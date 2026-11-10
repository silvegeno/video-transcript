from app.stt import build_utterances


def word(text, start, end, speaker=None):
    return {'word': text, 'start': start, 'end': end, 'speaker': speaker}


def test_speaker_change():
    result = build_utterances([word('Привет', 0, .2, 0), word('Здравствуйте', .3, .7, 1)])
    assert [u['speaker'] for u in result] == [0, 1]


def test_long_pause_and_time_bounds():
    result = build_utterances([word('один', 0, .5, 0), word('два', 1.6, 2, 0)])
    assert [(u['start'], u['end']) for u in result] == [(0, .5), (1.6, 2)]


def test_short_and_equal_pause_merge():
    result = build_utterances([word('  один ', 0, .5, 0), word(' два ', 1.5, 2, 0)])
    assert result == [{'speaker': 0, 'start': 0, 'end': 2, 'text': 'один два'}]


def test_empty():
    assert build_utterances([]) == []


def test_missing_speaker():
    assert build_utterances([{'word': 'текст', 'start': 0, 'end': 1}])[0]['speaker'] is None
