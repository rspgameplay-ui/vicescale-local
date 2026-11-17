"""Agendador automático do ViceScale (liga junto com o atalho ViceScale).

Todo corte pronto que ainda não tem horário entra sozinho no próximo horário
livre do YouTube Shorts: 12 por dia entre 8h e 22h, espaçados com variação
natural. Roda enquanto o PC estiver ligado; ao religar, continua de onde parou
(a agenda fica no Supabase). Uma instância só por vez.
"""
import os
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

LOCK = Path(r"C:\ViceScale\agendador.lock")
PER_DAY, FROM_H, TO_H = 12, 8, 22   # 12 por dia, das 8h às 22h (~70 min entre posts; mínimo de 45)
CHECK_EVERY_S = 120


def pid_alive(pid: int) -> bool:
    """No Windows, os.kill(pid, 0) NÃO testa: ele MATA o processo (TerminateProcess).
    Aqui só consulta o status do processo, sem efeito colateral."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def already_running() -> bool:
    if LOCK.exists():
        try:
            pid = int(LOCK.read_text())
            if pid != os.getpid() and pid_alive(pid):
                return True
        except ValueError:
            pass
    LOCK.write_text(str(os.getpid()))
    return False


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
env = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
URL, KEY = env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"]
c = httpx.Client(timeout=60, headers={"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})


def day_slots(day: datetime) -> list[datetime]:
    span = TO_H - FROM_H
    rnd = random.Random(day.strftime("%Y%m%d"))
    return [day + timedelta(minutes=(FROM_H + span * (k + 0.5) / PER_DAY) * 60 + rnd.uniform(-7, 7)) for k in range(PER_DAY)]


def next_free_slot(taken: list[datetime]) -> datetime:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    for d in range(366):
        day = today + timedelta(days=d)
        used = [t for t in taken if t.date() == day.date()]
        if len(used) >= PER_DAY:
            continue
        for s in day_slots(day):
            if s > datetime.now() + timedelta(minutes=5) and all(abs((s - t).total_seconds()) > 2700 for t in used):
                return s
    raise RuntimeError("sem horário livre")


def copyright_blocked(clip: dict) -> bool:
    """Música detectada (Content ID) e trilha original NÃO removida: não agenda.
    Re-renderize sem música no Editor para liberar."""
    cr = (clip.get("retention_map") or {}).get("copyright") or {}
    return bool(cr.get("risky")) and not cr.get("music_removed")


def tick() -> None:
    clips = c.get(f"{URL}/rest/v1/viral_clips", params={
        "select": "id,title,description,hook_text,created_at,retention_map", "status": "eq.completed",
        "order": "created_at.asc"}).json()
    posts = c.get(f"{URL}/rest/v1/scheduled_posts", params={"select": "clip_id,scheduled_for,status"}).json()
    scheduled = {p["clip_id"] for p in posts}
    # Ocupam horário: tudo que ainda não saiu (agendado) + o que já foi programado no Studio no futuro.
    taken = [datetime.fromisoformat(p["scheduled_for"]).astimezone().replace(tzinfo=None)
             for p in posts if p.get("scheduled_for") and p["status"] in ("pending", "published")]
    for clip in clips:
        if clip["id"] in scheduled:
            continue
        if copyright_blocked(clip):
            continue
        when = next_free_slot(taken)
        taken.append(when)
        r = c.post(f"{URL}/rest/v1/scheduled_posts", json={
            "clip_id": clip["id"], "platform": "youtube_shorts", "status": "pending", "hashtags": [],
            "caption": clip.get("description") or clip.get("hook_text") or clip.get("title") or "",
            "scheduled_for": when.astimezone().isoformat(),
        })
        print(f"{datetime.now():%d/%m %H:%M} agendado: {clip.get('title')!r} -> {when:%d/%m %H:%M} ({r.status_code})", flush=True)


if __name__ == "__main__":
    if already_running():
        sys.exit(0)
    while True:
        try:
            tick()
        except Exception as exc:  # noqa: BLE001 - sem internet/serviço: tenta de novo no próximo ciclo
            print(f"{datetime.now():%H:%M} erro: {exc}", flush=True)
        time.sleep(CHECK_EVERY_S)
