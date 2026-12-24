"""Заголовки разделов: модель только называет абзацы, мусор отбрасывается."""
from io import BytesIO

from docx import Document

from app import sections
from app.export import build_docx


def test_parse_sections_drops_bad_entries():
    content = ('```json\n{"sections": ['
               '{"paragraph": 0, "title": "«Начало»"},'
               '{"paragraph": 9, "title": "Нет такого абзаца"},'
               '{"paragraph": 2, "title": "   "},'
               '{"paragraph": "3", "title": "Тема 3."}]}\n```')
    items = sections.parse_sections(content, 4)
    assert items == [{'paragraph': 0, 'title': 'Начало'}, {'paragraph': 3, 'title': 'Тема 3'}]


def test_parse_sections_rejects_garbage():
    assert sections.parse_sections('не JSON', 5) is None
    assert sections.parse_sections('{"sections": [{"paragraph": -1, "title": "x"}]}', 5) is None
    assert sections.parse_sections('{"sections": []}', 5) is None


def test_build_sections_skips_short_text(monkeypatch):
    monkeypatch.setattr(sections.providers, 'chat_completion',
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError('не должен вызываться')))
    assert sections.build_sections(['Один абзац.', 'Второй абзац.']) is None


def test_build_sections_uses_provider_cascade(monkeypatch):
    seen = {}

    def fake(messages, **kwargs):
        seen['prompt'] = messages[0]['content']
        seen['model'] = kwargs['model']
        return {'content': '{"sections": [{"paragraph": 0, "title": "Введение"}, '
                           '{"paragraph": 2, "title": "Форматы файлов"}]}',
                'usage': {'prompt_tokens': 100, 'completion_tokens': 20}, 'provider': 'normahub'}

    monkeypatch.setattr(sections.providers, 'chat_completion', fake)
    monkeypatch.setattr(sections.providers, 'key_present', lambda provider: True)
    result = sections.build_sections(['Первый абзац.', 'Второй абзац.', 'Третий абзац.'],
                                     model='glm-5.3-flash')
    assert [item['title'] for item in result['items']] == ['Введение', 'Форматы файлов']
    assert result['provider'] == 'normahub'
    assert result['usage']['cost'] is not None and result['usage']['cost'] > 0
    assert '"0"' in seen['prompt'] and 'Первый абзац.' in seen['prompt']


def test_build_sections_returns_none_on_provider_failure(monkeypatch):
    def fail(*args, **kwargs):
        raise sections.providers.ProviderError('нет связи')

    monkeypatch.setattr(sections.providers, 'chat_completion', fail)
    monkeypatch.setattr(sections.providers, 'key_present', lambda provider: True)
    assert sections.build_sections(['Раз.', 'Два.', 'Три.']) is None


def test_docx_export_puts_section_headings_before_paragraphs():
    meeting = {
        'file_name': 'lecture.mp4',
        'polish': {
            'paragraphs': [{'speaker': None, 'text': 'Первый абзац.'},
                           {'speaker': None, 'text': 'Второй абзац.'}],
            'sections': {'items': [{'paragraph': 1, 'title': 'Форматы файлов'}]},
        },
    }
    doc = Document(BytesIO(build_docx(meeting, '.')))
    texts = [paragraph.text for paragraph in doc.paragraphs]
    assert 'Форматы файлов' in texts
    assert texts.index('Форматы файлов') < texts.index('Второй абзац.')
