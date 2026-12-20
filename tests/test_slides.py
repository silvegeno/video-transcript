import math

import numpy as np

from tools.attach_slides import (anchor_to_paragraph, build_blocks, detect_segments,
                                 find_slide_bbox, match_pdf_page)


def test_bbox_and_small_region():
    frame = np.zeros((100, 100), dtype=np.uint8)
    frame[10:90, 5:85] = 255
    assert find_slide_bbox(frame, frame.shape) == (5, 10, 80, 80)
    frame[:] = 0
    frame[10:30, 10:30] = 255
    assert find_slide_bbox(frame, frame.shape) is None


def test_segments_merge_nearby_changes_and_handle_uint8():
    frames = np.zeros((50, 2, 2), dtype=np.uint8)
    frames[20:23] = 255
    frames[23:] = 100
    frames[40:] = 0
    assert detect_segments(frames, 1.5, 15) == [(0, 20), (20, 40), (40, 50)]
    assert detect_segments(np.empty((0, 2, 2)), 1.5, 15) == []


def test_pdf_match_threshold_ambiguity_and_missing_pages():
    thumb = np.zeros((2, 2))
    assert match_pdf_page(thumb, [thumb + 4, thumb + 20]) == (1, 4, 20)
    assert match_pdf_page(thumb, [thumb + 4, thumb + 5])[0] is None
    assert match_pdf_page(thumb, [thumb + 15, thumb + 40])[0] is None
    assert match_pdf_page(thumb, []) == (None, None, None)
    assert math.isinf(match_pdf_page(thumb, [thumb])[2])


def test_anchor_normalization_ambiguity_and_missing():
    paragraphs = ['Начало. Ёж, живёт здесь и читает книгу.', 'Другой текст.']
    assert anchor_to_paragraph('еж живет здесь и читает книгу', paragraphs, .8) == 0
    assert anchor_to_paragraph('неизвестные слова', paragraphs, .8) is None
    assert anchor_to_paragraph('ёж живёт здесь', paragraphs + [paragraphs[0]], .8) is None
    assert anchor_to_paragraph('!!!', paragraphs, .8) is None


def test_build_blocks_ignores_no_slide_and_formats_time():
    slides = [dict(index=1, image='slides/slide-01.png', source='pdf', pdf_page=4, kind='slide'),
              dict(index=2, kind='no-slide')]
    assert build_blocks([(3661, 3700), (3700, 3800)], slides, [3, None]) == [
        dict(slide='slides/slide-01.png', timecode='01:01:01', paragraph_index=3,
             source='pdf', pdf_page=4, index=1)]


def test_anchor_combines_short_utterances():
    from tools.attach_slides import anchor_query
    utterances = [{'start': 0, 'end': 1, 'text': 'Собственно, что нам'},
                  {'start': 1, 'end': 2, 'text': 'нужно сделать для защиты этих важных объектов'}]
    query, count = anchor_query(utterances, 0)
    assert count == 2
    assert anchor_to_paragraph(query, ['Вступление. Собственно что нам нужно сделать для защиты этих важных объектов'], .75) == 0


def test_short_or_dark_sparse_text_is_no_slide():
    from tools.attach_slides import is_no_slide
    assert is_no_slide(4.99, 'много слов на белом слайде', .9, 2)
    assert is_no_slide(5, 'Следующий урок', .3, None)
    assert not is_no_slide(5, None, .3, None)
    assert not is_no_slide(5, 'раз два три четыре', .3, None)


def test_best_pdf_match_uses_both_frames():
    from tools.attach_slides import best_frame_match
    page = np.zeros((2, 2))
    index, result = best_frame_match([page + 30, page + 3], [page, page + 40])
    assert index == 1
    assert result == (1, 3, 37)
