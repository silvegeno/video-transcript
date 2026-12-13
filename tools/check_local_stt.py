"""Проверка локального движка: faster-whisper на CPU, модель tiny, 30 секунд записи."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault('WHISPER_MODEL_PATH', 'tiny')
os.environ.setdefault('WHISPER_DEVICE', 'cpu')
os.environ.setdefault('WHISPER_COMPUTE_TYPE', 'int8')

from app import stt  # noqa: E402


def make_clip(source, seconds=30):
    tmp = Path(tempfile.mkdtemp(prefix='local-stt-'))
    clip = tmp / 'clip.mp4'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', source,
                    '-t', str(seconds), '-c', 'copy', str(clip)], check=True)
    return tmp, clip


def main():
    source = sys.argv[1] if len(sys.argv) > 1 else 'samples/monologue.mp4'
    tmp, clip = make_clip(source)
    audio = stt.extract_audio(clip, tmp / 'audio.ogg')
    words, seconds = stt.local_transcribe(audio)
    print('words', len(words), 'seconds', round(seconds, 1))
    print(' '.join(w['word'] for w in words)[:400])
    print('speakers', {w['speaker'] for w in words})


if __name__ == '__main__':
    main()
