"""Agenda um lote assim que ele terminar, sem depender do Claude aberto.

Espera todos os cortes criados a partir de --desde ficarem prontos (ou falharem),
distribui os prontos com espaço igual de agora (+10 min) até --ate, alternando
shorts e vídeos longos, e liga o publicador automático no fim.

Uso (roda escondido, fecha sozinho):
    python agendar_lote.py --desde 2026-11-12T19:45-03:00 --ate 2026-11-13T01:00-03:00 --total 10
"""
import os
import argparse
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

def _project_root() -> Path:
    """Pasta do projeto (onde fica o .env): a variável VICESCALE_ROOT, depois o repositório
    em que este script está e, por fim, o caminho da instalação original."""
    candidates = [os.environ.get("VICESCALE_ROOT"), Path(__file__).resolve().parents[1],
                  r"H:\Meu Drive\script video gta 6"]
    for candidate in candidates:
        if candidate and (Path(candidate) / ".env").is_file():
            return Path(candidate)
    raise SystemExit("Não achei o .env do ViceScale. Defina VICESCALE_ROOT com a pasta do projeto.")


ROOT = _project_root()
PY = r"C:\ViceScale\mcp-venv\Scripts\python.exe"
PUBLICADOR = r"C:\ViceScale\publicador_chrome.py"
ACTIVE = {"queued", "downloading", "transcribing", "analyzing_ai", "tracking_faces", "rendering_ffmpeg",
          "generating_thumb", "cloning_voice", "processing"}

env = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
URL, KEY = env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"]
c = httpx.Client(timeout=60, headers={"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})


LOG = Path(r"C:\ViceScale\agendar_lote.log")


def log(msg: str) -> None:
    line = f"{datetime.now():%d/%m %H:%M} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:  # roda sem console (WMI): log em arquivo
        fh.write(line + "\n")


def clips_since(since: datetime) -> list[dict]:
    r = c.get(f"{URL}/rest/v1/viral_clips", params={
        "select": "id,status,title,start_time,end_time,retention_map,created_at,description,hook_text,projects(name)",
        "created_at": f"gte.{since.isoformat()}", "order": "created_at.asc"})
    r.raise_for_status()
    # Reposts automáticos (trailers) não entram no lote: risco alto de Content ID.
    return [x for x in r.json() if not ((x.get("projects") or {}).get("name") or "").startswith("Repost")]


def already_out(clip_id: str) -> bool:
    """Já publicado (ou publicando): não reagenda, senão posta duas vezes."""
    r = c.get(f"{URL}/rest/v1/scheduled_posts", params={"select": "status", "clip_id": f"eq.{clip_id}"})
    return any(p["status"] in ("published", "publishing") for p in r.json())


def is_long(clip: dict) -> bool:
    return ((clip.get("end_time") or 0) - (clip.get("start_time") or 0)) > 180


def blocked(clip: dict) -> bool:
    cr = (clip.get("retention_map") or {}).get("copyright") or {}
    return bool(cr.get("risky")) and not cr.get("music_removed")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", required=True)
    ap.add_argument("--ate", required=True)
    ap.add_argument("--total", type=int, default=10)
    ap.add_argument("--limite-espera-h", type=float, default=4.0)
    a = ap.parse_args()
    since, until = datetime.fromisoformat(a.desde), datetime.fromisoformat(a.ate)
    give_up = time.time() + a.limite_espera_h * 3600

    while True:
        clips = clips_since(since)
        active = [x for x in clips if x["status"] in ACTIVE]
        done = [x for x in clips if x["status"] in ("completed", "failed")]
        log(f"{len(done)}/{a.total} terminados, {len(active)} em produção")
        if (len(done) >= a.total and not active) or time.time() > give_up:
            break
        time.sleep(120)

    ready = [x for x in clips if x["status"] == "completed" and not blocked(x) and not already_out(x["id"])]
    shorts = [x for x in ready if not is_long(x)]
    longs = [x for x in ready if is_long(x)]
    order = []
    while shorts or longs:  # alterna short / longo
        if shorts:
            order.append(shorts.pop(0))
        if longs:
            order.append(longs.pop(0))
    if not order:
        log("nada pronto para agendar")
        return

    now = datetime.now().astimezone()
    start = now + timedelta(minutes=10)
    end = max(until, start + timedelta(minutes=5 * len(order)))
    step = (end - start) / max(len(order) - 1, 1)
    for i, clip in enumerate(order):
        when = start + step * i
        payload = {"scheduled_for": when.isoformat(), "status": "pending", "error_log": None}
        existing = c.get(f"{URL}/rest/v1/scheduled_posts", params={"select": "id", "clip_id": f"eq.{clip['id']}"}).json()
        if existing:
            c.patch(f"{URL}/rest/v1/scheduled_posts", params={"clip_id": f"eq.{clip['id']}"}, json=payload).raise_for_status()
        else:
            c.post(f"{URL}/rest/v1/scheduled_posts", json={
                **payload, "clip_id": clip["id"], "platform": "youtube_shorts", "hashtags": [],
                "caption": clip.get("description") or clip.get("hook_text") or clip.get("title") or "",
            }).raise_for_status()
        log(f"{when:%d/%m %H:%M} {'LONGO' if is_long(clip) else 'short'} {clip.get('title')!r}")

    # liga o publicador automático (o lock impede duas instâncias)
    subprocess.Popen([PY, PUBLICADOR], stdout=open(r"C:\ViceScale\publicador.log", "a", encoding="utf-8"),
                     stderr=subprocess.STDOUT, creationflags=0x08000000)
    log("publicador ligado")


if __name__ == "__main__":
    main()
