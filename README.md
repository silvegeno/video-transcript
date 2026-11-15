# Локальная расшифровка встреч

Видеозапись встречи (MP4/WebM) → аудио → расшифровка с метками говорящих → конспект:
краткое содержание, решения, задачи, открытые вопросы.

## Запуск через Docker

Нужен Docker Desktop (или Docker Engine + compose на Linux).

```
cp .env.example .env      # вписать OPENROUTER_API_KEY
docker compose up --build -d
```

Открыть <http://127.0.0.1:8767>.

Проверить состояние: `docker compose ps` (ждём `Up (healthy)`),
`docker compose logs --tail=30`, `curl http://127.0.0.1:8767/health`.

Остановить: `docker compose down` (данные остаются в `./data`).
Пересобрать после правок кода: `docker compose up -d --build`.

Переменные `.env`:

```dotenv
OPENROUTER_API_KEY=ваш-ключ
STT_MODEL=elevenlabs/scribe-v2
STT_FALLBACK_MODEL=google/gemini-3.5-transcribe
SUMMARY_MODEL=google/gemini-3.1-flash-lite
CHUNK_SECONDS=1200
MAX_DURATION_SEC=7200
```

`elevenlabs/scribe-v2` распознаёт с диаризацией, `google/gemini-3.5-transcribe` —
резерв без разметки говорящих, если основная модель отклонила запрос (HTTP 400).

Порт на хосте и адрес публикации меняются в `.env` (`HOST_PORT=8767`,
`BIND_ADDR=127.0.0.1`). Наружу сервис без пароля не выставлять.

Если OpenRouter доступен только через прокси хоста, добавьте в `.env`:

```dotenv
HTTP_PROXY=http://host.docker.internal:10809
HTTPS_PROXY=http://host.docker.internal:10809
```

(`host.docker.internal` — адрес хоста из контейнера, в compose он проброшен
через `extra_hosts`.)

Данные встреч — JSON в `./data/meetings`: каталог смонтирован в контейнер,
поэтому переживает `down` и пересборку.

## Страницы

- `/` — лендинг проекта, `/workspace.html` — рабочая страница: загрузка файла,
  прогресс, расшифровка, конспект, скачивание `.txt`.
- `/legacy-ui` — простая служебная страница со списком всех встреч, включая упавшие.
- `/api/meetings` — JSON всех встреч из `./data/meetings`, `/health` — проверка живости.

## Запуск без Docker (для отладки)

Требуются Python 3.12 и FFmpeg/ffprobe в `PATH`.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:DATA_DIR = ".\data"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8767
```

Ключ и модели приложение читает из `.env` в корне проекта (переменные окружения
имеют приоритет). Исходное видео хранится только на время обработки.

## Тесты

```
.venv/Scripts/python.exe -m pytest -q
```

Если падает `PermissionError` на каталоге `pytest-of-<user>` — задайте `TMPDIR`
на другой каталог: это ограничение прав Windows, не код.

## Командная обработка

```powershell
.venv\Scripts\python.exe tools\run_pipeline.py .\samples\monologue.mp4 --out reports\stage2
```

## Ограничения текущей версии

- Пароля нет: сервис слушает только 127.0.0.1.
- Обрабатывается одна запись за раз, вторая загрузка получает 409.
- Обработка идёт внутри HTTP-запроса: на часовой записи страница ждёт несколько
  минут, полоса прогресса приблизительная. Перезапуск контейнера во время
  обработки переводит встречу в «прервано перезапуском».
- Переименования и слияния меток говорящих нет.
- Страница не показывает историю: результат виден сразу после загрузки, история —
  в `/legacy-ui` и JSON-файлах.
- Качество диаризации и конспекта зависит от записи и модели, результат надо
  проверять по исходнику. Стоимость: распознавание ≈ $0.004/мин, конспект
  ≈ $0.001–0.005 на встречу.
