"""Auto-Publisher (Módulo 8, Parte B) + agendador.

`dispatch_due_posts` roda a cada minuto (Celery beat, ver celery_app.py),
pega os `scheduled_posts` pendentes cujo horário já chegou e dispara
`process_scheduled_post` para cada um.
"""
import asyncio
import os
import re
from datetime import datetime, timedelta, timezone

from celery_app import celery_app
from config import settings
from modules import thumbnail_and_publisher as publisher
import supabase_client

RENDERED_CLIPS_BUCKET = "rendered_clips"

# Novas tentativas de um post que falhou (rede, UI do Studio, timeout do upload).
# O contador fica no próprio error_log ("[tentativa N/3] ...") para não exigir migration.
MAX_PUBLISH_ATTEMPTS = 3
RETRY_BASE_MINUTES = 10  # 10 min, depois 20 min
_ATTEMPT_RE = re.compile(r"^\[tentativa (\d+)/\d+\]")
# Erros que nova tentativa não resolve: precisa de ação do usuário.
_PERMANENT_ERRORS = ("Sem sessão salva", "Sessão expirou", "Plataforma desconhecida", "ainda não foi renderizado")

# Depois de publicado, o MP4 já está na rede: apaga do Storage após N dias.
PUBLISHED_RETENTION_DAYS = 7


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
        .select("*, viral_clips(output_storage_path, title, retention_map)")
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
        cr = (clip.get("retention_map") or {}).get("copyright") or {}
        if cr.get("risky") and not cr.get("music_removed"):
            # volta para pending: depois do re-render sem música sai no próximo ciclo
            client.table("scheduled_posts").update({
                "status": "pending", "error_log": f"Bloqueado: risco de copyright ({cr.get('reason', '')}). "
                "Re-renderize sem música no Editor.",
            }).eq("id", post["id"]).execute()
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
        _handle_publish_failure(post_id, str(exc))
        raise
    finally:
        # O MP4 baixado do Storage só serve para este upload.
        try:
            os.remove(local_video_path)
        except OSError:
            pass


def _handle_publish_failure(post_id: str, error: str) -> None:
    """Reagenda o post com espera crescente; após MAX_PUBLISH_ATTEMPTS marca `failed`."""
    client = supabase_client.get_client()
    rows = client.table("scheduled_posts").select("error_log").eq("id", post_id).execute().data or [{}]
    match = _ATTEMPT_RE.match(rows[0].get("error_log") or "")
    attempt = (int(match.group(1)) if match else 0) + 1
    permanent = any(k in error for k in _PERMANENT_ERRORS)
    if permanent or attempt >= MAX_PUBLISH_ATTEMPTS:
        _update_scheduled_post(post_id, status="failed", error=f"[tentativa {attempt}/{MAX_PUBLISH_ATTEMPTS}] {error}")
        return
    retry_at = datetime.now(timezone.utc) + timedelta(minutes=RETRY_BASE_MINUTES * 2 ** (attempt - 1))
    client.table("scheduled_posts").update({
        "status": "pending",
        "scheduled_for": retry_at.isoformat(),
        "error_log": f"[tentativa {attempt}/{MAX_PUBLISH_ATTEMPTS}] {error}"[:2000],
    }).eq("id", post_id).execute()


@celery_app.task(name="tasks.cleanup_published_clips")
def cleanup_published_clips(retention_days: int = PUBLISHED_RETENTION_DAYS) -> dict:
    """Apaga do bucket `rendered_clips` os MP4 de cortes já publicados há mais de
    `retention_days` dias e sem nenhum outro post pendente. A thumbnail, os
    metadados e a transcrição continuam no banco; `output_storage_path` vira NULL
    (re-renderizar no Editor gera o arquivo de novo)."""
    client = supabase_client.get_client()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    published = (
        client.table("scheduled_posts").select("clip_id")
        .eq("status", "published").lte("scheduled_for", cutoff).execute().data
    ) or []
    clip_ids = sorted({p["clip_id"] for p in published if p.get("clip_id")})
    removed, skipped = [], 0
    for clip_id in clip_ids:
        still_needed = (
            client.table("scheduled_posts").select("id").eq("clip_id", clip_id)
            .in_("status", ["pending", "publishing", "failed"]).limit(1).execute().data
        )
        clip = (client.table("viral_clips").select("output_storage_path").eq("id", clip_id).execute().data or [{}])[0]
        path = clip.get("output_storage_path")
        if still_needed or not path:
            skipped += 1
            continue
        client.storage.from_(RENDERED_CLIPS_BUCKET).remove([path])
        client.table("viral_clips").update({"output_storage_path": None}).eq("id", clip_id).execute()
        removed.append(clip_id)
    return {"removed": len(removed), "skipped": skipped, "uploads_removed": _purge_old_uploads(retention_days)}


# Nenhuma task passa de task_time_limit (3h10, celery_app.py). Um corte parado num
# estado intermediário há mais que isso perdeu o worker (queda de energia, OOM, spot
# interrompido sem reentrega): ninguém mais vai atualizá-lo.
STALE_CLIP_HOURS = 4.0
STALE_POST_HOURS = 2.0
_ACTIVE_CLIP_STATUSES = [
    "downloading", "transcribing", "analyzing_ai", "cloning_voice",
    "tracking_faces", "rendering_ffmpeg", "generating_thumb",
]


@celery_app.task(name="tasks.reap_stale_jobs")
def reap_stale_jobs(clip_hours: float = STALE_CLIP_HOURS, post_hours: float = STALE_POST_HOURS) -> dict:
    """Marca como `failed` o que ficou travado, para a UI oferecer "Tentar de novo" em
    vez de mostrar progresso eterno. `queued` não entra: a fila do Redis é persistente
    e o job roda quando o worker voltar."""
    client = supabase_client.get_client()
    now = datetime.now(timezone.utc)

    clips = (
        client.table("viral_clips")
        .update({
            "status": "failed",
            "error_log": "Job interrompido: o worker reiniciou ou travou no meio do processamento. Tente de novo.",
        })
        .in_("status", _ACTIVE_CLIP_STATUSES)
        .lt("updated_at", (now - timedelta(hours=clip_hours)).isoformat())
        .execute()
        .data
    ) or []
    for project_id in sorted({c["project_id"] for c in clips if c.get("project_id")}):
        _close_project_if_done(client, project_id)

    # Post preso em "publishing": não dá para saber se o upload chegou a sair. Não
    # reenvia sozinho (duplicaria o vídeo no canal); pede conferência manual.
    posts = (
        client.table("scheduled_posts")
        .update({
            "status": "failed",
            "error_log": "Publicação interrompida no meio. Confira no canal se o vídeo saiu antes de reagendar.",
        })
        .eq("status", "publishing")
        .lt("scheduled_for", (now - timedelta(hours=post_hours)).isoformat())
        .execute()
        .data
    ) or []
    if clips or posts:
        print(f"[reaper] {len(clips)} corte(s) e {len(posts)} post(s) travados marcados como failed", flush=True)
    return {"clips": len(clips), "posts": len(posts)}


def _close_project_if_done(client, project_id: str) -> None:
    """Mesma regra do worker-webhook: o projeto fecha quando todos os clips terminaram."""
    rows = client.table("viral_clips").select("status").eq("project_id", project_id).execute().data or []
    statuses = [r["status"] for r in rows]
    if statuses and all(s in ("completed", "failed") for s in statuses):
        client.table("projects").update(
            {"status": "completed" if "completed" in statuses else "failed"}
        ).eq("id", project_id).execute()


def _purge_old_uploads(max_age_days: float) -> int:
    """Modo nuvem: o PC (stack de controle) guarda os vídeos enviados e a GPU os busca
    aqui. Sem o cleanup_temp_files (que roda no worker pesado), apaga os de mais de 7 dias."""
    import time

    from modules.downloader import uploads_dir

    root, limit, removed = uploads_dir(), time.time() - max_age_days * 86400, 0
    for name in os.listdir(root):
        path = os.path.join(root, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < limit:
                os.remove(path)
                removed += 1
        except OSError as exc:
            print(f"[cleanup] não removi o upload {name}: {exc}")
    return removed


def _update_scheduled_post(
    post_id: str, status: str, published_url: str | None = None, error: str | None = None
) -> None:
    payload: dict = {"status": status}
    if published_url:
        payload["published_url"] = published_url
    if error is not None:
        payload["error_log"] = error[:2000]
    supabase_client.get_client().table("scheduled_posts").update(payload).eq("id", post_id).execute()
