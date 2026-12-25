"""Atomic JSON persistence for meeting records."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import uuid

MESSAGE = 'Обработка была прервана перезапуском приложения. Загрузите файл повторно.'


def directory():
    path = Path(os.environ.get('DATA_DIR', './data')) / 'meetings'
    path.mkdir(parents=True, exist_ok=True)
    return path


def meeting_path(id):
    if not isinstance(id, str) or len(id) != 32 or any(c not in '0123456789abcdef' for c in id):
        raise ValueError('invalid meeting id')
    return directory() / f'{id}.json'


def meeting_dir(id):
    """Каталог вложений встречи (картинки слайдов)."""
    meeting_path(id)  # проверка id
    path = directory() / id
    path.mkdir(parents=True, exist_ok=True)
    return path


def slides_dir(id):
    path = meeting_dir(id) / 'slides'
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(meeting):
    target = meeting_path(meeting['id'])
    serialized = json.dumps(meeting, ensure_ascii=False, indent=2)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, suffix='.tmp', delete=False) as f:
            temp = Path(f.name)
            f.write(serialized + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def create_meeting(file_name, recording_type='dialog', engine='openrouter', topic='auto'):
    meeting = {'id': uuid.uuid4().hex, 'file_name': file_name,
               'created_at': datetime.now(timezone.utc).isoformat(), 'status': 'processing',
               'recording_type': recording_type, 'engine': engine, 'topic': topic,
               'transcript': None, 'summary': None, 'speaker_labels': {}, 'error': None}
    save(meeting)
    return meeting


def load(id):
    return json.loads(meeting_path(id).read_text(encoding='utf-8'))


def delete(id):
    """Удаляет запись вместе с расшифровкой и картинками слайдов."""
    path = meeting_path(id)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    shutil.rmtree(directory() / id, ignore_errors=True)
    return True


def list_meetings():
    meetings = []
    for path in directory().glob('*.json'):
        try:
            item = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(item, dict) or not isinstance(item.get('created_at'), str):
                raise ValueError('invalid meeting')
            meetings.append(item)
        except (OSError, ValueError, TypeError):
            logging.warning('Не удалось прочитать встречу: %s', path)
    return sorted(meetings, key=lambda m: m['created_at'], reverse=True)


def eta_seconds(meeting):
    """Сколько ещё ждать по последней оценке: остаток минус время с момента расчёта."""
    remaining = meeting.get('eta_remaining_seconds')
    computed = meeting.get('eta_computed_at')
    if not isinstance(remaining, (int, float)) or not isinstance(computed, str):
        return None
    try:
        elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(computed)).total_seconds()
    except (TypeError, ValueError):
        elapsed = 0.0
    return max(0, round(remaining - elapsed))


def public_meeting(meeting):
    """Compact list card; transcript and internal error details stay private."""
    transcript = meeting.get('transcript') or {}
    summary = meeting.get('summary') or {}
    stt_cost = ((transcript.get('usage') or {}).get('cost'))
    summary_cost = ((summary.get('usage') or {}).get('cost'))
    polish_cost = (meeting.get('polish') or {}).get('usage', {}).get('cost')
    cost = None if stt_cost is None and summary_cost is None else \
        (stt_cost or 0) + (summary_cost or 0) + (polish_cost or 0)
    speakers = transcript.get('speakers') or []
    error = meeting.get('error')
    slides = meeting.get('slides')
    slides_segments = slides.get('segments') if isinstance(slides, dict) else None
    slides_count = sum(1 for item in (slides_segments or []) if item.get('kind') == 'slide')
    return {
        'id': meeting.get('id'), 'file_name': meeting.get('file_name'),
        'created_at': meeting.get('created_at'), 'status': meeting.get('status'),
        'stage': meeting.get('stage'), 'eta_seconds': eta_seconds(meeting),
        'source': meeting.get('source', 'manual'),
        'error': ({'code': error.get('code'), 'message': error.get('message')}
                  if isinstance(error, dict) else None),
        'summary': summary, 'speakers': speakers,
        'speaker_labels': meeting.get('speaker_labels') or {},
        'recording_type': meeting.get('recording_type') or 'dialog',
        'engine': meeting.get('engine') or 'openrouter',
        'topic': meeting.get('topic') or 'auto',
        'terms_topic': (transcript.get('terms_topic') if isinstance(transcript, dict) else None),
        'terms_fixes_count': (transcript.get('terms_fixes_count') if isinstance(transcript, dict) else None),
        'polished': bool((meeting.get('polish') or {}).get('blocks')),
        'slides_count': slides_count,
        'cost_usd': cost,
    }


def find_by_sha256(digest):
    for meeting in list_meetings():
        if meeting.get('status') == 'done' and meeting.get('file_sha256') == digest:
            return meeting
    return None


def recover_interrupted():
    recovered = 0
    for meeting in list_meetings():
        if meeting.get('status') == 'processing':
            meeting['status'] = 'error'
            meeting['error'] = {'code': 'interrupted', 'message': MESSAGE, 'detail': 'прервано перезапуском'}
            save(meeting)
            recovered += 1
    return recovered


def rename_speakers(id, labels):
    meeting = load(id)
    meeting['speaker_labels'].update(labels)
    save(meeting)
    return meeting


def update_speakers(id, labels=None, merges=None):
    meeting = load(id)
    transcript = meeting.get('transcript') or {}
    speakers = set(transcript.get('speakers') or [])
    labels = labels or {}
    merges = merges or []
    mapping = {}
    for pair in merges:
        source, target = pair
        if source == target or source not in speakers or target not in speakers:
            raise ValueError('invalid speaker merge')
        mapping[source] = target
    for source, target in mapping.items():
        source_name = labels.get(str(source), (meeting.get('speaker_labels') or {}).get(str(source)))
        target_name = labels.get(str(target), (meeting.get('speaker_labels') or {}).get(str(target)))
        if source_name and not target_name:
            labels[str(target)] = source_name
    for item in transcript.get('utterances') or []:
        speaker = item.get('speaker')
        seen = set()
        while speaker in mapping:
            if speaker in seen:
                raise ValueError('cyclic speaker merge')
            seen.add(speaker)
            speaker = mapping[speaker]
        item['speaker'] = speaker
    speakers = sorted({u['speaker'] for u in transcript.get('utterances', [])
                       if u.get('speaker') is not None})
    old_labels = meeting.get('speaker_labels') or {}
    new_labels = {}
    for speaker in speakers:
        label = labels.get(str(speaker), old_labels.get(str(speaker)))
        if label is not None:
            new_labels[str(speaker)] = label
    meeting['speaker_labels'] = new_labels
    transcript['speakers'] = speakers
    meeting['transcript'] = transcript
    save(meeting)
    return meeting
