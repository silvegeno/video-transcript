"""LLM post-editing of a transcript: fillers out, broken lines joined into paragraphs.

The polished text is an *additional* representation. Strict transcript, stored
utterances and summary are never modified by this module.

Safety rule: the editor may only delete and re-punctuate. Every accepted block is
checked against its source — numbers must survive unchanged, no new words may
appear, and the word order must stay close to the original. A block that fails
the check is discarded and the source text is kept.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import collections
import difflib
import json
import os
import re

import httpx

from app.paragraphs import split_blocks

# Цены нормы (доллары за миллион токенов), замер 2026-12-13 по /v1/models.
PRICES = {
    'glm-5.3-flash': (0.025, 0.10),
    'gpt-6-luna': (0.035, 0.12),
}
DEFAULT_MODEL = 'glm-5.3-flash'
DEFAULT_BASE_URL = 'https://api.normahub.cc/v1'

PROMPT = """Ты редактор стенограммы. Ниже фрагмент автоматической расшифровки.

Разрешено:
- удалять слова-паразиты (ну, вот, это, как бы, значит, типа, короче, то есть), междометия (э-э, а-а, мм, гм, ага, угу), повторы слогов и слов, обрывки и брошенные фразы;
- исправлять пунктуацию и заглавные буквы, склеивать разорванные предложения;
- делить результат на абзацы по 3-6 предложений.

Запрещено: добавлять любые новые слова, пересказывать, сокращать смысл, менять порядок слов, числа, имена и термины, ставить заголовки и комментарии.

Верни только готовый текст, без пояснений.

Расшифровка:
"""

_WORD = re.compile(r'[0-9a-zа-я]+')
_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')
_PREFIX = re.compile(r'^(?:готовый текст|текст|результат|отредактированный текст)\s*:\s*', re.I)


def normalize(text):
    return _WORD.findall((text or '').casefold().replace('ё', 'е'))


def check_block(source, edited):
    """Return (ok, reason). Accepts deletions and punctuation only."""
    edited = _PREFIX.sub('', (edited or '').strip()).strip().strip('«»"').strip()
    if not edited:
        return False, 'пустой ответ'
    if edited.lstrip().startswith('{') or edited.lstrip().startswith('['):
        return False, 'вернулся JSON'
    src_words, out_words = normalize(source), normalize(edited)
    if not out_words:
        return False, 'нет слов'
    src_numbers = collections.Counter(_NUMBER.findall(source))
    out_numbers = collections.Counter(_NUMBER.findall(edited))
    if src_numbers != out_numbers:
        return False, 'изменились числа'
    extra = collections.Counter(out_words) - collections.Counter(src_words)
    allowed = max(2, len(src_words) // 200)
    if sum(extra.values()) > allowed:
        return False, 'добавлены слова: ' + ', '.join(list(extra)[:5])
    matcher = difflib.SequenceMatcher(None, src_words, out_words, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    if matched / len(out_words) < 0.95:
        return False, 'переписан порядок слов'
    return True, ''


def build_blocks(utterances, *, recording_type='dialog', chunk_chars=7000):
    """Group utterances into editable blocks.

    Lecture: consecutive speech up to ``chunk_chars`` — the editor joins the
    broken lines inside a block. Dialog: one block per speaker turn, so speaker
    labels survive and the editor never has to reason about who is talking.
    """
    blocks = []
    for utterance in utterances:
        text = (utterance.get('text') or '').strip()
        if not text:
            continue
        speaker = utterance.get('speaker')
        last = blocks[-1] if blocks else None
        joinable = (
            last is not None
            and (recording_type != 'dialog' or last['speaker'] == speaker)
            and len(last['text']) + len(text) + 1 <= chunk_chars
        )
        if joinable:
            last['text'] += ' ' + text
        else:
            blocks.append({'speaker': speaker, 'text': text})
    return blocks


_SENTENCE = re.compile(r'(?<=[.!?…])\s+')


def _split_long(text, chunk_chars):
    """Один блок не должен превышать chunk_chars: длинный текст режется по предложениям."""
    if len(text) <= chunk_chars:
        return [text]
    parts, current = [], ''
    for sentence in _SENTENCE.split(text):
        if current and len(current) + len(sentence) + 1 > chunk_chars:
            parts.append(current)
            current = sentence
        else:
            current = f'{current} {sentence}'.strip()
    if current:
        parts.append(current)
    return parts


def _batches(blocks, chunk_chars, max_items):
    """Несколько блоков в один запрос: 700 коротких реплик — это 700 HTTP-вызовов иначе."""
    batch, size = [], 0
    for index, block in enumerate(blocks):
        for piece in _split_long(block['text'], chunk_chars):
            if batch and (size + len(piece) > chunk_chars or len(batch) >= max_items):
                yield batch
                batch, size = [], 0
            batch.append((index, piece))
            size += len(piece) + 8
    if batch:
        yield batch


GROUP_PROMPT = """Ты редактор стенограммы. На вход приходит JSON-объект: ключ — номер фрагмента, значение — текст автоматической расшифровки.

Разрешено:
- удалять слова-паразиты (ну, вот, это, как бы, значит, типа, короче, то есть), междометия (э-э, а-а, мм, гм, ага, угу), повторы слов и слогов, обрывки и брошенные фразы;
- исправлять пунктуацию и заглавные буквы, склеивать разорванные предложения.

Важно: удаляй только то, без чего смысл фразы не меняется. Частицы и союзы «не», «ни», «пока», «уже», «только», «же», «ли», «бы», «ведь», «даже», «но», «зато» оставляй — они несут смысл («пока не предложили» и «не предложили» — разное).

Запрещено: добавлять любые новые слова, пересказывать, сокращать смысл, менять порядок слов, числа, имена и термины, ставить заголовки и комментарии. Внутри значения можно делить текст на абзацы пустой строкой — это помогает читать длинную расшифровку.

Ответ — только JSON-объект с теми же ключами и тем же числом фрагментов; значение — очищенный текст. Если во фрагменте нечего удалять, верни его без изменений.

Фрагменты:
"""


def _parse_json_object(content):
    text = (content or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-z]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text).strip()
    start, end = text.find('{'), text.rfind('}')
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def polish_group(items, *, model, base_url, api_key, timeout=180, attempts=2):
    """Один запрос на группу фрагментов. Возвращает {ключ: (текст, ok, причина)} и usage."""
    import time as _time
    payload = {'model': model, 'temperature': 0,
               'messages': [{'role': 'user',
                             'content': GROUP_PROMPT + json.dumps({k: t for k, t in items}, ensure_ascii=False)}]}
    usage_total = {'prompt_tokens': 0, 'completion_tokens': 0}
    for attempt in range(attempts):
        try:
            response = httpx.post(f'{base_url}/chat/completions',
                                  headers={'Authorization': f'Bearer {api_key}'},
                                  json=payload, timeout=timeout)
        except httpx.RequestError as exc:
            if attempt + 1 < attempts:
                _time.sleep(1.5)
                continue
            return ({k: (t, False, f'сеть: {exc.__class__.__name__}') for k, t in items}, usage_total)
        if response.is_error:
            if response.status_code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                _time.sleep(2.0)
                continue
            return ({k: (t, False, f'HTTP {response.status_code}') for k, t in items}, usage_total)
        try:
            data = response.json()
            content = data['choices'][0]['message'].get('content') or ''
        except (ValueError, KeyError, IndexError, TypeError):
            return ({k: (t, False, 'некорректный ответ') for k, t in items}, usage_total)
        usage = data.get('usage') or {}
        usage_total['prompt_tokens'] += usage.get('prompt_tokens') or 0
        usage_total['completion_tokens'] += usage.get('completion_tokens') or 0
        parsed = _parse_json_object(content)
        if parsed is None:
            # Модель ответила не JSON — пробуем ещё раз, ответ уже оплачен.
            if attempt + 1 < attempts:
                continue
            return ({k: (t, False, 'ответ не JSON') for k, t in items}, usage_total)
        results = {}
        for key, source in items:
            value = parsed.get(key)
            if not isinstance(value, str) or not value.strip():
                results[key] = (source, False, 'фрагмент потерян')
                continue
            ok, reason = check_block(source, value)
            if ok:
                results[key] = (_PREFIX.sub('', value.strip()).strip().strip('«»"').strip(), True, '')
            else:
                results[key] = (source, False, reason)
        return results, usage_total
    return ({k: (t, False, 'не удалось') for k, t in items}, usage_total)


def estimate_cost(model, prompt_tokens, completion_tokens):
    prices = PRICES.get(model)
    if not prices:
        return None
    return round(prices[0] * (prompt_tokens or 0) / 1e6 + prices[1] * (completion_tokens or 0) / 1e6, 6)


def polish_transcript(utterances, *, recording_type='dialog', model=None, base_url=None,
                      api_key=None, chunk_chars=7000, max_workers=3, timeout=180):
    """Clean every block; blocks that fail verification stay untouched."""
    model = model or os.environ.get('POLISH_MODEL') or DEFAULT_MODEL
    base_url = (base_url or os.environ.get('POLISH_BASE_URL') or DEFAULT_BASE_URL).rstrip('/')
    api_key = api_key or os.environ.get('POLISH_API_KEY') or os.environ.get('NORMAHUB_API_KEY')
    if not api_key:
        raise RuntimeError('Не задан ключ для чистки текста (POLISH_API_KEY).')
    chunk_chars = int(os.environ.get('POLISH_CHUNK_CHARS') or chunk_chars)
    blocks = build_blocks(utterances, recording_type=recording_type, chunk_chars=chunk_chars)
    if not blocks:
        raise RuntimeError('В расшифровке нет текста для чистки.')
    groups = list(_batches(blocks, chunk_chars, int(os.environ.get('POLISH_BATCH_ITEMS') or 20)))

    def run(group):
        items = [(str(pos + 1), piece) for pos, (_, piece) in enumerate(group)]
        results, usage = polish_group(items, model=model, base_url=base_url, api_key=api_key,
                                      timeout=timeout)
        return group, results, usage

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        outcomes = list(pool.map(run, groups))

    texts = [[] for _ in blocks]
    failed = []
    prompt_tokens = completion_tokens = 0
    for group, results, usage in outcomes:
        prompt_tokens += usage['prompt_tokens']
        completion_tokens += usage['completion_tokens']
        for pos, (index, source) in enumerate(group):
            text, ok, reason = results.get(str(pos + 1), (source, False, 'фрагмент потерян'))
            texts[index].append(text)
            if not ok:
                failed.append({'reason': reason, 'chars': len(source)})
    polished = [{'speaker': b['speaker'], 'text': ' '.join(texts[i]).strip() or b['text']}
                for i, b in enumerate(blocks)]
    return {
        'model': model,
        'blocks': polished,
        # Готовые абзацы по смыслу. Блоки — куски запроса к модели по ~7000 знаков,
        # их границы не совпадают с границами абзацев, поэтому считается отдельно.
        'paragraphs': split_blocks(polished),
        'chunks': len(groups),
        'chunks_failed': len(failed),
        'failures': failed,
        'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
                  'cost': estimate_cost(model, prompt_tokens, completion_tokens)},
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
