"""HTTP API and static pages for meeting transcription."""
import asyncio
import copy
import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import time

from datetime import datetime, timezone
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from app import cloud
from app import estimate
from app import polish as polish_module
from app import providers
from app import sections
from app import slides as slides_module
from app import storage
from app import terms as terms_module
from app.export import build_docx
from app.paragraphs import MAX_CHARS, split_blocks
from app.processing import polish_enabled, process_video
from app.stt import BAD_FILE_MESSAGE, STTError, LOCAL_MODELS, local_model_path
from app.transcript import strip_fillers, strip_service_lines, transcript_lines

app = FastAPI(title='Конспект встреч')
if not os.environ.get('OPENROUTER_API_KEY'):
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=True)
PRESENTATION_DIR = Path(__file__).resolve().parents[1] / 'presentation'

# Страницы правятся часто: без no-store браузер держит старый app.js и не видит новых кнопок.
NO_STORE = {'Cache-Control': 'no-store, max-age=0'}
DATA_DIR = Path(os.environ.get('DATA_DIR', './data'))
_busy = False
_lock = asyncio.Lock()
_tasks = set()

# Форматы приёма: видео и аудио. Проверка по расширению — грубая защита,
# настоящая проверка потоков идёт в ffprobe (app/stt.py: probe_media).
VIDEO_SUFFIXES = {'.mp4', '.webm'}
AUDIO_SUFFIXES = {'.m4a', '.mp3', '.wav', '.ogg', '.oga', '.opus', '.aac', '.flac', '.wma'}
ALLOWED_SUFFIXES = VIDEO_SUFFIXES | AUDIO_SUFFIXES
ENGINES = {'openrouter': 'OpenRouter (Scribe)', 'polza': 'polza.ai (GigaAM)',
           'local': 'Локально (Whisper, без спикеров)',
           'local_large_v3': 'Локально (Whisper large-v3, без спикеров)',
           'local_russian': 'Локально (Whisper large-v3 Russian, без спикеров)'}
RECORDING_TYPES = {'dialog': 'Разговор', 'lecture': 'Лекция (один голос)'}


def local_stt_available():
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def local_engine_available(engine):
    if not local_stt_available():
        return False
    if engine == 'local':
        return True
    model_dir = Path(local_model_path(engine))
    return (not (model_dir / '.download-incomplete').exists() and
            all((model_dir / name).is_file() for name in ('model.bin', 'config.json', 'tokenizer.json')))


def polish_available():
    return any(providers.key_present(p) for p in providers.PROVIDERS)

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
    return FileResponse(PRESENTATION_DIR / 'index.html', media_type='text/html', headers=NO_STORE)


@app.get('/index.html', response_class=HTMLResponse)
def index_page():
    return index()


@app.get('/workspace.html', response_class=HTMLResponse)
def workspace():
    return FileResponse(PRESENTATION_DIR / 'workspace.html', media_type='text/html', headers=NO_STORE)


@app.get('/styles.css')
def styles():
    return FileResponse(PRESENTATION_DIR / 'styles.css', media_type='text/css', headers=NO_STORE)


@app.get('/app.js')
def app_js():
    return FileResponse(PRESENTATION_DIR / 'app.js', media_type='application/javascript', headers=NO_STORE)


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
    engines = {key: name for key, name in ENGINES.items()
               if key not in ('local', *LOCAL_MODELS) or local_engine_available(key)}
    if not os.environ.get('POLZA_API_KEY'):
        engines.pop('polza', None)
    return {'max_upload_mb': 0 if limit is None else round(limit / 1024 / 1024, 1),
            'engines': engines, 'recording_types': RECORDING_TYPES,
            'topics': terms_module.TOPICS,
            'default_topic': os.environ.get('TERMS_TOPIC') or terms_module.DEFAULT_TOPIC,
            'default_engine': (os.environ.get('STT_ENGINE') or 'openrouter'),
            'polish_available': polish_available(),
            'polish_models': sorted(polish_module.PRICES),
            'polish_model': providers.resolve_model(os.environ.get('POLISH_MODEL'), polish_module.DEFAULT_MODEL),
            'summary_model': providers.resolve_model(os.environ.get('SUMMARY_MODEL'), 'gpt-6-luna'),
            'provider_order': providers.provider_order()}


@app.get('/api/providers/health')
def providers_health(refresh: bool = False):
    return providers.health_snapshot(refresh=refresh)


def speaker_label(speaker, labels):
    label = (labels or {}).get(str(speaker)) or (labels or {}).get(speaker)
    if label:
        return label
    return f'Спикер {speaker + 1}' if isinstance(speaker, int) else 'Спикер не определён'


def decorate(meeting):
    """Additive readable views; the stored meeting is never modified."""
    meeting = copy.deepcopy(meeting)
    lecture = (meeting.get('recording_type') or 'dialog') == 'lecture'
    transcript = meeting.get('transcript')
    labels = meeting.get('speaker_labels') or {}
    if isinstance(transcript, dict) and isinstance(transcript.get('utterances'), list):
        interval = float(os.environ.get('TRANSCRIPT_TIMECODE_SEC', '120'))
        transcript['lines'] = transcript_lines(transcript['utterances'], labels,
                                               interval_seconds=interval, clean=False, lecture=lecture)
        transcript['lines_clean'] = transcript_lines(transcript['utterances'], labels,
                                                     interval_seconds=interval, clean=True, lecture=lecture)
        transcript['fillers_removed'] = sum(strip_fillers(u.get('text') or '')[1]
                                            for u in transcript['utterances'])
        service_clean = strip_service_lines(transcript['utterances'])
        transcript['lines_service_clean'] = transcript_lines(service_clean, labels,
                                                            interval_seconds=interval, clean=True,
                                                            lecture=lecture)
        transcript['service_lines_removed'] = len(transcript['utterances']) - len(service_clean)
    polish = meeting.get('polish')
    if isinstance(polish, dict):
        stored = polish.get('paragraphs')
        if (not (isinstance(stored, list) and stored) or
                (len(stored) == 1 and len(((stored[0].get('text') if isinstance(stored[0], dict)
                                           else stored[0]) or '')) > MAX_CHARS)) \
                and isinstance(polish.get('blocks'), list):
            # Старые встречи: абзацев в JSON нет (или один абзац на всю лекцию
            # из-за текста без знаков препинания) — считаем по блокам чистки на чтении.
            stored = split_blocks(polish['blocks'])
        if isinstance(stored, list) and stored:
            lines, paragraphs = [], []
            for item in stored:
                part = (item.get('text') if isinstance(item, dict) else item) or ''
                part = part.replace('\n', ' ').strip()
                if not part:
                    continue
                speaker = item.get('speaker') if isinstance(item, dict) else None
                prefix = '' if (lecture and speaker is None) else f'{speaker_label(speaker, labels)}: '
                paragraphs.append(part)
                lines.append(prefix + part)
            polish['lines'] = lines
            polish['paragraphs'] = paragraphs
            polish['text'] = '\n\n'.join(paragraphs)
    slides = meeting.get('slides')
    if isinstance(slides, dict):
        for segment in slides.get('segments') or []:
            image = segment.get('image')
            if isinstance(image, str) and image.startswith('slides/'):
                segment['image_url'] = f"/api/meetings/{meeting['id']}/slides/{Path(image).name}"
    return meeting


@app.get('/api/meetings/{meeting_id}')
def meeting_detail(meeting_id: str):
    try:
        return decorate(storage.load(meeting_id))
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, 'Встреча не найдена.')


@app.delete('/api/meetings/{meeting_id}')
def delete_meeting(meeting_id: str):
    try:
        removed = storage.delete(meeting_id)
    except ValueError:
        raise HTTPException(404, 'Встреча не найдена.')
    if not removed:
        raise HTTPException(404, 'Встреча не найдена.')
    return {'deleted': meeting_id}


@app.get('/api/meetings/{meeting_id}/slides/{name}')
def meeting_slide(meeting_id: str, name: str):
    if not re.fullmatch(r'slide-\d+\.png', name):
        raise HTTPException(404, 'Слайд не найден.')
    try:
        record = storage.meeting_path(meeting_id)
    except ValueError:
        raise HTTPException(404, 'Встреча не найдена.')
    if not record.is_file():
        raise HTTPException(404, 'Встреча не найдена.')
    path = storage.directory() / meeting_id / 'slides' / name
    if not path.is_file():
        raise HTTPException(404, 'Слайд не найден.')
    return FileResponse(path, media_type='image/png', headers=NO_STORE)


@app.get('/api/meetings/{meeting_id}/export.docx')
def export_docx(meeting_id: str):
    try:
        meeting = decorate(storage.load(meeting_id))
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, 'Встреча не найдена.')
    data = build_docx(meeting, storage.directory() / meeting_id)
    name = (Path(meeting.get('file_name') or 'meeting').stem or 'meeting') + '.docx'
    return Response(data,
                    media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}",
                             'Cache-Control': 'no-store, max-age=0'})


@app.post('/api/meetings/{meeting_id}/slides')
async def attach_slides(meeting_id: str, file: UploadFile | None = File(None),
                        presentation: UploadFile | None = File(None)):
    """Добавить слайды к уже готовой встрече: заново загрузить видео и PDF.

    Для встречи, импортированной по ссылке с Яндекс Диска, видео не нужно:
    оно скачивается повторно по сохранённой ссылке (source_url).
    """
    global _busy
    try:
        meeting = storage.load(meeting_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, 'Встреча не найдена.')
    if meeting.get('status') != 'done':
        raise HTTPException(400, 'Слайды можно добавить только к готовой расшифровке.')
    if file is not None and not (file.filename or '').strip():
        file = None
    filename = Path(file.filename or '').name if file is not None else ''
    if file is not None and Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(400, {'code': 'bad_file', 'message': ERROR_MESSAGES['bad_file']})
    if not presentation or not (presentation.filename or '').strip() or Path(presentation.filename or '').suffix.lower() != '.pdf':
        raise HTTPException(400, 'Нужна презентация в PDF.')
    source_url = meeting.get('source_url')
    cloud_source = meeting.get('source') == 'cloud' and bool(source_url)
    if file is None and not cloud_source:
        raise HTTPException(400, 'Нужно видео, к которому относится презентация.')
    async with _lock:
        if _busy:
            raise HTTPException(409, 'Дождитесь завершения текущей обработки.')
        _busy = True
    temp = tmp_dir()
    suffix = Path(filename).suffix.lower() or Path(meeting.get('file_name') or 'clip.mp4').suffix.lower() or '.mp4'
    video_path = temp / f'attach-{os.urandom(8).hex()}{suffix}'
    pdf_path = temp / f'attach-{os.urandom(8).hex()}.pdf'
    try:
        with pdf_path.open('wb') as out:
            while chunk := await presentation.read(1024 * 1024):
                out.write(chunk)
        if file is not None:
            with video_path.open('wb') as out:
                while chunk := await file.read(1024 * 1024):
                    out.write(chunk)
        else:
            try:
                await asyncio.to_thread(cloud.download, source_url, video_path,
                                        max_upload_bytes(), meeting.get('file_sha256'))
            except cloud.CloudError as exc:
                raise HTTPException(400, str(exc))
        result = await asyncio.to_thread(
            slides_module.extract_slides, video_path, meeting, pdf_path=pdf_path,
            out_dir=storage.meeting_dir(meeting_id))
        meeting['slides'] = {
            'source': presentation.filename or 'presentation.pdf',
            'created_at': datetime.now(timezone.utc).isoformat(),
            'crop': result['crop'], 'fps': result['fps'],
            'warnings': result['warnings'], 'segments': result['segments'],
        }
        meeting['presentation_name'] = Path(presentation.filename or 'presentation.pdf').name
        meeting.pop('slides_error', None)
        storage.save(meeting)
        return decorate(meeting)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logging.warning('Не удалось добавить слайды к %s: %s', meeting_id, exc)
        raise HTTPException(400, f'Не удалось разобрать слайды: {exc}')
    finally:
        video_path.unlink(missing_ok=True)
        pdf_path.unlink(missing_ok=True)
        async with _lock:
            _busy = False


@app.post('/api/meetings/{meeting_id}/polish')
def repolish(meeting_id: str, body: dict | None = None):
    """Re-run the LLM cleanup of an already transcribed meeting."""
    body = body or {}
    model = body.get('model')
    if model is not None and model not in polish_module.PRICES:
        raise HTTPException(400, 'Неизвестная модель чистки.')
    try:
        meeting = storage.load(meeting_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, 'Встреча не найдена.')
    transcript = meeting.get('transcript') or {}
    if not transcript.get('utterances'):
        raise HTTPException(400, 'В этой встрече ещё нет расшифровки.')
    if not polish_available():
        raise HTTPException(400, 'Чистка текста не настроена: нужен ключ LLM-провайдера.')
    try:
        result = polish_module.polish_transcript(
            transcript['utterances'],
            recording_type=meeting.get('recording_type') or 'dialog',
            model=model)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f'Чистка текста не удалась: {exc}')
    meeting['polish'] = result
    try:
        sections.attach(result)
    except Exception as exc:  # noqa: BLE001 — заголовки разделов необязательны
        logging.warning('Разделы не построены у %s: %s', meeting_id, exc)
    slides_module.reanchor_slides(meeting)
    storage.save(meeting)
    return decorate(meeting)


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


async def _process_meeting(meeting_id, path, engine, recording_type, topic='auto',
                           presentation_path=None, presentation_name=None):
    global _busy
    meeting = None
    try:
        started = time.monotonic()
        duration = await asyncio.to_thread(estimate.probe_duration, path)
        stages = (estimate.stage_estimates(duration, engine,
                                           presentation=bool(presentation_path),
                                           polish=polish_enabled())
                  if duration else None)
        if stages:
            current = storage.load(meeting_id)
            current['audio_duration'] = round(duration, 1)
            current['eta_stages'] = stages
            storage.save(current)
        stage_state = {'stage': storage.load(meeting_id).get('stage'), 'started': None}

        def set_stage(stage):
            now = time.monotonic()
            current = storage.load(meeting_id)
            times = dict(current.get('stage_times') or {})
            if stage_state['stage'] and stage_state['started'] is not None:
                times[stage_state['stage']] = round(now - stage_state['started'], 1)
            current['stage'] = stage
            current['stage_times'] = times
            stage_state['stage'], stage_state['started'] = stage, now
            remaining = estimate.remaining_seconds(stage, stages) if stages else None
            if remaining is not None:
                current['eta_remaining_seconds'] = remaining
                current['eta_computed_at'] = datetime.now(timezone.utc).isoformat()
            storage.save(current)

        result = await asyncio.to_thread(process_video, path, engine=engine,
                                         recording_type=recording_type, topic=topic, on_stage=set_stage)
        meeting = storage.load(meeting_id)
        meeting.update(result, status='done', error=None,
                       finished_at=datetime.now(timezone.utc).isoformat(),
                       processing_seconds=round(time.monotonic() - started, 1))
        meeting.pop('eta_remaining_seconds', None)
        meeting.pop('eta_computed_at', None)
        if presentation_path:
            try:
                set_stage('slides')
                slides = await asyncio.to_thread(
                    slides_module.extract_slides, path, meeting,
                    pdf_path=presentation_path, out_dir=storage.meeting_dir(meeting_id))
                meeting['slides'] = {
                    'source': presentation_name or Path(presentation_path).name,
                    'created_at': datetime.now(timezone.utc).isoformat(),
                    'crop': slides['crop'], 'fps': slides['fps'],
                    'warnings': slides['warnings'], 'segments': slides['segments'],
                }
                meeting.pop('slides_error', None)
            except Exception as exc:  # noqa: BLE001 — слайды не должны валить расшифровку
                logging.warning('Не удалось разобрать слайды у %s: %s', meeting_id, exc)
                meeting['slides_error'] = str(exc)
    except Exception as exc:
        code = getattr(exc, 'code', 'processing_error')
        detail = str(exc)
        key = os.environ.get('OPENROUTER_API_KEY', '')
        if key:
            detail = detail.replace(key, '[скрыто]')
        logging.error('Ошибка обработки встречи %s (%s): %s', meeting_id, code, detail)
        meeting = storage.load(meeting_id)
        meeting.update(status='error', error={'code': code, 'message': user_message(code), 'detail': detail})
        meeting.pop('eta_remaining_seconds', None)
        meeting.pop('eta_computed_at', None)
        meeting['finished_at'] = datetime.now(timezone.utc).isoformat()
    finally:
        Path(path).unlink(missing_ok=True)
        if presentation_path:
            Path(presentation_path).unlink(missing_ok=True)
        if meeting is not None:
            storage.save(meeting)
        async with _lock:
            _busy = False


async def _import_cloud(meeting_id, url, info, engine, recording_type, topic,
                        presentation_path=None, presentation_name=None):
    global _busy
    path = tmp_dir() / f"cloud-{os.urandom(8).hex()}{Path(info['name']).suffix.lower()}"
    try:
        digest, size = await asyncio.to_thread(cloud.download, url, path, max_upload_bytes(), info.get('sha256'))
        prior = storage.find_by_sha256(digest)
        meeting = storage.load(meeting_id)
        if prior:
            meeting.update(status='error', error={'code': 'duplicate',
                'message': f"Эта запись уже обработана: {prior['file_name']}. Откройте её в списке встреч.", 'detail': ''})
            storage.save(meeting)
            path.unlink(missing_ok=True)
            if presentation_path:
                Path(presentation_path).unlink(missing_ok=True)
            async with _lock:
                _busy = False
            return
        meeting.update(file_sha256=digest, file_size=size)
        storage.save(meeting)
        await _process_meeting(meeting_id, path, engine, recording_type, topic,
                               presentation_path=presentation_path, presentation_name=presentation_name)
    except Exception as exc:
        path.unlink(missing_ok=True)
        if presentation_path:
            Path(presentation_path).unlink(missing_ok=True)
        meeting = storage.load(meeting_id)
        message = str(exc) if isinstance(exc, cloud.CloudError) else cloud.MESSAGE
        meeting.update(status='error', error={'code': 'cloud_error', 'message': message, 'detail': ''})
        storage.save(meeting)
        async with _lock:
            _busy = False


@app.post('/api/meetings/cloud')
async def import_cloud(url: str = Form(...), recording_type: str = Form('dialog'),
                       engine: str = Form('openrouter'), topic: str = Form('auto'),
                       presentation: UploadFile | None = File(None)):
    global _busy
    if recording_type not in RECORDING_TYPES or topic not in terms_module.TOPICS or engine not in ENGINES:
        raise HTTPException(400, 'Неизвестные параметры обработки.')
    if engine in ('local', *LOCAL_MODELS) and not local_engine_available(engine):
        raise HTTPException(400, 'Локальная модель недоступна.')
    if engine == 'polza' and not os.environ.get('POLZA_API_KEY'):
        raise HTTPException(400, 'Не задан ключ polza.ai (POLZA_API_KEY).')
    if presentation is not None and not (presentation.filename or '').strip():
        presentation = None
    if presentation is not None and Path(presentation.filename or '').suffix.lower() != '.pdf':
        raise HTTPException(400, 'Презентация должна быть в формате PDF.')
    try:
        normalized = cloud.normalize_url(url)
    except (cloud.CloudError, ValueError):
        raise HTTPException(400, cloud.MESSAGE)
    presentation_path = None
    presentation_name = None
    try:
        if presentation is not None:
            presentation_name = Path(presentation.filename or 'presentation.pdf').name
            presentation_path = tmp_dir() / f'cloud-{os.urandom(8).hex()}.pdf'
            with presentation_path.open('wb') as out:
                while chunk := await presentation.read(1024 * 1024):
                    out.write(chunk)
        async with _lock:
            if _busy:
                raise HTTPException(409, 'Дождитесь завершения текущей обработки.')
            _busy = True
        try:
            info = await asyncio.to_thread(cloud.metadata, normalized, max_upload_bytes())
            prior = storage.find_by_sha256(info['sha256']) if info.get('sha256') else None
            if prior:
                raise HTTPException(409, {'code': 'duplicate', 'message': 'Эта запись уже загружалась.',
                                          'meeting': storage.public_meeting(prior)})
            meeting = storage.create_meeting(info['name'], recording_type=recording_type, engine=engine, topic=topic)
            meeting.update(source='cloud', source_url=normalized, stage='downloading')
            if presentation_name:
                meeting['presentation_name'] = presentation_name
            storage.save(meeting)
            task = asyncio.create_task(_import_cloud(
                meeting['id'], normalized, info, engine, recording_type, topic,
                presentation_path=presentation_path, presentation_name=presentation_name))
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
            presentation_path = None  # now owned by the background task
            return storage.public_meeting(meeting)
        except cloud.CloudError as exc:
            async with _lock:
                _busy = False
            raise HTTPException(400, str(exc))
        except HTTPException:
            async with _lock:
                _busy = False
            raise
        except Exception:
            async with _lock:
                _busy = False
            raise
    finally:
        if presentation_path:
            Path(presentation_path).unlink(missing_ok=True)


@app.post('/upload')
async def upload(request: Request, file: UploadFile = File(...),
                 recording_type: str = Form('dialog'), engine: str = Form('openrouter'),
                 topic: str = Form('auto'), presentation: UploadFile | None = File(None)):
    global _busy
    filename = Path(file.filename or '').name
    if recording_type not in RECORDING_TYPES:
        raise HTTPException(400, 'Неизвестный тип записи.')
    if topic not in terms_module.TOPICS:
        raise HTTPException(400, 'Неизвестная тема записи.')
    if engine not in ENGINES:
        raise HTTPException(400, 'Неизвестный движок распознавания.')
    if engine in ('local', *LOCAL_MODELS) and not local_engine_available(engine):
        raise HTTPException(400, 'Локальная модель недоступна или распознавание не установлено в этом образе.')
    if engine == 'polza' and not os.environ.get('POLZA_API_KEY'):
        raise HTTPException(400, 'Не задан ключ polza.ai (POLZA_API_KEY).')
    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(400, {'code': 'bad_file', 'message': ERROR_MESSAGES['bad_file']})
    if presentation is not None and not (presentation.filename or '').strip():
        presentation = None
    if presentation is not None and Path(presentation.filename or '').suffix.lower() != '.pdf':
        raise HTTPException(400, 'Презентация должна быть в формате PDF.')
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
    presentation_path = None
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
        if presentation is not None:
            presentation_path = temp / f'upload-{os.urandom(8).hex()}.pdf'
            with presentation_path.open('wb') as out:
                while chunk := await presentation.read(1024 * 1024):
                    out.write(chunk)
        prior = storage.find_by_sha256(digest.hexdigest())
        if prior:
            path.unlink(missing_ok=True)
            path = None
            if presentation_path:
                presentation_path.unlink(missing_ok=True)
                presentation_path = None
            raise HTTPException(409, {'code': 'duplicate', 'message': 'Эта запись уже загружалась.',
                                      'meeting': storage.public_meeting(prior)})
        meeting = storage.create_meeting(filename, recording_type=recording_type, engine=engine,
                                         topic=topic)
        meeting['file_sha256'] = digest.hexdigest()
        meeting['file_size'] = size
        presentation_name = None
        if presentation is not None:
            presentation_name = Path(presentation.filename or 'presentation.pdf').name
            meeting['presentation_name'] = presentation_name
        storage.save(meeting)
        task = asyncio.create_task(_process_meeting(
            meeting['id'], path, engine, recording_type, topic,
            presentation_path=presentation_path, presentation_name=presentation_name))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        path = None  # now owned by the background task
        presentation_path = None
        return storage.public_meeting(meeting)
    except HTTPException:
        if path:
            path.unlink(missing_ok=True)
        if presentation_path:
            presentation_path.unlink(missing_ok=True)
        async with _lock:
            _busy = False
        raise
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        if presentation_path:
            presentation_path.unlink(missing_ok=True)
        async with _lock:
            _busy = False
        raise
