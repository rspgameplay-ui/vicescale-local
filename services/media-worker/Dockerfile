# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsm6 \
    libxext6 \
    libgl1 \
    git \
    curl \
    fontconfig \
    fonts-dejavu-core \
    chromium \
    && rm -rf /var/lib/apt/lists/*

# Fontes dos templates de legenda/thumbnail (libass só desenha fontes instaladas).
RUN mkdir -p /usr/share/fonts/truetype/vicescale \
    && cd /usr/share/fonts/truetype/vicescale \
    && for f in Montserrat-ExtraBold Montserrat-Regular; do \
         curl -fsSL -o "$f.ttf" "https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/$f.ttf" \
         || echo "AVISO: fonte $f não baixada"; \
       done \
    && (curl -fsSL -o Anton-Regular.ttf "https://github.com/google/fonts/raw/main/ofl/anton/Anton-Regular.ttf" \
         || echo "AVISO: fonte Anton não baixada") \
    && fc-cache -f

WORKDIR /app

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --default-timeout=180 --retries 10 -r requirements.txt

# Edição dinâmica: librosa detecta as batidas que sincronizam os micro-cortes
# (dynamic_editor.py). Camada separada para não reinstalar o torch a cada ajuste.
RUN --mount=type=cache,target=/root/.cache/pip pip install --default-timeout=120 --retries 5 librosa==0.10.2.post1
# Emojis coloridos da edição dinâmica (renderizados em PNG com Pillow).
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-color-emoji     && rm -rf /var/lib/apt/lists/* && fc-cache -f

# Auto-Publisher usa o Chromium do apt (acima): o `playwright install --with-deps`
# pede pacotes de fonte que não existem mais no Debian 13 e quebra o build.
ENV CHROMIUM_PATH=/usr/bin/chromium
# Bibliotecas CUDA 12 (pip nvidia-*) para o faster-whisper rodar na GPU.
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib

# Código: em produção vem do volume C:/ViceScale/build/media-worker (docker-compose.yml);
# a cópia abaixo só serve de fallback para rodar a imagem sozinha.
COPY . .

RUN mkdir -p /tmp/vicescale

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
