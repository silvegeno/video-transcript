"""Entry point for processing a local video, independent of web or storage."""
from pathlib import Path
from app.stt import STTError, transcribe
from app.summary import make_summary


def process_video(video_path, *, workdir=None):
    path = Path(video_path)
    transcript = transcribe(path, workdir=workdir)
    return {'transcript': transcript, 'summary': make_summary(transcript['utterances'])}
