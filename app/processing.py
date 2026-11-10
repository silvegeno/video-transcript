"""Entry point for processing a local video, independent of web or storage."""
import os
from pathlib import Path
from app.stt import STTError, transcribe
from app.summary import make_summary


def process_video(video_path, *, workdir=None):
    path = Path(video_path)
    if path.exists() and path.stat().st_size > int(os.environ.get('MAX_UPLOAD_MB', '100')) * 1_000_000:
        raise STTError('too_large', 'Файл больше 100 МБ. Загрузите запись короче или сожмите её.')
    transcript = transcribe(path, workdir=workdir)
    return {'transcript': transcript, 'summary': make_summary(transcript['utterances'])}
