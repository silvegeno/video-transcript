"""Atomic JSON persistence for meeting records."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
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


def create_meeting(file_name):
    meeting = {'id': uuid.uuid4().hex, 'file_name': file_name,
               'created_at': datetime.now(timezone.utc).isoformat(), 'status': 'processing',
               'transcript': None, 'summary': None, 'speaker_labels': {}, 'error': None}
    save(meeting)
    return meeting


def load(id):
    return json.loads(meeting_path(id).read_text(encoding='utf-8'))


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
