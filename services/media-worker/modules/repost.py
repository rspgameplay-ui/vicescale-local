"""ViceRepost: repostagem de vídeos em alta com legenda traduzida por IA e
crédito automático ao autor original.

Fluxo por vídeo: metadados (yt-dlp) -> download -> 9:16 (fundo desfocado se
for horizontal) -> legenda traduzida/adaptada pela IA local + crédito ->
clip pronto no Editor (e, se pedido, agendado).

Repost automático: regras salvas em C:\\ViceScale\\config\\repost_rules.json,
verificadas pelo agendador a cada 2h. Uso pretendido: conteúdo com
permissão do autor; o crédito é sempre incluído.
"""
import json
import os
import subprocess
import uuid
from datetime import datetime, timedelta

import yt_dlp

from modules import viral_brain
from modules.video_composer import TARGET_FPS, TARGET_HEIGHT, TARGET_WIDTH, codec_args

CONFIG_DIR = "/config"
RULES_PATH = os.path.join(CONFIG_DIR, "repost_rules.json")


def fetch_meta(url: str) -> dict:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    return {
        "title": info.get("title") or "",
        "description": info.get("description") or "",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id") or "autor original",
        "uploader_id": info.get("uploader_id") or "",
        "platform": (info.get("extractor_key") or "").replace("Tab", "") or "web",
        "webpage_url": info.get("webpage_url") or url,
        "tags": info.get("tags") or [],
    }


def to_vertical(src: str, out: str, max_seconds: float = 170.0, credit_text: str | None = None) -> float:
    """Vídeo vertical 1080x1920: vertical já ocupa a tela; horizontal entra no
    centro com o próprio vídeo desfocado de fundo (formato padrão de repost).

    `max_seconds` = 170 (mesmo teto SHORT_MAX_OUT do Auto-Clipper): o limite do Short é 3 min e
    com exatamente 180 s o arquivo sai com 180,02 s, que o YouTube Studio mostra como 3:01 e
    publica como vídeo comum, não como Short."""
    graph = (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{TARGET_HEIGHT},boxblur=24:2,eq=brightness=-0.08[b];"
        f"[fg]scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease[f];"
        f"[b][f]overlay=(W-w)/2:(H-h)/2,fps={TARGET_FPS},format=yuv420p[v]"
    )
    if credit_text:
        # Crédito ao autor no canto superior, o vídeo inteiro.
        from modules import subtitle_engine
        ass = os.path.splitext(out)[0] + "_credito.ass"
        subtitle_engine.generate_ass_subtitles([], ass, subtitle_engine.resolve_template({}), None, credit_text=credit_text)
        esc = ass.replace("\\", "/").replace(":", r"\:")
        graph = graph.replace(",format=yuv420p[v]", f",format=yuv420p,ass='{esc}'[v]")
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                           capture_output=True, text=True)
    duration = min(float(probe.stdout.strip() or 0) or max_seconds, max_seconds)
    r = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", src, "-t", f"{duration:.2f}", "-filter_complex", graph,
        "-map", "[v]", "-map", "0:a?", *codec_args(duration), "-c:a", "aac", "-b:a", "160k",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=9", "-movflags", "+faststart", out,
    ], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"FFmpeg (repost) falhou: {r.stderr[-800:]}")
    return duration


def build_caption(meta: dict, language: str = "pt-BR", credit: bool = True) -> dict:
    """Título (<= 50) + legenda traduzida e adaptada pela IA + crédito."""
    original = f"{meta['title']}\n{meta['description']}".strip()[:2500]
    prompt = f"""Você adapta legendas de vídeos curtos para repostagem no idioma {language}.
Texto original do post:
\"\"\"{original}\"\"\"

Tarefas:
- Traduza e adapte para {language} com linguagem natural de redes sociais (não traduza nomes próprios nem "GTA 6").
- "title": título magnético com no máximo 50 caracteres, sem clickbait vazio.
- "description": 1 a 2 frases + CTA sutil + 3 a 5 hashtags relevantes no fim (pode reaproveitar as originais).
Responda ESTRITAMENTE em JSON: {{"title": "...", "description": "..."}}"""
    try:
        data = viral_brain._call_ollama(prompt)
        data = data if isinstance(data, dict) else {}
    except viral_brain.ViralBrainError:
        data = {}
    data = viral_brain.normalize_metadata(
        {"title": data.get("title") or meta["title"], "description": data.get("description") or meta["title"]},
        fallback_text=meta["title"],
    )
    if credit:
        handle = meta["uploader_id"] or meta["uploader"]
        handle = handle if handle.startswith("@") else f"@{handle}"
        data["description"] = f"{data['description']}\n\n🎥 Créditos: {handle} ({meta['platform']}) — {meta['webpage_url']}"[:2200]
    return data


def schedule_slots(count: int, per_day: int, start_date: str | None, from_hour: int, to_hour: int,
                   taken: list[datetime] | None = None) -> list[datetime]:
    """Horários espaçados (N por dia na janela), pulando os já ocupados."""
    import random

    base = datetime.strptime(start_date, "%Y-%m-%d") if start_date else datetime.now().replace(
        hour=0, minute=0, second=0, microsecond=0)
    span = max(to_hour - from_hour, 1)
    busy = {t.strftime("%Y-%m-%d %H") for t in (taken or [])}
    slots: list[datetime] = []
    day = 0
    while len(slots) < count and day < 366:
        for k in range(per_day):
            t = base + timedelta(days=day, minutes=(from_hour + span * (k + 0.5) / per_day) * 60 + random.uniform(-7, 7))
            if t > datetime.now() + timedelta(minutes=3) and t.strftime("%Y-%m-%d %H") not in busy and len(slots) < count:
                slots.append(t)
        day += 1
    return slots


def load_rules() -> list[dict]:
    try:
        with open(RULES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_rules(rules: list[dict]) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = RULES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)
    os.replace(tmp, RULES_PATH)


def new_rule_id() -> str:
    return uuid.uuid4().hex[:10]
