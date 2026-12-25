"""Entry point for processing a local video, independent of web or storage."""
import logging
import os
from pathlib import Path

from app import sections
from app.polish import polish_transcript
from app.stt import transcribe
from app.summary import make_summary


def polish_enabled():
    return (os.environ.get('POLISH_ENABLED', '1') or '1').strip().lower() not in ('0', 'false', 'no', 'off')


def process_video(video_path, *, workdir=None, engine=None, recording_type=None, topic=None, on_stage=None):
    path = Path(video_path)
    if on_stage:
        on_stage('transcribing')
    transcript = transcribe(path, workdir=workdir, engine=engine, recording_type=recording_type,
                            topic=topic)
    if on_stage:
        on_stage('analyzing')
    result = {'transcript': transcript,
              'summary': make_summary(transcript['utterances'], recording_type=transcript.get('recording_type'))}
    if polish_enabled():
        try:
            if on_stage:
                on_stage('polishing')
            result['polish'] = polish_transcript(transcript['utterances'],
                                                 recording_type=transcript.get('recording_type') or 'dialog')
            try:
                if on_stage:
                    on_stage('sections')
                sections.attach(result['polish'])
            except Exception as exc:  # noqa: BLE001 — заголовки не обязательны
                logging.warning('Разделы не построены: %s', exc)
        except Exception as exc:  # noqa: BLE001 — чистка не должна валить расшифровку
            logging.warning('Чистка текста не удалась: %s', exc)
            result['polish'] = {'error': str(exc)}
    return result
