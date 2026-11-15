# Демо на VPS

Инструкция выполняется владельцем на сервере `109.66.243.108`. Приложение не реализует вход и
доверяет внешнему `demo-gate`; порт слушает только loopback.

## 1. Код

```bash
sudo mkdir -p /opt/my_projects/video-transcript
sudo chown "$USER":"$USER" /opt/my_projects/video-transcript
git clone git@github-video-transcript:silvegeno/video-transcript.git /opt/my_projects/video-transcript
cd /opt/my_projects/video-transcript
```

Ожидается: клон без пароля, в каталоге `docker-compose.vps.yml`, `Dockerfile`, `app/`.
Деплой-ключ `~/.ssh/id_github_video_transcript` (read-only, отдельный для этого репозитория) и
алиас `github-video-transcript` уже заведены; ключ `id_github_kiirag` открывает только `kii-rag`
и здесь не работает. Обновление дальше — `git pull --ff-only`.

## 2. `.env`: секрет берётся из центрального хранилища

Ключи на этом сервере руками не вписываются: единственный источник правды —
`/opt/secrets/portfolio.env`, а `.env` проектов получают секретные строки рендером.

```bash
cd /opt/my_projects/video-transcript
cp .env.example .env
chmod 600 .env
```

В `.env` ничего секретного не пишем. Несекретные настройки по желанию: модели, `MAX_UPLOAD_MB`,
`HOST_PORT`. По умолчанию порт `8130` и лимит 100 МБ уже заданы в `docker-compose.vps.yml`.

Прописать проект в карту соответствий (одна строка, в конец `/opt/secrets/projects.conf`):

```
/opt/my_projects/video-transcript|OPENROUTER_API_KEY|OPENROUTER_API_KEY
```

Накатить и проверить:

```bash
python3 /opt/secrets/render-env.py --check     # покажет расхождение по OPENROUTER_API_KEY
python3 /opt/secrets/render-env.py             # впишет ключ в .env, chmod 600
grep -c '^OPENROUTER_API_KEY=sk-or-' .env      # ожидается 1
```

`apply.sh` перезапускает сервисы, но он перебирает известные ему проекты — наш добавляется в него
отдельной строкой (см. §8 «Ротация ключа»).

## 3. Запуск контейнера

На сервере используется только `docker-compose.vps.yml` (так же, как у ai-saller и ai-recruiter):

```bash
cd /opt/my_projects/video-transcript
docker compose -f docker-compose.vps.yml config --quiet && echo CONFIG_OK
docker compose -f docker-compose.vps.yml up -d --build
curl -s http://127.0.0.1:8130/health          # {"status":"ok"}
docker compose -f docker-compose.vps.yml ps   # web ... Up (healthy)
```

`config` без `--quiet` печатает значения `.env`, включая ключ — не запускать при записи экрана.

Данные — каталог `./data` проекта (bind `./data:/data`), JSON в `./data/meetings`.
Он переживает пересборку и не попадает в Git.

## 4. Регистрация в demo-gate

Файл `/opt/demo-gate/projects.json`, добавить объект внутрь корневого JSON (не заменять файл,
соседние проекты и запятые сохранить):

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

Одна отправка `POST /upload` списывает одну запись квоты, включая точный дубль (шлюз считает
HTTP-запрос до проверки хэша).

```bash
python3 -m json.tool /opt/demo-gate/projects.json >/dev/null && echo 'projects.json: OK'
```

## 5. Caddy

```bash
cd /opt/demo-gate
python3 gen_caddy.py --write
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

Caddyfile и `/etc/caddy/demos/*` руками не правятся — только реестр и генератор.

## 6. Демо-ссылка

```bash
cd /opt/demo-gate
python3 gate.py grant --project video-transcript --tier client --note "демо"
```

В выводе — `https://video-transcript.praktik-ai.ru/?k=t_...`. Это и отправляется заказчику.
Без ссылки шлюз показывает страницу доступа; `/health` проксируется напрямую.

## 7. Приёмка на сервере

1. Без cookie домен отдаёт страницу шлюза, а не приложение.
2. По ссылке `?k=...` открывается рабочая страница, ставится cookie `demo_sid`.
3. Загрузка `meeting_dialog.mp4` (02:13, ≈$0.009): статус «Обрабатывается» → «Готово», в карточке
   стоимость и конспект.
4. Четвёртая загрузка при тире `client` (3 записи) получает отказ шлюза.
5. `docker compose -f docker-compose.vps.yml restart` — встречи на месте.
6. `python3 /opt/demo-gate/gate.py list --project video-transcript` показывает расход;
   `gate.py revoke t_...` закрывает доступ.

## 8. Бэкап, восстановление, ротация ключа

```bash
cd /opt/my_projects/video-transcript
bash deploy/backup.sh                 # backups/meetings-<UTC>.tar.gz, хранятся 14 последних
```

Восстановление (данные лежат на хосте, контейнер можно не останавливать):

```bash
cd /opt/my_projects/video-transcript
ARCHIVE="$(ls -1t backups/meetings-*.tar.gz | head -1)"
docker compose -f docker-compose.vps.yml stop web
rm -rf data/meetings && tar xzf "$ARCHIVE" -C data
docker compose -f docker-compose.vps.yml start web
curl -s http://127.0.0.1:8130/health
```

Ротация ключа: правится только `/opt/secrets/portfolio.env`. Чтобы `apply.sh` перезапускал и наш
контейнер, в его блок «перезапуск контейнеров» добавляется строка

```
recreate /opt/my_projects/video-transcript docker-compose.vps.yml
```

и в блок health — `http://127.0.0.1:8130/health`. Дальше `/opt/secrets/apply.sh` накатывает ключ
во все проекты и перезапускает их (для Docker нужен `up -d --force-recreate`: `restart` новый
`env_file` не подхватывает).

## 9. Эксплуатация

- Обновление: `git pull --ff-only`, затем `docker compose -f docker-compose.vps.yml up -d --build`.
- Бэкап перед обновлением: `bash deploy/backup.sh`.
- Логи: `docker compose -f docker-compose.vps.yml logs --tail=50`, Caddy — `journalctl -u caddy`.
- Лимит размера на сервере — `MAX_UPLOAD_MB` (по умолчанию 100 МБ из compose); длинные записи
  на демо не загружаются, меняется переменной в `.env`.
- Своей авторизации в приложении нет: порт 8130 не публиковать наружу, доступ только через
  `demo-gate`.
