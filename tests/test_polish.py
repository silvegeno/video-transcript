"""Проверки чистки текста: редактор только удаляет, проверка ловит добавленное."""
import json

import pytest

from app import polish


def test_check_block_accepts_deletions_and_punctuation():
    source = 'Ну, вот, я думаю, что э-э договор нужно уточнить. Сроки, значит, тоже.'
    edited = 'Я думаю, что договор нужно уточнить. Сроки тоже.'
    ok, reason = polish.check_block(source, edited)
    assert ok, reason


def test_check_block_rejects_added_words():
    source = 'Договор нужно уточнить.'
    edited = 'Договор нужно внимательно уточнить и согласовать.'
    ok, reason = polish.check_block(source, edited)
    assert not ok
    assert 'слова' in reason or 'переписан' in reason


def test_check_block_rejects_changed_numbers():
    ok, reason = polish.check_block('Первая очередь — 12 объектов.', 'Первая очередь — 13 объектов.')
    assert not ok
    assert 'числ' in reason


def test_check_block_rejects_rewrite():
    source = 'Мы обсудили сроки и договорились перенести поставку.'
    edited = 'Обсуждали сроки, поставку решили перенести.'
    ok, _ = polish.check_block(source, edited)
    assert not ok


def test_group_request_cleans_each_fragment(monkeypatch):
    sent = {}

    class Response:
        is_error = False
        def json(self):
            return {'choices': [{'message': {'content': '{"1": "Первая реплика.", "2": "Вторая реплика."}'}}],
                    'usage': {'prompt_tokens': 42, 'completion_tokens': 9}}

    def fake_post(url, headers=None, **kwargs):
        sent['payload'] = kwargs['json']
        return Response()

    monkeypatch.setattr(polish.httpx, 'post', fake_post)
    items = [('1', 'Ну, первая реплика.'), ('2', 'Вот, вторая реплика.')]
    results, usage = polish.polish_group(items, model='glm-5.3-flash', base_url='http://x/v1', api_key='t')
    assert results['1'][0] == 'Первая реплика.' and results['1'][1]
    assert results['2'][0] == 'Вторая реплика.' and results['2'][1]
    assert usage == {'prompt_tokens': 42, 'completion_tokens': 9}
    assert '"1"' in sent['payload']['messages'][0]['content']


def test_many_short_turns_are_batched_into_few_requests(monkeypatch):
    calls = []

    class Response:
        is_error = False
        def __init__(self, body):
            self.body = body
        def json(self):
            return {'choices': [{'message': {'content': self.body}}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1}}

    def fake_post(url, headers=None, **kwargs):
        content = kwargs['json']['messages'][0]['content']
        fragments = json.loads(content[content.index('{'):])
        calls.append(len(fragments))
        # Редактор-заглушка удаляет только филлер: это законная правка.
        return Response(json.dumps({k: v.replace('Ну, ', '') for k, v in fragments.items()},
                                   ensure_ascii=False))

    monkeypatch.setattr(polish.httpx, 'post', fake_post)
    utterances = [{'speaker': i % 2, 'text': f'Ну, реплика номер {i}.'} for i in range(40)]
    result = polish.polish_transcript(utterances, recording_type='dialog', api_key='t', chunk_chars=200)
    assert result['chunks'] <= 6
    assert result['chunks_failed'] == 0
    assert len(result['blocks']) == 40


def test_build_blocks_joins_lecture_lines_and_keeps_dialog_turns():
    utterances = [{'speaker': None, 'text': 'раз'}, {'speaker': None, 'text': 'два'},
                  {'speaker': None, 'text': 'три'}]
    blocks = polish.build_blocks(utterances, recording_type='lecture')
    assert [b['text'] for b in blocks] == ['раз два три']
    dialog = [{'speaker': 0, 'text': 'вопрос'}, {'speaker': 1, 'text': 'ответ'}]
    blocks = polish.build_blocks(dialog, recording_type='dialog')
    assert [(b['speaker'], b['text']) for b in blocks] == [(0, 'вопрос'), (1, 'ответ')]


def test_polish_transcript_keeps_source_when_block_fails(monkeypatch):
    class Response:
        is_error = False
        def json(self):
            return {'choices': [{'message': {'content': '{"1": "Посторонний текст без исходных слов."}'}}],
                    'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}

    monkeypatch.setattr(polish.httpx, 'post', lambda *a, **k: Response())
    result = polish.polish_transcript([{'speaker': None, 'text': 'Исходная реплика лекции.'}],
                                      recording_type='lecture', api_key='test')
    assert result['blocks'][0]['text'] == 'Исходная реплика лекции.'
    assert result['chunks_failed'] == 1
    assert result['failures'][0]['reason']


def test_polish_transcript_applies_cleaned_block(monkeypatch):
    class Response:
        is_error = False
        def json(self):
            return {'choices': [{'message': {'content': '{"1": "Исходная реплика лекции."}'}}],
                    'usage': {'prompt_tokens': 10, 'completion_tokens': 5}}

    monkeypatch.setattr(polish.httpx, 'post', lambda *a, **k: Response())
    result = polish.polish_transcript([{'speaker': None, 'text': 'Ну, вот, исходная реплика лекции.'}],
                                      recording_type='lecture', api_key='test')
    assert result['blocks'][0]['text'] == 'Исходная реплика лекции.'
    assert result['chunks_failed'] == 0
    assert result['usage']['cost'] > 0


def test_polish_requires_api_key(monkeypatch):
    for name in ('OPENROUTER_API_KEY', 'POLZA_API_KEY', 'VSELLM_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv('POLISH_API_KEY', raising=False)
    monkeypatch.delenv('NORMAHUB_API_KEY', raising=False)
    with pytest.raises(RuntimeError):
        polish.polish_transcript([{'speaker': None, 'text': 'текст'}], recording_type='lecture')
