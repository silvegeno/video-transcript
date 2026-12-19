"""Experimental WhisperX text comparison; alignment does not change recognized words."""
import json
import sys
import time

import whisperx
from app import terms

model_path, audio_path, output_path = sys.argv[1:]
_, prompt = terms.resolve('infosec', 'lecture.mp4')
started = time.monotonic()
model = whisperx.load_model(model_path, 'cuda', compute_type='float16', language='ru',
                            vad_method='silero', asr_options={'initial_prompt': prompt})
loaded = time.monotonic()
audio = whisperx.load_audio(audio_path)
result = model.transcribe(audio, batch_size=4, language='ru')
finished = time.monotonic()
with open(output_path, 'w', encoding='utf-8') as f:
    json.dump({'model': model_path, 'engine': 'whisperx', 'topic': 'infosec',
               'audio_seconds': len(audio) / 16000, 'load_seconds': loaded-started,
               'transcription_seconds': finished-loaded, 'segments': result['segments']},
              f, ensure_ascii=False, indent=2)
print(f'WhisperX: {finished-loaded:.1f}s transcription', flush=True)
