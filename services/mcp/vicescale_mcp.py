"""ViceScale MCP: controle a plataforma pelo chat do Claude.

Servidor MCP (stdio) que roda no seu PC e conversa com o Supabase e o Media
Worker local. Com ele você pede, em português, coisas como:

  "gera 5 cortes desse vídeo: https://youtube.com/..."
  "como estão os cortes do último projeto?"
  "faz 8 variações do melhor corte"
  "agenda os cortes prontos no TikTok, 3 por dia a partir de amanhã"
  "busca os vídeos mais vistos de gta 6 no youtube"

Configuração: veja services/mcp/README.md.
"""
import json
import os
import random
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parents[2]


def _env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


ENV = {**_env(ROOT / ".env"), **_env(ROOT / "apps" / "web" / ".env.local")}
SUPABASE_URL = ENV.get("NEXT_PUBLIC_SUPABASE_URL") or ENV.get("SUPABASE_URL", "")
ANON_KEY = ENV.get("NEXT_PUBLIC_SUPABASE_ANON_KEY") or ENV.get("SUPABASE_ANON_KEY", "")
WORKER_URL = os.environ.get("VICESCALE_WORKER_URL", "http://127.0.0.1:8000")
WORKER_SECRET = ENV.get("WORKER_WEBHOOK_SECRET", "")
PANEL_URL = "http://localhost:3000"

mcp = FastMCP("vicescale")
_http = httpx.Client(timeout=120)
PLATFORMS = ("youtube_shorts",)  # TikTok desativado por enquanto


def _rest(method: str, table: str, params: dict | None = None, body=None) -> list | dict:
    r = _http.request(
        method,
        f"{SUPABASE_URL}/rest/v1/{table}",
        params=params,
        json=body,
        headers={
            "apikey": ANON_KEY,
            "Authorization": f"Bearer {ANON_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")
    return r.json() if r.text else []


def _dispatch(payload: dict) -> dict:
    r = _http.post(
        f"{SUPABASE_URL}/functions/v1/dispatch-job",
        json=payload,
        headers={"Authorization": f"Bearer {ANON_KEY}", "Content-Type": "application/json"},
    )
    data = r.json() if r.text else {}
    if r.status_code >= 400:
        raise RuntimeError(data.get("error") or data.get("detail") or r.text[:300])
    return data


def _worker(path: str, body: dict) -> dict:
    r = _http.post(f"{WORKER_URL}/{path}", json=body, headers={"X-Worker-Secret": WORKER_SECRET})
    if r.status_code >= 400:
        raise RuntimeError(f"Worker {r.status_code}: {r.text[:300]}")
    return r.json()


def _clip_summary(c: dict) -> dict:
    rmap = c.get("retention_map") or {}
    return {
        "id": c["id"],
        "titulo": c.get("title"),
        "status": c.get("status"),
        "progresso": c.get("progress_pct"),
        "score_viral": c.get("viral_score"),
        "score_retencao": rmap.get("retention_score"),
        "duracao_s": rmap.get("duration_s"),
        "descricao": c.get("description"),
        "erro": (c.get("error_log") or "")[:200] or None,
    }


@mcp.tool()
def status_servicos() -> dict:
    """Verifica se o Media Worker local e o Supabase estão online."""
    out = {}
    try:
        out["worker"] = _http.get(f"{WORKER_URL}/health", timeout=10).json().get("status")
    except Exception as exc:  # noqa: BLE001
        out["worker"] = f"offline ({exc.__class__.__name__}) — abra o atalho ViceScale"
    try:
        _rest("GET", "projects", {"select": "id", "limit": 1})
        out["supabase"] = "ok"
    except Exception as exc:  # noqa: BLE001
        out["supabase"] = f"erro: {exc}"
    return out


@mcp.tool()
def listar_projetos(limite: int = 10) -> list[dict]:
    """Lista os projetos mais recentes com a contagem de cortes por status."""
    projects = _rest("GET", "projects", {"select": "id,name,status,created_at", "order": "created_at.desc", "limit": limite})
    for p in projects:
        clips = _rest("GET", "viral_clips", {"select": "status", "project_id": f"eq.{p['id']}"})
        p["cortes"] = {s: sum(1 for c in clips if c["status"] == s) for s in {c["status"] for c in clips}}
        p["link"] = f"{PANEL_URL}/editor?project={p['id']}"
    return projects


@mcp.tool()
def listar_cortes(projeto_id: str | None = None, apenas_prontos: bool = False, limite: int = 30) -> list[dict]:
    """Lista cortes (de um projeto ou os mais recentes) com título, status,
    scores e descrição pronta para postar."""
    params = {"select": "*", "order": "created_at.desc", "limit": limite}
    if projeto_id:
        params["project_id"] = f"eq.{projeto_id}"
    if apenas_prontos:
        params["status"] = "eq.completed"
    return [_clip_summary(c) for c in _rest("GET", "viral_clips", params)]


@mcp.tool()
def gerar_cortes(
    url: str,
    quantidade: int = 5,
    modo: str = "short",
    layout: str = "smart_face_crop",
    template: str = "hormozi_pink",
) -> dict:
    """Gera cortes de um vídeo (YouTube, TikTok, Twitch, Kick, Instagram).

    modo: "short" (30-90s, até 8 cortes) ou "long" (um vídeo editado de 8-10 min).
    layout: "smart_face_crop" (enquadramento inteligente) ou "split_screen" (precisa de B-Roll).
    template: hormozi_pink, gta_vice_city, mrbeast_yellow, gta_green_money, minimal_clean.
    """
    data = _dispatch({
        "job_type": "auto_clipper",
        "source_url": url,
        "clip_mode": modo,
        "max_clips": 1 if modo == "long" else max(1, min(quantidade, 8)),
        "layout_mode": layout,
        "subtitle_style": {"template": template},
    })
    return {**data, "acompanhe": f"{PANEL_URL}/editor?project={data.get('project_id')}"}


@mcp.tool()
def multiplicar_corte(corte_id: str, quantidade: int = 6, templates: list[str] | None = None) -> dict:
    """Cria variações de um corte pronto (headline, gancho, descrição e
    template diferentes) para teste A/B. quantidade: 2 a 20."""
    return _dispatch({
        "job_type": "multiply_clip",
        "clip_id": corte_id,
        "count": max(1, min(quantidade, 20)),
        **({"templates": templates} if templates else {}),
    })


@mcp.tool()
def gerar_video_faceless(tema: str) -> dict:
    """Gera um vídeo sem rosto: roteiro por IA + narração + gameplay da
    Biblioteca de B-Roll + legenda. Exige B-Roll cadastrado."""
    return _dispatch({"job_type": "faceless_generator", "script_topic": tema})


@mcp.tool()
def agendar_cortes(
    corte_ids: list[str],
    redes: list[str],
    posts_por_dia: int = 3,
    data_inicio: str | None = None,
    hora_inicio: int = 12,
    hora_fim: int = 21,
) -> dict:
    """Agenda cortes prontos espaçados automaticamente.

    redes: youtube_shorts (única rede ativa no momento).
    data_inicio: AAAA-MM-DD (padrão: hoje). Os posts são distribuídos entre
    hora_inicio e hora_fim, posts_por_dia por dia, com ±7 min aleatórios.
    """
    redes = [r for r in redes if r in PLATFORMS]
    if not redes or not corte_ids:
        raise ValueError(f"Informe cortes e ao menos uma rede entre: {', '.join(PLATFORMS)}")
    clips = {c["id"]: c for c in _rest("GET", "viral_clips", {
        "select": "id,title,description,hook_text,status", "id": f"in.({','.join(corte_ids)})"})}
    prontos = [cid for cid in corte_ids if clips.get(cid, {}).get("status") == "completed"]
    base = datetime.strptime(data_inicio, "%Y-%m-%d") if data_inicio else datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    span = max(hora_fim - hora_inicio, 1)
    slots, day = [], 0
    while len(slots) < len(prontos) and day < 366:
        for k in range(posts_por_dia):
            t = base + timedelta(days=day, minutes=(hora_inicio + span * (k + 0.5) / posts_por_dia) * 60 + random.uniform(-7, 7))
            if t > datetime.now() + timedelta(minutes=2) and len(slots) < len(prontos):
                slots.append(t)
        day += 1
    rows = []
    for cid, when in zip(prontos, slots):
        c = clips[cid]
        for j, rede in enumerate(redes):
            rows.append({
                "clip_id": cid, "platform": rede, "status": "pending", "hashtags": [],
                "caption": c.get("description") or c.get("hook_text") or c.get("title") or "",
                "scheduled_for": (when + timedelta(minutes=4 * j)).astimezone().isoformat(),
            })
    if rows:
        _rest("POST", "scheduled_posts", body=rows)
    return {
        "agendados": len(rows),
        "ignorados_nao_prontos": [cid for cid in corte_ids if cid not in prontos],
        "primeiro": slots[0].isoformat() if slots else None,
        "ultimo": slots[-1].isoformat() if slots else None,
        "acompanhe": f"{PANEL_URL}/publicacoes",
    }


@mcp.tool()
def publicar_agora(corte_id: str, redes: list[str]) -> dict:
    """Publica um corte pronto agora (o worker posta no próximo minuto)."""
    clip = _rest("GET", "viral_clips", {"select": "id,description,hook_text,title,status", "id": f"eq.{corte_id}"})
    if not clip or clip[0]["status"] != "completed":
        raise ValueError("Corte não encontrado ou ainda não está pronto")
    c = clip[0]
    rows = [{
        "clip_id": corte_id, "platform": r, "status": "pending", "hashtags": [],
        "caption": c.get("description") or c.get("hook_text") or c.get("title") or "",
        "scheduled_for": datetime.now().astimezone().isoformat(),
    } for r in redes if r in PLATFORMS]
    _rest("POST", "scheduled_posts", body=rows)
    return {"publicando_em": [r["platform"] for r in rows], "acompanhe": f"{PANEL_URL}/publicacoes"}


@mcp.tool()
def listar_publicacoes(status: str | None = None, limite: int = 30) -> list[dict]:
    """Lista publicações agendadas/feitas. status: pending, publishing, published, failed."""
    params = {"select": "id,platform,status,scheduled_for,published_url,error_log,viral_clips(title)",
              "order": "scheduled_for.asc", "limit": limite}
    if status:
        params["status"] = f"eq.{status}"
    return _rest("GET", "scheduled_posts", params)


@mcp.tool()
def buscar_videos_em_alta(busca: str, plataforma: str = "youtube", limite: int = 20) -> list[dict]:
    """ViceScrap: busca vídeos ordenados por visualizações.
    plataforma: youtube (texto, @canal ou link), tiktok (@perfil, #hashtag),
    instagram (@perfil; precisa da conta conectada)."""
    return _worker("scrap/search", {"query": busca, "platform": plataforma, "limit": limite})["items"]


@mcp.tool()
def importar_para_broll(urls: list[str], categoria: str = "GTA 6") -> dict:
    """Baixa vídeos para a Biblioteca de B-Roll (fundo do Split-Screen e do
    Faceless). Categorias: GTA 6, Subway Surfers, Minecraft, Satisfying, Other."""
    return _worker("scrap/import", {"urls": urls, "category": categoria})


@mcp.tool()
def repostar(urls: list[str], idioma: str = "pt-BR", agendar_por_dia: int | None = 3) -> dict:
    """ViceRepost: reposta vídeos (9:16, legenda traduzida pela IA, crédito ao
    autor). agendar_por_dia: agenda no YouTube Shorts N por dia (None = só gera)."""
    schedule = {"per_day": agendar_por_dia, "from_hour": 12, "to_hour": 21} if agendar_por_dia else None
    return _worker("repost/run", {"urls": urls, "language": idioma, "credit": True, "schedule": schedule})


@mcp.tool()
def montar_pack_broll(buscas: list[str] | None = None, videos_por_busca: int = 6, categoria: str = "GTA 6") -> dict:
    """Pack de vídeos: baixa os mais vistos de cada busca como B-Roll e guarda
    no PC (C:\\ViceScale\\broll_pack). Sem buscas, usa uma lista padrão de GTA 6."""
    return _worker("library/pack", {"queries": buscas, "per_query": videos_por_busca, "category": categoria})


@mcp.tool()
def baixar_para_pc(urls: list[str]) -> dict:
    """Baixa vídeos em MP4 para C:\\ViceScale\\downloads (pasta com a data de hoje)."""
    return _worker("scrap/download", {"urls": urls})


if __name__ == "__main__":
    if not SUPABASE_URL or not ANON_KEY:
        raise SystemExit(f"Não achei as chaves do Supabase em {ROOT / 'apps' / 'web' / '.env.local'}")
    mcp.run()
