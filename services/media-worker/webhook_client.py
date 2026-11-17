"""Cliente HTTP para reportar progresso à Edge Function `worker-webhook` do Supabase.

Centraliza o envio de status/progress_pct/outputs para que cada módulo do pipeline
só precise chamar `report_progress(...)` em pontos-chave do processamento.
"""
import time

import httpx

from config import settings

# Tempo de cada etapa por clip (logs do Celery: "[timing]"), para achar gargalos.
_last_mark: dict[str, tuple[float, str]] = {}


# Relógio do "tempo de render por corte": do começo do tracking/render até o `completed`.
_render_started: dict[str, float] = {}
_RENDER_START_STATUSES = ("tracking_faces", "rendering_ffmpeg")


def _track_render_time(clip_id: str, fields: dict) -> None:
    """Alimenta a telemetria do /health (tempo médio por corte e uso de VRAM)."""
    status = fields.get("status")
    try:
        import telemetry

        if status in _RENDER_START_STATUSES:
            _render_started.setdefault(clip_id, time.monotonic())
        elif status == "completed" and clip_id in _render_started:
            telemetry.record_render(time.monotonic() - _render_started.pop(clip_id))
        elif status == "failed":
            _render_started.pop(clip_id, None)
        telemetry.publish_gpu()
    except Exception as exc:  # noqa: BLE001 - telemetria nunca derruba o pipeline
        print(f"[webhook_client] telemetria falhou: {exc}", flush=True)


def _log_timing(clip_id: str, fields: dict) -> None:
    now = time.monotonic()
    label = f"{fields.get('status', '')}@{fields.get('progress_pct', '')}"
    prev = _last_mark.get(clip_id)
    if prev:
        print(f"[timing] {clip_id[:8]} {prev[1]} -> {label}: {now - prev[0]:.1f}s", flush=True)
    _last_mark[clip_id] = (now, label)
    if fields.get("status") in ("completed", "failed"):
        _last_mark.pop(clip_id, None)


# Um callback perdido de `completed`/`failed` deixa o corte "em produção" para sempre
# na UI: os estados finais insistem mais; o progresso intermediário só uma vez a mais.
_TERMINAL_ATTEMPTS = 5
_PROGRESS_ATTEMPTS = 2
_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _post_once(payload: dict) -> tuple[bool, bool, str]:
    """Um envio. Devolve (ok, vale_tentar_de_novo, detalhe_do_erro)."""
    try:
        response = httpx.post(
            settings.worker_webhook_url,
            json=payload,
            headers={"X-Worker-Secret": settings.worker_webhook_secret},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        return False, True, f"{type(exc).__name__}: {exc}"
    if response.status_code < 300:
        return True, False, ""
    return False, response.status_code in _RETRY_STATUS, f"HTTP {response.status_code}: {response.text[:300]}"


def report_progress(clip_id: str, **fields) -> bool:
    """Envia um callback de progresso para o Supabase worker-webhook.

    Falhas aqui não derrubam o pipeline de vídeo: tenta de novo (com espera
    crescente) e, se não der, apenas loga. Devolve True se o webhook aceitou.
    """
    _log_timing(clip_id, fields)
    _track_render_time(clip_id, fields)
    payload = {"clip_id": clip_id, **fields}
    terminal = fields.get("status") in ("completed", "failed")
    attempts = _TERMINAL_ATTEMPTS if terminal else _PROGRESS_ATTEMPTS
    detail = ""
    for attempt in range(1, attempts + 1):
        ok, retryable, detail = _post_once(payload)
        if ok:
            return True
        if not retryable or attempt == attempts:
            break
        time.sleep(min(2 ** (attempt - 1), 8))
    print(f"[webhook_client] Falha ao reportar progresso do clip {clip_id} ({fields.get('status', 'meta')}): {detail}", flush=True)
    return False
