"""Run one model per process using the application's local STT settings."""
import json
import os
import sys
import time

from faster_whisper import WhisperModel
from app import terms

model_path, audio, output = sys.argv[1:]
_, prompt = terms.resolve('infosec', 'lecture.mp4')
started = time.monotonic()
model = WhisperModel(model_path, device='cuda', compute_type='float16')
loaded = time.monotonic()
segments, info = model.transcribe(audio, language='ru', vad_filter=True,
    vad_parameters={'min_silence_duration_ms': 500},
    condition_on_previous_text=False, beam_size=5, word_timestamps=True,
    initial_prompt=prompt or None)
result = [{'start': s.start, 'end': s.end, 'text': s.text} for s in segments
          if not prompt or not terms.is_prompt_echo(s.text, s.start, prompt)]
finished = time.monotonic()
with open(output, 'w', encoding='utf-8') as f:
    json.dump({'model': model_path, 'audio_seconds': info.duration, 'topic': 'infosec',
               'load_seconds': loaded-started, 'transcription_seconds': finished-loaded,
               'segments': result}, f, ensure_ascii=False, indent=2)
print(f'{model_path}: {info.duration:.1f}s audio, {finished-loaded:.1f}s transcription', flush=True)
