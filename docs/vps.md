# Демо на VPS

Инструкция выполняется владельцем на сервере `109.66.243.108`. Приложение не реализует вход и доверяет внешнему `demo-gate`; порт приложения слушает только loopback. Серверные команды ниже здесь не запускались.

## 1. Получить код и настроить окружение

Репозиторий: `git@github.com:silvegeno/video-transcript.git` (private). Деплой-ключ на сервере
уже создан: `~/.ssh/id_github_video_transcript` (read-only, добавлен в Settings → Deploy keys
репозитория), в `~/.ssh/config` есть алиас `github-video-transcript`. Отдельный ключ нужен
потому, что у каждого репозитория свой deploy key: существующий `id_github_kiirag` открывает
только `kii-rag`, и SSH после успешной аутентификации им второй ключ уже не пробует.

Вариант А — git-доставка (основной, после первой настройки обновление = `git pull`):

```bash
sudo mkdir -p /opt/my_projects/video-transcript
sudo chown "$USER":"$USER" /opt/my_projects/video-transcript
git clone git@github-video-transcript:silvegeno/video-transcript.git /opt/my_projects/video-transcript
cd /opt/my_projects/video-transcript
```

Ожидается: клон без запроса пароля, в каталоге `docker-compose.yml`, `docker-compose.vps.yml`,
`Dockerfile`, `app/`. Проверка доступа до клона:
`git ls-remote git@github-video-transcript:silvegeno/video-transcript.git` — две строки с хешами.
Обновление дальше — `git pull --ff-only` в каталоге проекта.

Вариант Б — архивом, если деплой-ключ заводить не хочется. На машине с проектом
(Windows PowerShell):

```powershell
$project = 'D:\BD_prog\education\uii_codex\7-multimodal-transcribe-video'
$archive = Join-Path $env:TEMP 'video-transcript.tar'
git -C $project archive --format=tar --output=$archive HEAD
scp $archive ubuntu@109.66.243.108:/tmp/video-transcript.tar
```

Затем на сервере:

```bash
sudo mkdir -p /opt/my_projects/video-transcript
sudo chown "$USER":"$USER" /opt/my_projects/video-transcript
tar -xf /tmp/video-transcript.tar -C /opt/my_projects/video-transcript
cd /opt/my_projects/video-transcript
```

Обновление в этом варианте — повторить PowerShell-команды и распаковать архив поверх каталога;
`.env`, `backups/` и именованный том находятся вне архива и сохраняются.

Создайте конфигурацию, задав секрет только в интерактивном редакторе:

```bash
cp .env.example .env
nano .env
chmod 600 .env
```

В `.env` установите `OPENROUTER_API_KEY`, `HOST_PORT=8130` и `BIND_ADDR=127.0.0.1`. Уберите `HTTP_PROXY` и `HTTPS_PROXY`, если они заданы. Не копируйте ключ в команды, логи или Git.

Ожидается: `grep -E '^(HOST_PORT|BIND_ADDR)=' .env` показывает `8130` и `127.0.0.1`; права файла — `-rw-------`. Лимит размера на сервере включается автоматически из `docker-compose.vps.yml` (`MAX_UPLOAD_MB`, по умолчанию 100 МБ); чтобы поставить другой, добавьте `MAX_UPLOAD_MB=` в `.env`.

## 2. Запустить контейнер

```bash
cd /opt/my_projects/video-transcript
docker compose -f docker-compose.yml -f docker-compose.vps.yml config
```

Ожидается в конфигурации: публикация `127.0.0.1:8130:8000`, mount `video_transcript_data:/data`, переменные прокси пустые.

```bash
docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build
curl -fsS http://127.0.0.1:8130/health
docker compose -f docker-compose.yml -f docker-compose.vps.yml ps
```

Ожидается: `{"status":"ok"}` и сервис `web` в состоянии `Up (healthy)`. Проверьте том:

```bash
docker volume inspect video_transcript_data --format '{{.Name}} {{.Mountpoint}}'
```

Ожидается имя `video_transcript_data` и путь Docker к его данным.

## 3. Зарегистрировать приложение в demo-gate

Откройте `/opt/demo-gate/projects.json` и добавьте этот объект внутрь корневого JSON-объекта. Не заменяйте весь файл, сохраните соседние проекты и корректные запятые:

```json
"video-transcript": {
  "title": "Конспект встречи по видеозаписи",
  "host": "https://video-transcript.praktik-ai.ru",
  "upstream": "127.0.0.1:8130",
  "costs": [
    {"method": "POST", "regex": "^/upload$", "counter": "meetings"}
  ],
  "tiers": {
    "client": {"meetings": 3, "ttl_h": 24},
    "friend": {"meetings": 20, "ttl_h": 168},
    "owner": {"meetings": null, "ttl_h": 720}
  }
}
```

Одна отправка `POST /upload` расходует одну запись из квоты `meetings`, включая загрузку точного дубля (шлюз видит HTTP-запрос до проверки хэша). Ожидается: JSON проверяется без ошибок:

```bash
python3 -m json.tool /opt/demo-gate/projects.json >/dev/null && echo 'projects.json: OK'
```

## 4. Сгенерировать и применить конфигурацию Caddy

```bash
cd /opt/demo-gate
python3 gen_caddy.py --write
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

Ожидается сообщение `Valid configuration` от Caddy и успешный код возврата `systemctl reload`.

## 5. Выдать демо-ссылку

```bash
cd /opt/demo-gate
python3 gate.py grant --project video-transcript --tier client --note "демо"
```

Скопируйте выданную ссылку вида `https://video-transcript.praktik-ai.ru/?k=t_...` и передайте её пользователю. Не публикуйте токен в репозитории. Без токена шлюз показывает страницу доступа; `/health` проксируется напрямую и остаётся доступным для healthcheck.

## 6. Проверить доступ и квоту

В браузере откройте выданную ссылку. Ожидается переход на чистый домен, установка сессии шлюза и доступная рабочая страница. Загрузите одну короткую тестовую запись; в приложении ожидаются статус «Готово», стоимость и результат.

На сервере проверьте расход:

```bash
cd /opt/demo-gate
python3 gate.py list --project video-transcript
```

Ожидается созданный grant и увеличение `meetings` после `POST /upload`. Тир `client` допускает три запроса. Повторная загрузка точного дубля расходует квоту шлюза, хотя приложение не запускает повторную расшифровку. После проверки отзовите тестовую ссылку:

```bash
python3 gate.py revoke t_ВСТАВЬТЕ_ВЫДАННЫЙ_ТОКЕН
```

Ожидается подтверждение отзыва; ранее выданная ссылка больше не открывает приложение.

## 7. Резервная копия и восстановление

Создать архив из корня проекта:

```bash
cd /opt/my_projects/video-transcript
bash deploy/backup.sh
ls -lh backups/meetings-*.tar.gz | tail -n 1
```

Ожидается строка `Backup created: .../backups/meetings-<UTC-время>.tar.gz`; хранятся последние 14 архивов.

Для восстановления сначала остановите сервис и выберите нужный архив. Команда ниже заменяет текущую папку встреч содержимым архива:

```bash
cd /opt/my_projects/video-transcript
ARCHIVE="$(ls -1t backups/meetings-*.tar.gz | head -n 1)"
docker compose -f docker-compose.yml -f docker-compose.vps.yml stop web
docker run --rm -v video_transcript_data:/data -v "$PWD/backups:/backups:ro" alpine sh -c "rm -rf /data/meetings && tar xzf /backups/$(basename "$ARCHIVE") -C /data"
docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d web
curl -fsS http://127.0.0.1:8130/health
```

Ожидается `{"status":"ok"}`. Восстановление должно выполняться из доверенного архива и сначала проверяться на копии тома.

## Эксплуатация

- Обновление: `git pull --ff-only`, затем
  `docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build`. Если доставка
  идёт архивом (вариант Б в §1) — повторите передачу архива и пересоберите.
- Бэкап перед обновлением: `bash deploy/backup.sh`.
- Данные: именованный том `video_transcript_data`; JSON лежат в `/data/meetings`.
- Приложение не содержит собственной авторизации. Не публикуйте `8130` на внешнем интерфейсе и проверяйте домен только через общий `demo-gate`.
