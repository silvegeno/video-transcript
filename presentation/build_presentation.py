from pathlib import Path
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'project-presentation.pptx'
prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
BLANK = prs.slide_layouts[6]
W, H = 13.333, 7.5
C = {
    'bg': 'F5F7FB', 'white': 'FFFFFF', 'navy': '14263F', 'text': '42556D',
    'muted': '77869A', 'line': 'E3E9F1', 'blue': '2B5DE8', 'blue_pale': 'EAF0FF',
    'mint': '219B80', 'mint_pale': 'E8F6F2', 'gold': 'C28B2C', 'gold_pale': 'FFF5DF',
    'dark': '101F35',
}
FONT = 'Aptos'

def rgb(hexv):
    return RGBColor.from_string(hexv)

def rect(slide, x, y, w, h, fill, radius=True, line=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
                                   Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid(); shape.fill.fore_color.rgb = rgb(fill)
    shape.line.fill.background() if not line else None
    if line:
        shape.line.color.rgb = rgb(line); shape.line.width = Pt(.8)
    if radius:
        try: shape.adjustments[0] = .12
        except Exception: pass
    return shape

def txt(slide, x, y, w, h, text, size=16, color=None, bold=False,
        font=FONT, align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, margin=0,
        italic=False, fit=True, spacing=1.0):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.margin_left = Inches(margin); tf.margin_right = Inches(margin)
    tf.margin_top = Inches(margin); tf.margin_bottom = Inches(margin)
    tf.vertical_anchor = valign
    p = tf.paragraphs[0]; p.alignment = align; p.space_after = Pt(0); p.line_spacing = spacing
    r = p.add_run(); r.text = text
    r.font.name = font; r.font.size = Pt(size); r.font.bold = bold; r.font.italic = italic
    r.font.color.rgb = rgb(color or C['navy'])
    if fit:
        try: tf.fit_text(font_family=font, max_size=size)
        except Exception: pass
    return box

def rich_lines(slide, x, y, w, h, lines, size=15, color=None, bullet=False, gap=7):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.margin_left = Inches(0); tf.margin_right = Inches(0); tf.margin_top = Inches(0); tf.margin_bottom = Inches(0)
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(gap); p.line_spacing = 1.08
        if bullet:
            p.text = '•  ' + line
            p.font.name = FONT; p.font.size = Pt(size); p.font.color.rgb = rgb(color or C['text'])
        else:
            r = p.add_run(); r.text = line; r.font.name = FONT; r.font.size = Pt(size); r.font.color.rgb = rgb(color or C['text'])
    return box

def image_cover(slide, filename, x, y, w, h, border=True):
    path = ROOT / filename
    pic = slide.shapes.add_picture(str(path), Inches(x), Inches(y), width=Inches(w), height=Inches(h))
    iw, ih = pic.image.size
    ir, tr = iw / ih, w / h
    if ir > tr:
        visible = tr / ir
        crop = (1 - visible) / 2
        pic.crop_left = crop; pic.crop_right = crop
    else:
        visible = ir / tr
        crop = (1 - visible) / 2
        pic.crop_top = crop; pic.crop_bottom = crop
    if border:
        frame = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        frame.fill.background(); frame.line.color.rgb = rgb(C['line']); frame.line.width = Pt(1)
        try: frame.adjustments[0] = .02
        except Exception: pass
    return pic

def image_contain(slide, filename, x, y, w, h, frame=True):
    if frame:
        rect(slide, x, y, w, h, C['white'], line=C['line'])
    path = ROOT / filename
    from PIL import Image
    with Image.open(path) as im:
        ir = im.width / im.height
    tr = w / h
    if ir >= tr:
        actual_w = w
        actual_h = w / ir
    else:
        actual_h = h
        actual_w = h * ir
    px = x + (w - actual_w) / 2
    py = y + (h - actual_h) / 2
    return slide.shapes.add_picture(str(path), Inches(px), Inches(py), width=Inches(actual_w), height=Inches(actual_h))

def bg(slide, color=None):
    fill = slide.background.fill; fill.solid(); fill.fore_color.rgb = rgb(color or C['bg'])

def top(slide, label, title, sub=None, num=None):
    txt(slide, .68, .42, 7.8, .24, label.upper(), 9, C['blue'], True, spacing=1)
    txt(slide, .68, .82, 11.7, .58, title, 28, C['navy'], True, spacing=.96)
    if sub: txt(slide, .7, 1.48, 11.6, .42, sub, 12, C['muted'], spacing=1.05)
    if num is not None:
        txt(slide, 12.15, .46, .5, .23, f'{num:02d} / 09', 9, C['muted'], True, align=PP_ALIGN.RIGHT)

def footer(slide, num):
    line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(.68), Inches(7.12), Inches(11.98), Inches(.012))
    line.fill.solid(); line.fill.fore_color.rgb = rgb(C['line']); line.line.fill.background()
    txt(slide, .7, 7.2, 6, .18, 'AI-BUSINESS-PROJECTS  ·  AI-КОНСПЕКТ ВСТРЕЧ', 8, C['muted'], True)
    txt(slide, 12, 7.2, .6, .18, f'{num:02d}', 8, C['muted'], True, align=PP_ALIGN.RIGHT)

def card(slide, x, y, w, h, title, body, accent=C['blue'], index=None):
    rect(slide, x, y, w, h, C['white'], line=C['line'])
    if index:
        txt(slide, x+.2, y+.2, .42, .24, index, 9, accent, True)
    txt(slide, x+.23, y+.56, w-.46, .45, title, 16, C['navy'], True)
    txt(slide, x+.23, y+1.08, w-.46, h-1.2, body, 11, C['text'], spacing=1.07)

# 1. Cover
s = prs.slides.add_slide(BLANK); bg(s, C['white'])
rect(s, 0, 0, .12, H, C['blue'], False)
txt(s, .72, .55, 4.2, .3, 'AI-BUSINESS-PROJECTS', 10, C['blue'], True)
rect(s, .72, 1.28, 1.16, .34, C['blue_pale'])
txt(s, .83, 1.36, .98, .16, 'ПРОДУКТОВЫЙ ПРОТОТИП', 7, C['blue'], True)
txt(s, .72, 1.95, 5.35, 1.55, 'Расшифровка\nвстреч', 38, C['navy'], True, spacing=.91)
txt(s, .75, 3.75, 4.7, .78, 'Полный текст записи и конспект —\nс решениями, задачами и вопросами.', 17, C['text'], spacing=1.1)
for i,(label,width) in enumerate([('MP4 / WebM',1.38),('Русская речь',1.42),('Длинные записи',1.58)]):
    x=.75+sum(v[1]+.13 for v in [('MP4 / WebM',1.38),('Русская речь',1.42),('Длинные записи',1.58)][:i])
    rect(s,x,5.05,width,.4,C['bg'])
    txt(s,x+.1,5.16,width-.2,.15,label,9,C['text'],True,align=PP_ALIGN.CENTER)
txt(s,.75,6.36,4.8,.3,'От загрузки видео до результата, который можно сохранить.',10,C['muted'])
image_contain(s,'img1.png',6.35,.72,6.35,5.78)
rect(s,11.72,5.88,.82,.55,C['white'],line=C['line'])
txt(s,11.82,6.01,.62,.26,'Текст →',10,C['blue'],True,align=PP_ALIGN.CENTER)
footer(s,1)

# 2. Product task
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Задача проекта','После встречи важные детали не должны теряться','Прототип превращает локальную видеозапись в доступный текст и структуру для дальнейшей работы.',2)
rect(s,.7,2.18,4.15,3.98,C['navy'])
txt(s,1.02,2.52,3.42,.32,'СЦЕНАРИЙ',9,'AFC2E2',True)
txt(s,1.02,3.02,3.45,1.17,'Одна запись —\nпонятный результат',25,C['white'],True,spacing=.95)
txt(s,1.02,4.55,3.35,1.0,'Загрузить видео с компьютера. Получить полную расшифровку с говорящими и краткий конспект.',13,'D4DEEC',spacing=1.1)
card(s,5.18,2.18,3.45,1.85,'Краткое содержание','О чём шла речь — в сжатом виде.',C['blue'],'01')
card(s,8.92,2.18,3.45,1.85,'Решения','О чём участники договорились.',C['mint'],'02')
card(s,5.18,4.3,3.45,1.85,'Задачи','Что нужно сделать после встречи.',C['gold'],'03')
card(s,8.92,4.3,3.45,1.85,'Открытые вопросы','Что осталось нерешённым.',C['blue'],'04')
footer(s,2)

# 3. Process
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Сценарий работы','От файла на компьютере — к рабочему материалу','Без подключения аккаунтов видеосервисов и без анализа изображения: обрабатывается звуковая дорожка.',3)
image_cover(s,'img2.png',.72,2.0,11.9,2.25)
steps=[('01','Загрузить','MP4 или WebM'),('02','Распознать','Русская речь и метки говорящих'),('03','Структурировать','Содержание, решения, задачи, вопросы'),('04','Сохранить','История встречи и текстовый файл')]
for i,(n,t,b) in enumerate(steps):
    x=.78+i*3.0
    txt(s,x,4.72,.55,.25,n,10,C['blue'],True)
    txt(s,x,5.08,2.65,.38,t,15,C['navy'],True)
    txt(s,x,5.52,2.55,.62,b,10,C['text'],spacing=1.04)
    if i<3:
        txt(s,x+2.62,5.08,.25,.25,'→',14,C['muted'],True,align=PP_ALIGN.CENTER)
footer(s,3)

# 4. Upload interface
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Пользовательский интерфейс','Загрузка начинается прямо на рабочей странице','Обработка запускается автоматически; список встреч сохраняет доступ к предыдущим результатам.',4)
image_cover(s,'img3.png',.7,2.03,8.25,4.22)
rect(s,9.32,2.04,3.28,4.2,C['white'],line=C['line'])
for i,(num,title,body) in enumerate([
 ('A','Выбор файла','Кнопка загрузки или перетаскивание.'),
 ('B','Статус','Состояние обработки видно в списке.'),
 ('C','Повторный доступ','Результаты остаются после обновления страницы.'),
]):
    yy=2.37+i*1.18
    rect(s,9.57,yy,.34,.34,C['blue_pale'])
    txt(s,9.65,yy+.08,.18,.13,num,8,C['blue'],True)
    txt(s,10.05,yy-.02,2.2,.32,title,13,C['navy'],True)
    txt(s,10.05,yy+.37,2.25,.5,body,10,C['text'],spacing=1.05)
footer(s,4)

# 5. Structured note
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Конспект','Четыре раздела помогают быстро сориентироваться','Если в записи нет решений, задач или открытых вопросов, система явно сообщает об этом.',5)
rect(s,.72,2.08,4.0,4.2,C['white'],line=C['line'])
labels=[('01','Содержание','Ключевые темы встречи'),('02','Решения','Договорённости участников'),('03','Задачи','Следующие действия'),('04','Открытые вопросы','То, что требует продолжения')]
for i,(n,t,d) in enumerate(labels):
    yy=2.37+i*.91
    txt(s,1.0,yy,.42,.2,n,9,C['blue'],True)
    txt(s,1.53,yy-.02,2.65,.28,t,12,C['navy'],True)
    txt(s,1.53,yy+.32,2.82,.28,d,9,C['muted'])
    if i<3:
        ln=s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1.0), Inches(yy+.73), Inches(3.2), Inches(.01)); ln.fill.solid(); ln.fill.fore_color.rgb=rgb(C['line']); ln.line.fill.background()
image_cover(s,'img4.png',5.05,2.08,7.55,4.25)
footer(s,5)

# 6. Transcript
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Полная расшифровка','Текст встречи можно читать и забирать с собой','Реплики отображаются с метками говорящих; готовую расшифровку можно скачать в .txt.',6)
image_cover(s,'img5.png',.7,2.02,8.0,3.86)
image_cover(s,'img6.png',8.95,2.02,3.65,1.35)
rect(s,8.95,3.64,3.65,2.24,C['white'],line=C['line'])
txt(s,9.25,3.92,3.0,.34,'ПОЛНЫЙ ТЕКСТ',9,C['blue'],True)
txt(s,9.25,4.42,3.0,.82,'Спикер 1: реплика\nСпикер 2: ответ',15,C['navy'],True,spacing=1.35)
txt(s,9.25,5.48,3.0,.22,'Сохранение одним нажатием',9,C['muted'])
footer(s,6)

# 7. Speaker labels
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Работа с говорящими','Метки можно настроить под реальную встречу','Система использует номера спикеров; пользователь может дать имена или объединить дублирующиеся метки.',7)
image_cover(s,'img8.png',.75,2.12,5.85,2.42)
image_cover(s,'img7.png',6.9,2.12,5.7,2.42)
card(s,.76,4.76,3.72,1.56,'Переименование','Присвоить метке имя и сохранить его.',C['blue'],'01')
card(s,4.82,4.76,3.72,1.56,'Объединение','Свести две метки к одному говорящему.',C['mint'],'02')
card(s,8.88,4.76,3.72,1.56,'Исполнители и сроки','Показываются только если прозвучали в записи.',C['gold'],'03')
footer(s,7)

# 8. Costs/results table
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Проверка на записях','Стоимость растёт вместе с длительностью аудио','Примеры по сохранённым результатам; длительность видео измерена через ffprobe.',8)
# Table frame and rows
x0,y0= .75,2.05
widths=[4.15,1.85,2.0,1.8,1.8]
headers=['Тестовая запись','Длительность','Распознавание','Конспект','Всего']
xx=x0
for w,hdr in zip(widths,headers):
    rect(s,xx,y0,w,.48,C['navy'],radius=False)
    txt(s,xx+.1,y0+.13,w-.2,.19,hdr,9,C['white'],True,align=PP_ALIGN.LEFT if xx==x0 else PP_ALIGN.CENTER)
    xx+=w
rows=[
('Монолог','00:31','$0.001691','$0.000292','$0.001983'),
('Диалог MP4','02:13','$0.007955','$0.000905','$0.008859'),
('Диалог WebM','02:11','$0.007955','$0.001490','$0.009444'),
('Структура 187-ФЗ','35:12','$0.129039','$0.003663','$0.132702'),
('ЕвроТранс','38:47','$0.142175','$0.006353','$0.148528'),
('Введение','1:25:22','$0.312981','$0.000932','$0.313913'),
]
for ri,row in enumerate(rows):
    yy=y0+.48+ri*.56
    fill=C['white'] if ri%2==0 else 'F0F3F8'
    xx=x0
    for ci,(w,value) in enumerate(zip(widths,row)):
        rect(s,xx,yy,w,.56,fill,radius=False,line=C['line'])
        txt(s,xx+.1,yy+.19,w-.2,.19,value,10,C['navy'] if ci in (0,4) else C['text'],ci in (0,4),align=PP_ALIGN.LEFT if ci==0 else PP_ALIGN.CENTER)
        xx+=w
rect(s,.75,6.12,11.0,.45,C['mint_pale'])
txt(s,.96,6.24,10.6,.17,'Итоговая сумма — фактическая usage.cost распознавания плюс стоимость конспекта. Это ориентиры, не фиксированный тариф.',9,C['mint'],True)
footer(s,8)

# 9. Architecture and next step
s=prs.slides.add_slide(BLANK); bg(s); top(s,'Техническая основа','Локальный прототип с подготовкой к развёртыванию','Данные результата остаются на диске; исходное видео после обработки удаляется.',9)
# architecture flow
arch=[('Веб-страница','Загрузка и история'),('FastAPI','Фоновая обработка'),('FFmpeg','Извлечение аудио'),('OpenRouter','Речь и конспект'),('JSON','Результаты встречи')]
for i,(title,sub) in enumerate(arch):
    x=.75+i*2.48
    rect(s,x,2.12,2.08,1.12,C['white'],line=C['line'])
    txt(s,x+.14,2.37,1.8,.25,title,12,C['navy'],True,align=PP_ALIGN.CENTER)
    txt(s,x+.12,2.76,1.84,.2,sub,8,C['muted'],align=PP_ALIGN.CENTER)
    if i<4: txt(s,x+2.12,2.51,.3,.23,'→',14,C['blue'],True,align=PP_ALIGN.CENTER)
# bottom cards
rect(s,.75,3.65,5.42,2.55,C['navy'])
txt(s,1.06,3.95,4.8,.27,'СТЕК И ХРАНЕНИЕ',9,'AFC2E2',True)
txt(s,1.06,4.4,4.7,.43,'Python · FastAPI · FFmpeg · Docker',16,C['white'],True)
txt(s,1.06,5.0,4.72,.74,'JSON-карточка на встречу сохраняет расшифровку, конспект, метки говорящих и стоимость.',11,'D4DEEC',spacing=1.08)
rect(s,6.48,3.65,6.1,2.55,C['white'],line=C['line'])
txt(s,6.82,3.95,5.36,.27,'ГРАНИЦЫ ПРОТОТИПА',9,C['blue'],True)
rich_lines(s,6.82,4.42,5.3,1.45,[
 'AI-расшифровку и конспект нужно проверять по записи.',
 'Точные повторы с сохранённым SHA-256 не отправляются повторно.',
 'Для VPS подготовлены compose и инструкция; серверная проверка остаётся за владельцем.'
],10,C['text'],bullet=True,gap=8)
txt(s,.78,6.58,11.8,.24,'AI-Business-Projects  ·  От прикладной задачи — к проверяемому прототипу',10,C['muted'],True)
footer(s,9)

# Metadata
prs.core_properties.title = 'AI-конспект встреч по видеозаписи'
prs.core_properties.subject = 'Описание проекта: задача, интерфейс, результаты, стоимость и архитектура'
prs.core_properties.author = 'AI-Business-Projects'
prs.core_properties.keywords = 'видеозапись, расшифровка, конспект, OpenRouter, FFmpeg'
prs.save(OUT)
print(f'created={OUT}')
print(f'slides={len(prs.slides)}')
print(f'bytes={OUT.stat().st_size}')
