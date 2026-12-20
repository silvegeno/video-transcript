"""Extract slides shown in a video and place them before transcript paragraphs.

Requires numpy and ffmpeg/ffprobe. PDF rendering optionally uses PyMuPDF; OCR
optionally uses Tesseract with Russian language data. Product code calls
``extract_slides``; the standalone CLI lives in ``tools/attach_slides.py``.
"""
from collections import Counter
from datetime import datetime, timezone
import difflib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np


def find_slide_bbox(gray_frame, shape):
    frame = np.asarray(gray_frame).reshape(shape[:2])
    mask = frame > 200
    rows = np.flatnonzero(mask.mean(axis=1) > .25)
    cols = np.flatnonzero(mask.mean(axis=0) > .25)
    if not len(rows) or not len(cols):
        return None
    x, y = int(cols[0]), int(rows[0])
    w, h = int(cols[-1] - x + 1), int(rows[-1] - y + 1)
    return (x, y, w, h) if w * h >= frame.size * .4 else None


def detect_segments(frames, threshold, min_gap):
    frames = np.asarray(frames)
    if not len(frames):
        return []
    differences = np.abs(np.diff(frames.astype(np.float32), axis=0)).mean(axis=(1, 2))
    events = np.flatnonzero(differences > threshold) + 1
    starts = [0]
    for event in events:
        if event - starts[-1] >= min_gap:
            starts.append(int(event))
    return [(start, starts[i + 1] if i + 1 < len(starts) else len(frames))
            for i, start in enumerate(starts)]


def match_pdf_page(slide_thumb, page_thumbs):
    scores = sorted((float(np.abs(np.asarray(slide_thumb, dtype=float) -
                                  np.asarray(page, dtype=float)).mean()), i + 1)
                    for i, page in enumerate(page_thumbs))
    if not scores:
        return None, None, None
    best, number = scores[0]
    second = scores[1][0] if len(scores) > 1 else math.inf
    return (number if best <= 14 and best * 1.35 < second else None, best, second)


def _words(text):
    return re.findall(r'[^\W_]+', text.lower().replace('ё', 'е'), re.UNICODE)


def anchor_to_paragraph(utterance_text, paragraphs, min_score):
    query = _words(utterance_text)[:8]
    if not query:
        return None
    matches = []
    for i, paragraph in enumerate(paragraphs):
        words = _words(paragraph.get('text', '') if isinstance(paragraph, dict) else paragraph)
        # Compare short windows, allowing words removed during polishing.
        best = 0.0
        query_counts = Counter(query)
        for length in range(max(1, len(query) - 2), len(query) + 3):
            if length > len(words):
                continue
            counts = Counter(words[:length])
            for start in range(len(words) - length + 1):
                # The word multiset intersection is an upper bound on the
                # ordered match used by SequenceMatcher.
                overlap = sum(min(counts[word], count) for word, count in query_counts.items())
                if 2 * overlap / (len(query) + length) >= min_score:
                    candidate = words[start:start + length]
                    best = max(best, difflib.SequenceMatcher(None, query, candidate, autojunk=False).ratio())
                if best == 1:
                    break
                if start + length < len(words):
                    counts[words[start]] -= 1
                    counts[words[start + length]] += 1
            if best == 1:
                break
        if best >= min_score:
            matches.append((best, i))
    if matches:
        if len(matches) == 1:
            return matches[0][1]
        matches.sort(reverse=True)
        # Общие слова («что у нас», «с точки зрения») дают совпадение в двух абзацах;
        # правильный отличается точным началом фразы и заметно более высоким счётом.
        if matches[0][0] - matches[1][0] >= 0.05:
            return matches[0][1]
        return None
    # Фраза говорящего может пересекать границу абзаца (анализ швов режет текст
    # по предложениям). Ищем её в склеенных словах и берём абзац, где она началась.
    joined, owners = [], []
    for i, paragraph in enumerate(paragraphs):
        words = _words(paragraph.get('text', '') if isinstance(paragraph, dict) else paragraph)
        joined.extend(words)
        owners.extend([i] * len(words))
    if not joined or len(query) > len(joined):
        return None
    query_counts = Counter(query)
    found = []
    for length in range(max(1, len(query) - 2), len(query) + 3):
        counts = Counter(joined[:length])
        for start in range(len(joined) - length + 1):
            overlap = sum(min(counts[word], count) for word, count in query_counts.items())
            if 2 * overlap / (len(query) + length) >= min_score:
                candidate = joined[start:start + length]
                ratio = difflib.SequenceMatcher(None, query, candidate, autojunk=False).ratio()
                if ratio >= min_score:
                    found.append((ratio, owners[start]))
            if start + length < len(joined):
                counts[joined[start]] -= 1
                counts[joined[start + length]] += 1
    if not found:
        return None
    found.sort(reverse=True)
    if len(found) == 1 or found[0][0] - found[1][0] >= 0.05:
        return found[0][1]
    return None


def anchor_query(utterances, t):
    selected = _utterance_at(utterances, t)
    if selected is None:
        return '', 0
    start = next(i for i, u in enumerate(utterances) if u is selected)
    texts = []
    for u in utterances[start:]:
        texts.append(u.get('text', ''))
        if len(_words(' '.join(texts))) >= 8:
            break
    return ' '.join(texts), len(texts)


def best_frame_match(frames, page_thumbs):
    results = [match_pdf_page(frame, page_thumbs) for frame in frames]
    return min(enumerate(results), key=lambda item: item[1][1] if item[1][1] is not None else math.inf)


def is_no_slide(duration, ocr, white, best):
    return (duration < 5 or
            (ocr is not None and (not ocr.strip() or (len(_words(ocr)) <= 3 and white < .4))) or
            (best is not None and best > 40 and white < .4))


def timed_segments(frames, times, duration, threshold, min_gap):
    if not len(frames):
        return []
    differences = np.abs(np.diff(frames.astype(np.float32), axis=0)).mean(axis=(1, 2))
    starts = [0.0]
    for index in np.flatnonzero(differences > threshold) + 1:
        t = float(times[index])
        if t - starts[-1] >= min_gap:
            starts.append(t)
    return [(t, starts[i + 1] if i + 1 < len(starts) else duration)
            for i, t in enumerate(starts)]


def _time(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600:02}:{seconds % 3600 // 60:02}:{seconds % 60:02}'


def build_blocks(segments, slides, anchors):
    return [dict(slide=slide.get('image'), timecode=_time(segment[0]),
                 paragraph_index=anchor, source=slide.get('source'),
                 pdf_page=slide.get('pdf_page'), index=slide.get('index'))
            for segment, slide, anchor in zip(segments, slides, anchors)
            if slide.get('kind') != 'no-slide']


def _run(args):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', errors='replace')[-1500:])
    return result.stdout


def _frame(video, timestamp, filters, output):
    _run(['ffmpeg', '-v', 'error', '-ss', str(timestamp), '-i', str(video),
          '-frames:v', '1', '-vf', filters,
          *(['-f', 'rawvideo'] if output.suffix == '.raw' else []), '-y', str(output)])


def _paragraphs(meeting, utterances):
    polish = meeting.get('polish') or {}
    if polish.get('paragraphs'):
        return polish['paragraphs']
    if polish.get('blocks'):
        # То же разбиение, что делает decorate() для старых встреч без paragraphs.
        from app.paragraphs import split_blocks
        return split_blocks(polish['blocks'])
    paragraphs = []
    previous_end = None
    for u in utterances:
        if previous_end is None or u['start'] - previous_end > 2:
            paragraphs.append({'text': u.get('text', '')})
        else:
            paragraphs[-1]['text'] += ' ' + u.get('text', '')
        previous_end = u.get('end', u['start'])
    return paragraphs


def _utterance_at(utterances, t):
    for u in utterances:
        if u['start'] <= t < u.get('end', u['start']):
            return u
        if u['start'] >= t:
            return u
    return None


def extract_slides(video, meeting, *, pdf_path=None, out_dir=None, crop=None, fps=1,
                   threshold=1.5, min_gap=15, full_decode=False, temp_root=None):
    """Find slides in ``video``, save PNGs under ``out_dir/slides`` and return metadata.

    Returns a dict with ``segments`` (all detected segments, including
    ``kind="no-slide"``), ``crop``, ``fps``, ``pdf``, ``warnings``, plus
    ``paragraphs`` and ``blocks`` used for rendering. Raises RuntimeError with
    a readable message when the video has no picture or ffmpeg fails.
    """
    video = Path(video)
    out = Path(out_dir) if out_dir else Path('reports/slides') / str(meeting.get('id', video.stem))
    if fps <= 0 or min_gap < 0 or threshold < 0:
        raise ValueError('fps must be positive; threshold and min-gap must be nonnegative')
    probe = json.loads(_run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(video)]))
    video_stream = next((s for s in probe['streams'] if s['codec_type'] == 'video'), None)
    if not video_stream:
        raise RuntimeError('В файле нет видеопотока')
    width, height = video_stream['width'], video_stream['height']
    duration = float(video_stream.get('duration') or probe['format']['duration'])
    pdf = None
    page_thumbs = []
    if pdf_path:
        try:
            import pymupdf
        except ImportError as exc:
            raise RuntimeError('Для PDF требуется PyMuPDF') from exc
        pdf = pymupdf.open(str(pdf_path))
        for page in pdf:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(160 / page.rect.width, 90 / page.rect.height),
                                  colorspace=pymupdf.csGRAY, alpha=False)
            page_thumbs.append(np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width))
    out.mkdir(parents=True, exist_ok=True)
    slides_dir = out / 'slides'
    slides_dir.mkdir(exist_ok=True)
    tesseract = shutil.which('tesseract')
    warnings = []
    if not tesseract:
        warnings.append('Tesseract не найден; OCR отключён')
    root = temp_root or os.environ.get('TMPDIR') or os.environ.get('TEMP')
    if not root or not Path(root).is_absolute() or Path(root) == Path('/tmp'):
        root = str(out.resolve())
    with tempfile.TemporaryDirectory(prefix='attach-slides-', dir=root) as tmp:
        tmp = Path(tmp)
        if crop:
            crop = tuple(crop)
            if len(crop) != 4:
                raise ValueError('crop must be x,y,width,height')
        else:
            raw = tmp / 'probe.raw'
            _frame(video, min(60, duration / 2), 'format=gray', raw)
            frame = np.fromfile(raw, dtype=np.uint8).reshape(height, width)
            crop = find_slide_bbox(frame, (height, width)) or (13, 106, 1533, 868)
        x, y, w, h = crop
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
            raise RuntimeError(f'Область слайда {crop} выходит за границы кадра {width}x{height}; задайте --crop')
        crop_filter = f'crop={w}:{h}:{x}:{y}'
        raw = tmp / 'frames.raw'
        if full_decode:
            _run(['ffmpeg', '-v', 'error', '-i', str(video), '-vf',
                  f'fps={fps},{crop_filter},scale=160:90,format=gray', '-f', 'rawvideo', '-y', str(raw)])
            frames = np.fromfile(raw, dtype=np.uint8).reshape(-1, 90, 160)
            segments = [(a / fps, min(b / fps, duration))
                        for a, b in detect_segments(frames, threshold, min_gap * fps)]
        else:
            result = subprocess.run(
                ['ffmpeg', '-hide_banner', '-skip_frame', 'nokey', '-i', str(video), '-vf',
                 f'{crop_filter},scale=160:90,format=gray,showinfo', '-fps_mode', 'passthrough',
                 '-f', 'rawvideo', '-y', str(raw)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            log = result.stderr.decode('utf-8', errors='replace')
            if result.returncode:
                raise RuntimeError(log[-1500:])
            times = [float(t) for t in re.findall(r'pts_time:([+-]?[\d.]+)', log)]
            frames = np.fromfile(raw, dtype=np.uint8).reshape(-1, 90, 160)
            if len(times) != len(frames):
                raise RuntimeError('Число меток времени не совпало с числом кадров')
            coarse = timed_segments(frames, times, duration, threshold, min_gap)
            boundaries = [0.0]
            for t, _ in coarse[1:]:
                window_start = max(0, t - 5)
                window = tmp / 'window.raw'
                _run(['ffmpeg', '-v', 'error', '-ss', str(window_start), '-i', str(video),
                      '-t', str(min(10, duration - window_start)), '-vf',
                      f'fps=1,{crop_filter},scale=160:90,format=gray', '-f', 'rawvideo', '-y', str(window)])
                samples = np.fromfile(window, dtype=np.uint8).reshape(-1, 90, 160)
                changes = np.abs(np.diff(samples.astype(np.float32), axis=0)).mean(axis=(1, 2))
                candidates = np.flatnonzero(changes > threshold) + 1
                boundaries.append(window_start + int(candidates[0]) if len(candidates) else t)
            segments = [(t, boundaries[i + 1] if i + 1 < len(boundaries) else duration)
                        for i, t in enumerate(boundaries)]
        utterances = meeting.get('transcript', {}).get('utterances', [])
        paragraphs = _paragraphs(meeting, utterances)
        slides, anchors, diffs = [], [], []
        for i, (start, end) in enumerate(segments, 1):
            timestamps = [start + (6 if end - start >= 12 else min(1, (end - start) / 2)), (start + end) / 2]
            images, pixels_list = [], []
            for j, timestamp in enumerate(timestamps):
                image = tmp / f'{i}-{j}.png'
                thumb = tmp / f'{i}-{j}.raw'
                _frame(video, timestamp, crop_filter, image)
                _frame(video, timestamp, f'{crop_filter},scale=160:90,format=gray', thumb)
                images.append(image)
                pixels_list.append(np.fromfile(thumb, dtype=np.uint8).reshape(90, 160))
            chosen, (page, best, _) = best_frame_match(pixels_list, page_thumbs)
            image, pixels = images[chosen], pixels_list[chosen]
            ocr = None
            if tesseract:
                try:
                    ocr = _run([tesseract, str(image), 'stdout', '-l', 'rus', '--psm', '6']).decode(
                        'utf-8', errors='replace').strip()
                except RuntimeError:
                    if 'Tesseract не смог распознать кадр; OCR отключён' not in warnings:
                        warnings.append('Tesseract не смог распознать кадр; OCR отключён')
            white = float((pixels > 200).mean())
            no_slide = is_no_slide(end - start, ocr, white, best)
            source = 'pdf' if page else 'frame'
            image_name = None
            if not no_slide:
                image_name = f'slides/slide-{i:02}.png'
                if page:
                    pdf[page - 1].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False).save(str(out / image_name))
                    diffs.append(best)
                else:
                    shutil.copyfile(image, out / image_name)
            query, utterance_count = anchor_query(utterances, start) if not no_slide else ('', 0)
            anchor = anchor_to_paragraph(query, paragraphs, .75) if query else None
            slides.append(dict(index=i, start_sec=start, end_sec=end,
                               source=source if not no_slide else None,
                               pdf_page=page if not no_slide else None, image=image_name,
                               ocr_title=next((line.strip() for line in (ocr or '').splitlines() if line.strip()), None),
                               kind='no-slide' if no_slide else 'slide', anchored=anchor is not None,
                               anchor_text=query or None, anchor_utterances=utterance_count,
                               paragraph_index=anchor, timecode=_time(start)))
            anchors.append(anchor)
        blocks = build_blocks(segments, slides, anchors)
    if pdf is not None:
        pdf.close()
    return dict(meeting_id=meeting.get('id'), video=str(video), pdf=str(pdf_path) if pdf_path else None,
                crop=list(crop), fps=fps, segments=slides, paragraphs=paragraphs, blocks=blocks,
                warnings=warnings, mean_pdf_diff=(sum(diffs) / len(diffs) if diffs else None))


def reanchor_slides(meeting):
    """Recompute paragraph_index of stored slides against current polish paragraphs."""
    slides = meeting.get('slides')
    if not isinstance(slides, dict):
        return meeting
    paragraphs = _paragraphs(meeting, (meeting.get('transcript') or {}).get('utterances') or [])
    if not paragraphs:
        return meeting
    for segment in slides.get('segments') or []:
        if segment.get('kind') != 'slide':
            continue
        anchor_text = segment.get('anchor_text')
        index = anchor_to_paragraph(anchor_text, paragraphs, .75) if anchor_text else None
        segment['paragraph_index'] = index
        segment['anchored'] = index is not None
    return meeting


def cli_main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', required=True, type=Path)
    parser.add_argument('--meeting', required=True, type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--pdf', type=Path, help='optional PDF (requires PyMuPDF)')
    parser.add_argument('--fps', type=float, default=1)
    parser.add_argument('--threshold', type=float, default=1.5)
    parser.add_argument('--min-gap', type=float, default=15)
    parser.add_argument('--crop', help='x,y,width,height')
    parser.add_argument('--full-decode', action='store_true', help='use the original full decoding pass')
    args = parser.parse_args(argv)
    if args.fps <= 0 or args.min_gap < 0 or args.threshold < 0:
        parser.error('fps must be positive; threshold and min-gap must be nonnegative')
    meeting = json.loads(args.meeting.read_text(encoding='utf-8'))
    meeting_id = meeting.get('id', args.meeting.stem)
    out = args.out or Path('reports/slides') / meeting_id
    meetings_dir = Path('data/meetings').resolve()
    if out.resolve().is_relative_to(meetings_dir):
        raise RuntimeError('Каталог результата не может находиться в data/meetings')
    crop = None
    if args.crop:
        try:
            crop = tuple(map(int, args.crop.split(',')))
            if len(crop) != 4:
                raise ValueError()
        except ValueError:
            parser.error('crop must be x,y,width,height')
    result = extract_slides(args.video, meeting, pdf_path=args.pdf, out_dir=out, crop=crop,
                            fps=args.fps, threshold=args.threshold, min_gap=args.min_gap,
                            full_decode=args.full_decode)
    slides = result['segments']
    blocks = result['blocks']
    paragraphs = result['paragraphs']

    def render(block):
        return f"⏱ {block['timecode']} · Слайд {block['index']}\n\n![Слайд {block['index']}]({block['slide']})"

    parts = []
    for i, paragraph in enumerate(paragraphs):
        parts.extend(render(b) for b in blocks if b['paragraph_index'] == i)
        parts.append(paragraph.get('text', '') if isinstance(paragraph, dict) else paragraph)
    unanchored = [b for b in blocks if b['paragraph_index'] is None]
    if unanchored:
        parts.append('## Слайды без привязки')
        parts.extend(render(b) for b in unanchored)
    (out / 'transcript.md').write_text('\n\n'.join(parts) + '\n', encoding='utf-8')
    summary = {k: result[k] for k in ('meeting_id', 'video', 'pdf', 'crop', 'fps', 'segments')}
    (out / 'slides.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"Сегменты: {len(slides)}; pdf: {sum(s['source'] == 'pdf' for s in slides)}; "
          f"frame: {sum(s['source'] == 'frame' for s in slides)}; "
          f"no-slide: {sum(s['kind'] == 'no-slide' for s in slides)}; "
          f"привязано: {sum(s['anchored'] for s in slides)}")
    print(f"Средний diff совпадений: {result['mean_pdf_diff']:.2f}"
          if result['mean_pdf_diff'] is not None else 'Средний diff совпадений: нет')
    print(f'transcript.md: {out / "transcript.md"}')
    for warning in result['warnings']:
        print(f'Предупреждение: {warning}')
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(cli_main())
