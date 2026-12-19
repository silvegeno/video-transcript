"""Audio extraction and OpenRouter speech transcription for one video."""
import base64
import json
import math
import os
import re
from pathlib import Path
import subprocess
import tempfile
import wave

import numpy as np

import httpx

from app import terms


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


def request_transcription(audio_path, model, diarize, prompt=None):
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        raise STTError('provider_error', 'Не задан ключ OPENROUTER_API_KEY.')
    payload = {'model': model, 'input_audio': {'data': base64.b64encode(Path(audio_path).read_bytes()).decode('ascii'), 'format': 'ogg'},
               'language': 'ru', 'response_format': 'verbose_json',
               'timestamp_granularities': ['word'], 'diarize': diarize}
    if prompt:
        # Подсказка доменной лексикой: OpenAI-совместимое поле `prompt`.
        payload['prompt'] = prompt
    try:
        response = httpx.post('https://openrouter.ai/api/v1/audio/transcriptions', json=payload,
                              headers={'Authorization': f'Bearer {key}'},
                              timeout=float(os.environ.get('STT_TIMEOUT_SEC', '300')))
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


def plan_chunks(size_bytes, duration, *, limit_bytes, chunk_seconds):
    """Plan one request when payload fits, otherwise proportional bounded chunks."""
    if size_bytes <= limit_bytes:
        return [(0.0, float(duration))]
    if min(size_bytes, duration, limit_bytes, chunk_seconds) <= 0:
        raise ValueError('sizes, duration, and limits must be positive')
    target = max(60.0, duration * limit_bytes / size_bytes)
    target = min(target, float(chunk_seconds))
    count = math.ceil(duration / target)
    return [(float(i * target), float(min(target, duration - i * target))) for i in range(count)]


def _voice_features(samples, sample_rate=16000):
    """Return a normalized 13 coefficient MFCC mean and median voiced pitch."""
    samples = np.asarray(samples, dtype=np.float64)
    frame, hop = int(.025 * sample_rate), int(.010 * sample_rate)
    if len(samples) < frame:
        return None
    frames = np.stack([samples[i:i + frame] for i in range(0, len(samples) - frame + 1, hop)])
    frames *= np.hamming(frame)
    power = np.abs(np.fft.rfft(frames, n=512)) ** 2
    hz = np.linspace(0, sample_rate / 2, power.shape[1])
    mel = 2595 * np.log10(1 + hz / 700)
    points = np.linspace(0, 2595 * np.log10(1 + 8000 / 700), 28)
    filters = np.zeros((26, len(hz)))
    for j in range(26):
        filters[j] = np.maximum(0, np.minimum((mel-points[j])/(points[j+1]-points[j]), (points[j+2]-mel)/(points[j+2]-points[j+1])))
    logmel = np.log(np.maximum(power @ filters.T, 1e-10))
    logmel -= logmel.mean(axis=0, keepdims=True)
    n = np.arange(26)
    dct = np.cos(np.pi / 26 * (n[None, :] + .5) * np.arange(13)[:, None])
    mfcc = (logmel @ dct.T).mean(axis=0)
    pitches = []
    for segment in frames:
        segment = segment - segment.mean()
        corr = np.correlate(segment, segment, mode='full')[frame-1:]
        lo, hi = int(sample_rate / 350), int(sample_rate / 60)
        if hi < len(corr) and corr[0] and corr[lo:hi+1].max() / corr[0] >= .3:
            lag = lo + int(np.argmax(corr[lo:hi+1]))
            pitches.append(sample_rate / lag)
    if not pitches:
        return None
    return mfcc, float(np.median(pitches))


def _voice_distance(a, b):
    x, y = a[0], b[0]
    denom = np.linalg.norm(x) * np.linalg.norm(y)
    cosine = 1.0 if denom == 0 else 1 - float(np.dot(x, y) / denom)
    pitch = abs(a[1] - b[1]) / max(a[1], b[1])
    return float(np.clip((np.clip(cosine, 0, 2) / 2 + pitch) / 2, 0, 1))


def cluster_speakers(chunks, fingerprints, threshold=.5):
    """Cluster (chunk index, local speaker) identities without same-chunk merges."""
    if not fingerprints:
        return merge_chunk_words(chunks)
    keys = [(ci, s) for ci, (words, _) in enumerate(chunks)
            for s in dict.fromkeys(w.get('speaker') for w in words if w.get('speaker') is not None)]
    clusters = [{key} for key in keys]
    while True:
        candidates = []
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                if {k[0] for k in clusters[i]} & {k[0] for k in clusters[j]}:
                    continue
                ds = [_voice_distance(fingerprints[a], fingerprints[b]) for a in clusters[i] for b in clusters[j] if a in fingerprints and b in fingerprints]
                if ds and max(ds) <= threshold:
                    candidates.append((max(ds), min(clusters[i]), min(clusters[j]), i, j))
        if not candidates:
            break
        _, _, _, i, j = min(candidates)
        clusters[i] |= clusters[j]
        del clusters[j]
    clusters.sort(key=lambda c: min(c))
    mapping = {key: gid for gid, c in enumerate(clusters) for key in c}
    output, maps = [], []
    for ci, (words, offset) in enumerate(chunks):
        m = {s: mapping[(ci, s)] for s in dict.fromkeys(w.get('speaker') for w in words if w.get('speaker') is not None)}
        output.extend([{**w, 'speaker': m.get(w.get('speaker')), 'start': w['start']+offset, 'end': w['end']+offset} for w in words])
        maps.append(m)
    return output, maps


def speaker_fingerprints(parts, chunks, workdir):
    """Extract up to 15 seconds per speaker, then compute numpy voice features."""
    fingerprints = {}
    for ci, ((path, _), (words, _)) in enumerate(zip(parts, chunks)):
        speakers = dict.fromkeys(w.get('speaker') for w in words if w.get('speaker') is not None)
        for speaker in speakers:
            intervals = sorted((w for w in words if w.get('speaker') == speaker), key=lambda w: w['end']-w['start'], reverse=True)
            collected, total = [], 0.0
            for idx, word in enumerate(intervals):
                if total >= 15: break
                dur = min(word['end']-word['start'], 15-total)
                wavpath = Path(workdir) / f'voice-{ci}-{len(fingerprints)}-{idx}.wav'
                subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-ss',str(word['start']),'-i',str(path),'-t',str(dur),'-vn','-ac','1','-ar','16000','-f','wav',str(wavpath)],capture_output=True,check=True)
                with wave.open(str(wavpath), 'rb') as wav:
                    collected.append(np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype(np.float64)/32768)
                total += dur
            feature = _voice_features(np.concatenate(collected)) if collected else None
            if feature is not None: fingerprints[(ci, speaker)] = feature
    return fingerprints



def stt_model(dialog):
    if dialog:
        return os.environ.get('STT_MODEL', 'elevenlabs/scribe-v2')
    return os.environ.get('STT_LECTURE_MODEL') or os.environ.get('STT_MODEL', 'elevenlabs/scribe-v2')


def polza_model(dialog):
    if dialog:
        return os.environ.get('POLZA_STT_MODEL', 'ai-sage/gigaam-v3-diarize')
    return os.environ.get('POLZA_STT_MODEL_LECTURE', 'ai-sage/gigaam-v3')


def polza_request_transcription(path, model, diarize, prompt=None):
    """OpenAI-compatible STT endpoint of polza.ai (GigaAM для русского)."""
    key = os.environ.get('POLZA_API_KEY')
    if not key:
        raise STTError('polza_unavailable', 'Не задан POLZA_API_KEY для распознавания через polza.ai.')
    base = (os.environ.get('POLZA_BASE_URL') or 'https://polza.ai/api/v1').rstrip('/')
    data_url = 'data:audio/ogg;base64,' + base64.b64encode(Path(path).read_bytes()).decode('ascii')
    # polza.ai принимает файл полем multipart в виде data-URL (см. их /docs/api-reference/audio/transcriptions).
    fields = {'model': model, 'file': data_url, 'language': 'ru',
              'response_format': 'verbose_json',
              'timestamp_granularities[0]': 'word', 'timestamp_granularities[1]': 'segment'}
    if prompt:
        fields['prompt'] = prompt
    try:
        response = httpx.post(f'{base}/audio/transcriptions', data=fields,
                              headers={'Authorization': f'Bearer {key}'},
                              timeout=float(os.environ.get('STT_TIMEOUT_SEC', '300')))
    except httpx.RequestError as exc:
        raise STTError('provider_error', f'Сервис распознавания недоступен: {exc}') from exc
    if response.is_error:
        body = response.text.replace(key, '[скрыто]')
        raise STTError('provider_error', f'polza.ai HTTP {response.status_code}: {body[:500]}',
                       response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise STTError('provider_error', 'polza.ai вернул некорректный JSON.') from exc


_SPEAKER_MARK = re.compile(r'\[S(\d+)\]')


def _norm_map(text):
    """Нормализованный текст (пробелы схлопнуты) для поиска фрагментов."""
    out, prev_space = [], False
    for ch in text or '':
        if ch.isspace():
            if not prev_space and out:
                out.append(' ')
            prev_space = True
        else:
            out.append(ch)
            prev_space = False
    return ''.join(out).strip()


def polza_segments_with_speakers(data):
    """polza.ai кладёт спикеров маркерами [S0] в text, а не в segments.

    Возвращает куски реплик со спикерами или None, если маркеров нет.
    """
    segments = [s for s in (data.get('segments') or []) if (s.get('text') or '').strip()]
    text = data.get('text') or ''
    marks = list(_SPEAKER_MARK.finditer(text))
    if not marks or not segments:
        return None
    norm_chars, owners = [], []
    for i, mark in enumerate(marks):
        start = mark.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        chunk = _norm_map(text[start:end])
        if not chunk:
            continue
        if norm_chars:
            norm_chars.append(' ')
            owners.append(int(mark.group(1)))
        speaker = int(mark.group(1))
        norm_chars.extend(chunk)
        owners.extend([speaker] * len(chunk))
    norm = ''.join(norm_chars)
    result, cursor = [], 0
    for segment in segments:
        seg_text = _norm_map(segment.get('text') or '')
        if not seg_text:
            continue
        at = norm.find(seg_text, cursor)
        if at < 0:
            at = norm.find(seg_text)
        if at < 0:
            return None
        cursor = at + len(seg_text)
        start = segment.get('start') or 0
        end = segment.get('end') or start
        span = max(end - start, 0)
        total = len(seg_text)
        cuts, piece_start, speaker = [], 0, owners[at]
        for offset in range(at, at + total):
            if owners[offset] != speaker:
                cuts.append((piece_start, offset - at, speaker))
                piece_start, speaker = offset - at, owners[offset]
        cuts.append((piece_start, total, speaker))
        for left, right, who in cuts:
            piece = seg_text[left:right].strip()
            if not piece:
                continue
            result.append({'word': piece,
                           'start': round(start + span * left / total, 2),
                           'end': round(start + span * right / total, 2),
                           'speaker': who})
    return result or None


def polza_words(data, dialog):
    """Words with speakers if the provider gave them; segments as a fallback."""
    if dialog:
        marked = polza_segments_with_speakers(data)
        if marked:
            return marked
    words = data.get('words') or []
    if not words and data.get('segments'):
        words = []
        for segment in data['segments']:
            text = (segment.get('text') or '').strip()
            if not text:
                continue
            words.append({'word': text, 'start': segment.get('start') or 0,
                          'end': segment.get('end') or segment.get('start') or 0,
                          'speaker': segment.get('speaker')})
    if not dialog:
        return [{**w, 'speaker': None} for w in words]
    return words


_WHISPER = {}
LOCAL_MODELS = {
    'local_large_v3': ('WHISPER_LARGE_V3_PATH', '/models/faster-whisper-large-v3'),
    'local_russian': ('WHISPER_RUSSIAN_PATH', '/models/faster-whisper-large-v3-russian'),
}


def local_model_path(engine):
    env, default = LOCAL_MODELS[engine]
    return os.environ.get(env) or default


def local_transcribe(path, prompt=None, model_path=None):
    """faster-whisper on the local GPU; no diarization — one voice per recording."""
    model_path = model_path or os.environ.get('WHISPER_MODEL_PATH', 'large-v3')
    device = os.environ.get('WHISPER_DEVICE', 'cuda')
    compute = os.environ.get('WHISPER_COMPUTE_TYPE') or ('float16' if device == 'cuda' else 'int8')
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise STTError('local_unavailable',
                       'Локальное распознавание не установлено в этом образе. '
                       'Соберите образ с INSTALL_LOCAL_STT=1 или выберите облачный движок.') from exc
    key = f'{model_path}|{device}|{compute}'
    if key not in _WHISPER:
        # A large model can occupy most of an 8 GB GPU. Release the previous one.
        _WHISPER.clear()
        try:
            _WHISPER[key] = WhisperModel(model_path, device=device, compute_type=compute)
        except Exception as exc:  # noqa: BLE001 — ctranslate2 бросает разные типы
            if device == 'cuda':
                _WHISPER[key] = WhisperModel(model_path, device='cpu', compute_type='int8')
            else:
                raise STTError('local_unavailable',
                               f'Не удалось загрузить локальную модель: {exc}') from exc
    model = _WHISPER[key]
    try:
        segments, info = model.transcribe(str(path), language='ru', vad_filter=True,
                                          vad_parameters={'min_silence_duration_ms': 500},
                                          condition_on_previous_text=False, beam_size=5,
                                          word_timestamps=True,
                                          initial_prompt=prompt or None)
        words = []
        for segment in segments:
            # Whisper умеет выводить подсказку как начало текста — такие сегменты выбрасываем.
            if prompt and terms.is_prompt_echo(segment.text, segment.start, prompt):
                continue
            for word in segment.words or []:
                text = (word.word or '').strip()
                if text:
                    words.append({'word': text, 'start': float(word.start),
                                  'end': float(word.end), 'speaker': None})
        duration = float(getattr(info, 'duration', 0) or 0)
    except STTError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise STTError('provider_error', f'Локальное распознавание не удалось: {exc}') from exc
    return words, duration


def engine_name():
    return os.environ.get('STT_ENGINE', 'openrouter')


def transcribe_part(path, engine, dialog, prompt=None):
    """One request for one audio part: (words, usage, model, diarized)."""
    if engine == 'local' or engine in LOCAL_MODELS:
        if engine == 'local':
            words, seconds = local_transcribe(path, prompt=prompt)
        else:
            words, seconds = local_transcribe(path, prompt=prompt, model_path=local_model_path(engine))
        return words, {'cost': 0, 'seconds': seconds}, 'whisper-local' if engine == 'local' else engine, False, ' '.join(w['word'] for w in words)
    if engine == 'polza':
        model = polza_model(dialog)
        data = polza_request_transcription(path, model, dialog, prompt=prompt)
        usage = data.get('usage') or {}
        seconds = usage.get('duration') or usage.get('durationSeconds') or 0
        words = polza_words(data, dialog)
        diarized = bool(dialog and any(w.get('speaker') is not None for w in words))
        return (words, {'cost': usage.get('cost') or 0, 'seconds': seconds}, model, diarized,
                data.get('text') or ' '.join(str(w.get('word', '')) for w in words))
    model = stt_model(dialog)
    try:
        data = request_transcription(path, model, dialog, prompt=prompt)
        diarized = dialog
    except STTError as exc:
        if exc.status != 400 and not (exc.status and 500 <= exc.status < 600):
            raise
        model = os.environ.get('STT_FALLBACK_MODEL', 'google/gemini-3.5-transcribe')
        data = request_transcription(path, model, False, prompt=prompt)
        diarized = False
    usage = data.get('usage') or {}
    words = data.get('words') or []
    if not diarized:
        words = [{**w, 'speaker': None} for w in words]
    return (words, {'cost': usage.get('cost', 0), 'seconds': usage.get('seconds', 0)}, model, diarized,
            data.get('text') or ' '.join(str(w.get('word', '')) for w in words))


def transcribe(video_path, *, workdir=None, engine=None, recording_type=None, topic=None):
    engine = engine or engine_name()
    if engine not in ('openrouter', 'polza', 'local', *LOCAL_MODELS):
        raise STTError('bad_engine', 'Неизвестный движок распознавания.')
    media = probe_media(video_path)
    if media['duration'] > float(os.environ.get('MAX_DURATION_SEC', '7200')):
        raise STTError('too_long', 'Запись длиннее 2 часов. Обработка такой длительности не поддерживается.')
    dialog = (recording_type or 'dialog') != 'lecture'
    # Тема записи → подсказка доменной лексикой. Пустая подсказка = распознаём как раньше.
    topic, prompt = terms.resolve(topic, Path(video_path).name)
    with tempfile.TemporaryDirectory(prefix='meeting-stt-', dir=workdir) as tmp:
        audio = extract_audio(video_path, Path(tmp) / 'audio.ogg')
        seconds = int(os.environ.get('CHUNK_SECONDS', '1200'))
        if seconds <= 0:
            raise ValueError('CHUNK_SECONDS must be positive')
        limit_bytes = int(float(os.environ.get('MAX_STT_PAYLOAD_MB', '18')) * 1_000_000)
        plan = plan_chunks(audio.stat().st_size, media['duration'], limit_bytes=limit_bytes, chunk_seconds=seconds)
        parts = [(audio, 0.0)] if len(plan) == 1 else []
        # Ensure proportional plan offsets are respected by splitting each requested interval.
        if len(plan) > 1:
            parts = []
            for index, (offset, span) in enumerate(plan):
                path = Path(tmp) / f'planned-{index:04d}.ogg'
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', str(offset), '-i', str(audio),
                                '-t', str(span), '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'libopus',
                                '-b:a', '24k', '-f', 'ogg', str(path)], capture_output=True, check=True)
                parts.append((path, offset))
        if any(p.stat().st_size > 25_000_000 for p, _ in parts):
            parts = split_audio(audio, max(1, seconds // 2), tmp)
            if any(p.stat().st_size > 25_000_000 for p, _ in parts):
                raise STTError('audio_too_large', 'Аудиозапись слишком велика для распознавания.')
        raw_chunks, metadata, texts = [], [], []
        single_request = len(parts) == 1
        diarized = dialog
        for index, (part, offset) in enumerate(parts):
            try:
                words, usage, used, chunk_diarized, chunk_text = transcribe_part(part, engine, dialog,
                                                                            prompt=prompt)
            except STTError as exc:
                if single_request and engine not in ('local', *LOCAL_MODELS) and exc.code == 'provider_error' and \
                        (exc.status is None or exc.status >= 500):
                    parts = split_audio(audio, seconds, tmp)
                    raw_chunks, metadata, texts = [], [], []
                    single_request = False
                    break
                raise
            if not chunk_diarized:
                diarized = False
            texts.append(chunk_text)
            raw_chunks.append((words, offset))
            metadata.append({'index': index, 'offset': offset, 'model': used,
                             'cost': usage.get('cost', 0), 'seconds': usage.get('seconds', 0)})
        if not single_request and not metadata:
            # Retry all chunks after a failed single large request.
            for index, (part, offset) in enumerate(parts):
                words, usage, used, chunk_diarized, chunk_text = transcribe_part(part, engine, dialog,
                                                                            prompt=prompt)
                if not chunk_diarized:
                    diarized = False
                texts.append(chunk_text)
                raw_chunks.append((words, offset))
                metadata.append({'index': index, 'offset': offset, 'model': used,
                                 'cost': usage.get('cost', 0), 'seconds': usage.get('seconds', 0)})
        matching = 'single_request' if len(raw_chunks) == 1 else 'boundary'
        if len(raw_chunks) > 1 and dialog:
            try:
                fingerprints = speaker_fingerprints(parts, raw_chunks, tmp)
                expected = {(ci, w.get('speaker')) for ci, (ws, _) in enumerate(raw_chunks)
                            for w in ws if w.get('speaker') is not None}
                if fingerprints and expected <= fingerprints.keys():
                    words, mappings = cluster_speakers(raw_chunks, fingerprints,
                                                       float(os.environ.get('SPEAKER_MATCH_THRESHOLD', '.5')))
                    matching = 'voice'
                else:
                    words, mappings = merge_chunk_words(raw_chunks)
            except (OSError, subprocess.SubprocessError, ValueError, wave.Error):
                words, mappings = merge_chunk_words(raw_chunks)
        else:
            words, mappings = merge_chunk_words(raw_chunks)
        for item, mapping in zip(metadata, mappings):
            item['speakers_local'] = list(mapping.keys())
            item['speakers_global'] = list(mapping.values())
            item['speaker_matching'] = matching
    # Стабильные искажения терминов правим в словах: тайм-коды остаются на месте.
    words, terms_fixes = terms.fix_words(words, topic)
    utterances = build_utterances(words)
    if not utterances:
        raise STTError('no_speech', 'Речь в записи не распознана: возможно, звук слишком тихий или отсутствует. Попробуйте другую запись.')
    speakers = sorted({u['speaker'] for u in utterances if u['speaker'] is not None}, key=str)
    if not speakers:
        diarized = False
    full_text = ' '.join(u['text'] for u in utterances) if terms_fixes else ' '.join(texts)
    return {'text': full_text or ' '.join(u['text'] for u in utterances),
            'utterances': utterances, 'speakers': speakers, 'diarized': diarized,
            'model_used': metadata[0]['model'] if metadata else '',
            'engine': engine, 'recording_type': 'dialog' if dialog else 'lecture',
            'usage': {'cost': sum(c['cost'] or 0 for c in metadata),
                      'seconds': sum(c['seconds'] or 0 for c in metadata), 'chunks': len(metadata)},
            'chunks': metadata, 'audio_duration': media['duration'], 'speaker_matching': matching,
            'terms_topic': topic, 'terms_prompt_chars': len(prompt),
            'terms_fixes': terms_fixes, 'terms_fixes_count': len(terms_fixes)}
