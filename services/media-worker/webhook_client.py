"""Cliente HTTP para reportar progresso à Edge Function `worker-webhook` do Supabase.

Centraliza o envio de status/progress_pct/outputs para que cada módulo do pipeline
só precise chamar `report_progress(...)` em pontos-chave do processamento.
"""
import httpx

from config import settings


def report_progress(clip_id: str, **fields) -> None:
    """Envia um callback de progresso para o Supabase worker-webhook.

    Falhas de rede aqui não devem derrubar o pipeline de vídeo — apenas logamos.
    """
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
