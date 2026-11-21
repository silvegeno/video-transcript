import pytest

from app.transcript import strip_fillers, transcript_lines


@pytest.mark.parametrize(('source', 'expected', 'count'), [
    ('Э-э, привет, гм!', 'привет!', 2),
    ('Это, эээ, очень, а-а-а, важно.', 'Это очень важно.', 2),
    ('МММ — продолжаем.', 'продолжаем.', 1),
    ('э-э эээ гм м-м ы-ы', '', 5),
    ('электричество, этаж, эмоция, грамм', 'электричество, этаж, эмоция, грамм', 0),
    ('а ну вот как бы то есть значит это', 'а ну вот как бы то есть значит это', 0),
    ('хмвнутри и электрохммм', 'хмвнутри и электрохммм', 0),
])
def test_strip_fillers_word_boundaries(source, expected, count):
    assert strip_fillers(source) == (expected, count)


def test_transcript_lines_timecodes_labels_and_long_utterances():
    utterances = [
        {'speaker': 0, 'start': 1, 'end': 130, 'text': 'длинная реплика'},
        {'speaker': 1, 'start': 240, 'end': 245, 'text': 'после четырёх минут'},
    ]
    assert transcript_lines(utterances, {'0': 'Анна'}) == [
        'Анна: длинная реплика', '[00:02:00]', '[00:04:00]',
        'Спикер 2: после четырёх минут']


def test_transcript_lines_skip_empty_clean_utterance_keep_crossed_timecode():
    utterances = [
        {'speaker': 0, 'start': 119, 'end': 120, 'text': 'э-э'},
        {'speaker': None, 'start': 121, 'end': 123, 'text': 'следующая реплика'},
    ]
    assert transcript_lines(utterances, {}, clean=True) == [
        '[00:02:00]', 'Спикер не определён: следующая реплика']


def test_transcript_lines_reject_nonpositive_interval():
    with pytest.raises(ValueError):
        transcript_lines([], {}, interval_seconds=0)


def test_detail_adds_views_without_mutating_stored_transcript(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'offline-test-only')
    from app import main
    saved = {'transcript': {'speaker_matching': 'single_request', 'utterances': [
        {'speaker': 0, 'start': 0, 'end': 1, 'text': 'э-э, пример'}]}, 'speaker_labels': {}}
    monkeypatch.setattr(main.storage, 'load', lambda _: saved)
    monkeypatch.delenv('TRANSCRIPT_TIMECODE_SEC', raising=False)
    response = main.meeting_detail('example')
    assert response['transcript']['lines'] == ['Спикер 1: э-э, пример']
    assert response['transcript']['lines_clean'] == ['Спикер 1: пример']
    assert response['transcript']['fillers_removed'] == 1
    assert 'lines' not in saved['transcript']


def test_old_meeting_gets_views_without_touching_saved_json(monkeypatch):
    """Встречи, обработанные до этапа 5, тоже получают тайм-коды и чистку."""
    monkeypatch.setenv('OPENROUTER_API_KEY', 'offline-test-only')
    from app import main
    saved = {'transcript': {'utterances': [{'speaker': 0, 'start': 0, 'end': 1, 'text': 'э-э'},
                                           {'speaker': 0, 'start': 130, 'end': 132, 'text': 'Слово'}]}}
    monkeypatch.setattr(main.storage, 'load', lambda _: saved)
    response = main.meeting_detail('old')
    assert response['transcript']['lines'] == ['Спикер 1: э-э', '[00:02:00]', 'Спикер 1: Слово']
    assert response['transcript']['lines_clean'] == ['[00:02:00]', 'Спикер 1: Слово']
    assert response['transcript']['fillers_removed'] == 1
    # сохранённые данные не переписываются: реплика, ставшая пустой, остаётся в JSON
    assert saved['transcript']['utterances'][0]['text'] == 'э-э'
    assert 'lines' not in saved['transcript']
