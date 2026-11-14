"""Cliente HTTP para reportar progresso à Edge Function `worker-webhook` do Supabase.

Centraliza o envio de status/progress_pct/outputs para que cada módulo do pipeline
só precise chamar `report_progress(...)` em pontos-chave do processamento.
"""
import time

import httpx

from config import settings

# Tempo de cada etapa por clip (logs do Celery: "[timing]"), para achar gargalos.
_last_mark: dict[str, tuple[float, str]] = {}


def _log_timing(clip_id: str, fields: dict) -> None:
    now = time.monotonic()
    label = f"{fields.get('status', '')}@{fields.get('progress_pct', '')}"
    prev = _last_mark.get(clip_id)
    if prev:
        print(f"[timing] {clip_id[:8]} {prev[1]} -> {label}: {now - prev[0]:.1f}s", flush=True)
    _last_mark[clip_id] = (now, label)
    if fields.get("status") in ("completed", "failed"):
        _last_mark.pop(clip_id, None)


def report_progress(clip_id: str, **fields) -> None:
    """Envia um callback de progresso para o Supabase worker-webhook.

    Falhas de rede aqui não devem derrubar o pipeline de vídeo — apenas logamos.
    """
    _log_timing(clip_id, fields)
    payload = {"clip_id": clip_id, **fields}
    try:
        httpx.post(
            settings.worker_webhook_url,
            json=payload,
            headers={"X-Worker-Secret": settings.worker_webhook_secret},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        print(f"[webhook_client] Falha ao reportar progresso do clip {clip_id}: {exc}")
