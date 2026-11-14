#!/usr/bin/env bash
# Prepara a EC2 GPU do ViceScale. Roda NA instância, como root, via SSM Run Command
# (AWS-RunShellScript), sem abrir porta nenhuma. Idempotente: pode repetir.
#
#   gpu-bootstrap.sh check               confere driver NVIDIA, Docker e o runtime de GPU
#   gpu-bootstrap.sh tailscale-login     instala o Tailscale e imprime o link de login (você aprova no navegador)
#   gpu-bootstrap.sh deploy <bucket>     baixa o pacote do S3, grava o .env.gpu (Parameter Store) e sobe o worker
#
# O pacote e o parâmetro são criados pelo PC com scripts/publicar-pacote-gpu.ps1.
set -euo pipefail

APP=/opt/vicescale
REGION="${AWS_REGION:-us-east-1}"
export AWS_DEFAULT_REGION="$REGION"

log() { echo "[bootstrap] $*"; }

cmd_check() {
  log "GPU:"; nvidia-smi -L
  log "Docker: $(docker --version)"
  docker compose version
  # O runtime nvidia precisa estar registrado, senão o container não enxerga a GPU.
  docker info 2>/dev/null | grep -qi nvidia && log "runtime nvidia OK" || {
    log "runtime nvidia ausente: configurando"
    nvidia-ctk runtime configure --runtime=docker
    systemctl restart docker
  }
  docker run --rm --gpus all ubuntu:22.04 nvidia-smi -L >/dev/null && log "container enxerga a GPU"
  df -h / | tail -1
}

cmd_tailscale_login() {
  if ! command -v tailscale >/dev/null; then
    log "instalando Tailscale"
    curl -fsSL https://tailscale.com/install.sh | sh
  fi
  systemctl enable --now tailscaled
  if tailscale status >/dev/null 2>&1 && tailscale ip -4 >/dev/null 2>&1; then
    log "Tailscale já conectado: $(tailscale ip -4)"
    return 0
  fi
  log "abra o link abaixo no navegador e aprove o dispositivo 'vicescale-gpu':"
  # `tailscale up` bloqueia até o login; o timeout só serve para imprimir o link e sair.
  timeout 25 tailscale up --hostname=vicescale-gpu --accept-dns=false 2>&1 || true
  tailscale ip -4 >/dev/null 2>&1 && log "conectado: $(tailscale ip -4)" || log "aguardando você aprovar o login; rode 'check' depois"
}

cmd_deploy() {
  local bucket="${1:?uso: gpu-bootstrap.sh deploy <bucket>}"
  tailscale ip -4 >/dev/null 2>&1 || { echo "Tailscale não conectado: rode tailscale-login primeiro"; exit 1; }

  log "baixando pacote de s3://$bucket/deploy/vicescale-gpu.tar.gz"
  mkdir -p "$APP"
  aws s3 cp "s3://$bucket/deploy/vicescale-gpu.tar.gz" /tmp/vicescale-gpu.tar.gz --only-show-errors
  tar -xzf /tmp/vicescale-gpu.tar.gz -C "$APP"
  rm -f /tmp/vicescale-gpu.tar.gz

  log "gravando .env.gpu (Parameter Store, cifrado)"
  umask 077
  aws ssm get-parameter --name /vicescale/gpu/env --with-decryption \
    --query Parameter.Value --output text > "$APP/.env.gpu"

  cd "$APP"
  log "build e subida dos containers (a 1a vez baixa ~16 GB; leva uns 15-25 min)"
  docker compose -f docker-compose.gpu.yml --env-file .env.gpu up -d --build

  model="$(grep -E '^OLLAMA_MODEL=' .env.gpu | cut -d= -f2- || true)"
  model="${model:-llama3.1:8b}"
  log "baixando o modelo $model no Ollama"
  for _ in $(seq 1 30); do docker exec vicescale_ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
  docker exec vicescale_ollama ollama pull "$model"

  docker ps --format 'table {{.Names}}\t{{.Status}}'
  log "pronto. Pode desligar a instância: o autoscaler do PC liga quando houver job."
}

case "${1:-}" in
  check)            cmd_check ;;
  tailscale-login)  cmd_tailscale_login ;;
  deploy)           shift; cmd_deploy "$@" ;;
  *) echo "uso: $0 {check|tailscale-login|deploy <bucket>}"; exit 2 ;;
esac
