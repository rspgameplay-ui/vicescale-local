"""Auto-Publisher (Módulo 8, Parte B) + agendador.

`dispatch_due_posts` roda a cada minuto (Celery beat, ver celery_app.py),
pega os `scheduled_posts` pendentes cujo horário já chegou e dispara
`process_scheduled_post` para cada um.
"""
import asyncio
import os
from datetime import datetime, timezone

from celery_app import celery_app
from config import settings
from modules import thumbnail_and_publisher as publisher
import supabase_client

RENDERED_CLIPS_BUCKET = "rendered_clips"


@celery_app.task(name="tasks.dispatch_due_posts")
def dispatch_due_posts() -> int:
    # Modo manual (padrão): os agendamentos viram o plano do "Pacote da semana" e
    # você programa no YouTube Studio. AUTO_PUBLISH=1 religa a postagem automática.
    if os.environ.get("AUTO_PUBLISH", "0") != "1":
        return 0
    client = supabase_client.get_client()
    now = datetime.now(timezone.utc).isoformat()
    due = (
        client.table("scheduled_posts")
        # "*" em vez de colunas fixas: funciona com ou sem a coluna `account` (várias contas).
        .select("*, viral_clips(output_storage_path, title)")
        .eq("status", "pending")
        .lte("scheduled_for", now)
        .execute()
        .data
    ) or []

    dispatched = 0
    for post in due:
        clip = post.get("viral_clips") or {}
        # Marca como "publishing" antes de enfileirar para o próximo ciclo não duplicar.
        claimed = (
            client.table("scheduled_posts")
            .update({"status": "publishing"})
            .eq("id", post["id"])
            .eq("status", "pending")
            .execute()
            .data
        )
        if not claimed:
            continue
        if not clip.get("output_storage_path"):
            _update_scheduled_post(post["id"], status="failed", error="Clip ainda não foi renderizado")
            continue
        process_scheduled_post.delay(
            post_id=post["id"],
            clip_id=post["clip_id"],
            platform=post["platform"],
            output_storage_path=clip["output_storage_path"],
            caption=post.get("caption") or clip.get("title") or "",
            hashtags=post.get("hashtags") or [],
            title=clip.get("title") or "",
            account=post.get("account"),
        )
        dispatched += 1
    return dispatched


@celery_app.task(name="tasks.process_scheduled_post", bind=True)
def process_scheduled_post(
    self, post_id: str, clip_id: str, platform: str, output_storage_path: str, caption: str, hashtags: list[str],
    title: str = "", account: str | None = None,
):
    job_dir = os.path.join(settings.media_worker_tmp_dir, "publish", post_id)
    os.makedirs(job_dir, exist_ok=True)
    local_video_path = os.path.join(job_dir, "video.mp4")

    try:
        _update_scheduled_post(post_id, status="publishing")
        supabase_client.download_from_storage(RENDERED_CLIPS_BUCKET, output_storage_path, local_video_path)

        if platform == "tiktok":
            result = asyncio.run(publisher.publish_to_tiktok(local_video_path, caption, hashtags, account=account))
        elif platform == "youtube_shorts":
            result = asyncio.run(
                # Título do vídeo = título do corte (<= 50 caracteres); a legenda completa vai na descrição.
                publisher.publish_to_youtube_shorts(local_video_path, title or caption, caption, hashtags, account=account)
            )
        elif platform == "instagram_reels":
            result = asyncio.run(publisher.publish_to_instagram_reels(local_video_path, caption, hashtags, account=account))
        elif platform == "facebook_reels":
            result = asyncio.run(publisher.publish_to_facebook_reels(local_video_path, caption, hashtags, account=account))
        else:
            raise ValueError(f"Plataforma desconhecida: {platform}")

        _update_scheduled_post(post_id, status="published", published_url=result["published_url"])
    except Exception as exc:  # noqa: BLE001
        _update_scheduled_post(post_id, status="failed", error=str(exc))
        raise


def _update_scheduled_post(
    post_id: str, status: str, published_url: str | None = None, error: str | None = None
) -> None:
    payload: dict = {"status": status}
    if published_url:
        payload["published_url"] = published_url
    if error is not None:
        payload["error_log"] = error[:2000]
    supabase_client.get_client().table("scheduled_posts").update(payload).eq("id", post_id).execute()
