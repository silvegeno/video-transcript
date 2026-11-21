"""Audio extraction and OpenRouter speech transcription for one video."""
import base64
import json
import math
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


BAD_FILE_MESSAGE = ('Файл повреждён или формат не поддерживается. '
                    'Нужна запись MP4/WebM или аудио M4A, MP3, WAV, OGG.')


def probe_media(path):
    """ffprobe: аудиопоток обязателен, видеопоток не нужен — принимаем и видео, и аудио."""
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', check=True,
        )
        info = json.loads(result.stdout)
        streams = info.get('streams', [])
        fmt = info['format']
        duration = float(fmt['duration'])
        if duration <= 0:
            raise ValueError('invalid duration')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise STTError('bad_file', BAD_FILE_MESSAGE) from exc
    if not any(s.get('codec_type') == 'audio' for s in streams):
        raise STTError('no_audio', 'В этой записи нет звуковой дорожки — распознавать нечего.')
    return {'format_name': fmt.get('format_name', ''), 'duration': duration, 'has_audio': True,
            'has_video': any(s.get('codec_type') == 'video' for s in streams)}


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


def split_audio(audio_path, chunk_seconds, out_dir):
    if chunk_seconds <= 0:
        raise ValueError('chunk_seconds must be positive')
    try:
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                '-of', 'default=noprint_wrappers=1:nokey=1', str(audio_path)],
                               capture_output=True, text=True, check=True)
        duration = float(probe.stdout.strip())
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError('invalid duration')
        parts = []
        for index in range(math.ceil(duration / chunk_seconds)):
            offset = index * chunk_seconds
            path = Path(out_dir) / f'chunk-{index:04d}.ogg'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', str(offset),
                            '-i', str(audio_path), '-t', str(min(chunk_seconds, duration - offset)),
                            '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'libopus',
                            '-b:a', '24k', '-f', 'ogg', str(path)], capture_output=True, check=True)
            parts.append((path, float(offset)))
        return parts
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise STTError('bad_file', 'Не удалось разделить аудиозапись.') from exc


def merge_chunk_words(chunks):
    """Assign global speaker ids, preserving a boundary speaker when pauses allow it."""
    merged, mappings = [], []
    next_id = 0
    for words, offset in chunks:
        local = []
        for word in words:
            speaker = word.get('speaker')
            if speaker is not None and speaker not in local:
                local.append(speaker)
        mapping = {}
        first = next((w for w in words if w.get('speaker') is not None), None)
        if first and merged and merged[-1].get('speaker') is not None:
            gap = first['start'] + offset - merged[-1]['end']
            if 0 <= gap <= 1.5:
                mapping[first['speaker']] = merged[-1]['speaker']
        for speaker in local:
            if speaker not in mapping:
                mapping[speaker] = next_id
                next_id += 1
        adjusted = [{**w, 'start': w['start'] + offset, 'end': w['end'] + offset,
                     'speaker': mapping.get(w.get('speaker'))} for w in words]
        merged.extend(adjusted)
        mappings.append(mapping)
    return merged, mappings


def transcribe(video_path, *, workdir=None):
    media = probe_media(video_path)
    if media['duration'] > float(os.environ.get('MAX_DURATION_SEC', '7200')):
        raise STTError('too_long', 'Запись длиннее 2 часов. Обработка такой длительности не поддерживается.')
    model = os.environ.get('STT_MODEL', 'elevenlabs/scribe-v2')
    fallback = os.environ.get('STT_FALLBACK_MODEL', 'google/gemini-3.5-transcribe')
    diarized = True
    with tempfile.TemporaryDirectory(prefix='meeting-stt-', dir=workdir) as tmp:
        audio = extract_audio(video_path, Path(tmp) / 'audio.ogg')
        seconds = int(os.environ.get('CHUNK_SECONDS', '1200'))
        if seconds <= 0:
            raise ValueError('CHUNK_SECONDS must be positive')
        parts = [(audio, 0.0)] if media['duration'] <= seconds else split_audio(audio, seconds, tmp)
        if any(p.stat().st_size > 25_000_000 for p, _ in parts):
            parts = split_audio(audio, max(1, seconds // 2), tmp)
            if any(p.stat().st_size > 25_000_000 for p, _ in parts):
                raise STTError('audio_too_large', 'Аудиозапись слишком велика для распознавания.')
        raw_chunks, metadata, texts = [], [], []
        for index, (part, offset) in enumerate(parts):
            used = model
            chunk_diarized = True
            try:
                data = request_transcription(part, model, True)
            except STTError as exc:
                if exc.status != 400 and not (exc.status and 500 <= exc.status < 600):
                    raise
                used = fallback
                chunk_diarized = False
                data = request_transcription(part, fallback, False)
            words = data.get('words') or []
            if not chunk_diarized:
                words = [{**w, 'speaker': None} for w in words]
                diarized = False
            texts.append(data.get('text', ''))
            raw_chunks.append((words, offset))
            usage = data.get('usage') or {}
            metadata.append({'index': index, 'offset': offset, 'model': used,
                             'cost': usage.get('cost', 0), 'seconds': usage.get('seconds', 0)})
        words, mappings = merge_chunk_words(raw_chunks)
        for item, mapping in zip(metadata, mappings):
            item['speakers_local'] = list(mapping.keys())
            item['speakers_global'] = list(mapping.values())
    utterances = build_utterances(words)
    if not utterances:
        raise STTError('no_speech', 'Речь в записи не распознана: возможно, звук слишком тихий или отсутствует. Попробуйте другую запись.')
    speakers = sorted({u['speaker'] for u in utterances if u['speaker'] is not None}, key=str)
    if not speakers:
        diarized = False
    return {'text': ' '.join(texts) or ' '.join(u['text'] for u in utterances),
            'utterances': utterances, 'speakers': speakers, 'diarized': diarized,
            'model_used': model if all(c['model'] == model for c in metadata) else fallback,
            'usage': {'cost': sum(c['cost'] or 0 for c in metadata),
                      'seconds': sum(c['seconds'] or 0 for c in metadata), 'chunks': len(metadata)},
            'chunks': metadata, 'audio_duration': media['duration']}
