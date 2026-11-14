"""API FastAPI do Media Worker local.

Recebe os jobs enfileirados pela Edge Function `dispatch-job` do Supabase e
os delega às tasks Celery assíncronas (tasks.py), que executam o pipeline
pesado de vídeo (download, transcrição, IA, voz, legendas, render).
"""
from typing import Literal

import os
import re
import uuid

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from celery_app import WORKER_ROLE, celery_app
from config import settings
import publisher_tasks  # noqa: F401 - garante registro da task de publicação

# Na stack de controle (Oracle/arm64) o tasks.py não é importado: ele puxa
# torch/Whisper/TTS. Os jobs pesados vão por send_task (nome) para a fila `gpu`.
if WORKER_ROLE != "control":
    import tasks  # noqa: F401 - garante registro das tasks no Celery
else:
    tasks = None  # type: ignore[assignment]

app = FastAPI(title="ViceScale Media Worker", version="0.1.0")


def _check_secret(x_worker_secret: str | None):
    if settings.worker_webhook_secret and x_worker_secret != settings.worker_webhook_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")


class AutoClipperJob(BaseModel):
    clip_id: str
    project_id: str
    source_id: str
    source_url: str
    layout_mode: str = "smart_face_crop"
    b_roll_category: str | None = None
    subtitle_style: dict | None = None
    max_clips: int = Field(default=5, ge=1, le=8)
    clip_mode: Literal["short", "long"] = "short"


class FacelessGeneratorJob(BaseModel):
    clip_id: str
    project_id: str
    script_topic: str
    voice_profile_id: str | None = None
    voice_profile: dict | None = None
    b_roll_category: str | None = None
    subtitle_style: dict | None = None


class DubbingTranslatorJob(BaseModel):
    clip_id: str
    project_id: str
    source_id: str
    source_url: str
    subtitle_style: dict | None = None


class MultiplyClipJob(BaseModel):
    clip_id: str
    count: int = Field(default=5, ge=1, le=20)
    templates: list[str] | None = None
    layouts: list[str] | None = None
    positions: list[str] | None = None
    b_roll_category: str | None = None


class RerenderClipJob(BaseModel):
    clip_id: str
    start_time: float | None = None
    end_time: float | None = None
    words: list[dict] | None = None
    hook_text: str | None = None
    subtitle_style: dict | None = None
    layout_mode: str | None = None
    b_roll_category: str | None = None


class ScheduledPostJob(BaseModel):
    post_id: str
    clip_id: str
    platform: str
    output_storage_path: str
    caption: str
    hashtags: list[str] = []


@app.get("/health")
def health():
    return {"status": "ok", "ollama_base_url": settings.ollama_base_url}


@app.post("/jobs/auto_clipper")
def dispatch_auto_clipper(job: AutoClipperJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_auto_clipper", kwargs=job.model_dump())
    return {"task_id": task.id, "clip_id": job.clip_id}


@app.post("/jobs/faceless_generator")
def dispatch_faceless_generator(job: FacelessGeneratorJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_faceless_generator", kwargs=job.model_dump())
    return {"task_id": task.id, "clip_id": job.clip_id}


@app.post("/jobs/dubbing_translator")
def dispatch_dubbing_translator(job: DubbingTranslatorJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_dubbing_translator", kwargs=job.model_dump())
    return {"task_id": task.id, "clip_id": job.clip_id}


@app.post("/jobs/rerender_clip")
def dispatch_rerender_clip(job: RerenderClipJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_rerender_clip", kwargs=job.model_dump())
    return {"task_id": task.id, "clip_id": job.clip_id}


@app.post("/jobs/scheduled_post")
def dispatch_scheduled_post(job: ScheduledPostJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_scheduled_post", kwargs=job.model_dump())
    return {"task_id": task.id, "post_id": job.post_id}


MAX_UPLOAD_BYTES = 8 * 1024**3  # 8 GB


@app.post("/uploads")
async def upload_video(request: Request, filename: str = "video.mp4", x_worker_secret: str | None = Header(default=None)):
    """Recebe o vídeo do PC em streaming (o corpo é o arquivo cru, sem
    multipart) e devolve o source_url `upload://...` para o Auto-Clipper.
    O frontend envia via /api/upload do Next, que injeta o segredo."""
    _check_secret(x_worker_secret)
    from modules.downloader import UPLOAD_SCHEME, uploads_dir

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename))[-120:] or "video.mp4"
    file_id = f"{uuid.uuid4().hex[:12]}__{safe}"
    path = os.path.join(uploads_dir(), file_id)
    size = 0
    try:
        with open(path, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Arquivo maior que 8 GB")
                f.write(chunk)
    except BaseException:
        if os.path.exists(path):
            os.remove(path)
        raise
    if size == 0:
        os.remove(path)
        raise HTTPException(status_code=400, detail="Arquivo vazio")
    if WORKER_ROLE == "control":
        # Quem processa é o worker GPU, em outra máquina: o arquivo vai para o Storage
        # (raw_sources/uploads/) e o disco desta VM fica livre.
        import supabase_client
        from starlette.concurrency import run_in_threadpool

        try:
            await run_in_threadpool(
                supabase_client.upload_file_streaming, supabase_client.RAW_SOURCES_BUCKET,
                f"{supabase_client.UPLOADS_PREFIX}/{file_id}", path, "application/octet-stream")
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"Falha ao guardar o upload no Storage: {exc}") from exc
        finally:
            if os.path.exists(path):
                os.remove(path)
    return {"source_url": f"{UPLOAD_SCHEME}{file_id}", "size": size, "filename": safe}


@app.post("/jobs/multiply_clip")
def dispatch_multiply_clip(job: MultiplyClipJob, x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.process_multiply_clip", kwargs=job.model_dump())
    return {"task_id": task.id, "status": "queued"}



class ScrapSearch(BaseModel):
    query: str
    platform: Literal["youtube", "tiktok", "instagram"] = "youtube"
    limit: int = Field(default=30, ge=1, le=60)


class ScrapImport(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    category: str = "Other"


@app.post("/scrap/search")
def scrap_search(body: ScrapSearch, x_worker_secret: str | None = Header(default=None)):
    """ViceScrap: lista vídeos (ordenados por views) de uma busca/perfil/link."""
    _check_secret(x_worker_secret)
    from modules import scraper

    try:
        return {"items": scraper.search(body.query, body.platform, body.limit)}
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/scrap/import")
def scrap_import(body: ScrapImport, x_worker_secret: str | None = Header(default=None)):
    """Baixa os vídeos escolhidos para a Biblioteca de B-Roll (em segundo plano)."""
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.import_to_broll", kwargs=body.model_dump())
    return {"task_id": task.id, "status": "queued", "count": len(body.urls)}



class ScrapDownload(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=100)


class PackBuild(BaseModel):
    queries: list[str] | None = None
    per_query: int = Field(default=6, ge=1, le=150)
    category: str = "GTA 6"
    clip_seconds: float = Field(default=90.0, ge=15, le=300)


@app.post("/scrap/download")
def scrap_download(body: ScrapDownload, x_worker_secret: str | None = Header(default=None)):
    """Baixa os vídeos escolhidos no ViceScrap para C:\\ViceScale\\downloads."""
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.download_to_pc", kwargs=body.model_dump())
    return {"task_id": task.id, "status": "queued", "count": len(body.urls), "folder": "C:\\ViceScale\\downloads"}


@app.post("/library/pack")
def library_pack(body: PackBuild, x_worker_secret: str | None = Header(default=None)):
    """Monta o Pack de vídeos (B-Roll local) a partir das buscas."""
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.build_broll_pack", kwargs=body.model_dump())
    return {"task_id": task.id, "status": "queued"}



class RepostRun(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    language: str = "pt-BR"
    credit: bool = True
    schedule: dict | None = None
    project_name: str | None = None


class RepostRule(BaseModel):
    id: str | None = None
    query: str
    platform: Literal["youtube", "tiktok", "instagram"] = "youtube"
    min_views: int = Field(default=10000, ge=0)
    max_per_day: int = Field(default=3, ge=1, le=20)
    language: str = "pt-BR"
    from_hour: int = Field(default=12, ge=0, le=23)
    to_hour: int = Field(default=21, ge=1, le=24)
    enabled: bool = True


@app.post("/repost/run")
def repost_run(body: RepostRun, x_worker_secret: str | None = Header(default=None)):
    """ViceRepost manual: reposta os links escolhidos (tradução + crédito)."""
    _check_secret(x_worker_secret)
    task = celery_app.send_task("tasks.repost_videos", kwargs=body.model_dump())
    return {"task_id": task.id, "status": "queued", "count": len(body.urls)}


@app.get("/repost/auto")
def repost_rules_get(x_worker_secret: str | None = Header(default=None)):
    _check_secret(x_worker_secret)
    from modules import repost

    return {"rules": [{k: v for k, v in r.items() if k != "seen"} | {"seen_count": len(r.get("seen", []))}
                      for r in repost.load_rules()]}


@app.post("/repost/auto")
def repost_rules_save(rules: list[RepostRule], x_worker_secret: str | None = Header(default=None)):
    """Salva as regras de repost automático (preserva o histórico de links já repostados)."""
    _check_secret(x_worker_secret)
    from modules import repost

    old = {r["id"]: r for r in repost.load_rules()}
    merged = []
    for r in rules:
        d = r.model_dump()
        d["id"] = d["id"] or repost.new_rule_id()
        prev = old.get(d["id"], {})
        for keep in ("seen", "day", "count_today", "last_run", "last_error"):
            if keep in prev:
                d[keep] = prev[keep]
        merged.append(d)
    repost.save_rules(merged)
    return {"ok": True, "count": len(merged)}



@app.get("/accounts")
def accounts(x_worker_secret: str | None = Header(default=None)):
    """Contas conectadas por rede (arquivos de sessão do login_social.py)."""
    _check_secret(x_worker_secret)
    from modules.thumbnail_and_publisher import list_accounts

    return {"accounts": list_accounts()}



class PostPack(BaseModel):
    start: str
    end: str


@app.post("/posts/pack")
def posts_pack(body: PostPack, x_worker_secret: str | None = Header(default=None)):
    """Gera o Pacote da semana (síncrono: devolve a pasta e quantos vídeos)."""
    _check_secret(x_worker_secret)
    if tasks is None:
        # O pacote grava na pasta de downloads do PC: na stack de controle (nuvem)
        # não existe esse disco. Use `baixar_para_pc` / o PC local.
        raise HTTPException(
            status_code=501,
            detail="Pacote da semana só roda no PC local (WORKER_ROLE=all), não na stack de controle.",
        )
    # Roda direto na API (só baixa arquivos prontos): não espera a fila de vídeos do worker.
    return tasks.build_post_pack(body.start, body.end)
