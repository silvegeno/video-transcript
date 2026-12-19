"""Словари терминов: подсказка для STT, автовыбор темы, отсечение эха промпта."""
import sys
import types

from app import stt, terms


def test_every_topic_gives_a_prompt_within_budget():
    for topic in ('court', 'infosec', 'ai'):
        prompt = terms.prompt_for(topic)
        assert prompt, topic
        assert prompt.startswith(terms.INTRO[topic])
        assert len(prompt) <= terms.MAX_PROMPT_CHARS
        # Первый термин из списка обязан попасть в подсказку.
        assert terms.TERMS[topic][0] in prompt


def test_prompts_carry_topic_terms():
    assert 'ФСТЭК' in terms.prompt_for('infosec')
    assert '187-ФЗ' in terms.prompt_for('infosec')
    assert 'истец' in terms.prompt_for('court')
    assert 'промпт' in terms.prompt_for('ai')


def test_prompt_is_trimmed_not_cut_mid_term(monkeypatch):
    """Длинный TERMS_EXTRA не должен ломать подсказку: лишнее отбрасывается целиком."""
    monkeypatch.setenv('TERMS_EXTRA', ', '.join(['очень длинный термин для проверки бюджета'] * 40))
    prompt = terms.prompt_for('court')
    assert len(prompt) <= terms.MAX_PROMPT_CHARS
    assert prompt.endswith('.')
    assert 'длинный термин для провер' in prompt or prompt.endswith('Термины:.')


def test_unknown_topic_means_no_prompt():
    assert terms.prompt_for('astrology') == ''
    assert terms.resolve('astrology', 'x.mp4') == (None, '')
    assert terms.resolve('auto', 'запись без темы 12.mp4') == (None, '')


def test_auto_topic_from_file_name():
    assert terms.guess_topic('3 Структура ФЗ№187 1.mp4') == 'infosec'
    assert terms.guess_topic('лекция_КИИ_21.mp4') == 'infosec'
    assert terms.guess_topic('Заседание арбитражного суда 12.03.mp4') == 'court'
    assert terms.guess_topic('семинар по промптам.mp4') == 'ai'
    # Короткий ключ не должен срабатывать внутри слова: «России» — не тема про ИИ.
    assert terms.guess_topic('новости России.mp4') is None


def test_explicit_topic_wins_over_file_name():
    topic, prompt = terms.resolve('court', 'лекция_КИИ.mp4')
    assert topic == 'court' and 'истец' in prompt


def test_prompt_echo_detection():
    prompt = terms.prompt_for('infosec')
    echo = 'Лекция по информационной безопасности и защите информации. Термины: ФСТЭК, ГосСОПКА, НКЦКИ.'
    assert terms.is_prompt_echo(echo, 0.0, prompt) is True
    assert terms.is_prompt_echo(echo, 300.0, prompt) is False  # позже 60 с — это уже речь
    assert terms.is_prompt_echo('Обсуждаем структуру закона и сроки перехода.', 1.0, prompt) is False
    assert terms.is_prompt_echo(echo, 0.0, '') is False


def test_polza_receives_prompt(tmp_path, monkeypatch):
    audio = tmp_path / 'a.ogg'
    audio.write_bytes(b'OggS')

    class Response:
        status_code = 200
        is_error = False

        def json(self):
            return {'text': 'привет', 'segments': [{'text': 'привет', 'start': 0, 'end': 1}]}

    sent = {}

    def fake_post(url, data=None, headers=None, timeout=None):
        sent.update(data=data)
        return Response()

    monkeypatch.setattr(stt.httpx, 'post', fake_post)
    monkeypatch.setenv('POLZA_API_KEY', 'secret')
    stt.polza_request_transcription(audio, 'ai-sage/gigaam-v3', True, prompt='ФСТЭК, ГосСОПКА')
    assert sent['data']['prompt'] == 'ФСТЭК, ГосСОПКА'


def test_openrouter_receives_prompt(tmp_path, monkeypatch):
    audio = tmp_path / 'a.ogg'
    audio.write_bytes(b'OggS')

    class Response:
        status_code = 200
        is_error = False

        def json(self):
            return {'text': 'привет', 'words': []}

    sent = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        sent.update(payload=json)
        return Response()

    monkeypatch.setattr(stt.httpx, 'post', fake_post)
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret')
    stt.request_transcription(audio, 'elevenlabs/scribe-v2', True, prompt='истец, ответчик')
    assert sent['payload']['prompt'] == 'истец, ответчик'

    sent.clear()
    stt.request_transcription(audio, 'elevenlabs/scribe-v2', True)
    assert 'prompt' not in sent['payload']


def test_local_engine_passes_initial_prompt_and_drops_echo(tmp_path, monkeypatch):
    audio = tmp_path / 'a.ogg'
    audio.write_bytes(b'OggS')
    prompt = 'Лекция по информационной безопасности и защите информации. Термины: ФСТЭК, ГосСОПКА.'
    seen = {}

    class Segment:
        def __init__(self, text, start, words):
            self.text, self.start, self.words = text, start, words

    class Word:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    class FakeModel:
        def __init__(self, path, device=None, compute_type=None):
            pass

        def transcribe(self, path, **kwargs):
            seen.update(kwargs)
            info = types.SimpleNamespace(duration=5.0)
            segments = [
                Segment('Лекция по информационной безопасности и защите информации. Термины: ФСТЭК, ГосСОПКА.',
                        0.0, [Word('ФСТЭК', 0.0, 0.5)]),
                Segment('Обсуждаем приказ 239.', 3.0, [Word('Обсуждаем', 3.0, 3.4), Word('приказ', 3.4, 3.9)]),
            ]
            return iter(segments), info

    module = types.ModuleType('faster_whisper')
    module.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, 'faster_whisper', module)
    monkeypatch.setattr(stt, '_WHISPER', {})

    words, duration = stt.local_transcribe(audio, prompt=prompt)
    assert seen['initial_prompt'] == prompt
    assert [w['word'] for w in words] == ['Обсуждаем', 'приказ']  # эхо промпта выброшено
    assert duration == 5.0


def test_local_engine_without_prompt_sends_none(tmp_path, monkeypatch):
    audio = tmp_path / 'a.ogg'
    audio.write_bytes(b'OggS')
    seen = {}

    class FakeModel:
        def __init__(self, path, device=None, compute_type=None):
            pass

        def transcribe(self, path, **kwargs):
            seen.update(kwargs)
            return iter([]), types.SimpleNamespace(duration=1.0)

    module = types.ModuleType('faster_whisper')
    module.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, 'faster_whisper', module)
    monkeypatch.setattr(stt, '_WHISPER', {})

    stt.local_transcribe(audio)
    assert seen['initial_prompt'] is None


def test_misheard_terms_are_normalised():
    words = [{'word': 'Госсофкой,', 'start': 0, 'end': 1, 'speaker': None},
             {'word': 'в', 'start': 1, 'end': 1.2, 'speaker': None},
             {'word': 'стэк', 'start': 1.2, 'end': 1.5, 'speaker': None},
             {'word': 'НКЦКИ', 'start': 1.5, 'end': 2, 'speaker': None}]
    fixed, applied = terms.fix_words(words, 'infosec')
    assert [w['word'] for w in fixed][0] == 'ГосСОПКА,'
    assert fixed[3]['word'] == 'НКЦКИ'  # уже канон — не трогаем
    assert {'from': 'Госсофкой', 'to': 'ГосСОПКА'} in applied
    assert len(applied) == 1


def test_common_words_are_not_touched():
    """Обычные слова не должны попадать под правила канона."""
    for word in ('стекло', 'совет', 'Лора', 'промпты', 'коаперация'):
        assert terms.fix_word(word, 'infosec') is None
        assert terms.fix_word(word, 'ai') is None
    words = [{'word': 'совет', 'start': 0, 'end': 1}, {'word': 'Лора', 'start': 1, 'end': 2}]
    fixed, applied = terms.fix_words(words, 'ai')
    assert applied == [] and [w['word'] for w in fixed] == ['совет', 'Лора']


def test_fixes_can_be_switched_off(monkeypatch):
    monkeypatch.setenv('TERMS_FIXES', '0')
    words = [{'word': 'Госсофкой', 'start': 0, 'end': 1}]
    fixed, applied = terms.fix_words(words, 'infosec')
    assert applied == [] and fixed[0]['word'] == 'Госсофкой'


def test_no_topic_means_no_fixes():
    words = [{'word': 'Госсофкой', 'start': 0, 'end': 1}]
    fixed, applied = terms.fix_words(words, None)
    assert applied == []
def test_kii_abbreviations_fit_in_infosec_prompt():
    from app import terms
    prompt = terms.prompt_for('infosec')
    for abbreviation in ('ЗОКИИ', 'ОКИИ', 'АСУП', 'АРМ', 'УБИ', 'ЦКЭ', 'ЭТХ'):
        assert abbreviation in prompt
    assert len(prompt) <= terms.MAX_PROMPT_CHARS

