"""Движки распознавания: polza.ai по докам и локальный Whisper — на заглушках."""
import json

from app import stt


class Response:
    status_code = 200
    is_error = False

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_polza_request_is_multipart_with_data_url(tmp_path, monkeypatch):
    audio = tmp_path / 'audio.ogg'
    audio.write_bytes(b'OggS test bytes')
    sent = {}

    def fake_post(url, data=None, headers=None, timeout=None):
        sent.update(url=url, data=data, headers=headers)
        return Response({'text': 'привет', 'segments': [
            {'text': 'привет', 'start': 0.0, 'end': 1.2, 'speaker': 0}]})

    monkeypatch.setattr(stt.httpx, 'post', fake_post)
    monkeypatch.setenv('POLZA_API_KEY', 'secret')
    data = stt.polza_request_transcription(audio, 'ai-sage/gigaam-v3-diarize', True)
    assert sent['url'].endswith('/audio/transcriptions')
    assert sent['headers']['Authorization'] == 'Bearer secret'
    assert sent['data']['file'].startswith('data:audio/ogg;base64,')
    assert sent['data']['model'] == 'ai-sage/gigaam-v3-diarize'
    assert sent['data']['response_format'] == 'verbose_json'
    assert data['segments'][0]['speaker'] == 0


def test_polza_requires_key(tmp_path, monkeypatch):
    monkeypatch.delenv('POLZA_API_KEY', raising=False)
    audio = tmp_path / 'audio.ogg'
    audio.write_bytes(b'x')
    try:
        stt.polza_request_transcription(audio, 'ai-sage/gigaam-v3', True)
    except stt.STTError as exc:
        assert exc.code == 'polza_unavailable'
    else:
        raise AssertionError('ожидали STTError')


def test_polza_segments_become_words_and_lecture_drops_speakers():
    payload = {'text': 'раз два', 'segments': [
        {'text': 'раз', 'start': 0.0, 'end': 0.5, 'speaker': 0},
        {'text': 'два', 'start': 0.6, 'end': 1.0, 'speaker': 1}]}
    dialog = stt.polza_words(payload, True)
    assert [w['speaker'] for w in dialog] == [0, 1]
    lecture = stt.polza_words(payload, False)
    assert [w['speaker'] for w in lecture] == [None, None]


def test_polza_speaker_markers_in_text():
    """Живой ответ polza: спикеры только маркерами [S0] в text, segments без поля speaker."""
    payload = {
        'text': '[S0] Привет. Давай обсудим запуск сайта. [S1] Привет. Структура устраивает. [S0] Согласна, нужен блок с ценами.',
        'segments': [
            {'start': 0.0, 'end': 5.0, 'text': 'Привет. Давай обсудим запуск сайта.'},
            {'start': 6.0, 'end': 10.0, 'text': 'Привет. Структура устраивает.'},
            {'start': 12.0, 'end': 18.0, 'text': 'Согласна, нужен блок с ценами.'},
        ]}
    words = stt.polza_words(payload, True)
    assert [w['speaker'] for w in words] == [0, 1, 0]
    assert '[S0]' not in ' '.join(w['word'] for w in words)
    assert words[1]['start'] == 6.0 and words[2]['end'] == 18.0


def test_polza_segment_split_when_speaker_changes_inside():
    payload = {
        'text': '[S0] Первая фраза. [S1] Вторая фраза.',
        'segments': [{'start': 0.0, 'end': 10.0,
                      'text': 'Первая фраза. Вторая фраза.'}]}
    words = stt.polza_words(payload, True)
    assert [w['speaker'] for w in words] == [0, 1]
    assert words[0]['word'] == 'Первая фраза.' and words[1]['word'] == 'Вторая фраза.'
    assert words[0]['end'] < words[1]['start'] + 0.01


def test_polza_lecture_ignores_markers():
    payload = {'text': '[S0] Одна реплика.', 'segments': [{'start': 0, 'end': 1, 'text': 'Одна реплика.'}]}
    words = stt.polza_words(payload, False)
    assert [w['speaker'] for w in words] == [None]
    assert words[0]['word'] == 'Одна реплика.'


def test_model_choice_depends_on_recording_type(monkeypatch):
    monkeypatch.setenv('STT_MODEL', 'elevenlabs/scribe-v2')
    monkeypatch.setenv('POLZA_STT_MODEL', 'ai-sage/gigaam-v3-diarize')
    monkeypatch.setenv('POLZA_STT_MODEL_LECTURE', 'ai-sage/gigaam-v3')
    assert stt.stt_model(True) == 'elevenlabs/scribe-v2'
    assert stt.polza_model(True) == 'ai-sage/gigaam-v3-diarize'
    assert stt.polza_model(False) == 'ai-sage/gigaam-v3'


def test_local_engine_maps_words_and_fails_loudly_without_library(monkeypatch):
    monkeypatch.setenv('WHISPER_MODEL_PATH', 'tiny')
    monkeypatch.setattr(stt, 'local_transcribe',
                        lambda path, prompt=None: ([{'word': 'привет', 'start': 0, 'end': 1, 'speaker': None}], 1.0))
    words, usage, model, diarized, text = stt.transcribe_part('x.ogg', 'local', True)
    assert model == 'whisper-local' and diarized is False
    assert words[0]['word'] == 'привет' and text == 'привет'
    assert usage['cost'] == 0


def test_unknown_engine_is_rejected_before_probing():
    try:
        stt.transcribe('missing.mp4', engine='magic')
    except stt.STTError as exc:
        assert exc.code == 'bad_engine'
    else:
        raise AssertionError('ожидали STTError')


def test_selected_local_model_is_passed_to_transcriber(monkeypatch):
    seen = {}
    monkeypatch.setenv('WHISPER_RUSSIAN_PATH', '/models/russian')
    def fake(path, prompt=None, model_path=None):
        seen.update(path=path, prompt=prompt, model_path=model_path)
        return [{'word': 'текст', 'start': 0, 'end': 1}], 1
    monkeypatch.setattr(stt, 'local_transcribe', fake)
    words, usage, model, diarized, text = stt.transcribe_part('audio.ogg', 'local_russian', False, prompt='термины')
    assert seen == {'path': 'audio.ogg', 'prompt': 'термины', 'model_path': '/models/russian'}
    assert model == 'local_russian' and not diarized and text == 'текст'


def test_additional_model_availability_requires_complete_download(monkeypatch, tmp_path):
    from app import main
    monkeypatch.setattr(main, 'local_stt_available', lambda: True)
    monkeypatch.setenv('WHISPER_RUSSIAN_PATH', str(tmp_path))
    assert not main.local_engine_available('local_russian')
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (tmp_path / name).write_bytes(b'x')
    assert main.local_engine_available('local_russian')
    (tmp_path / '.download-incomplete').touch()
    assert not main.local_engine_available('local_russian')
