"""Pure helpers for readable transcript views; stored utterances stay untouched."""
import re


_TOKEN = r'(?:э(?:-э){0,2}|ээ+|а-а(?:-а)?|м{2,}|м-м|гм|хм|ы-ы)'
_FILLER = re.compile(
    rf'(?<!\w){_TOKEN}(?!\w)',
    re.IGNORECASE,
)
_FILLER_WITH_SEPARATORS = re.compile(
    rf'(?:(?<=\w)[,;:—–-]\s*|(?<!\w)[,;:—–-]*\s*)?(?<!\w){_TOKEN}(?!\w)\s*[,;:—–-]*(?!\w)',
    re.IGNORECASE)


def strip_fillers(text):
    """Remove only the explicitly listed nonlexical tokens at word boundaries."""
    if not text:
        return '', 0
    removed = len(list(_FILLER.finditer(text)))
    cleaned = _FILLER_WITH_SEPARATORS.sub(' ', text)
    # Drop conversational separators left around a deleted filler while retaining
    # sentence-ending punctuation (. ! ?) and all lexical tokens.
    cleaned = re.sub(r'\s+([,;:])', r'\1', cleaned)
    cleaned = re.sub(r'([,;:])\s*([,;:])', r'\1', cleaned)
    cleaned = re.sub(r'\s+([.!?])', r'\1', cleaned)
    cleaned = re.sub(r'\s{2,}', ' ', cleaned).strip()
    return cleaned, removed


def transcript_lines(utterances, labels, *, interval_seconds=120, clean=False, lecture=False):
    """Format utterances with time markers before the next utterance at each tick."""
    if interval_seconds <= 0:
        raise ValueError('interval_seconds must be positive')
    labels = labels or {}
    lines, tick = [], interval_seconds
    pending = []
    for utterance in utterances:
        start = float(utterance.get('start') or 0)
        while tick <= start:
            h, rem = divmod(int(tick), 3600)
            m, s = divmod(rem, 60)
            pending.append(f'[{h:02d}:{m:02d}:{s:02d}]')
            tick += interval_seconds
        text = utterance.get('text') or ''
        if clean:
            text, _ = strip_fillers(text)
            if not text:
                continue
        speaker = utterance.get('speaker')
        label = labels.get(str(speaker)) or labels.get(speaker)
        if not label:
            label = f'Спикер {speaker + 1}' if isinstance(speaker, int) else 'Спикер не определён'
        lines.extend(pending)
        pending.clear()
        lines.append(text if lecture and speaker is None else f'{label}: {text}')
    # pending markers at EOF have no following speech and are intentionally omitted.
    return lines


_SERVICE_PHRASES = {
    'да', 'нет', 'угу', 'ага', 'а', 'а?', 'ну', 'так', 'что', 'что?',
    'понятно', 'спасибо', 'хорошо', 'ясно', 'конечно', 'прошу прощения',
    'да да', 'да безусловно', 'прошу',
}
_WORD = re.compile(r'\w+', re.UNICODE)


def _normalize_service_text(text):
    return ' '.join(_WORD.findall((text or '').casefold().replace('ё', 'е')))


def strip_service_lines(utterances):
    """Filter whole short service utterances, retaining yes/no answers to questions."""
    kept = []
    previous_was_question = False
    for utterance in utterances:
        text = utterance.get('text') or ''
        normalized = _normalize_service_text(text)
        word_count = len(_WORD.findall(text))
        is_short_service = word_count <= 3 and normalized in _SERVICE_PHRASES
        is_answer = normalized in {'да', 'нет'} and previous_was_question
        if not (is_short_service and not is_answer):
            kept.append(utterance)
        previous_was_question = text.rstrip().endswith('?')
    return kept
