"""HTTP API and static pages for meeting transcription."""
import asyncio
import copy
import hashlib
import logging
import os
from pathlib import Path
import shutil

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from app import storage
from app.processing import process_video
from app.stt import BAD_FILE_MESSAGE, STTError
from app.transcript import strip_fillers, strip_service_lines, transcript_lines

app = FastAPI(title='Конспект встреч')
if not os.environ.get('OPENROUTER_API_KEY'):
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=True)
PRESENTATION_DIR = Path(__file__).resolve().parents[1] / 'presentation'
DATA_DIR = Path(os.environ.get('DATA_DIR', './data'))
_busy = False
_lock = asyncio.Lock()
_tasks = set()

# Форматы приёма: видео и аудио. Проверка по расширению — грубая защита,
# настоящая проверка потоков идёт в ffprobe (app/stt.py: probe_media).
VIDEO_SUFFIXES = {'.mp4', '.webm'}
AUDIO_SUFFIXES = {'.m4a', '.mp3', '.wav', '.ogg', '.oga', '.opus', '.aac', '.flac', '.wma'}
ALLOWED_SUFFIXES = VIDEO_SUFFIXES | AUDIO_SUFFIXES

ERROR_MESSAGES = {
    'bad_file': BAD_FILE_MESSAGE,
    'no_audio': 'В этой записи нет звуковой дорожки — распознавать нечего.',
    'too_large': 'Файл больше установленного лимита. Загрузите запись короче или сожмите её.',
    'too_long': 'Запись длиннее 2 часов. Обработка такой длительности не поддерживается.',
    'no_speech': 'Речь в записи не распознана: возможно, звук слишком тихий или отсутствует. Попробуйте другую запись.',
    'provider_error': 'Сервис распознавания сейчас недоступен. Загрузите файл ещё раз через минуту.',
    'audio_too_large': 'Не удалось подготовить аудиозапись для распознавания. Попробуйте другой файл.',
    'summary_failed': 'Расшифровка готова, но составить конспект не удалось. Попробуйте загрузить файл ещё раз.',
    'interrupted': storage.MESSAGE,
    'processing_error': 'Не удалось обработать запись. Проверьте файл и попробуйте загрузить его ещё раз.',
}


def user_message(code):
    return ERROR_MESSAGES.get(code, ERROR_MESSAGES['processing_error'])


def tmp_dir():
    path = DATA_DIR / 'tmp'
    path.mkdir(parents=True, exist_ok=True)
    return path


@app.on_event('startup')
def startup():
    tmp = tmp_dir()
    for path in tmp.iterdir():
        if path.is_file() or path.is_symlink():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    storage.recover_interrupted()


@app.get('/', response_class=HTMLResponse)
def index():
    return FileResponse(PRESENTATION_DIR / 'index.html', media_type='text/html')


@app.get('/index.html', response_class=HTMLResponse)
def index_page():
    return index()


@app.get('/workspace.html', response_class=HTMLResponse)
def workspace():
    return FileResponse(PRESENTATION_DIR / 'workspace.html', media_type='text/html')


@app.get('/styles.css')
def styles():
    return FileResponse(PRESENTATION_DIR / 'styles.css', media_type='text/css')


@app.get('/app.js')
def app_js():
    return FileResponse(PRESENTATION_DIR / 'app.js', media_type='application/javascript')


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/api/meetings')
def meetings():
    return [storage.public_meeting(m) for m in storage.list_meetings()]


def max_upload_bytes():
    """0 или пусто — без ограничения размера (локальный режим)."""
    try:
        limit = float(os.environ.get('MAX_UPLOAD_MB') or 0)
    except ValueError:
        limit = 0
    return int(limit * 1024 * 1024) if limit > 0 else None


@app.get('/api/config')
def public_config():
    limit = max_upload_bytes()
    return {'max_upload_mb': 0 if limit is None else round(limit / 1024 / 1024, 1)}


@app.get('/api/meetings/{meeting_id}')
def meeting_detail(meeting_id: str):
    try:
        meeting = copy.deepcopy(storage.load(meeting_id))
        transcript = meeting.get('transcript')
        if isinstance(transcript, dict) and isinstance(transcript.get('utterances'), list):
            labels = meeting.get('speaker_labels') or {}
            interval = float(os.environ.get('TRANSCRIPT_TIMECODE_SEC', '120'))
            transcript['lines'] = transcript_lines(transcript['utterances'], labels,
                                                   interval_seconds=interval, clean=False)
            transcript['lines_clean'] = transcript_lines(transcript['utterances'], labels,
                                                         interval_seconds=interval, clean=True)
            transcript['fillers_removed'] = sum(strip_fillers(u.get('text') or '')[1]
                                                for u in transcript['utterances'])
            service_clean = strip_service_lines(transcript['utterances'])
            transcript['lines_service_clean'] = transcript_lines(service_clean, labels,
                                                                 interval_seconds=interval, clean=True)
            transcript['service_lines_removed'] = len(transcript['utterances']) - len(service_clean)
        return meeting
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, 'Встреча не найдена.')


@app.patch('/api/meetings/{meeting_id}/speakers')
def patch_speakers(meeting_id: str, body: dict):
    labels = body.get('labels') or {}
    merges = body.get('merge') or []
    if not isinstance(labels, dict) or not isinstance(merges, list):
        raise HTTPException(400, 'Некорректные метки говорящих.')
    try:
        meeting = storage.load(meeting_id)
        valid = {str(s) for s in ((meeting.get('transcript') or {}).get('speakers') or [])}
        normalized = {}
        for key, value in labels.items():
            if str(key) not in valid or not isinstance(value, str) or not value.strip():
                raise ValueError('invalid speaker label')
            normalized[str(int(key))] = value.strip()[:100]
        numeric_merges = []
        for pair in merges:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError('invalid merge')
            source, target = (int(x) for x in pair)
            if str(source) not in valid or str(target) not in valid:
                raise ValueError('unknown speaker')
            numeric_merges.append((source, target))
        updated = storage.update_speakers(meeting_id, normalized, numeric_merges)
        return storage.public_meeting(updated)
    except FileNotFoundError:
        raise HTTPException(404, 'Встреча не найдена.')
    except (ValueError, TypeError):
        raise HTTPException(400, 'Указана неверная метка говорящего или операция слияния.')


async def _process_meeting(meeting_id, path):
    global _busy
    meeting = None
    try:
        result = await asyncio.to_thread(process_video, path)
        meeting = storage.load(meeting_id)
        meeting.update(result, status='done', error=None)
    except Exception as exc:
        code = getattr(exc, 'code', 'processing_error')
        detail = str(exc)
        key = os.environ.get('OPENROUTER_API_KEY', '')
        if key:
            detail = detail.replace(key, '[скрыто]')
        logging.error('Ошибка обработки встречи %s (%s): %s', meeting_id, code, detail)
        meeting = storage.load(meeting_id)
        meeting.update(status='error', error={'code': code, 'message': user_message(code), 'detail': detail})
    finally:
        Path(path).unlink(missing_ok=True)
        if meeting is not None:
            storage.save(meeting)
        async with _lock:
            _busy = False


@app.post('/upload')
async def upload(request: Request, file: UploadFile = File(...)):
    global _busy
    filename = Path(file.filename or '').name
    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(400, {'code': 'bad_file', 'message': ERROR_MESSAGES['bad_file']})
    max_bytes = max_upload_bytes()
    content_length = int(request.headers.get('content-length') or 0)
    if max_bytes and content_length and content_length > max_bytes + 1024 * 1024:
        raise HTTPException(413, {'code': 'too_large', 'message': user_message('too_large')})
    async with _lock:
        if _busy:
            raise HTTPException(409, 'Дождитесь завершения текущей обработки.')
        _busy = True
    meeting = None
    path = None
    try:
        temp = tmp_dir()
        path = temp / f'upload-{os.urandom(8).hex()}{Path(filename).suffix.lower()}'
        digest = hashlib.sha256()
        size = 0
        with path.open('wb') as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if max_bytes and size > max_bytes:
                    raise HTTPException(413, {'code': 'too_large', 'message': user_message('too_large')})
                digest.update(chunk)
                out.write(chunk)
        prior = storage.find_by_sha256(digest.hexdigest())
        if prior:
            path.unlink(missing_ok=True)
            path = None
            raise HTTPException(409, {'code': 'duplicate', 'message': 'Эта запись уже загружалась.',
                                      'meeting': storage.public_meeting(prior)})
        meeting = storage.create_meeting(filename)
        meeting['file_sha256'] = digest.hexdigest()
        meeting['file_size'] = size
        storage.save(meeting)
        task = asyncio.create_task(_process_meeting(meeting['id'], path))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        path = None  # now owned by the background task
        return storage.public_meeting(meeting)
    except HTTPException:
        if path:
            path.unlink(missing_ok=True)
        async with _lock:
            _busy = False
        raise
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        async with _lock:
            _busy = False
        raise
