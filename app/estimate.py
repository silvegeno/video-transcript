"""Оценка времени обработки записи: длительность × скорость движка + постоянные этапы.

Коэффициенты — из замеров проекта (AGENTS.md, docs/audit-project.md):
локальный Whisper medium 11,5–22,5x реального времени, large-v3 7,8–17,4x,
облачное распознавание 38:46 за ~95 с (~24x), чистка 119 с на 65 минут записи,
слайды 32–57 с почти независимо от длины. Оценка бесплатная: длительность
берётся из ffprobe до распознавания, ни одного платного запроса не делается.
"""
import subprocess

from app.stt import LOCAL_MODELS, STTError, probe_media

# Во сколько раз распознавание быстрее реального времени (нижняя граница замера).
REALTIME_FACTORS = {'openrouter': 24.0, 'polza': 24.0,
                    'local': 14.0, 'local_large_v3': 10.0, 'local_russian': 10.0}
DEFAULT_FACTOR = 24.0
LOCAL_LOAD_SECONDS = 13.0      # загрузка локальной модели в GPU (замер: 12,6 с)
# Остальные этапы — один-два запроса к модели: время растёт с объёмом текста
# (~0,03 с на секунду записи у чистки), но у коротких записей упирается в пол.
POLISH_PER_SECOND = 0.03       # 119 с чистки на 65 минут (3900 с) записи
POLISH_MIN_SECONDS = 4.0       # живой прогон 25 с: чистка одного блока 3,4 с
POLISH_MAX_SECONDS = 300.0
ANALYZE_PER_SECOND = 0.007     # конспект: 0,4 с на минуту записи (прогон 25 с: 5,1 с)
ANALYZE_MIN_SECONDS = 6.0
SECTIONS_PER_SECOND = 0.008    # заголовки: 0,5 с на минуту (прогон 25 с: ~3 с)
SECTIONS_MIN_SECONDS = 4.0
SLIDES_SECONDS = 55.0          # поиск слайдов в видео и сопоставление с PDF

# Порядок этапов: по нему считается «сколько ещё осталось» с текущего шага.
STAGE_ORDER = ('downloading', 'transcribing', 'analyzing', 'polishing', 'sections', 'slides')


def is_local(engine):
    return engine == 'local' or engine in LOCAL_MODELS


def stage_estimates(duration, engine, *, presentation=False, polish=True):
    """Секунды по этапам; duration — длительность записи в секундах."""
    duration = max(0.0, float(duration or 0))
    factor = REALTIME_FACTORS.get(engine, DEFAULT_FACTOR)
    transcribing = duration / factor + (LOCAL_LOAD_SECONDS if is_local(engine) else 0.0)
    polishing = min(max(duration * POLISH_PER_SECOND, POLISH_MIN_SECONDS),
                    POLISH_MAX_SECONDS) if polish else 0.0
    return {'transcribing': round(transcribing, 1),
            'analyzing': round(max(ANALYZE_MIN_SECONDS, duration * ANALYZE_PER_SECOND), 1),
            'polishing': round(polishing, 1),
            'sections': round(max(SECTIONS_MIN_SECONDS, duration * SECTIONS_PER_SECOND), 1) if polish else 0.0,
            'slides': SLIDES_SECONDS if presentation else 0.0}


def total_seconds(stages):
    return round(sum(stages.values()), 1)


def remaining_seconds(stage, stages):
    """Сколько ещё ждать с этапа stage: он сам и все следующие. None для неизвестного этапа."""
    if stage not in STAGE_ORDER:
        return None
    index = STAGE_ORDER.index(stage)
    return round(sum(seconds for name, seconds in stages.items()
                     if name in STAGE_ORDER and STAGE_ORDER.index(name) >= index), 1)


def probe_duration(path):
    """Длительность записи до начала распознавания. None, если ffprobe не смог."""
    try:
        return float(probe_media(path)['duration'])
    except (STTError, OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None
