"""Cliente Supabase (service_role) usado pelo Media Worker para:
- sortear um B-Roll aleatório da biblioteca (`b_roll_library`) sem repetir o
  mesmo trecho em renders consecutivos;
- buscar perfis de voz (`voice_profiles`);
- subir os arquivos finais (clipes renderizados e thumbnails) para o Storage.

Mantém a separação de responsabilidades: o worker fala com o Supabase
diretamente apenas para dados/arquivos, nunca a Edge Function executa FFmpeg.
"""
import os
import random

from supabase import Client, create_client

from config import settings

_client: Client | None = None


def get_client() -> Client:
    global _client
    if _client is None:
        _client = create_client(settings.supabase_url, settings.supabase_service_role_key)
    return _client


MASTERS_BUCKET = "masters"
RAW_SOURCES_BUCKET = "raw_sources"
UPLOADS_PREFIX = "uploads"
_STREAM_CHUNK = 1 << 20  # 1 MiB


class StorageObjectNotFound(Exception):
    """O objeto não existe no bucket (HTTP 400/404 do Storage)."""


def _storage_headers() -> dict[str, str]:
    key = settings.supabase_service_role_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _object_url(bucket: str, storage_path: str, authenticated: bool = False) -> str:
    kind = "object/authenticated" if authenticated else "object"
    return f"{settings.supabase_url.rstrip('/')}/storage/v1/{kind}/{bucket}/{storage_path}"


def _iter_file(path: str):
    with open(path, "rb") as f:
        while chunk := f.read(_STREAM_CHUNK):
            yield chunk


def upload_file_streaming(bucket: str, storage_path: str, local_path: str, content_type: str) -> str:
    """Envia o arquivo em streaming (sem carregar na RAM): vídeos de GBs passam
    por aqui. O SDK `storage3` lê o arquivo inteiro na memória."""
    import httpx

    headers = {**_storage_headers(), "Content-Type": content_type, "x-upsert": "true",
               "Content-Length": str(os.path.getsize(local_path))}
    r = httpx.post(_object_url(bucket, storage_path), headers=headers, content=_iter_file(local_path),
                   timeout=httpx.Timeout(60.0, read=1800.0, write=1800.0))
    if r.status_code >= 300:
        raise RuntimeError(f"Upload no Storage falhou ({r.status_code}): {r.text[:300]}")
    return storage_path


def download_file_streaming(bucket: str, storage_path: str, local_path: str) -> str:
    """Baixa em streaming para um .part e só então renomeia (nunca deixa arquivo pela metade)."""
    import httpx

    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    part = f"{local_path}.part"
    try:
        with httpx.stream("GET", _object_url(bucket, storage_path, authenticated=True),
                          headers=_storage_headers(), timeout=httpx.Timeout(60.0, read=1800.0)) as r:
            if r.status_code in (400, 404):
                raise StorageObjectNotFound(f"{bucket}/{storage_path}")
            if r.status_code != 200:
                raise RuntimeError(f"Download do Storage falhou ({r.status_code}) para {bucket}/{storage_path}")
            with open(part, "wb") as f:
                for chunk in r.iter_bytes(_STREAM_CHUNK):
                    f.write(chunk)
        os.replace(part, local_path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return local_path


def remove_objects(bucket: str, storage_paths: list[str]) -> None:
    if storage_paths:
        get_client().storage.from_(bucket).remove(storage_paths)


def purge_older_than(bucket: str, prefix: str, max_age_days: float) -> int:
    """Apaga do bucket os objetos de `prefix` (nível único) mais antigos que `max_age_days`.
    Devolve quantos foram removidos."""
    import httpx
    from datetime import datetime, timedelta, timezone

    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/list/{bucket}"
    old: list[str] = []
    offset = 0
    while True:
        r = httpx.post(url, headers=_storage_headers(), timeout=60,
                       json={"prefix": prefix, "limit": 1000, "offset": offset,
                             "sortBy": {"column": "name", "order": "asc"}})
        r.raise_for_status()
        items = r.json()
        for it in items:
            stamp = it.get("updated_at") or it.get("created_at")
            if not it.get("id") or not stamp:
                continue  # pasta virtual
            if datetime.fromisoformat(stamp.replace("Z", "+00:00")) < cutoff:
                old.append(f"{prefix}/{it['name']}" if prefix else it["name"])
        if len(items) < 1000:
            break
        offset += 1000
    for i in range(0, len(old), 100):
        remove_objects(bucket, old[i:i + 100])
    return len(old)


def get_random_broll(category: str | None = None, exclude_path: str | None = None) -> dict:
    """Sorteia um B-Roll (gameplay de GTA 6, Minecraft, etc.) da biblioteca,
    evitando repetir o mesmo arquivo do render anterior quando possível.
    """
    client = get_client()
    query = client.table("b_roll_library").select("*")
    if category:
        query = query.eq("category", category)

    response = query.execute()
    rows = response.data or []
    if not rows:
        raise RuntimeError(f"Nenhum b_roll encontrado para a categoria '{category}'")

    if exclude_path and len(rows) > 1:
        rows = [r for r in rows if r["storage_path"] != exclude_path] or rows

    return random.choice(rows)


def download_from_storage(bucket: str, storage_path: str, local_path: str) -> str:
    client = get_client()
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    data = client.storage.from_(bucket).download(storage_path)
    with open(local_path, "wb") as f:
        f.write(data)
    return local_path


def upload_to_storage(bucket: str, storage_path: str, local_path: str, content_type: str) -> str:
    client = get_client()
    with open(local_path, "rb") as f:
        client.storage.from_(bucket).upload(
            path=storage_path,
            file=f,
            file_options={"content-type": content_type, "upsert": "true"},
        )
    return storage_path


def get_voice_profile(voice_profile_id: str) -> dict | None:
    client = get_client()
    response = client.table("voice_profiles").select("*").eq("id", voice_profile_id).single().execute()
    return response.data


def create_clip_row(project_id: str, source_id: str | None, layout_mode: str, subtitle_style: dict | None) -> str:
    """Cria um novo registro em `viral_clips` (Multiplicador: um por corte
    encontrado). O INSERT aparece na UI na hora via Supabase Realtime."""
    client = get_client()
    response = (
        client.table("viral_clips")
        .insert({
            "project_id": project_id,
            "source_id": source_id,
            "layout_mode": layout_mode,
            "subtitle_style_json": subtitle_style or {},
            "status": "queued",
            "progress_pct": 0,
        })
        .execute()
    )
    return response.data[0]["id"]


def get_clip_with_source(clip_id: str) -> tuple[dict, dict | None]:
    client = get_client()
    clip = client.table("viral_clips").select("*").eq("id", clip_id).single().execute().data
    source = None
    if clip.get("source_id"):
        source = client.table("source_media").select("*").eq("id", clip["source_id"]).single().execute().data
    return clip, source
