@echo off
chcp 866 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "ACTION=%~1"
set "URL=http://127.0.0.1:8767/workspace.html"
set "STT_ARG="

if /i "%ACTION%"=="help" goto :help
if /i "%ACTION%"=="-h" goto :help
if /i "%ACTION%"=="/?" goto :help

rem Docker должен быть запущен
where docker >nul 2>nul
if errorlevel 1 (
  echo [Ошибка] Docker не найден. Установите Docker Desktop и запустите его.
  pause
  exit /b 1
)
docker info >nul 2>nul
if errorlevel 1 (
  echo [Ошибка] Docker Desktop не запущен. Запустите его и повторите.
  pause
  exit /b 1
)

if /i "%ACTION%"=="stop" (
  echo Останавливаю контейнер...
  docker compose down
  goto :done
)

if /i "%ACTION%"=="logs" (
  docker compose logs -f --tail 50
  goto :done
)

rem Первый запуск: нужен .env с ключом
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo.
  echo Создан файл .env. Открываю его в блокноте.
  echo Впишите OPENROUTER_API_KEY = sk-or-... и сохраните, затем запустите run.cmd снова.
  echo Для чистки текста добавьте POLISH_API_KEY, для polza.ai - POLZA_API_KEY.
  echo.
  start notepad ".env"
  pause
  exit /b 0
)

if /i "%ACTION%"=="local" (
  echo Собираю образ с локальным Whisper: нужен GPU, драйвер NVIDIA и модели в WHISPER_MODELS_DIR.
  set "INSTALL_LOCAL_STT=1"
  set "STT_ARG=1"
)

if /i "%ACTION%"=="rebuild" (
  echo Пересобираю образ без кеша...
  docker compose build --no-cache
  if errorlevel 1 goto :failed
)

echo Поднимаю контейнер...
docker compose up -d --build
if errorlevel 1 goto :failed

echo.
echo Жду готовности приложения...
set "READY="
for /l %%i in (1,1,30) do (
  if not defined READY (
    curl -s -o nul -m 2 http://127.0.0.1:8767/health >nul 2>nul
    if not errorlevel 1 (
      set "READY=1"
    ) else (
      ping -n 3 127.0.0.1 >nul
    )
  )
)

if not defined READY (
  echo.
  echo [Внимание] Приложение не ответило за 60 секунд. Смотрите журнал: run.cmd logs
  pause
  exit /b 1
)

echo.
echo Готово: %URL%
echo Распознавание и чистка работают, пока контейнер запущен. Остановка: run.cmd stop
if defined STT_ARG echo Локальный движок собран. Модель задается WHISPER_MODEL_PATH, каталог - WHISPER_MODELS_DIR.
start "" "%URL%"
ping -n 3 127.0.0.1 >nul
exit /b 0

:failed
echo.
echo [Ошибка] Сборка или запуск не удались. Подробности: run.cmd logs
pause
exit /b 1

:help
echo Использование: run.cmd [команда]
echo.
echo   (без команды^)  создать .env при необходимости, собрать и запустить
echo   stop           остановить контейнер
echo   logs           показать журнал
echo   rebuild        пересобрать образ без кеша
echo   local          собрать с локальным Whisper (GPU^)
echo   help           эта справка
echo.
echo Страница: %URL%
goto :done

:done
endlocal
