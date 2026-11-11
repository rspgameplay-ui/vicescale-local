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
