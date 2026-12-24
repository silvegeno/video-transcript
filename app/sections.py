"""Заголовки разделов для вычитки: модель только называет готовые абзацы.

Текст расшифровки не меняется — результат это список
``[{'paragraph': N, 'title': '...'}]``, где N — номер абзаца, перед которым
стоит заголовок. Модель ошибается и придумывает лишнее, поэтому ответ
проверяется: индексы существуют, заголовок короткий, повторов нет.
"""
import json
import os
import re

from app import providers
from app.polish import estimate_cost

PROMPT = """Ты редактор расшифровки лекции. На вход приходит JSON-объект: номер абзаца — его текст.

Раздели текст на смысловые разделы и придумай каждому короткий заголовок на русском языке (2-6 слов, без кавычек, нумерации и точки в конце). Раздел — это 2-5 соседних абзацев об одной теме; если текст короткий и тема одна, можно один раздел.

Верни только JSON-объект вида {"sections": [{"paragraph": 0, "title": "..."}]}. Поле paragraph — номер первого абзаца раздела; первый раздел всегда начинается с абзаца 0. Не придумывай фактов, которых нет в тексте.

Абзацы:
"""

MAX_TITLE = 80
_FENCES = re.compile(r'^\s*```(?:json)?\s*|\s*```\s*$', re.I)


def _clean_title(value):
    title = re.sub(r'\s+', ' ', value.strip().strip('«»"\'“”‘’'))
    title = title.lstrip('#*-–— ').strip()
    if title.endswith('.') and not title.endswith('..'):
        title = title[:-1]
    return title.strip()


def parse_sections(content, count):
    """Ответ модели → проверенный список заголовков (или None, если ничего годного)."""
    text = _FENCES.sub('', (content or '').strip())
    start = text.find('{')
    if start == -1:
        return None
    try:
        data = json.loads(text[start:text.rfind('}') + 1])
    except ValueError:
        return None
    if isinstance(data, dict):
        data = data.get('sections')
    if not isinstance(data, list):
        return None
    items = {}
    for entry in data:
        if not isinstance(entry, dict):
            continue
        index, title = entry.get('paragraph'), entry.get('title')
        if isinstance(index, str) and index.strip().isdigit():
            index = int(index.strip())
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < count:
            continue
        if not isinstance(title, str):
            continue
        title = _clean_title(title)
        if not title or len(title) > MAX_TITLE:
            continue
        items.setdefault(index, title)
    if not items:
        return None
    return [{'paragraph': index, 'title': items[index]} for index in sorted(items)]


def build_sections(paragraphs, *, model=None, timeout=120):
    """Абзацы (строки или {'text': ...}) → {'model', 'provider', 'items', 'usage'} или None."""
    texts = []
    for item in paragraphs or []:
        part = item.get('text') if isinstance(item, dict) else item
        texts.append((part or '').strip())
    texts = [part for part in texts if part]
    if len(texts) < 3:
        return None
    model = providers.resolve_model(model or os.environ.get('POLISH_MODEL'), 'glm-5.3-flash')
    if not any(providers.key_present(p) for p in providers.PROVIDERS):
        return None
    prompt = PROMPT + json.dumps({str(i): text for i, text in enumerate(texts)}, ensure_ascii=False)
    try:
        payload = providers.chat_completion(
            [{'role': 'user', 'content': prompt}], model=model, temperature=0,
            max_tokens=1500, response_format={'type': 'json_object'}, timeout=timeout)
    except providers.ProviderError:
        return None
    items = parse_sections(payload.get('content') or '', len(texts))
    if not items:
        return None
    usage = payload.get('usage') or {}
    cost = estimate_cost(model, usage.get('prompt_tokens'), usage.get('completion_tokens'))
    return {'model': model, 'provider': payload.get('provider'), 'items': items,
            'usage': {**usage, 'cost': cost}}


def attach(polish, *, model=None):
    """Дописать заголовки разделов в результат чистки. Ошибка сети не валит чистку."""
    paragraphs = polish.get('paragraphs') if isinstance(polish, dict) else None
    result = build_sections(paragraphs or [], model=model or (polish or {}).get('model'))
    if result:
        polish['sections'] = result
    return result
