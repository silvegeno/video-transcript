import json
from unittest.mock import Mock
import pytest
from app import summary
from app.stt import STTError


VALID = {'summary': 'Встреча', 'decisions': [], 'tasks': [], 'open_questions': []}


@pytest.mark.parametrize('wrapped', [False, True])
def test_valid_json(wrapped):
    content = json.dumps(VALID, ensure_ascii=False)
    if wrapped:
        content = '```json\n' + content + '\n```'
    assert summary.parse_summary(content, '')[0] == VALID


def test_filter_unsupported_owner_and_deadline():
    data = {**VALID, 'tasks': [{'text': 'Сделать', 'owner': 'Спикер 1', 'deadline': 'в пятницу'},
                               {'text': 'Ещё', 'owner': 'Анна', 'deadline': 'к четвергу'}]}
    parsed, dropped = summary.parse_summary(json.dumps(data, ensure_ascii=False), 'Спикер 1: сделать к ЧЕТВЕРГУ')
    assert parsed['tasks'][0]['owner'] == 'Спикер 1'
    assert parsed['tasks'][0]['deadline'] is None
    assert parsed['tasks'][1]['owner'] is None
    assert parsed['tasks'][1]['deadline'] == 'к четвергу'
    assert [x['field'] for x in dropped] == ['deadline', 'owner']


@pytest.mark.parametrize('bad', ['{', json.dumps({**VALID, 'extra': 1}),
                                 json.dumps({'summary': 'x'}), json.dumps({**VALID, 'tasks': {}})])
def test_invalid_response_retried_once(monkeypatch, bad):
    monkeypatch.setenv('OPENROUTER_API_KEY', 'test')
    response = Mock(is_error=False)
    response.json.return_value = {'choices': [{'message': {'content': bad}}], 'usage': {}}
    post = Mock(return_value=response)
    monkeypatch.setattr(summary.providers, 'provider_status', lambda *args: True)
    monkeypatch.setattr(summary.providers.httpx, 'post', post)
    with pytest.raises(STTError, match='дважды') as exc:
        summary.make_summary([{'speaker': 0, 'text': 'слова'}])
    assert exc.value.code == 'summary_failed'
    assert post.call_count == 2
