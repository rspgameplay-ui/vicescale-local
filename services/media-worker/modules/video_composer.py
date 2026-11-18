"""Módulo 7: Renderizador Master FFmpeg 1080x1920 @ 60fps.

Constrói pipelines reais de `filter_complex` para os 3 modos de layout:

1. split_screen      -> vídeo principal (metade superior) + B-Roll hipnótico
                         (metade inferior), com legendas .ass centralizadas
                         exatamente na divisória entre os dois vídeos.
2. smart_face_crop    -> vídeo original em tela cheia 9:16, guiado pelas
                         coordenadas dinâmicas do face_tracker.py (Módulo 4).
3. faceless_broll     -> gameplay em tela cheia + narração (voice_cloner.py)
                         + zoom lento + música com sidechaincompress
                         (auto-ducking) + legendas .ass.
"""
import os
import random
import subprocess
from dataclasses import dataclass


def _nvenc_available() -> bool:
    """O FFmpeg lista o NVENC mesmo quando o driver não expõe a biblioteca
    dentro do Docker: testa de verdade codificando um quadro."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1",
             "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=30,
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


NVENC = _nvenc_available()
# Limite de upload do Supabase (plano grátis): 50 MB por arquivo. Mira em 46 MB.
UPLOAD_BUDGET_BYTES = 46 * 1024 * 1024
MAX_VIDEO_KBPS = 6500          # acima dos ~3-5 Mbps que o YouTube entrega nos Shorts: sem perda visível, upload ~30% mais rápido
MIN_VIDEO_KBPS = 700
AUDIO_KBPS = 192


def video_bitrate_kbps(duration_s: float) -> int:
    budget = UPLOAD_BUDGET_BYTES * 8 / 1000 / max(duration_s, 1.0) - AUDIO_KBPS
    return int(max(MIN_VIDEO_KBPS, min(MAX_VIDEO_KBPS, budget * 0.92)))


# Master em QUALIDADE CONSTANTE (é ele que vai para o YouTube). Antes a taxa de bits
# era calculada para o arquivo caber nos 46 MB do Supabase: num vídeo de 7 min isso
# dava < 1 Mbps em 1080p (artefatos). Agora o master sai em CQ ~19-21 com teto na
# taxa recomendada pelo YouTube (8-12 Mbps em 1080p30) e o upload para o Supabase
# leva só uma cópia de prévia comprimida (tasks._fit_upload_size).
MASTER_CQ = 20
MASTER_MAXRATE_KBPS = 12000


def codec_args(duration_s: float) -> list[str]:  # noqa: ARG001 - duração só importava no modo por orçamento
    """Codificador do master: H.264 high, qualidade constante, AQ ligado
    (NVENC na RTX; libx264 CRF sem GPU)."""
    cap = ["-maxrate", f"{MASTER_MAXRATE_KBPS}k", "-bufsize", f"{MASTER_MAXRATE_KBPS * 2}k"]
    if NVENC:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(MASTER_CQ),
                "-b:v", "0", *cap, "-spatial-aq", "1", "-temporal-aq", "1", "-aq-strength", "8",
                "-bf", "3", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(MASTER_CQ - 2), *cap,
            "-profile:v", "high", "-pix_fmt", "yuv420p"]



TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_FPS = 30   # padrão de Shorts/Reels: mais qualidade por MB que 60fps


class RenderError(Exception):
    pass


@dataclass
class RenderResult:
    output_path: str
    duration_s: float


def _run_ffmpeg(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RenderError(f"FFmpeg falhou (cmd: {' '.join(cmd)})\nstderr: {result.stderr[-4000:]}")


def _probe_duration(path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RenderError(f"ffprobe falhou: {result.stderr}")
    return float(result.stdout.strip())


def _random_offset(broll_path: str, needed_s: float) -> float:
    """Ponto de início aleatório no B-Roll, para cada clip mostrar um trecho
    diferente da gameplay (0 se o B-Roll for mais curto que o clip)."""
    try:
        available = _probe_duration(broll_path) - needed_s
    except RenderError:
        return 0.0
    return random.uniform(0, available) if available > 1 else 0.0


def _escape_ass_path(path: str) -> str:
    """Escapa o caminho do arquivo .ass para uso dentro do filtro FFmpeg `ass=`
    (barra invertida e dois-pontos precisam de escape em filtros no Windows/Unix).
    """
    escaped = path.replace("\\", "/").replace(":", "\\:")
    return escaped


PROGRESS_BAR_HEIGHT = 14


def _video_tail(
    label: str, ass_escaped: str, duration_s: float, progress_color: str | None, dynamic=None,
) -> str:
    """Final comum da cadeia de vídeo: queima as legendas .ass, sobrepõe os
    emojis da edição dinâmica (por cima da legenda) e, se o template pedir,
    uma barra de progresso que cresce da esquerda para a direita ao longo do
    clip (desliza com x = -w + w*t/duração)."""
    chain = f"[{label}]ass='{ass_escaped}'[subbed]"
    cur = "subbed"
    if dynamic is not None and dynamic.emoji_overlays:
        from modules import dynamic_editor

        graph, cur = dynamic_editor.overlay_graph(dynamic, cur)
        chain += ";" + graph
    if not progress_color:
        return chain + f";[{cur}]null[final_v]"
    return (
        chain + ";"
        f"color=c={progress_color}:s={TARGET_WIDTH}x{PROGRESS_BAR_HEIGHT}:r={TARGET_FPS}[bar];"
        f"[{cur}][bar]overlay=x='-w+w*t/{duration_s:.3f}':y=H-h:shortest=1[final_v]"
    )


@dataclass
class Polish:
    """Acabamento de retenção aplicado depois da composição do quadro.

    keep         -> intervalos (relativos ao corte) que ficam: corta pausas
                    > 0,3s e hesitações (retention.keep_intervals).
    punch_amount -> zoom punch-in (0.12 = 12%) alternado a cada
                    `punch_period` segundos: quebra de padrão visual.
    master_audio -> denoise + compressão de voz + -14 LUFS.
    """
    keep: list[tuple[float, float]] | None = None
    punch_amount: float = 0.12
    punch_period: float = 4.0
    master_audio: bool = True
    fade_s: float = 0.15
    audio_path: str | None = None   # WAV do audio_master (já cortado, mixado e em -14 LUFS)
    audio_index: int = 1
    dynamic: object | None = None   # dynamic_editor.DynamicPlan (jump cuts, ênfase, grade, ramp...)
    intermediate: bool = False      # saída vai para o pós-processo (cold open/loop): qualidade alta

    def out_duration(self, raw_duration: float) -> float:
        if self.dynamic is not None:
            return self.dynamic.out_len
        return self.out_duration_raw(raw_duration)

    def out_duration_raw(self, raw_duration: float) -> float:
        """Duração só sem os silêncios (antes do speed ramp)."""
        return sum(b - a for a, b in self.keep) if self.keep else raw_duration

    def punch_count(self, raw_duration: float) -> int:
        return int(self.out_duration(raw_duration) // self.punch_period) if self.punch_amount > 0 else 0


# Voz de estúdio: tira chiado de fundo, encorpa a voz e padroniza a
# loudness em -14 LUFS (padrão de TikTok/YouTube/Instagram), pico <= -1.5 dBTP.
AUDIO_MASTER = (
    "highpass=f=70,afftdn=nf=-28:tn=1,"
    "acompressor=threshold=-20dB:ratio=3:attack=5:release=90:makeup=3,"
    "loudnorm=I=-14:TP=-1.5:LRA=9,aresample=48000"
)


def _finish_chain(
    composed_label: str,
    start_time_s: float,
    end_time_s: float,
    polish: Polish | None,
    ass_escaped: str,
    progress_color: str | None,
) -> tuple[str, float]:
    """Do quadro 1080x1920 composto até [final_v]/[final_a]:
    cortes de silêncio (select) -> punch-in -> fade in/out -> legenda ->
    barra de progresso; áudio: trim -> cortes -> master -> micro-fades."""
    raw = end_time_s - start_time_s
    p = polish or Polish(keep=None, punch_amount=0, master_audio=False, fade_s=0)
    out = p.out_duration(raw)
    sel = bool(p.keep)

    # Cortes de fala: trim/atrim por trecho + PTS-STARTPTS + concat (sincronia
    # exata, sem a deriva de select/aselect em trechos longos).
    pre = ""
    v = [f"[{composed_label}]"]
    if sel:
        n = len(p.keep)
        pre = f"[{composed_label}]split={n}" + "".join(f"[ks{i}]" for i in range(n)) + ";"
        pre += "".join(f"[ks{i}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[kt{i}];"
                       for i, (a, b) in enumerate(p.keep))
        pre += "".join(f"[kt{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[kcut];"
        v = ["[kcut]"]
    steps: list[str] = []
    if p.dynamic is not None:
        from modules import dynamic_editor

        steps += dynamic_editor.video_steps(p.dynamic)
    elif p.punch_amount > 0:
        frames = int(p.punch_period * TARGET_FPS)
        steps.append(
            f"zoompan=z='1+{p.punch_amount}*mod(floor(on/{frames}),2)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:"
            f"s={TARGET_WIDTH}x{TARGET_HEIGHT}:fps={TARGET_FPS}"
        )
    if p.fade_s > 0 and p.dynamic is None:   # na edição dinâmica o gancho entra seco (sem fade do preto)
        steps.append(f"fade=t=in:st=0:d={p.fade_s}")
        steps.append(f"fade=t=out:st={max(out - 0.2, 0):.3f}:d=0.2")
    elif p.fade_s > 0 and not p.dynamic.cfg["loop"]:   # com loop, o fim emenda no 1º quadro (sem preto)
        steps.append(f"fade=t=out:st={max(out - 0.2, 0):.3f}:d=0.2")
    video = pre + ((v[0] + ",".join(steps) + "[polished];") if steps else "")
    tail_label = "polished" if steps else (v[0].strip("[]"))

    if p.audio_path:
        audio = f"[{p.audio_index}:a]anull[final_a]"
        return f"{video}{_video_tail(tail_label, ass_escaped, out, progress_color, p.dynamic)};{audio}", out

    a_pre = f"[0:a]atrim=start={start_time_s}:end={end_time_s},asetpts=PTS-STARTPTS"
    if sel:
        n = len(p.keep)
        a_pre += f",asplit={n}" + "".join(f"[as{i}]" for i in range(n)) + ";"
        a_pre += "".join(f"[as{i}]atrim=start={a0:.3f}:end={b0:.3f},asetpts=PTS-STARTPTS[at{i}];"
                         for i, (a0, b0) in enumerate(p.keep))
        a_pre += "".join(f"[at{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[acut];[acut]"
    else:
        a_pre += ","
    a: list[str] = []
    if p.master_audio:
        a.append(AUDIO_MASTER)
    if p.fade_s > 0:
        a += [f"afade=t=in:st=0:d={p.fade_s}", f"afade=t=out:st={max(out - 0.2, 0):.3f}:d=0.2"]
    audio = f"{a_pre}{','.join(a) or 'anull'}[final_a]"

    return f"{video}{_video_tail(tail_label, ass_escaped, out, progress_color)};{audio}", out


def _inputs(main_video_path: str, polish: Polish | None, extra: list[str] | None = None) -> list[str]:
    """Entradas do FFmpeg; o WAV masterizado entra por último e o Polish
    aprende o índice dele."""
    inputs = ["-i", main_video_path, *(extra or [])]
    if polish and polish.audio_path:
        polish.audio_index = inputs.count("-i")
        inputs += ["-i", polish.audio_path]
    if polish and polish.dynamic is not None and polish.dynamic.emoji_overlays:
        from modules import dynamic_editor

        polish.dynamic.overlay_input_index = inputs.count("-i")
        inputs += dynamic_editor.overlay_inputs(polish.dynamic)
    return inputs


def intermediate_codec_args() -> list[str]:
    """Arquivo intermediário (vai ser re-codificado no pós-processo): qualidade
    quase sem perda, sem se preocupar com tamanho."""
    if NVENC:
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "constqp", "-qp", "17", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p"]


def _encode(
    inputs: list[str], filter_complex: str, duration_s: float, output_path: str, polish: "Polish | None" = None,
) -> None:
    codec = intermediate_codec_args() if polish is not None and polish.intermediate else codec_args(duration_s)
    _run_ffmpeg([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", filter_complex,
        "-map", "[final_v]", "-map", "[final_a]",
        "-t", f"{duration_s:.3f}",
        *codec,
        "-r", str(TARGET_FPS),
        "-c:a", "aac", "-b:a", "192k",
        output_path,
    ])


def render_split_screen(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    broll_video_path: str,
    ass_subtitle_path: str,
    output_path: str,
    progress_color: str | None = None,
    polish: Polish | None = None,
) -> RenderResult:
    """Vídeo principal cortado na metade superior (1080x960) + B-Roll
    hipnótico (gameplay de GTA 6 em loop) na metade inferior (1080x960),
    legendas .ass centralizadas na divisória entre os dois vídeos.
    """
    half_height = TARGET_HEIGHT // 2  # 960
    duration_s = end_time_s - start_time_s
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    compose = (
        f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,"
        f"scale={TARGET_WIDTH}:{half_height}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{half_height},fps={TARGET_FPS}[top];"
        # B-Roll já em loop via -stream_loop, começando num ponto aleatório.
        f"[1:v]scale={TARGET_WIDTH}:{half_height}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{half_height},fps={TARGET_FPS},setpts=PTS-STARTPTS,"
        f"trim=duration={duration_s}[bottom];"
        f"[top][bottom]vstack=inputs=2[stacked];"
    )
    extra = ["-stream_loop", "-1", "-ss", f"{_random_offset(broll_video_path, duration_s):.2f}", "-i", broll_video_path]
    inputs = _inputs(main_video_path, polish, extra)
    tail, out = _finish_chain("stacked", start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


PUNCH_IN_S = 0.08    # entrada rápida do punch-in
PUNCH_OUT_S = 0.25   # saída suave


def _region_zoom_filter(width: int, height: int, windows: list[tuple[float, float, float]], anchor_y: float) -> str:
    """zoompan de UMA região do split: punch-in de `factor` (1,12-1,22) em cada janela
    (t0, t1, factor), com entrada de 0,08 s e saída de 0,25 s. `t` = tempo do trecho original."""
    if not windows:
        return "null"
    t = f"(on/{TARGET_FPS})"
    terms = "".join(
        f"+{factor - 1:.3f}*between({t},{t0:.3f},{t1:.3f})"
        f"*min(min(({t}-{t0:.3f})/{PUNCH_IN_S},1),({t1:.3f}-{t})/{PUNCH_OUT_S})"
        for t0, t1, factor in windows
    )
    return (
        f"zoompan=z='1{terms}':x='iw/2-(iw/zoom/2)':y='ih*{anchor_y:.2f}-(ih/zoom)*{anchor_y:.2f}':"
        f"d=1:s={width}x{height}:fps={TARGET_FPS}"
    )


def render_retention_stack(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    ass_subtitle_path: str,
    output_path: str,
    *,
    cam_rect: tuple[int, int, int, int] | None = None,
    game_crop: str | None = None,
    broll_path: str | None = None,
    punch_windows: list[tuple[float, float, str, float]] | None = None,
    cam_ratio: float = 0.40,
    border_px: int = 4,
    progress_color: str | None = None,
    polish: Polish | None = None,
) -> RenderResult:
    """Split da Engenharia de Retenção: FACECAM no topo (40%) e GAMEPLAY embaixo (60%),
    separados só por uma borda de `border_px` (sem tarja central) e com a legenda na linha divisória.

    - `cam_rect` (x, y, w, h): webcam sobreposta ao jogo no vídeo original; `game_crop` é a
      expressão `crop=...` que segue a ação (face_tracker.build_ffmpeg_crop_expression).
    - sem `cam_rect`/`game_crop`: o próprio vídeo é a facecam e `broll_path` é o gameplay (em loop).
    - `punch_windows` (t0, t1, "face"|"game", factor): punch-in por região, em tempo do trecho original.
    """
    if bool(game_crop) == bool(broll_path):
        raise RenderError("render_retention_stack: informe game_crop (jogo no próprio vídeo) OU broll_path")
    top_h = int(TARGET_HEIGHT * cam_ratio) // 2 * 2
    bot_h = TARGET_HEIGHT - top_h
    wins = punch_windows or []
    face_w = [(a, b, f) for a, b, r, f in wins if r == "face"]
    game_w = [(a, b, f) for a, b, r, f in wins if r == "game"]
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    scale_top = (f"scale={TARGET_WIDTH}:{top_h}:force_original_aspect_ratio=increase,"
                 f"crop={TARGET_WIDTH}:{top_h},fps={TARGET_FPS}")
    scale_bot = (f"scale={TARGET_WIDTH}:{bot_h}:force_original_aspect_ratio=increase,"
                 f"crop={TARGET_WIDTH}:{bot_h},fps={TARGET_FPS}")
    trim = f"trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS"
    if game_crop:
        if not cam_rect:
            raise RenderError("render_retention_stack: game_crop exige cam_rect")
        cx, cy, cw, ch = cam_rect
        compose = (
            f"[0:v]{trim},split=2[a][b];"
            f"[a]crop={cw // 2 * 2}:{ch // 2 * 2}:{cx}:{cy},{scale_top}[top0];"
            f"[b]{game_crop},{scale_bot}[bot0];"
        )
        extra: list[str] | None = None
    else:
        compose = (
            f"[0:v]{trim},{scale_top}[top0];"
            f"[1:v]{scale_bot},setpts=PTS-STARTPTS,trim=duration={end_time_s - start_time_s}[bot0];"
        )
        extra = ["-stream_loop", "-1", "-ss", f"{_random_offset(broll_path, end_time_s - start_time_s):.2f}",
                 "-i", broll_path]
    compose += (
        # rosto: âncora no terço superior (não corta testa); jogo: centro
        f"[top0]{_region_zoom_filter(TARGET_WIDTH, top_h, face_w, 0.35)}[top];"
        f"[bot0]{_region_zoom_filter(TARGET_WIDTH, bot_h, game_w, 0.50)}[bot];"
        f"[top][bot]vstack=inputs=2,"
        f"drawbox=x=0:y={top_h - border_px // 2}:w={TARGET_WIDTH}:h={border_px}:color=white@0.9:t=fill[stacked];"
    )
    inputs = _inputs(main_video_path, polish, extra)
    tail, out = _finish_chain("stacked", start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


def render_podcast_split(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    full_crop_expression: str,
    half_crop_expression: str,
    broll_track_path: str,
    states: list[tuple[float, float, str]],
    ass_subtitle_path: str,
    output_path: str,
    progress_color: str | None = None,
    polish: Polish | None = None,
    watermark: str | None = None,
    punch_windows: list[tuple[float, float]] | None = None,
) -> RenderResult:
    """Estilo dos cortes de podcast de GTA (referências do usuário): locutor
    em cima + B-roll contextual embaixo, alternando com locutor em tela cheia
    e B-roll em tela cheia a cada ~1,5-2s, legenda na emenda. Um único passe:
    as três composições saem do mesmo decode e trocam por `overlay enable`.
    `states` em tempo do corte original (antes do corte de silêncios)."""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    half = TARGET_HEIGHT // 2
    split_win = [(a, b) for a, b, s in states if s == "split"]
    broll_win = [(a, b) for a, b, s in states if s == "broll"]
    compose = (
        f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,split=2[ps_a][ps_b];"
        f"[ps_a]{full_crop_expression},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos,fps={TARGET_FPS}[sp_full0];"
        # punch-in 100% <-> 114% em planos alternados do locutor (variedade sem efeito brega)
        + (f"[sp_full0]split=2[pf_a][pf_b];[pf_b]crop=iw/1.14:ih/1.14,scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos[pf_t];"
           f"[pf_a][pf_t]overlay=0:0:enable='{_enable(punch_windows)}'[sp_full];"
           if punch_windows else "[sp_full0]null[sp_full];") +
        f"[ps_b]{half_crop_expression},scale={TARGET_WIDTH}:{half}:flags=lanczos,fps={TARGET_FPS}[sp_half];"
        f"[1:v]fps={TARGET_FPS},setpts=PTS-STARTPTS,split=2[br_full][br_x];"
        f"[br_x]crop={TARGET_WIDTH}:{half}:0:{(TARGET_HEIGHT - half) // 2}[br_half];"
        f"[sp_half][br_half]vstack=inputs=2[split_v];"
    )
    label = "sp_full"
    if split_win:
        compose += f"[{label}][split_v]overlay=0:0:enable='{_enable(split_win)}'[ps_s];"
        label = "ps_s"
    else:
        compose += "[split_v]nullsink;"
    if broll_win:
        compose += f"[{label}][br_full]overlay=0:0:enable='{_enable(broll_win)}'[ps_b2];"
        label = "ps_b2"
    else:
        compose += "[br_full]nullsink;"
    if watermark:
        text = watermark.replace("'", "").replace(":", "\\:")
        compose += (f"[{label}]drawtext=fontfile=/usr/share/fonts/truetype/vicescale/Montserrat-ExtraBold.ttf:"
                    f"text='{text}':x=40:y=60:fontsize=38:fontcolor=white@0.85:borderw=3:bordercolor=black@0.6[ps_w];")
        label = "ps_w"
    compose += f"[{label}]null[pre_v];"
    extra = ["-i", broll_track_path]
    inputs = _inputs(main_video_path, polish, extra)
    tail, out = _finish_chain("pre_v", start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


def render_dark_tech(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    window_crop_expression: str,
    broll_track_path: str,
    states: list[tuple[float, float, str]],
    punch_windows: list[tuple[float, float]],
    layers,
    ass_subtitle_path: str,
    output_path: str,
    progress_color: str | None = None,
    polish: Polish | None = None,
) -> RenderResult:
    """Estética Dark Tech / Builder (skill motion-video-builder), num único passe:

    - fundo grafite com grade + blocos modulares + título/badges (PNG do Playwright);
    - janela principal 960x960 com cantos arredondados (máscara): locutor, com
      punch-in alternado 100% <-> 114% (`punch_windows`), ou B-roll;
    - PIP 360x360 no canto da janela: B-roll durante "split", locutor durante "broll";
    - moldura/cantos verdes e seta curva por cima (PNG transparente).

    Estados (tempo do corte original): face = só locutor; split = locutor + PIP
    de B-roll; broll = B-roll na janela + PIP do locutor.
    """
    from modules import dark_tech as dt

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    raw = end_time_s - start_time_s
    mx, my, mw, mh = dt.MAIN
    px, py, pw, ph = dt.PIP
    broll_win = [(a, b) for a, b, s in states if s == "broll"]
    pip_win = [(a, b) for a, b, s in states if s in ("split", "broll")]

    def on(win: list[tuple[float, float]]) -> str:
        return _enable(win) if win else "0"

    compose = (
        f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,{window_crop_expression},"
        f"scale={mw}:{mh}:flags=lanczos,fps={TARGET_FPS},setsar=1,split=3[fa][fb][fp];"
        f"[fb]crop=iw/1.14:ih/1.14,scale={mw}:{mh}:flags=lanczos,setsar=1[fbt];"
        f"[fa][fbt]overlay=0:0:enable='{on(punch_windows)}'[face_main];"
        f"[fp]scale={pw}:{ph}:flags=lanczos,setsar=1[face_pip];"
        f"[1:v]fps={TARGET_FPS},setpts=PTS-STARTPTS,split=2[b1][b2];"
        f"[b1]scale={mw}:{mh}:force_original_aspect_ratio=increase:flags=lanczos,crop={mw}:{mh},setsar=1[broll_main];"
        f"[b2]scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=lanczos,crop={pw}:{ph},setsar=1[broll_pip];"
        f"[face_main][broll_main]overlay=0:0:enable='{on(broll_win)}'[win_c];"
        f"[4:v]format=gray,fps={TARGET_FPS}[m_main];[win_c][m_main]alphamerge[win_a];"
        f"[broll_pip][face_pip]overlay=0:0:enable='{on(broll_win)}'[pip_c];"
        f"[5:v]format=gray,fps={TARGET_FPS}[m_pip];[pip_c][m_pip]alphamerge[pip_a];"
        f"[2:v]fps={TARGET_FPS},format=yuv420p[bg];"
        f"[bg][win_a]overlay={mx}:{my}:shortest=1[s1];"
        f"[s1][3:v]overlay=0:0[s2];"
        f"[s2][pip_a]overlay={px}:{py}:enable='{on(pip_win)}'[s3];"
        f"[s3][6:v]overlay=0:0:enable='{on(pip_win)}',format=yuv420p[pre_v];"
    )
    still = ["-loop", "1", "-framerate", str(TARGET_FPS), "-t", f"{raw + 0.5:.3f}", "-i"]
    extra = [
        "-i", broll_track_path,
        *still, layers.bg, *still, layers.fg, *still, layers.mask_main, *still, layers.mask_pip,
        *still, layers.pip_frame,
    ]
    inputs = _inputs(main_video_path, polish, extra)
    tail, out = _finish_chain("pre_v", start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


def render_smart_face_crop(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    ffmpeg_crop_expression: str,
    ass_subtitle_path: str,
    output_path: str,
    progress_color: str | None = None,
    polish: Polish | None = None,
    zoom_windows: list[tuple[float, float, str]] | None = None,
    zoom_y: float = 0.5,
    fit_aspect: float | None = None,
) -> RenderResult:
    """Vídeo original em tela cheia vertical (1080x1920), guiado pela
    expressão de crop dinâmico (rosto do locutor ou região ativa da tela)
    + legendas .ass.

    `fit_aspect` (largura/altura do crop, > 9/16): enquadramento aberto — o
    quadro largo entra inteiro, um pouco acima do centro, sobre o mesmo vídeo
    ampliado e desfocado (rosto menor, com ombros e respiro; a legenda fica
    na faixa de baixo, fora do rosto).
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    # `ffmpeg_crop_expression` vem de face_tracker.build_ffmpeg_crop_expression().
    if fit_aspect and fit_aspect > TARGET_WIDTH / TARGET_HEIGHT + 0.01:
        fg_h = int(TARGET_WIDTH / fit_aspect) // 2 * 2
        top = int((TARGET_HEIGHT - fg_h) * 0.40) // 2 * 2
        compose = (
            f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,"
            f"{ffmpeg_crop_expression},fps={TARGET_FPS},split=2[fit_a][fit_b];"
            f"[fit_a]scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_WIDTH}:{TARGET_HEIGHT},gblur=sigma=28,eq=brightness=-0.12:saturation=0.85[fit_bg];"
            f"[fit_b]scale={TARGET_WIDTH}:{fg_h}:flags=lanczos[fit_fg];"
            f"[fit_bg][fit_fg]overlay=0:{top}"
        )
    else:
        compose = (
            f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,"
            f"{ffmpeg_crop_expression},"
            f"scale={TARGET_WIDTH}:{TARGET_HEIGHT},fps={TARGET_FPS}"
        )
    label = "pre_v"
    close = [(a, b) for a, b, k in (zoom_windows or []) if k == "close"]
    detail = [(a, b) for a, b, k in (zoom_windows or []) if k == "detail"]
    if close or detail:
        # Hard-cut pacing sem webcam sobreposta: alterna o quadro normal com
        # zoom no detalhe (tela) ou close-up com shake (rosto), em cortes secos.
        compose += f",split={1 + bool(close) + bool(detail)}[pre_v]" + ("[zc]" if close else "") + ("[zd]" if detail else "") + ";"
        if detail:
            compose += f"[zd]{_zoom_filter(ZOOM_DETAIL, zoom_y, shake=False)}[detail];"
            compose += f"[{label}][detail]overlay=0:0:enable='{_enable(detail)}'[v_detail];"
            label = "v_detail"
        if close:
            compose += f"[zc]{_zoom_filter(ZOOM_CLOSE, 0.3, shake=True)}[close];"
            compose += f"[{label}][close]overlay=0:0:enable='{_enable(close)}'[v_close];"
            label = "v_close"
    else:
        compose += "[pre_v];"
    inputs = _inputs(main_video_path, polish)
    tail, out = _finish_chain(label, start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


SCREEN_PANEL_HEIGHT = 1260               # tela/código: 2/3 de cima, onde o olho lê
WEBCAM_PANEL_HEIGHT = TARGET_HEIGHT - SCREEN_PANEL_HEIGHT  # 660: webcam embaixo


ZOOM_DETAIL = 1.25      # zoom no detalhe da ação (25%)
ZOOM_CLOSE = 1.12       # close-up no rosto (12%: ainda mostra os ombros)
SHAKE = ("", "")   # camera shake desligado: no vídeo final parecia tremedeira


def _zoom_filter(factor: float, y_bias: float, shake: bool) -> str:
    """Crop de zoom sobre um quadro 1080x1920 já composto, voltando a 1080x1920.
    y_bias posiciona o zoom na altura onde a ação acontece."""
    ow, oh = int(TARGET_WIDTH / factor) // 2 * 2, int(TARGET_HEIGHT / factor) // 2 * 2
    x = str((TARGET_WIDTH - ow) // 2)
    y = str(int((TARGET_HEIGHT - oh) * min(max(y_bias, 0.0), 1.0)))
    if shake:
        x = "'min(max(" + x + SHAKE[0] + ",0)," + str(TARGET_WIDTH - ow) + ")'"
        y = "'min(max(" + y + SHAKE[1] + ",0)," + str(TARGET_HEIGHT - oh) + ")'"
    return f"crop={ow}:{oh}:{x}:{y},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos"


def _enable(windows: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in windows)


def render_screen_with_webcam(
    main_video_path: str,
    start_time_s: float,
    end_time_s: float,
    panel_crop_expression: str,
    full_crop_expression: str,
    webcam_rect: tuple[int, int, int, int],
    ass_subtitle_path: str,
    output_path: str,
    progress_color: str | None = None,
    polish: Polish | None = None,
    states: list[tuple[float, float, str]] | None = None,
    hybrid_style: str = "stack",
    pip_position: tuple[int, int] = (660, 360),
    zoom_y: float = 0.5,
) -> RenderResult:
    """Vídeo com webcam sobreposta, dirigido em 3 estados (de retention.direct_scene):

    - "full"   -> tela cheia 9:16 seguindo a ação, webcam OCULTA;
    - "face"   -> close no rosto em tela cheia (reação, hook, conclusão);
    - "hybrid" -> tela + webcam: empilhado (tutorial: tela 1080x1260 em cima,
                  webcam 1080x660 embaixo) ou PiP numa zona morta do HUD (gameplay).
    """
    cx, cy, cw, ch = webcam_rect
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    states = states or [(0.0, end_time_s - start_time_s, "hybrid")]

    def enable(kind: str) -> str:
        wins = [(a, b) for a, b, s in states if s == kind]
        return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in wins)

    pip_w, pip_h = 380, int(380 * ch / max(cw, 1)) // 2 * 2
    fw = min(cw, int(ch * 9 / 16)) // 2 * 2
    fx = cx + (cw - fw) // 2
    if {s for _, _, s in states} & {"face_close", "clean_zoom", "clean", "hook"}:
        return _render_paced_webcam(
            main_video_path, start_time_s, end_time_s, full_crop_expression, (fx, cy, fw, ch),
            ass_subtitle_path, output_path, progress_color, polish, states, zoom_y, cam_rect=webcam_rect,
        )
    trim = f"[0:v]trim=start={start_time_s}:end={end_time_s},setpts=PTS-STARTPTS,split=4[a][b][c][d];"
    full = f"[a]{full_crop_expression},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos,fps={TARGET_FPS},split=2[full][fullbase];"
    face = f"[d]crop={fw}:{ch}:{fx}:{cy},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos,fps={TARGET_FPS}[face];"
    if hybrid_style == "pip":
        hybrid = (
            f"[b]nullsink;"
            f"[c]crop={cw}:{ch}:{cx}:{cy},scale={pip_w}:{pip_h},fps={TARGET_FPS},"
            f"pad={pip_w + 8}:{pip_h + 8}:4:4:color=0xEC4899[pip];"
            f"[fullbase][pip]overlay={pip_position[0]}:{pip_position[1]}[hyb];"
        )
    else:
        hybrid = (
            f"[fullbase]nullsink;"
            f"[b]{panel_crop_expression},scale={TARGET_WIDTH}:{SCREEN_PANEL_HEIGHT}:flags=lanczos,fps={TARGET_FPS}[top];"
            f"[c]crop={cw}:{ch}:{cx}:{cy},"
            f"scale={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT},fps={TARGET_FPS}[bottom];"
            f"[top][bottom]vstack=inputs=2[hyb];"
        )
    compose = trim + full + face + hybrid
    label = "hyb"
    for kind, src in (("full", "full"), ("face", "face")):
        expr = enable(kind)
        if expr:
            compose += f"[{label}][{src}]overlay=0:0:enable='{expr}'[{kind}_on];"
            label = f"{kind}_on"
        else:
            compose += f"[{src}]nullsink;"

    inputs = _inputs(main_video_path, polish)
    tail, out = _finish_chain(label, start_time_s, end_time_s, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, compose + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


def _render_paced_webcam(
    src: str, start: float, end: float, full_crop_expression: str, face_rect: tuple[int, int, int, int],
    ass_subtitle_path: str, output_path: str, progress_color: str | None, polish: "Polish | None",
    states: list[tuple[float, float, str]], zoom_y: float, cam_rect: tuple[int, int, int, int] | None = None,
) -> RenderResult:
    """Hard-Cut Pacing com webcam sobreposta. Base = tela 100% limpa (webcam
    oculta, a voz segue por cima); em cortes secos entram: zoom no detalhe da
    ação, webcam em tela cheia (hook / começo de frase) e close-up com shake
    (punchlines e reações). `states` vem em tempo do corte original."""
    fx, fy, fw, fh = face_rect
    groups = {"zoom": ("clean_zoom",), "face": ("face", "hook"), "close": ("face_close",), "split": ("split",)}
    win = {k: [(a, b) for a, b, s in states if s in v] for k, v in groups.items()}
    n = 1 + bool(win["face"]) + bool(win["close"]) + bool(win["split"])
    g = f"[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,split={n}" + "".join(f"[s{i}]" for i in range(n)) + ";"
    g += f"[s0]{full_crop_expression},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos,fps={TARGET_FPS}"
    outs = 1 + bool(win["zoom"]) + bool(win["split"])
    g += f",split={outs}[base]" + ("[zsrc]" if win["zoom"] else "") + ("[gtop]" if win["split"] else "") + ";" if outs > 1 else "[base];"
    label, idx = "base", 1
    if win["split"]:
        # Metade/metade: centro da tela cheia em cima, webcam (rosto) embaixo.
        half = TARGET_HEIGHT // 2
        rx, ry, rw, rh = cam_rect or face_rect          # webcam inteira na metade de baixo
        cw2, ch2 = rw // 2 * 2, rh // 2 * 2
        g += (f"[gtop]crop={TARGET_WIDTH}:{half}:0:{(TARGET_HEIGHT - half) // 2}[stop];"
              f"[s{n - 1}]crop={cw2}:{ch2}:{rx}:{ry},scale={TARGET_WIDTH}:{half}:force_original_aspect_ratio=increase,"
              f"crop={TARGET_WIDTH}:{half},fps={TARGET_FPS}[sbot];"
              f"[stop][sbot]vstack=inputs=2[splitv];"
              f"[{label}][splitv]overlay=0:0:enable='{_enable(win['split'])}'[v_split];")
        label = "v_split"
    if win["zoom"]:
        g += f"[zsrc]{_zoom_filter(ZOOM_DETAIL, zoom_y, shake=False)}[zoom];"
        g += f"[{label}][zoom]overlay=0:0:enable='{_enable(win['zoom'])}'[v_zoom];"
        label = "v_zoom"
    for key, factor, shake in (("face", 1.0, False), ("close", ZOOM_CLOSE, True)):
        if not win[key]:
            continue
        cw2, ch2 = int(fw / factor) // 2 * 2, int(fh / factor) // 2 * 2
        cx2, cy2 = fx + (fw - cw2) // 2, fy + int((fh - ch2) * 0.3)
        x, y = str(cx2), str(cy2)
        if shake:
            x = "'min(max(" + str(cx2) + SHAKE[0] + f",{fx}),{fx + fw - cw2})'"
            y = "'min(max(" + str(cy2) + SHAKE[1] + f",{fy}),{fy + fh - ch2})'"
        g += (f"[s{idx}]crop={cw2}:{ch2}:{x}:{y},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=lanczos,"
              f"fps={TARGET_FPS}[{key}];[{label}][{key}]overlay=0:0:enable='{_enable(win[key])}'[v_{key}];")
        label, idx = f"v_{key}", idx + 1

    inputs = _inputs(src, polish)
    tail, out = _finish_chain(label, start, end, polish, _escape_ass_path(ass_subtitle_path), progress_color)
    _encode(inputs, g + tail, out, output_path, polish)
    return RenderResult(output_path=output_path, duration_s=out)


def concat_with_crossfade(segment_paths: list[str], output_path: str, fade_s: float = 0.35) -> RenderResult:
    """Junta os blocos do Modo Vídeo Longo com transição suave (xfade de
    vídeo + acrossfade de áudio) entre cada bloco. Todos os segmentos já
    saem do mesmo pipeline (1080x1920 @ 60fps, AAC), então o xfade é seguro.
    """
    if len(segment_paths) == 1:
        os.replace(segment_paths[0], output_path)
        return RenderResult(output_path, _probe_duration(output_path))

    durations = [_probe_duration(p) for p in segment_paths]
    inputs: list[str] = []
    for p in segment_paths:
        inputs += ["-i", p]

    parts: list[str] = []
    v_prev, a_prev, offset = "0:v", "0:a", 0.0
    for i in range(1, len(segment_paths)):
        offset += durations[i - 1] - fade_s
        v_out, a_out = f"v{i}", f"a{i}"
        parts.append(f"[{v_prev}][{i}:v]xfade=transition=fade:duration={fade_s}:offset={offset:.3f}[{v_out}]")
        parts.append(f"[{a_prev}][{i}:a]acrossfade=d={fade_s}[{a_out}]")
        v_prev, a_prev = v_out, a_out

    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(parts),
        "-map", f"[{v_prev}]", "-map", f"[{a_prev}]",
        *codec_args(sum(durations) - fade_s * (len(segment_paths) - 1)),
        "-r", str(TARGET_FPS),
        "-c:a", "aac", "-b:a", "192k",
        output_path,
    ]
    _run_ffmpeg(cmd)
    return RenderResult(output_path, _probe_duration(output_path))


def render_faceless_broll(
    broll_video_path: str,
    narration_audio_path: str,
    ass_subtitle_path: str,
    output_path: str,
    music_path: str | None = None,
    zoom_speed: float = 0.0006,
    progress_color: str | None = None,
) -> RenderResult:
    """Gameplay em tela cheia vertical + narração (voice_cloner.py) + efeito
    de zoom lento (Ken Burns) + música de fundo com `sidechaincompress`
    (auto-ducking: abaixa o volume da música automaticamente quando a voz
    fala) + legendas .ass.
    """
    duration_s = _probe_duration(narration_audio_path)
    ass_escaped = _escape_ass_path(ass_subtitle_path)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # Zoom lento (Ken Burns) sobre o vídeo EM MOVIMENTO: d=1 gera exatamente
    # um frame de saída por frame de entrada e o zoom cresce com `on` (índice
    # do frame de saída). Com d>1 o zoompan congelaria cada frame de entrada.
    video_filter = (
        f"[0:v]fps={TARGET_FPS},"
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{TARGET_HEIGHT},setpts=PTS-STARTPTS,"
        f"zoompan=z='min(1+{zoom_speed}*on,1.25)':d=1:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={TARGET_WIDTH}x{TARGET_HEIGHT}:fps={TARGET_FPS}[pre_v];"
        f"{_video_tail('pre_v', ass_escaped, duration_s, progress_color)}"
    )
    broll_offset = f"{_random_offset(broll_video_path, duration_s):.2f}"

    if music_path:
        # Narração (voz) é o input 1, música de fundo é o input 2.
        # sidechaincompress usa a voz como gatilho para comprimir (abaixar) a música.
        audio_filter = (
            "[2:a]volume=0.35[music_quiet];"
            "[music_quiet][1:a]sidechaincompress="
            "threshold=0.05:ratio=8:attack=20:release=400:makeup=1[music_ducked];"
            "[1:a][music_ducked]amix=inputs=2:duration=first:dropout_transition=2[final_a]"
        )
        inputs = [
            "-stream_loop", "-1", "-ss", broll_offset, "-i", broll_video_path,
            "-i", narration_audio_path,
            "-stream_loop", "-1", "-i", music_path,
        ]
        filter_complex = f"{video_filter};{audio_filter}"
        audio_map = "[final_a]"
    else:
        inputs = [
            "-stream_loop", "-1", "-ss", broll_offset, "-i", broll_video_path,
            "-i", narration_audio_path,
        ]
        filter_complex = video_filter
        audio_map = "1:a"

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[final_v]",
        "-map", audio_map,
        "-t", str(duration_s),
        *codec_args(duration_s),
        "-r", str(TARGET_FPS),
        "-c:a", "aac", "-b:a", "192k",
        output_path,
    ]
    _run_ffmpeg(cmd)
    return RenderResult(output_path=output_path, duration_s=duration_s)


def compose_clip(
    layout_mode: str,
    output_path: str,
    ass_subtitle_path: str,
    main_video_path: str | None = None,
    start_time_s: float | None = None,
    end_time_s: float | None = None,
    broll_video_path: str | None = None,
    ffmpeg_crop_expression: str | None = None,
    narration_audio_path: str | None = None,
    music_path: str | None = None,
) -> RenderResult:
    """Dispatcher único usado pelo tasks.py para acionar o pipeline FFmpeg
    correto com base no `layout_mode` do clip (`viral_clips.layout_mode`).
    """
    if layout_mode == "split_screen":
        if not (main_video_path and start_time_s is not None and end_time_s is not None and broll_video_path):
            raise RenderError("split_screen requer main_video_path, start/end_time_s e broll_video_path")
        return render_split_screen(
            main_video_path, start_time_s, end_time_s, broll_video_path, ass_subtitle_path, output_path
        )

    if layout_mode == "smart_face_crop":
        if not (main_video_path and start_time_s is not None and end_time_s is not None and ffmpeg_crop_expression):
            raise RenderError("smart_face_crop requer main_video_path, start/end_time_s e ffmpeg_crop_expression")
        return render_smart_face_crop(
            main_video_path, start_time_s, end_time_s, ffmpeg_crop_expression, ass_subtitle_path, output_path
        )

    if layout_mode == "faceless_broll":
        if not (broll_video_path and narration_audio_path):
            raise RenderError("faceless_broll requer broll_video_path e narration_audio_path")
        return render_faceless_broll(
            broll_video_path, narration_audio_path, ass_subtitle_path, output_path, music_path=music_path
        )

    raise RenderError(f"layout_mode desconhecido: {layout_mode}")
