"""Export a decorated meeting to a .docx with transcript and slides."""
from datetime import datetime
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor


def _slide_segments(meeting):
    slides = meeting.get('slides')
    if not isinstance(slides, dict):
        return []
    return [item for item in (slides.get('segments') or []) if item.get('kind') == 'slide']


def _add_slide(doc, meeting_dir, segment):
    image = segment.get('image')
    if not image:
        return
    path = Path(meeting_dir) / image
    if not path.is_file():
        return
    caption = segment.get('timecode') or ''
    label = f"⏱ {caption} · Слайд {segment.get('index')}" if caption else f"Слайд {segment.get('index')}"
    doc.add_picture(str(path), width=Cm(15.5))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    line = doc.add_paragraph()
    line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = line.add_run(label)
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x69, 0x77, 0x89)


def _add_text(doc, text):
    paragraph = doc.add_paragraph(text)
    paragraph.paragraph_format.space_after = Pt(8)
    paragraph.paragraph_format.line_spacing = 1.25
    return paragraph


def build_docx(meeting, meeting_dir):
    """Build a .docx from a decorated meeting (polish.paragraphs + slide images)."""
    doc = Document()
    for style_name in ('Normal', 'Heading 1', 'Heading 2', 'Heading 3', 'List Bullet'):
        try:
            doc.styles[style_name].font.size = Pt(12)
        except KeyError:
            pass
    section = doc.sections[0]
    section.left_margin = section.right_margin = Cm(2.2)
    section.top_margin = section.bottom_margin = Cm(1.8)

    title = doc.add_heading(f"Расшифровка: {meeting.get('file_name') or 'запись'}", level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    meta = []
    created = meeting.get('created_at')
    if created:
        try:
            meta.append(datetime.fromisoformat(created.replace('Z', '+00:00')).strftime('%d.%m.%Y %H:%M'))
        except ValueError:
            meta.append(created)
    if meeting.get('recording_type') == 'lecture':
        meta.append('лекция')
    if meta:
        p = doc.add_paragraph(' · '.join(meta))
        p.runs[0].font.size = Pt(10)
        p.runs[0].font.color.rgb = RGBColor(0x69, 0x77, 0x89)

    summary = meeting.get('summary')
    if isinstance(summary, dict):
        doc.add_heading('Конспект', level=2)
        sections = (('Краткое содержание', summary.get('summary')),
                    ('Решения', summary.get('decisions')),
                    ('Задачи', summary.get('tasks')),
                    ('Открытые вопросы', summary.get('open_questions')))
        for name, value in sections:
            doc.add_heading(name, level=3)
            if isinstance(value, list):
                if not value:
                    _add_text(doc, 'Не обсуждалось')
                for item in value:
                    if isinstance(item, dict):
                        text = item.get('text') or item.get('question') or str(item)
                        extras = []
                        if item.get('owner'):
                            extras.append(f"исполнитель: {item['owner']}")
                        if item.get('deadline'):
                            extras.append(f"срок: {item['deadline']}")
                        if extras:
                            text = f"{text} ({', '.join(extras)})"
                    else:
                        text = str(item)
                    doc.add_paragraph(text, style='List Bullet')
            else:
                _add_text(doc, value or 'Не обсуждалось')

    doc.add_heading('Расшифровка', level=2)
    slides = _slide_segments(meeting)
    by_paragraph = {}
    unanchored = []
    for segment in slides:
        index = segment.get('paragraph_index')
        if isinstance(index, int):
            by_paragraph.setdefault(index, []).append(segment)
        else:
            unanchored.append(segment)

    polish = meeting.get('polish') or {}
    paragraphs = polish.get('paragraphs') if isinstance(polish, dict) else None
    sections = ((polish.get('sections') or {}).get('items') or []) if isinstance(polish, dict) else []
    titles = {}
    for item in sections:
        if isinstance(item, dict) and isinstance(item.get('paragraph'), int) and item.get('title'):
            titles[item['paragraph']] = str(item['title'])
    if not (isinstance(paragraphs, list) and paragraphs):
        transcript = meeting.get('transcript') or {}
        paragraphs = transcript.get('lines') or transcript.get('lines_clean') or []
        titles = {}
    if not paragraphs:
        paragraphs = [line for line in ((meeting.get('transcript') or {}).get('text') or '').split('\n\n') if line.strip()]

    for index, paragraph in enumerate(paragraphs):
        title = titles.get(index)
        if title:
            doc.add_heading(title, level=3)
        for segment in by_paragraph.get(index, []):
            _add_slide(doc, meeting_dir, segment)
        text = paragraph if isinstance(paragraph, str) else (paragraph.get('text') if isinstance(paragraph, dict) else str(paragraph))
        if text:
            _add_text(doc, text)
    if unanchored:
        doc.add_heading('Слайды без привязки', level=2)
        for segment in unanchored:
            _add_slide(doc, meeting_dir, segment)

    for paragraph in doc.paragraphs:
        for run in paragraph.runs:
            run.font.size = Pt(12)

    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
