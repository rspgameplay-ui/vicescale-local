"""Instância Celery compartilhada pelos workers de processamento de vídeo."""
from celery import Celery

from config import settings

celery_app = Celery(
    "vicescale_media_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["tasks", "publisher_tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="America/Sao_Paulo",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    # O Multiplicador renderiza até 8 clips numa task, em CPU pode levar horas.
    task_soft_time_limit=60 * 60 * 3,
    task_time_limit=60 * 60 * 3 + 600,
    # Com acks_late, o Redis reentrega tasks não confirmadas após o visibility
    # timeout (padrão 1h) — precisa ser maior que a task mais longa.
    broker_transport_options={"visibility_timeout": 60 * 60 * 4},
    beat_schedule={
        "dispatch-due-posts": {"task": "tasks.dispatch_due_posts", "schedule": 60.0},
        # Limpa vídeos/renders temporários de jobs com mais de 24h (disco do Docker).
        "cleanup-temp-files": {"task": "tasks.cleanup_temp_files", "schedule": 3600.0},
        # ViceRepost automático: verifica as regras a cada 2h.
        "repost-rules": {"task": "tasks.run_repost_rules", "schedule": 7200.0},
    },
)
