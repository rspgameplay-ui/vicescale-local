"""Modo Vídeos Longos em 16:9 (1920x1080), rápido.

O vídeo de origem já é horizontal: sem face tracking, sem reframe, sem
zoompan. UM passe de FFmpeg para o vídeo inteiro:
  trechos escolhidos (select de intervalos, já sem silêncios/vinhetas/tela
  preta) -> scale/pad 1920x1080 -> legenda horizontal (2 linhas, terço
  inferior, sem animação por palavra) -> NVENC p4, decodificação na GPU.
O áudio é masterizado UMA vez (Demucs uma vez no span inteiro, mesmo
critério de copyright dos Shorts: música detectada = só voz).
"""
import os
import subprocess
import time

from modules import audio_master, retention, video_composer

W, H, FPS = 1920, 1080, 30
LINE_WORDS = 7            # palavras por linha de legenda
MAX_LINE_S = 3.2


def _ts(t: float) -> str:
    t = max(t, 0.0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}.{int(t * 100 % 100):02d}"


def write_ass(words_out: list[dict], path: str, font: str = "Montserrat ExtraBold") -> str:
    """Legenda estilo YouTube horizontal: blocos de até 2 linhas, branco com
    contorno, no terço inferior. Sem pop palavra a palavra (rápido e limpo)."""
    lines: list[tuple[float, float, str]] = []
    cur: list[dict] = []
    for w in words_out:
        cur.append(w)
        dur = cur[-1]["end_ms"] / 1000 - cur[0]["start_ms"] / 1000
        if len(cur) >= LINE_WORDS or dur >= MAX_LINE_S or w["word"].rstrip().endswith((".", "!", "?")):
            lines.append((cur[0]["start_ms"] / 1000, cur[-1]["end_ms"] / 1000, " ".join(x["word"].strip() for x in cur)))
            cur = []
    if cur:
        lines.append((cur[0]["start_ms"] / 1000, cur[-1]["end_ms"] / 1000, " ".join(x["word"].strip() for x in cur)))
    # junta 2 linhas seguidas num bloco (2 linhas na tela)
    events = []
    for k in range(0, len(lines), 2):
        pair = lines[k:k + 2]
        a, b = pair[0][0], pair[-1][1]
        nxt = lines[k + 2][0] if k + 2 < len(lines) else b + 0.6
        events.append((a, min(b + 0.25, nxt), "\\N".join(t for _, _, t in pair)))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},58,&H00FFFFFF,&H000000FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,4,2,2,160,160,70,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(head)
        for a, b, text in events:
            text = text.replace("{", "(").replace("}", ")")
            f.write(f"Dialogue: 0,{_ts(a)},{_ts(b)},Default,,0,0,0,,{text}\n")
    return path


def _codec(duration_s: float) -> list[str]:
    # Master em qualidade constante (o mesmo do short): é ele que vai para o YouTube.
    # Antes: taxa calculada para caber em 46 MB -> < 1 Mbps num vídeo de 7 min.
    return video_composer.codec_args(duration_s)


def render(
    src: str,
    words_json: list[dict],
    segments: list[tuple[float, float]],
    out_path: str,
    work_dir: str,
    title: str = "",
) -> dict:
    """Renderiza o vídeo longo 16:9. `segments` em tempo absoluto da origem.
    Retorna dados para o mapa de retenção + tempos de cada etapa."""
    os.makedirs(work_dir, exist_ok=True)
    timings: dict[str, float] = {}
    t0 = time.time()
    span_a = min(a for a, _ in segments)
    span_b = max(b for _, b in segments)

    # 1) o que fica: fala de cada bloco, sem pausas, sem vinheta/tela preta
    keep: list[tuple[float, float]] = []
    junk_total = 0
    for a, b in sorted(segments):
        k = retention.keep_intervals(words_json, a, b, max_pause=0.35, pad=0.12)
        junk = retention.junk_intervals(src, a, b, words_json)
        junk_total += len(junk)
        if junk:
            cleaned = retention.subtract_intervals(k, junk)
            if retention.kept_duration(cleaned) >= retention.kept_duration(k) * 0.5:
                k = cleaned
        keep += [(a + x - span_a, a + y - span_a) for x, y in k]       # relativo ao span
    keep = [(round(x, 3), round(y, 3)) for x, y in keep if y - x > 0.08]
    out_len = retention.kept_duration(keep)
    timings["plan_s"] = round(time.time() - t0, 1)

    # 2) áudio: Demucs uma vez no span inteiro + copyright + cortes com micro-fade
    t1 = time.time()
    stems_cache = os.path.join(work_dir, f"stems_{span_a:.1f}_{span_b:.1f}.npz")
    audio = audio_master.master_clip_audio(src, span_a, span_b, keep, os.path.join(work_dir, "audio"),
                                           stems_cache=stems_cache, sample_check=True)
    timings["audio_s"] = round(time.time() - t1, 1)

    # 3) legenda na linha do tempo final
    words_rel = [{**w, "start_ms": w["start_ms"] - int(span_a * 1000), "end_ms": w["end_ms"] - int(span_a * 1000)}
                 for w in words_json if span_a * 1000 <= w["start_ms"] < span_b * 1000]
    words_out = retention.remap_words(words_rel, keep)
    ass = write_ass(words_out, os.path.join(work_dir, "long.ass"))

    # 4) vídeo: UM passe (select + scale/pad + legenda) + NVENC
    t2 = time.time()
    sel = retention.select_expr(keep)
    sel_file = os.path.join(work_dir, "select.txt")
    vf = (f"select='{sel}',setpts=N/FRAME_RATE/TB,fps={FPS},"
          f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=bicubic,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,"
          f"subtitles='{ass.replace(':', chr(92) + ':')}'")
    with open(sel_file, "w", encoding="utf-8") as f:
        f.write(f"[0:v]{vf}[v]")
    hw = ["-hwaccel", "cuda"] if video_composer.NVENC else []
    cmd = ["ffmpeg", "-y", "-v", "error", *hw, "-ss", f"{span_a:.3f}", "-to", f"{span_b:.3f}", "-i", src,
           "-i", audio.path, "-filter_complex_script", sel_file, "-map", "[v]", "-map", "1:a",
           *_codec(out_len), "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 and hw:
        # decodificação CUDA indisponível para esse codec: refaz no CPU
        cmd = [c for c in cmd if c not in hw]
        r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"Render do vídeo longo falhou: {r.stderr[-2000:]}")
    timings["video_s"] = round(time.time() - t2, 1)
    timings["total_s"] = round(time.time() - t0, 1)
    return {
        "duration_out": round(out_len, 2),
        "words_out": words_out,
        "timeline": [{"t": 0.0, "view": "Horizontal 16:9"}],
        "silence_removed_s": round((span_b - span_a) - out_len, 1),
        "interrupts": len(keep) - 1,
        "edit_log": [f"{len(segments)} blocos, {len(keep)} trechos de fala, {junk_total} vinhetas/telas pretas removidas"],
        "ducking": [{"start": a, "end": b} for a, b in audio.ducking],
        "voice_separated": audio.separated,
        "copyright": {"risk_pct": audio.music_risk_pct, "reason": audio.music_risk_reason,
                      "risky": audio.music_risky, "music_removed": audio.music_removed},
        "master_audio": audio.path,
        "timings": timings,
    }


def thumbnail(src: str, at_s: float, title: str, out_path: str) -> str:
    """Thumbnail 1280x720: quadro do vídeo + título grande com contorno."""
    font = "/usr/share/fonts/truetype/vicescale/Anton-Regular.ttf"
    if not os.path.exists(font):
        font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    title = " ".join(w for w in str(title or "").split() if not w.startswith("#"))
    text = title.upper().replace("'", "").replace(":", "\\:").replace("%", "\\%")[:60]
    words = text.split()
    half = (len(words) + 1) // 2
    l1, l2 = " ".join(words[:half]), " ".join(words[half:])
    draw = (f"drawtext=fontfile={font}:text='{l1}':fontsize=92:fontcolor=white:borderw=8:bordercolor=black:"
            f"x=(w-text_w)/2:y=h-250,drawtext=fontfile={font}:text='{l2}':fontsize=92:fontcolor=#FFD400:"
            f"borderw=8:bordercolor=black:x=(w-text_w)/2:y=h-140") if text else "null"
    # `thumbnail` escolhe o quadro mais representativo de 8s (nunca o preto da vinheta)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(at_s, 8.0):.2f}", "-t", "8", "-i", src, "-frames:v", "1",
                    "-vf", f"thumbnail=120,scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
                           f"eq=saturation=1.15:contrast=1.08,{draw}",
                    "-q:v", "3", out_path], check=True)
    return out_path
