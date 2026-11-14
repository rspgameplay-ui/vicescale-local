"""Ponte entre o worker GPU (AWS) e a API do PC (stack de controle), pela rede privada.

A GPU não compartilha disco com o PC, e o Storage do Supabase (plano grátis) limita
arquivos a 50 MB. Então os arquivos grandes andam direto, em streaming:

  PC  -> GPU : vídeo enviado pelo usuário (`GET  /uploads/<id>`)
  GPU -> PC  : master em qualidade cheia  (`PUT  /masters/<clip_id>`), que o
               publicador do Windows lê de C:\\ViceScale\\renders.

Autenticação: o mesmo segredo `x-worker-secret` das demais rotas.
"""
import os

import httpx

from config import settings

_CHUNK = 1 << 20  # 1 MiB
_TIMEOUT = httpx.Timeout(30.0, read=1800.0, write=1800.0)


class UploadNotFound(Exception):
    """O PC não tem esse upload (expirou ou nunca chegou)."""


def enabled() -> bool:
    return bool(settings.control_api_url.strip())


def _base() -> str:
    return settings.control_api_url.strip().rstrip("/")


def _headers() -> dict[str, str]:
    return {"x-worker-secret": settings.worker_webhook_secret}


def fetch_upload(file_id: str, dest: str) -> str:
    """Baixa o upload do PC para `dest` (via .part: nunca deixa arquivo pela metade)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = f"{dest}.part"
    try:
        with httpx.stream("GET", f"{_base()}/uploads/{file_id}", headers=_headers(), timeout=_TIMEOUT) as r:
            if r.status_code == 404:
                raise UploadNotFound(file_id)
            if r.status_code != 200:
                raise RuntimeError(f"PC respondeu {r.status_code} ao enviar o upload {file_id}")
            with open(part, "wb") as f:
                for chunk in r.iter_bytes(_CHUNK):
                    f.write(chunk)
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return dest


def _iter_file(path: str):
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            yield chunk


def push_master(clip_id: str, path: str) -> None:
    """Envia o master para o PC. Levanta exceção se falhar (quem chama decide o que fazer)."""
    headers = {**_headers(), "Content-Type": "video/mp4", "Content-Length": str(os.path.getsize(path))}
    r = httpx.put(f"{_base()}/masters/{clip_id}", headers=headers, content=_iter_file(path), timeout=_TIMEOUT)
    if r.status_code >= 300:
        raise RuntimeError(f"PC recusou o master ({r.status_code}): {r.text[:200]}")
