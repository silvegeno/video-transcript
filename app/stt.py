"""Audio extraction and OpenRouter speech transcription for one video."""
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile

import httpx


class STTError(Exception):
    def __init__(self, code, message, status=None):
        super().__init__(message)
        self.code = code
        self.status = status


def probe_video(path):
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', check=True,
        )
        info = json.loads(result.stdout)
        streams = info.get('streams', [])
        fmt = info['format']
        if not any(s.get('codec_type') == 'video' for s in streams):
            raise ValueError('no video stream')
        duration = float(fmt['duration'])
        if duration <= 0:
            raise ValueError('invalid duration')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise STTError('bad_file', 'Файл повреждён или это не видео MP4/WebM. Выберите другой файл.') from exc
    if not any(s.get('codec_type') == 'audio' for s in streams):
        raise STTError('no_audio', 'В этой записи нет звуковой дорожки — распознавать нечего.')
    return {'format_name': fmt.get('format_name', ''), 'duration': duration, 'has_audio': True}


def extract_audio(video_path, out_path):
    out_path = Path(out_path)
    try:
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(video_path),
                        '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'libopus', '-b:a', '24k',
                        '-f', 'ogg', str(out_path)], capture_output=True, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise STTError('bad_file', 'Не удалось извлечь аудио из файла. Выберите другую запись.') from exc
    return out_path


def request_transcription(audio_path, model, diarize):
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        raise STTError('provider_error', 'Не задан ключ OPENROUTER_API_KEY.')
    payload = {'model': model, 'input_audio': {'data': base64.b64encode(Path(audio_path).read_bytes()).decode('ascii'), 'format': 'ogg'},
               'language': 'ru', 'response_format': 'verbose_json',
               'timestamp_granularities': ['word'], 'diarize': diarize}
    try:
        response = httpx.post('https://openrouter.ai/api/v1/audio/transcriptions', json=payload,
                              headers={'Authorization': f'Bearer {key}'}, timeout=300.0)
    except httpx.RequestError as exc:
        raise STTError('provider_error', f'Сервис распознавания недоступен: {exc}') from exc
    if response.is_error:
        body = response.text.replace(key, '[скрыто]')
        raise STTError('provider_error', f'OpenRouter HTTP {response.status_code}: {body}', response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise STTError('provider_error', 'OpenRouter вернул некорректный JSON.') from exc


def build_utterances(words, min_pause=1.0):
    result = []
    for word in words:
        text = ' '.join(str(word.get('word', word.get('text', ''))).split())
        if not text:
            continue
        speaker = word.get('speaker')
        start, end = word['start'], word['end']
        if not result or speaker != result[-1]['speaker'] or start - result[-1]['end'] > min_pause:
            result.append({'speaker': speaker, 'start': start, 'end': end, 'text': text})
        else:
            result[-1]['text'] += ' ' + text
            result[-1]['end'] = end
    return result


def transcribe(video_path):
    video = probe_video(video_path)
    model = os.environ.get('STT_MODEL', 'elevenlabs/scribe-v2')
    fallback = os.environ.get('STT_FALLBACK_MODEL', 'google/gemini-3.5-transcribe')
    diarized = True
    with tempfile.TemporaryDirectory(prefix='meeting-stt-') as tmp:
        audio = extract_audio(video_path, Path(tmp) / 'audio.ogg')
        try:
            data = request_transcription(audio, model, True)
        except STTError as exc:
            if exc.status != 400 and not (exc.status and 500 <= exc.status < 600):
                raise
            model = fallback
            diarized = False
            data = request_transcription(audio, model, False)
    words = data.get('words') or []
    if not diarized:
        words = [{**word, 'speaker': None} for word in words]
    utterances = build_utterances(words)
    if not utterances:
        raise STTError('no_speech', 'Речь в записи не распознана: возможно, звук слишком тихий или отсутствует. Попробуйте другую запись.')
    speakers = sorted({u['speaker'] for u in utterances if u['speaker'] is not None}, key=str)
    if not speakers:
        diarized = False
    return {'text': data.get('text') or ' '.join(u['text'] for u in utterances),
            'utterances': utterances, 'speakers': speakers, 'diarized': diarized,
            'model_used': model, 'usage': data.get('usage', {}), 'audio_duration': video['duration']}
