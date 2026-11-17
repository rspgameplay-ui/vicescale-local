"""Instância Celery compartilhada pelos workers de processamento de vídeo.

Papéis (variável WORKER_ROLE):
  all      (padrão) tudo num só processo, como no PC local: consome as filas
           `control` e `gpu` e roda o beat completo.
  control  stack 24/7 (Oracle): só publicação/agendamento. Não importa torch,
           Whisper nem TTS. Roda o beat de agendamento.
  gpu      worker pesado (AWS spot): transcrição, IA, TTS, FFmpeg. Liga e
           desliga sob demanda, então NÃO roda beat.
"""
import os

from celery import Celery
from celery.signals import task_postrun, worker_ready
from kombu import Exchange, Queue

from config import settings

WORKER_ROLE = os.getenv("WORKER_ROLE", "all").strip().lower()
if WORKER_ROLE not in {"all", "control", "gpu"}:
    raise RuntimeError(f"WORKER_ROLE inválido: {WORKER_ROLE!r} (use all, control ou gpu)")

QUEUE_CONTROL = "control"
QUEUE_GPU = "gpu"

# O role "control" não carrega tasks.py (ele importa torch/Whisper/TTS no topo);
# só publisher_tasks, que é leve.
_INCLUDE = {
    "all": ["tasks", "publisher_tasks"],
    "gpu": ["tasks"],
    "control": ["publisher_tasks"],
}[WORKER_ROLE]

celery_app = Celery(
    "vicescale_media_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=_INCLUDE,
)

# Nomes exatos têm prioridade sobre o padrão "tasks.*" (as tasks de publicação
# também começam com "tasks."), por isso entram primeiro.
_TASK_ROUTES = {
    "tasks.dispatch_due_posts": {"queue": QUEUE_CONTROL},
    "tasks.process_scheduled_post": {"queue": QUEUE_CONTROL},
    "tasks.cleanup_published_clips": {"queue": QUEUE_CONTROL},
    "tasks.reap_stale_jobs": {"queue": QUEUE_CONTROL},
    "tasks.*": {"queue": QUEUE_GPU},
}

# Agendamentos. Os dois primeiros só enfileiram para `control` (leves).
_BEAT_CONTROL = {
    "dispatch-due-posts": {"task": "tasks.dispatch_due_posts", "schedule": 60.0},
    # Apaga do Storage os MP4 publicados há mais de 7 dias (bucket rendered_clips).
    "cleanup-published-clips": {"task": "tasks.cleanup_published_clips", "schedule": 6 * 3600.0},
    # Cortes/posts que ficaram "em produção" depois de o worker morrer viram `failed`.
    "reap-stale-jobs": {"task": "tasks.reap_stale_jobs", "schedule": 900.0},
}
_BEAT_HEAVY = {
    # Limpa vídeos/renders temporários de jobs com mais de 24h (disco do Docker).
    "cleanup-temp-files": {"task": "tasks.cleanup_temp_files", "schedule": 3600.0},
    # ViceRepost automático: verifica as regras a cada 2h. Cai na fila `gpu`
    # (acorda a instância), por isso na stack de controle é opt-in: REPOST_BEAT=1.
    "repost-rules": {"task": "tasks.run_repost_rules", "schedule": 7200.0},
}


def _beat_schedule() -> dict:
    if WORKER_ROLE == "all":
        return {**_BEAT_CONTROL, **_BEAT_HEAVY}
    if WORKER_ROLE == "control":
        schedule = dict(_BEAT_CONTROL)
        if os.getenv("REPOST_BEAT", "0") == "1":
            schedule["repost-rules"] = _BEAT_HEAVY["repost-rules"]
        return schedule
    return {}  # gpu: liga/desliga, sem beat


celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="America/Sao_Paulo",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    # Se o spot for interrompido no meio do job, a task volta para a fila.
    task_reject_on_worker_lost=True,
    task_default_queue=QUEUE_CONTROL,
    # Exchange e routing key explícitos por fila. Com Queue(nome) puro, ambas herdavam o
    # exchange/routing key padrão ("control") e o Redis ligava as DUAS filas à mesma chave:
    # cada job ia para control E gpu (execução duplicada e GPU ligando à toa).
    task_default_exchange=QUEUE_CONTROL,
    task_default_routing_key=QUEUE_CONTROL,
    task_queues=(
        Queue(QUEUE_CONTROL, Exchange(QUEUE_CONTROL, type="direct"), routing_key=QUEUE_CONTROL),
        Queue(QUEUE_GPU, Exchange(QUEUE_GPU, type="direct"), routing_key=QUEUE_GPU),
    ),
    task_routes=_TASK_ROUTES,
    # O Multiplicador renderiza até 8 clips numa task, em CPU pode levar horas.
    task_soft_time_limit=60 * 60 * 3,
    task_time_limit=60 * 60 * 3 + 600,
    # Com acks_late, o Redis reentrega tasks não confirmadas após o visibility
    # timeout (padrão 1h) — precisa ser maior que a task mais longa.
    broker_transport_options={"visibility_timeout": 60 * 60 * 4},
    beat_schedule=_beat_schedule(),
)


@worker_ready.connect
def _cleanup_on_gpu_boot(**_kwargs) -> None:
    """A instância GPU fica desligada entre lotes e não roda beat: limpa os
    temporários de jobs antigos toda vez que sobe."""
    if WORKER_ROLE == "gpu":
        celery_app.send_task("tasks.cleanup_temp_files", queue=QUEUE_GPU)


_HEAVY_TASK_PREFIX = "tasks.process_"


@task_postrun.connect
def _release_gpu_after_job(task=None, **_kwargs) -> None:
    """Fim de job pesado: nenhum modelo fica na VRAM/RAM enquanto o worker espera o
    próximo (o Ollama e o NVENC do job seguinte começam com a placa livre)."""
    name = getattr(task, "name", "") or ""
    if WORKER_ROLE == "control" or not name.startswith(_HEAVY_TASK_PREFIX) or name == "tasks.process_scheduled_post":
        return
    from modules import gpu_lifecycle

    gpu_lifecycle.release_all()
