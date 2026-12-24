"""Автоматическое разбиение расшифровки на абзацы.

Текст не переписывается: алгоритм только расставляет границы между
предложениями. Работает без сети и без модели, поэтому одинаковый вход даёт
одинаковый результат.

Как выбираются границы:
1. Предложения режутся по знакам конца фразы (с оглядкой на сокращения «т. е.», «др.»).
2. Для каждой пары соседних фрагментов считается лексическая близость
   (TextTiling): чем меньше общих значимых слов у окна слева и окна справа,
   тем выше оценка шва по разрыву темы.
3. Оценка поднимается у фраз, которые открывают новую мысль: маркеры
   («Итак», «Теперь», «Отдельно», «Собственно», «Давайте»...) и вопросы
   к слушателям («как вы считаете», «напишите в чат»); короткие реплики
   вроде «Понятно.» оценку снижают.
4. Динамическое программирование выбирает набор швов: абзац не короче
   min_chars и не длиннее max_chars, каждый лишний шов платит penalty —
   так абзацев получается столько, сколько нужно для чтения, а не максимум.
"""
import collections
import math
import re

# Абзацы короткие: на телефоне 1200-1600 знаков читаются как стена текста.
# Замер на лекциях 4-1 и «Занятие 7»: 450-1000 даёт абзац ~700 знаков (5-7 предложений).
MIN_CHARS = 450
MAX_CHARS = 1000
PENALTY = 0.08
WINDOW = 8
CUE_WEIGHT = 0.15
AUDIENCE_WEIGHT = 0.1
SHORT_PENALTY = 0.05

# Русские стоп-слова и междометия: по ним тема не определяется.
_STOP = set("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только
ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него
до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут где есть надо ней для мы те их
чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой
совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при
наконец два об другой хоть после над больше тот через эти нас про всего них какая много разве три эту
моя впрочем свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между это
который которые которая которое которых котором также этих всем лишь такая такие такое есть являться
свой свои наших ваших этот эта эти того этому этой тех эти это значит типа короче просто вообще наверное
буквально как-то какой-то ага угу ээ нуу""".split())

# Огрублённые окончания: «безопасности/безопасность» → «безопасн», «объектов/объектам» → «объект».
_SUFFIXES = ("иями", "ями", "ами", "ого", "его", "ыми", "ими", "ания", "ения", "нию", "ние", "ния",
             "ний", "ную", "ной", "ных", "ные", "ный", "ание", "ение", "ость", "ские", "ский",
             "ской", "ство", "ства", "стве", "ому", "ему", "ешь", "ишь", "ете", "ите", "ала", "или",
             "ело", "ели", "ует", "ают", "ать", "ять", "ить", "еть", "ая", "ое", "ые", "ой", "ом",
             "ем", "ах", "ях", "ов", "ев", "ей", "ий", "ый", "ую", "юю", "им", "ым", "ее")

# Слова, с которых начинают новую мысль.
_OPENER = re.compile(
    r"^(?:итак|и вот|теперь|далее|дальше|собственно|отдельно|возвращаясь|с другой стороны|"
    r"второй момент|ещё один|еще один|другой момент|давайте|что касается|и последнее|подводя|"
    r"на этом|хорошо|смотрите|для примера|например|у нас\b|поэтому\b|тут другая|первоначально|"
    r"прокуратуру|а какая|а у нас|но у нас|здесь|и здесь|исходя из|с точки зрения|есть отдельные)", re.I)

# Обращения к аудитории и вопросы в чат: это всегда начало нового блока.
_AUDIENCE = re.compile(
    r"(?:как вы считаете|напишите[^.]{0,40}чат|кто из вас|кто в курсе|есть ли среди|"
    r"есть ли еще|есть ли ещё|как вы думаете)", re.I)

_ABBREV = {"т", "е", "к", "п", "д", "г", "гг", "др", "пр", "см", "ср", "стр", "им", "ул", "рис",
           "тыс", "млн", "млрд", "руб", "кол", "обл", "напр"}
_CANDIDATE = re.compile(r"(?<=[.!?…])\s+")
_WORD = re.compile(r"[0-9a-zа-я]+")
_TAIL_WORD = re.compile(r"([A-Za-zА-Яа-яЁё]+)\.$")


def _ends_with_abbrev(sentence):
    """«т. е.», «др.», «А. Иванов» — точка не конец фразы."""
    match = _TAIL_WORD.search(sentence)
    if not match:
        return False
    word = match.group(1)
    return word.casefold().replace('ё', 'е') in _ABBREV or (len(word) == 1 and word.isupper())


def split_sentences(text):
    """Режет на предложения; «т. е.», «др.», инициалы не считаются концом фразы."""
    parts = _CANDIDATE.split((text or '').strip())
    out = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if out and _ends_with_abbrev(out[-1]):
            out[-1] = f'{out[-1]} {part}'
            continue
        out.append(part)
    return out


def _stem(word):
    for suffix in _SUFFIXES:
        if len(word) - len(suffix) >= 4 and word.endswith(suffix):
            return word[:-len(suffix)]
    return word


def _tokens(sentence):
    words = _WORD.findall(sentence.casefold().replace('ё', 'е'))
    return [_stem(w) for w in words if w not in _STOP and (len(w) >= 4 or w.isdigit())]


def _cosine(left, right):
    if not left or not right:
        return 0.0
    shared = sum(v * right[k] for k, v in left.items() if k in right)
    norm_left = math.sqrt(sum(v * v for v in left.values()))
    norm_right = math.sqrt(sum(v * v for v in right.values()))
    return shared / (norm_left * norm_right) if norm_left and norm_right else 0.0


def _screen(sentences, window):
    counts = [collections.Counter(_tokens(s)) for s in sentences]
    total = len(sentences)
    similarity = [0.0] * (total + 1)
    for gap in range(1, total):
        left, right = collections.Counter(), collections.Counter()
        for index in range(max(0, gap - window), gap):
            left.update(counts[index])
        for index in range(gap, min(total, gap + window)):
            right.update(counts[index])
        similarity[gap] = _cosine(left, right)
    return similarity


def _scores(sentences, window=WINDOW, cue=CUE_WEIGHT, audience=AUDIENCE_WEIGHT,
            short=SHORT_PENALTY):
    similarity = _screen(sentences, window)
    total = len(sentences)
    scores = [0.0] * (total + 1)
    for gap in range(1, total):
        depth = (similarity[gap - 1] + similarity[gap + 1] - 2 * similarity[gap]) / 2 if gap + 1 < total else 0.0
        text = sentences[gap]
        if _OPENER.match(text):
            depth += cue
        if _AUDIENCE.search(text):
            depth += audience
        if len(text) < 40:
            depth -= short
        scores[gap] = depth
    return scores


def _boundaries(scores, prefix_chars, total, min_chars, max_chars, penalty):
    """DP: лучший набор границ при ограничениях на длину абзаца."""
    negative = float('-inf')
    best = [negative] * (total + 1)
    previous = [None] * (total + 1)
    best[0] = 0.0
    for end in range(1, total + 1):
        for start in range(end - 1, -1, -1):
            length = prefix_chars[end] - prefix_chars[start]
            if length > max_chars:
                break
            if length < min_chars or best[start] == negative:
                continue
            value = best[start] + scores[start] - (penalty if start else 0.0)
            if value > best[end]:
                best[end] = value
                previous[end] = start
    if previous[total] is None:
        return None
    starts = []
    end = total
    while end:
        start = previous[end]
        if start:
            starts.append(start)
        end = start
    return sorted(starts)


def _split_long_sentence(sentence, limit):
    """Фраза без знаков препинания длиннее limit режется по словам.

    Слабая модель STT (например, Whisper large-v3) может вернуть минуты текста
    без единой точки, и тогда одна «фраза» не влезает в max_chars — без этого
    весь текст остаётся одним абзацем.
    """
    if len(sentence) <= limit:
        return [sentence]
    pieces, current = [], ''
    for word in sentence.split():
        if current and len(current) + 1 + len(word) > limit:
            pieces.append(current)
            current = word
        else:
            current = f'{current} {word}'.strip()
    if current:
        pieces.append(current)
    return pieces


def _hard_split(text, max_chars):
    """Последний резерв: делим текст на куски по словам не длиннее max_chars."""
    pieces = []
    for word in text.split():
        if pieces and len(pieces[-1]) + 1 + len(word) <= max_chars:
            pieces[-1] = f'{pieces[-1]} {word}'
        else:
            pieces.append(word)
    return pieces or [text]


def split_paragraphs(text, *, min_chars=MIN_CHARS, max_chars=MAX_CHARS, penalty=PENALTY):
    """Текст → список абзацев. Слова и знаки препинания сохраняются до единого символа."""
    text = (text or '').strip()
    if not text:
        return []
    sentences = split_sentences(text)
    limit = max(200, max_chars // 2)
    sentences = [piece for sentence in sentences for piece in _split_long_sentence(sentence, limit)]
    if len(sentences) < 4 or len(text) <= max_chars:
        return [text]
    scores = _scores(sentences)
    prefix_chars = [0]
    for sentence in sentences:
        prefix_chars.append(prefix_chars[-1] + len(sentence) + 1)
    starts = _boundaries(scores, prefix_chars, len(sentences), min_chars, max_chars, penalty)
    if starts is None:
        # Ни один набор швов не уложился в лимиты (например, одно слово длиннее max_chars).
        return _hard_split(text, max_chars)
    bounds = [0] + starts + [len(sentences)]
    return [' '.join(sentences[a:b]) for a, b in zip(bounds, bounds[1:])]


MIN_MERGE = 350  # абзац короче — приклеиваем к соседу, если влезает в MAX_CHARS


def split_blocks(blocks, *, min_merge=MIN_MERGE, max_chars=MAX_CHARS):
    """Блоки чистки (текст одного говорящего кусками) → абзацы с меткой говорящего.

    Соседние блоки одного говорящего склеиваются: чистка режет лекцию на куски
    по символам, а границы абзацев должны считаться по смыслу, а не по кускам.
    Пустая строка, которую модель уже поставила внутри блока, остаётся границей.
    """
    runs, run_speaker, run_parts = [], None, []
    for block in blocks:
        text = (block.get('text') or '').strip()
        if not text:
            continue
        speaker = block.get('speaker')
        if run_parts and speaker != run_speaker:
            runs.append((run_speaker, ' '.join(run_parts)))
            run_parts = []
        run_speaker = speaker
        run_parts.append(text)
    if run_parts:
        runs.append((run_speaker, ' '.join(run_parts)))

    paragraphs = []
    for speaker, text in runs:
        pieces = []
        for piece in re.split(r'\n\s*\n', text):
            piece = piece.replace('\n', ' ').strip()
            if piece:
                pieces.extend(split_paragraphs(piece, max_chars=max_chars))
        paragraphs.extend({'speaker': speaker, 'text': part}
                          for part in _merge_short(pieces, min_merge, max_chars))
    return paragraphs


def _merge_short(pieces, min_merge, max_chars):
    """Короткий абзац (обрывок после модельного деления) приклеиваем к соседу."""
    merged = []
    for piece in pieces:
        if merged and len(piece) < min_merge and len(merged[-1]) + len(piece) + 1 <= max_chars:
            merged[-1] = f'{merged[-1]} {piece}'
        else:
            merged.append(piece)
    return merged
