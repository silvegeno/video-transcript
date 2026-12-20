FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

# ffmpeg/ffprobe извлекают и режут аудио, tesseract читает заголовки слайдов.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Локальный Whisper не нужен по умолчанию: он тянет cuDNN/cuBLAS (~1.5 ГБ)
# и работает только там, где есть GPU. Включается аргументом сборки.
ARG INSTALL_LOCAL_STT=0
COPY requirements-local.txt ./
RUN if [ "$INSTALL_LOCAL_STT" = "1" ]; then pip install --no-cache-dir -r requirements-local.txt; fi

# ctranslate2 грузит libcublas.so.12/libcudnn.so.9 через загрузчик, а pip-пакеты
# кладут их в site-packages/nvidia/*/lib — без этого падает «Library libcublas.so.12 is not found».
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib

COPY app ./app
COPY presentation ./presentation
COPY tools ./tools

RUN mkdir -p /data

EXPOSE 8000

# Один процесс: блокировка «одна встреча за раз» живёт в памяти процесса,
# несколько воркеров её не увидят.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
