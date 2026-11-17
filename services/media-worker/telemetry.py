"""Telemetria leve do worker, guardada no Redis que já existe (sem banco novo).

A API (`/health`) roda num container sem GPU; quem enxerga a placa é o worker
Celery. Então o worker publica aqui e a API só lê:

  vicescale:gpu              uso de VRAM (expira em 3 min: some se o worker parar)
  vicescale:render_seconds   duração dos últimos 50 cortes (tracking -> upload)
  vicescale:stage:<nome>     duração das últimas 20 execuções de cada etapa da GPU

Tudo é "melhor esforço": Redis fora do ar nunca derruba um job.
"""
import json
import os
import shutil
import time

from config import settings

GPU_KEY = "vicescale:gpu"
RENDER_KEY = "vicescale:render_seconds"
STAGE_PREFIX = "vicescale:stage:"
GPU_TTL_S = 180
GPU_PUBLISH_EVERY_S = 15.0
RENDER_KEEP = 50
STAGE_KEEP = 20

_client = None
_last_gpu_publish = 0.0


def _redis():
    global _client
    if _client is None:
        import redis

        _client = redis.Redis.from_url(
            settings.celery_broker_url, socket_connect_timeout=1, socket_timeout=1, decode_responses=True
        )
    return _client


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - Redis indisponível, valor corrompido: telemetria é opcional
        return default


def _push(key: str, value: float, keep: int) -> None:
    def run():
        pipe = _redis().pipeline()
        pipe.lpush(key, f"{value:.2f}")
        pipe.ltrim(key, 0, keep - 1)
        pipe.execute()

    _safe(run)


def _average(key: str) -> tuple[float | None, int]:
    values = [float(v) for v in _safe(lambda: _redis().lrange(key, 0, -1), []) or []]
    return (round(sum(values) / len(values), 1), len(values)) if values else (None, 0)


def record_render(seconds: float) -> None:
    if seconds > 0:
        _push(RENDER_KEY, seconds, RENDER_KEEP)


def record_stage(name: str, seconds: float) -> None:
    _push(STAGE_PREFIX + name, seconds, STAGE_KEEP)


def publish_gpu(snapshot: dict | None = None, force: bool = False) -> None:
    """Publica o uso da GPU, no máximo uma vez a cada 15s (cada leitura custa um nvidia-smi)."""
    global _last_gpu_publish
    now = time.monotonic()
    if not force and now - _last_gpu_publish < GPU_PUBLISH_EVERY_S:
        return
    _last_gpu_publish = now
    if snapshot is None:
        from modules import gpu_lifecycle

        snapshot = gpu_lifecycle.vram_snapshot()
    if snapshot:
        _safe(lambda: _redis().set(GPU_KEY, json.dumps(snapshot), ex=GPU_TTL_S))


def disk_snapshot(path: str | None = None) -> dict | None:
    """Espaço da pasta temporária dos jobs (o volume que enche quando a limpeza falha)."""
    path = path or settings.media_worker_tmp_dir
    try:
        os.makedirs(path, exist_ok=True)
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {"free_gb": round(usage.free / 1e9, 1), "total_gb": round(usage.total / 1e9, 1)}


def snapshot() -> dict:
    """Resumo para o /health (lido pela API)."""
    raw_gpu = _safe(lambda: _redis().get(GPU_KEY))
    gpu = _safe(lambda: json.loads(raw_gpu)) if raw_gpu else None
    avg, count = _average(RENDER_KEY)
    stages = {}
    for key in _safe(lambda: list(_redis().scan_iter(match=STAGE_PREFIX + "*", count=50)), []) or []:
        stage_avg, _n = _average(key)
        if stage_avg is not None:
            stages[key[len(STAGE_PREFIX):]] = stage_avg
    return {
        "gpu": gpu,
        "disk": disk_snapshot(),
        "avg_render_s": avg,
        "renders_sampled": count,
        "stage_avg_s": stages,
    }
