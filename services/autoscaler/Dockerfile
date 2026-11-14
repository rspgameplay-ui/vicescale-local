# syntax=docker/dockerfile:1
# Autoscaler da GPU (roda na Oracle A1, arm64; só Python, imagem pequena).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY autoscaler.py .

# Sem root: o serviço só fala com o Redis e com a API da AWS.
RUN useradd --system --no-create-home autoscaler
USER autoscaler

CMD ["python", "autoscaler.py"]
