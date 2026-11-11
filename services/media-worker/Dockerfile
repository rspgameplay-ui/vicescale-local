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
RUN pip install --no-cache-dir -r requirements.txt

# Auto-Publisher usa o Chromium do apt (acima): o `playwright install --with-deps`
# pede pacotes de fonte que não existem mais no Debian 13 e quebra o build.
ENV CHROMIUM_PATH=/usr/bin/chromium
# Bibliotecas CUDA 12 (pip nvidia-*) para o faster-whisper rodar na GPU.
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib

COPY . .

RUN mkdir -p /tmp/vicescale

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
