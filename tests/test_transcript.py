import pytest

from app.transcript import strip_fillers, strip_service_lines, transcript_lines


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


@pytest.mark.parametrize('text', ['да.', 'УГУ!', 'а?', 'понятно.', 'спасибо!', 'да, да.',
                                  'да, безусловно', 'ПРОШУ ПРОЩЕНИЯ.'])
def test_strip_service_lines_removes_listed_short_phrases(text):
    assert strip_service_lines([{'speaker': 0, 'start': 0, 'end': 1, 'text': text}]) == []


@pytest.mark.parametrize('answer', ['да.', 'НЕТ!'])
def test_strip_service_lines_preserves_yes_no_answers_after_question(answer):
    utterances = [
        {'speaker': 0, 'start': 0, 'end': 1, 'text': 'Вы согласны?'},
        {'speaker': 1, 'start': 1.1, 'end': 1.4, 'text': answer},
    ]
    assert strip_service_lines(utterances) == utterances


@pytest.mark.parametrize('text', ['да, я подтверждаю', 'нет, я не согласен',
                                  'это содержательная реплика', 'позже'])
def test_strip_service_lines_keeps_content_and_unlisted_phrases(text):
    utterance = {'speaker': 0, 'start': 0, 'end': 1, 'text': text}
    assert strip_service_lines([utterance]) == [utterance]


def test_service_lines_keep_time_markers_and_count_removed_lines():
    utterances = [
        {'speaker': 0, 'start': 119, 'end': 120, 'text': 'угу.'},
        {'speaker': 1, 'start': 122, 'end': 124, 'text': 'Продолжаем.'},
    ]
    retained = strip_service_lines(utterances)
    assert len(utterances) - len(retained) == 1
    assert transcript_lines(retained, {}, clean=True) == [
        '[00:02:00]', 'Спикер 2: Продолжаем.']


def test_service_lines_can_remove_all_replies():
    assert strip_service_lines([{'text': 'ага.'}, {'text': 'Спасибо!'}]) == []


def test_detail_adds_views_without_mutating_stored_transcript(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'offline-test-only')
    from app import main
    saved = {'transcript': {'speaker_matching': 'single_request', 'utterances': [
        {'speaker': 0, 'start': 0, 'end': 1, 'text': 'э-э, пример'},
        {'speaker': 1, 'start': 1, 'end': 1.2, 'text': 'угу.'}]}, 'speaker_labels': {}}
    monkeypatch.setattr(main.storage, 'load', lambda _: saved)
    monkeypatch.delenv('TRANSCRIPT_TIMECODE_SEC', raising=False)
    response = main.meeting_detail('example')
    assert response['transcript']['lines'] == ['Спикер 1: э-э, пример', 'Спикер 2: угу.']
    assert response['transcript']['lines_clean'] == ['Спикер 1: пример', 'Спикер 2: угу.']
    assert response['transcript']['fillers_removed'] == 1
    assert response['transcript']['lines_service_clean'] == ['Спикер 1: пример']
    assert response['transcript']['service_lines_removed'] == 1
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
    assert response['transcript']['lines_service_clean'] == ['[00:02:00]', 'Спикер 1: Слово']
    assert response['transcript']['service_lines_removed'] == 0
    # сохранённые данные не переписываются: реплика, ставшая пустой, остаётся в JSON
    assert saved['transcript']['utterances'][0]['text'] == 'э-э'
    assert 'lines' not in saved['transcript']
