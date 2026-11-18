"""Tasks Celery que orquestram o pipeline de vídeo ponta a ponta:
download -> transcrição -> IA -> (voz) -> legendas -> render FFmpeg ->
thumbnail -> upload no Storage -> webhook `completed`.

Auto-Clipper é um *Multiplicador*: um vídeo longo vira N clips, cada um com
seu próprio registro em `viral_clips` (aparece na UI via Realtime) e seu
próprio render, isolado — a falha de um corte não derruba os outros.
"""
import os
import subprocess

from celery_app import celery_app
from config import settings
from modules import (
    downloader,
    audio_master,
    broll_library,
    long_horizontal,
    dynamic_editor,
    face_tracker,
    gpu_lifecycle,
    hardsubs,
    retention,
    subtitle_engine,
    thumbnail_and_publisher,
    transcriber,
    video_composer,
    viral_brain,
    voice_cloner,
)
import control_link
import supabase_client
# O container roda em UTC: o pacote mostra os horários de Brasília (YouTube Studio do usuário).
from zoneinfo import ZoneInfo as _ZoneInfo
_BRT = _ZoneInfo("America/Sao_Paulo")
from webhook_client import report_progress

RENDERED_CLIPS_BUCKET = "rendered_clips"
THUMBNAILS_BUCKET = "thumbnails"
B_ROLLS_BUCKET = "b_rolls"
MAX_CLIPS_LIMIT = 8
PACK_DIR = "/broll_pack"              # C:\ViceScale\broll_pack no seu PC
DOWNLOADS_DIR = "/downloads"          # C:\ViceScale\downloads no seu PC
LOCAL_PACK_PREFIX = "local:"
MAX_VARIATIONS = 20
NO_SPEECH_MAX_S = 120.0   # vídeo sem fala até 2 min vira um corte inteiro

# Análise de cena e áudio masterizado por trecho: o Multiplicador de variações
# renderiza o MESMO trecho várias vezes (só muda headline/template/layout),
# então a parte cara (Demucs, MediaPipe) roda uma vez só. Limpo a cada job.
_RENDER_CACHE: dict[tuple, object] = {}


UPLOAD_LIMIT_BYTES = 49 * 1024 * 1024   # Supabase Storage (plano grátis): 50 MB por arquivo


def _cap_intervals(intervals: list[tuple[float, float]], max_total: float) -> list[tuple[float, float]]:
    out, total = [], 0.0
    for a, b in intervals:
        if total + (b - a) >= max_total:
            out.append((a, a + (max_total - total)))
            break
        out.append((a, b))
        total += b - a
    return out


def _fit_upload_size(path: str) -> str:
    """Garantia final: se o MP4 passar do limite de upload, recomprime com a
    taxa de bits calculada para caber (em vez de falhar com 413)."""
    size = os.path.getsize(path)
    if size <= UPLOAD_LIMIT_BYTES:
        return path
    duration = video_composer._probe_duration(path)
    kbps = video_composer.video_bitrate_kbps(duration)   # orçamento de ~46 MB para essa duração
    out = path.replace(".mp4", "_fit.mp4")
    enc = "h264_nvenc" if video_composer.NVENC else "libx264"
    r = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", path, "-c:v", enc, "-b:v", f"{kbps}k",
        "-maxrate", f"{int(kbps * 1.1)}k", "-bufsize", f"{kbps * 2}k", "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", out,
    ], capture_output=True, text=True)
    if r.returncode != 0 or os.path.getsize(out) > UPLOAD_LIMIT_BYTES:
        raise RuntimeError(f"Vídeo final com {size / 1e6:.0f} MB passa do limite de 50 MB do Supabase")
    return out


MASTERS_DIR = "/renders"   # C:\ViceScale\renders no PC (docker-compose)
MASTER_RETENTION_DAYS = 7


def _save_master(clip_id: str, path: str) -> None:
    """Guarda o master em qualidade cheia no PC: o publicador (Windows) envia ESTE
    arquivo ao YouTube; o Supabase fica só com a prévia comprimida. Apaga masters
    com mais de MASTER_RETENTION_DAYS dias (o publicador apaga ao publicar).

    Na nuvem (CONTROL_API_URL definida) o disco do worker GPU não chega ao PC: o master
    é enviado direto para a API do PC, que o grava em C:\\ViceScale\\renders."""
    if control_link.enabled():
        try:
            control_link.push_master(clip_id, path)
        except Exception as exc:  # noqa: BLE001 - sem master o publicador usa a prévia comprimida
            print(f"[master] não enviei {clip_id} ao PC: {exc}")
        return
    if not os.path.isdir(MASTERS_DIR):
        return
    import shutil
    import time as _time
    try:
        shutil.copyfile(path, os.path.join(MASTERS_DIR, f"{clip_id}.mp4"))
        limit = _time.time() - MASTER_RETENTION_DAYS * 86400
        for f in os.listdir(MASTERS_DIR):
            p = os.path.join(MASTERS_DIR, f)
            if f.endswith(".mp4") and os.path.getmtime(p) < limit:
                os.remove(p)
    except OSError as exc:
        print(f"[master] não salvou {clip_id}: {exc}")


_UPLOADS = None
_PENDING_UPLOADS: list = []


def _upload_and_complete(clip_id: str, render_output_path: str, thumbnail_path: str) -> None:
    try:
        _do_upload(clip_id, render_output_path, thumbnail_path)
    except Exception as exc:  # noqa: BLE001 - falha de upload marca só este corte
        report_progress(clip_id, status="failed", error_log=f"Falha no upload: {exc}")


def _wait_uploads() -> None:
    """Espera os uploads em segundo plano terminarem (fim de cada lote)."""
    while _PENDING_UPLOADS:
        _PENDING_UPLOADS.pop().result()


def _finalize_and_upload(clip_id: str, render_output_path: str, thumbnail_path: str, background: bool = False) -> None:
    """Com background=True, o upload (limitado pela internet) roda numa thread
    enquanto o worker já monta o próximo corte (limitado pelo processador)."""
    global _UPLOADS
    _save_master(clip_id, render_output_path)
    render_output_path = _fit_upload_size(render_output_path)
    if not background:
        _do_upload(clip_id, render_output_path, thumbnail_path)
        return
    if _UPLOADS is None:
        from concurrent.futures import ThreadPoolExecutor
        _UPLOADS = ThreadPoolExecutor(max_workers=2)
    _PENDING_UPLOADS.append(_UPLOADS.submit(_upload_and_complete, clip_id, render_output_path, thumbnail_path))


def _do_upload(clip_id: str, render_output_path: str, thumbnail_path: str) -> None:
    output_storage_path = f"{clip_id}/final.mp4"
    thumb_storage_path = f"{clip_id}/thumbnail.jpg"
    supabase_client.upload_to_storage(RENDERED_CLIPS_BUCKET, output_storage_path, render_output_path, "video/mp4")
    supabase_client.upload_to_storage(THUMBNAILS_BUCKET, thumb_storage_path, thumbnail_path, "image/jpeg")
    report_progress(
        clip_id,
        status="completed",
        progress_pct=100,
        output_storage_path=output_storage_path,
        thumbnail_path=thumb_storage_path,
        error_log=None,
    )


def _report_source_meta(clip_id: str, source_id: str, download_result: downloader.DownloadResult) -> None:
    """Salva título/duração do vídeo de origem (vira o nome do projeto na UI)."""
    meta: dict = {"source_id": source_id, "source_duration": round(download_result.duration or 0, 2)}
    if download_result.title:
        meta["source_title"] = download_result.title[:200]
    report_progress(clip_id, **meta)


def _progress_color(template: dict) -> str | None:
    return subtitle_engine.hex_to_ffmpeg(template["progress_color"]) if template["progress_bar"] else None


class _BRollPicker:
    """Sorteia B-Rolls diferentes para cada clip do Multiplicador e reaproveita
    downloads já feitos no mesmo job."""

    def __init__(self, category: str | None, job_dir: str):
        self.category = category or "GTA 6"
        self.job_dir = job_dir
        self._last_path: str | None = None

    def pick(self) -> str:
        row = supabase_client.get_random_broll(category=self.category, exclude_path=self._last_path)
        self._last_path = row["storage_path"]
        if row["storage_path"].startswith(LOCAL_PACK_PREFIX):
            # Pack local (no seu PC, montado em /broll_pack): sem download.
            local = os.path.join(PACK_DIR, row["storage_path"][len(LOCAL_PACK_PREFIX):])
            if os.path.exists(local):
                return local
            raise RuntimeError(f"Vídeo do pack não encontrado no PC: {local}")
        local = os.path.join(self.job_dir, "brolls", row["storage_path"].replace("/", "_"))
        if not os.path.exists(local):
            supabase_client.download_from_storage(B_ROLLS_BUCKET, row["storage_path"], local)
        return local


def _rebase_words(words_json: list[dict], start_time: float, end_time: float) -> list[dict]:
    start_ms, end_ms = int(start_time * 1000), int(end_time * 1000)
    return [
        {**w, "start_ms": w["start_ms"] - start_ms, "end_ms": min(w["end_ms"], end_ms) - start_ms}
        for w in words_json
        if start_ms <= w["start_ms"] < end_ms
    ]


def _render_segment(clip_id: str, *args, **kwargs) -> tuple[str, dict]:
    """Renderiza o trecho (núcleo abaixo) e aplica o pós-processo da edição
    dinâmica: cold open (pico de energia nos 1-3s iniciais com texto grande)
    e loop no fim (crossfade para o primeiro quadro)."""
    body_path, info = _render_segment_core(clip_id, *args, **kwargs)
    plan = info.pop("_plan", None)
    hook_ass = info.pop("_hook_ass", None)
    if plan is None or not (plan.teaser or plan.cfg["loop"]):
        return body_path, info
    final = body_path.replace(".mp4", "_dyn.mp4")
    teaser_len = (plan.teaser[1] - plan.teaser[0]) if plan.teaser else 0.0
    total = dynamic_editor.finalize(
        body_path, plan, hook_ass, final, video_composer.codec_args(plan.out_len + teaser_len),
    )
    os.replace(final, body_path)
    if teaser_len:
        shift = int(teaser_len * 1000)
        info["words_out"] = [{**w, "start_ms": w["start_ms"] + shift, "end_ms": w["end_ms"] + shift} for w in info["words_out"]]
        info["timeline"] = [{"t": 0.0, "view": "Cold Open: Pico"}] + [
            {"t": round(x["t"] + teaser_len, 1), "view": x["view"]} for x in info["timeline"]
        ]
        info["interrupts"] += 1
    info["duration_out"] = total
    return body_path, info


def _render_segment_core(
    clip_id: str,
    download_result: downloader.DownloadResult,
    words_json: list[dict],
    start_time: float,
    end_time: float,
    hook_text: str,
    layout_mode: str,
    template: dict,
    broll_picker: _BRollPicker,
    out_dir: str,
    name: str,
    pct: tuple[int, int] = (65, 75),
    long_form: bool = False,
    keep_pauses: bool = False,
    teaser_abs: tuple[float, float] | None = None,
) -> tuple[str, dict]:
    """Renderiza um trecho contínuo e devolve (caminho do MP4, dados de retenção).

    Direção de cena (layout "Enquadramento Inteligente"):
    - tela + webcam sobreposta -> tela ativa em cima, webcam embaixo, com
      cortes para CLOSE no rosto no hook, na conclusão e quando a tela para;
    - só tela (sem rosto)      -> crop 9:16 que segue a região ativa;
    - rosto em primeiro plano  -> face tracking clássico.

    Acabamento em todos os layouts: corte de pausas > 0,3s e hesitações,
    punch-in a cada 4s (6s no vídeo longo), fades e áudio masterizado.
    """
    ass_path = os.path.join(out_dir, f"{name}.ass")
    output_path = os.path.join(out_dir, f"{name}.mp4")
    progress_color = _progress_color(template)
    src = download_result.video_path
    clip_len = end_time - start_time

    dyn_cfg = dynamic_editor.resolve_intensity(template.get("intensity"), template.get("dynamic"))

    scene = None
    if layout_mode != "split_screen":
        report_progress(clip_id, status="tracking_faces", progress_pct=pct[0])
        key = ("scene", src, round(start_time, 2), round(end_time, 2))
        scene = _RENDER_CACHE.get(key) or face_tracker.analyze_scene(src, start_time, end_time)
        _RENDER_CACHE[key] = scene

    # Retenção: split 40% facecam / 60% gameplay só existe com webcam sobreposta ao jogo
    # ou no layout split_screen; nos demais, o punch-in vira zoom do quadro inteiro.
    stack_cam = scene is not None and scene.kind == "screen_with_webcam" and bool(
        scene.webcam and scene.activity_track and scene.full_track)
    stack_mode = bool(template.get("retention_split")) and (layout_mode == "split_screen" or stack_cam)
    dyn_cfg = dynamic_editor.adapt_for_layout(dyn_cfg, stack_mode)
    if template.get("retention_split") and not stack_mode and template.get("position") == "split_line":
        template = {**template, "position": "lower_safe"}   # sem divisória, a legenda vai para a safe zone inferior
    keep_kw = _keep_kwargs(dyn_cfg)

    # Corta pausas mortas, mas preserva a ação do jogo quando ninguém fala e as
    # pausas com som relevante (risada/reação acima do piso de ruído + 10 dB).
    audible = retention.audible_gaps(download_result.audio_path, start_time, end_time) \
        if download_result.audio_path and os.path.exists(download_result.audio_path) else []
    keep = retention.keep_intervals(
        words_json, start_time, end_time, activity=scene.activity if scene else None,
        max_pause=dyn_cfg["max_pause"], pad=dyn_cfg["pad"], audible=audible, **keep_kw,
    )
    if keep_pauses:
        # Vídeo com pouca fala (trailer, gameplay): as "pausas" são a própria ação.
        keep = [(0.0, round(clip_len, 3))]
    if not long_form and retention.kept_duration(keep) > SHORT_BODY_MAX:
        # Pausas com ação na tela estouraram o limite: mantém só a fala.
        keep = retention.keep_intervals(words_json, start_time, end_time, max_pause=dyn_cfg["max_pause"],
                                        pad=dyn_cfg["pad"], **keep_kw)
    # Fora: tela preta, tela congelada e frases de vinheta/abertura/patrocínio.
    junk = retention.junk_intervals(src, start_time, end_time, words_json)
    if junk:
        cleaned = retention.subtract_intervals(keep, junk)
        if retention.kept_duration(cleaned) >= min(retention.kept_duration(keep) * 0.5, 20):
            keep = cleaned
    # Retakes e falsos começos: fica só o último take (skill motion-video-builder 1.2).
    if not keep_pauses:
        retakes = retention.retake_intervals(words_json, start_time, end_time)
        if retakes:
            cleaned = retention.subtract_intervals(keep, [(a, b, "retake") for a, b in retakes])
            if retention.kept_duration(cleaned) >= retention.kept_duration(keep) * 0.7:
                keep = cleaned
                print(f"[retakes] {len(retakes)} falso(s) começo(s) removido(s): "
                      f"{sum(b - a for a, b in retakes):.1f}s")
    if not long_form:
        keep = retention.cap_at_sentence(keep, _rebase_words(words_json, start_time, end_time), SHORT_BODY_MAX)

    # Enquadramento aberto: rosto grande no quadro limita o zoom (cabeça +
    # ombros + respiro em cima) e o zoom fica ancorado na altura do rosto.
    if scene is not None and scene.face_boxes:
        fh = sorted(b[3] for b in scene.face_boxes)[len(scene.face_boxes) // 2]
        fyc = sorted(b[1] + b[3] / 2 for b in scene.face_boxes)[len(scene.face_boxes) // 2]
        cap = max(1.0, min(1.15, 0.36 / max(fh, 0.05)))
        dyn_cfg["zoom_cap"] = cap
        dyn_cfg["zoom_anchor_y"] = max(0.25, min(0.6, fyc))
        dyn_cfg["hook_zoom"] = min(dyn_cfg["hook_zoom"], cap - 1)
        if fh > 0.22:
            dyn_cfg["shake_px"] = 0
    words = retention.remap_words(_rebase_words(words_json, start_time, end_time), keep)
    # Legenda: "auto" não legenda se o vídeo já tiver legenda embutida; "off" nunca; "on" sempre.
    captions_mode = template.get("captions", "auto")
    skip_captions = captions_mode == "off" or (
        captions_mode == "auto" and hardsubs.has_burned_subtitles(src, start_time, end_time, words_json)
    )
    if skip_captions:
        caption_words = []
    else:
        # Vídeo em outro idioma: a legenda sai em português (o áudio continua o original).
        caption_src = viral_brain.translate_caption_words(
            [w for w in words_json if start_time * 1000 <= w["start_ms"] < end_time * 1000]
        )
        caption_words = retention.remap_words(_rebase_words(caption_src, start_time, end_time), keep)
    credit_on_screen = f"créditos: @{download_result.uploader.lstrip('@')}" if download_result.uploader else None

    # Áudio de estúdio: separação voz x jogo, EQ/de-esser/compressão, ducking,
    # micro-fades nas junções e -14 LUFS.
    report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[0])
    # Copyright: o Demucs roda UMA vez por trecho (stems em cache no job dir,
    # compartilhados por todas as intensidades/re-renders); a mesma separação
    # mede o risco de Content ID e, se arriscado, tira a trilha original.
    strip_music = template.get("strip_music")
    akey = ("audio", src, round(start_time, 2), round(end_time, 2), tuple(keep), strip_music)
    audio = _RENDER_CACHE.get(akey)
    if audio is None or not os.path.exists(audio.path):
        stems_cache = os.path.join(
            download_result.job_dir, "stems",
            f"{os.path.splitext(os.path.basename(src))[0]}_{start_time:.2f}_{end_time:.2f}.npz",
        )
        audio = audio_master.master_clip_audio(
            src, start_time, end_time, keep, os.path.join(out_dir, f"{name}_audio"),
            stems_cache=stems_cache, strip_music=strip_music, music_bed=_copyright_bed(),
        )
        _RENDER_CACHE[akey] = audio

    polish = video_composer.Polish(
        keep=keep,
        punch_amount=0.08 if long_form else 0.12,
        punch_period=6.0 if long_form else 4.0,
        audio_path=audio.path,
    )
    out_len = polish.out_duration(clip_len)
    peaks_out = [retention.map_time(t, keep) for t, db in audio.voice_rms if db >= _voice_peak_db(audio.voice_rms)]

    # ---- Edição dinâmica (clean/dynamic/insane): jump cuts de enquadramento,
    # ênfase (zoom-punch/shake/flash/palavra gigante/emoji/SFX), Ken Burns,
    # speed ramp, batidas, color grade, cold open e loop.
    report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[0])
    position_eff = template.get("position") if template.get("position_explicit") else (
        "center" if layout_mode == "split_screen" else template.get("position", "bottom_third")
    )
    emoji_y = {"top": 560, "center": 620}.get(position_eff, 1180)
    teaser_hint = None
    if teaser_abs:
        # frase de entrega escolhida pelo validate_arc -> linha do tempo editada
        ta = retention.map_time(teaser_abs[0] - start_time, keep)
        tb = retention.map_time(teaser_abs[1] - start_time, keep)
        if tb - ta >= 0.8:
            teaser_hint = (ta, tb)
    display_title = hook_text or ""   # Dark Tech: título condensado no topo (antes do cold open limpar o hook)
    # Impactos na tela (salto brusco de movimento) -> punch-in no gameplay e boom (só no split 40/60).
    impacts_out = [retention.map_time(t, keep) for t in retention.impact_times(scene.activity)] \
        if stack_mode and scene is not None and scene.activity else []
    plan, words, dyn_audio = dynamic_editor.build_plan(
        words, peaks_out, out_len, dyn_cfg, audio.path, os.path.join(out_dir, f"{name}_dyn"),
        seed=abs(hash((clip_id, name))) % 10_000, long_form=long_form, emoji_y=emoji_y,
        teaser_hint=teaser_hint, impacts_out=impacts_out,
    )
    caption_words = dynamic_editor.ramp_words(caption_words, plan.ramps)
    # Retenção: a legenda é só o karaokê de 2-3 palavras; palavra gigante solta quebraria o bloco.
    emphasis = _caption_emphasis(caption_words, plan.events) if dyn_cfg.get("giant_captions", True) else {}
    polish.dynamic = plan
    polish.audio_path = dyn_audio
    polish.intermediate = bool(plan.teaser or plan.cfg["loop"])
    out_len = plan.out_len
    hook_ass = None
    if plan.teaser and hook_text and not template.get("dark_tech"):   # Dark Tech: o título já fica fixo no topo
        # O gancho vira texto GRANDE no cold open; o banner normal sai do corte.
        hook_ass = subtitle_engine.generate_hook_ass(
            hook_text, os.path.join(out_dir, f"{name}_hook.ass"), template, plan.teaser[1] - plan.teaser[0],
            two_lines=bool(template.get("hook_two_lines")),
        )
        hook_text = ""
    ass_kw = {"emphasis": emphasis, "hook_big": dyn_cfg["hook_big"], "tilt": dyn_cfg["name"] == "insane"}
    ducking_out = [
        {"start": round(retention.map_time(x, keep), 1), "end": round(retention.map_time(y, keep), 1)}
        for x, y in audio.ducking
        if retention.map_time(y, keep) - retention.map_time(x, keep) >= 0.5
    ]
    info = {
        "duration_out": out_len,
        "silence_removed_s": max(clip_len - out_len, 0.0),
        "interrupts": polish.punch_count(clip_len),
        "words_out": words,
        "timeline": [{"t": 0.0, "view": "Rosto"}],
        "ducking": ducking_out,
        "voice_separated": audio.separated,
        "copyright": {"risk_pct": audio.music_risk_pct, "reason": audio.music_risk_reason,
                      "risky": audio.music_risky, "music_removed": audio.music_removed},
        "master_audio": audio.path,
        "dynamic_edit": plan.summary(),
        "_plan": plan,
        "_hook_ass": hook_ass,
    }

    if (template.get("dark_tech") and scene is not None and scene.face_boxes
            and scene.kind in ("talking_head", "screen_with_webcam") and layout_mode != "split_screen"):
        dt_res = _render_dark_tech(
            clip_id, src, start_time, end_time, keep, scene, plan, caption_words, template, hook_text,
            credit_on_screen, ass_kw, ass_path, output_path, progress_color, polish, pct, info,
            seed=abs(hash((clip_id, name))) % 10_000, out_dir=out_dir, name=name, title=display_title, words=words,
        )
        if dt_res:
            return dt_res

    # Locutor + B-roll só faz sentido com alguém falando na câmera. Vídeo que já é
    # trailer/gameplay narrado (rosto só de personagem, de vez em quando) virava
    # "trailer em cima de trailer" com as tarjas pretas do letterbox.
    # Tela + webcam pequena (tweet, site) também fica de fora: a metade de cima
    # cortava o texto da tela; esse caso tem layout próprio (tela + webcam).
    if (template.get("podcast_split") and scene is not None and scene.face_boxes
            and scene.kind == "talking_head" and layout_mode != "split_screen"):
        pod = _render_podcast_split(
            clip_id, download_result, src, start_time, end_time, keep, scene, plan, caption_words, words,
            template, hook_text, credit_on_screen, ass_kw, ass_path, output_path, progress_color, polish, pct, info,
            seed=abs(hash((clip_id, name))) % 10_000, out_dir=out_dir, name=name,
        )
        if pod:
            return pod

    if stack_mode:
        # Engenharia de Retenção: facecam 40% em cima, gameplay 60% embaixo, borda de 4 px,
        # legenda karaokê na divisória e punch-in (112-122%) por região, em tempo do trecho original.
        subtitle_engine.generate_ass_subtitles(
            caption_words, ass_path, template, hook_text, position=None, credit_text=credit_on_screen, **ass_kw)
        windows = []
        for p in plan.region_punches:
            t0 = retention.unmap_time(p["t0"], keep)
            windows.append((t0, t0 + (p["t1"] - p["t0"]), p["region"], p["factor"]))
        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
        stack_kw = dict(
            punch_windows=windows, cam_ratio=float(template.get("split_ratio", 0.40)),
            border_px=int(template.get("split_border", 4)), progress_color=progress_color, polish=polish,
        )
        if layout_mode == "split_screen":
            video_composer.render_retention_stack(
                src, start_time, end_time, ass_path, output_path, broll_path=broll_picker.pick(), **stack_kw)
        else:
            cam = scene.webcam
            video_composer.render_retention_stack(
                src, start_time, end_time, ass_path, output_path, cam_rect=(cam.x, cam.y, cam.w, cam.h),
                game_crop=face_tracker.build_ffmpeg_crop_expression(scene.activity_track), **stack_kw)
        info["timeline"] = [{"t": 0.0, "view": "Facecam 40% + Gameplay 60%"}]
        info["interrupts"] = len(plan.region_punches)
        return output_path, info

    if layout_mode == "split_screen":
        # Padrão no split: legenda na divisória entre os vídeos, salvo escolha explícita.
        split_position = None if template.get("position_explicit") else "center"
        subtitle_engine.generate_ass_subtitles(caption_words, ass_path, template, hook_text, position=split_position, credit_text=credit_on_screen, **ass_kw)
        broll_path = broll_picker.pick()
        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
        video_composer.render_split_screen(
            src, start_time, end_time, broll_path, ass_path, output_path,
            progress_color=progress_color, polish=polish,
        )
        info["timeline"] = [{"t": 0.0, "view": "Rosto + Gameplay"}]
        return output_path, info

    # ---- Hard-Cut Pacing: a voz conduz (voice-over) e a imagem alterna por
    # ritmo/ênfase, não por "está falando". Planejado na linha do tempo final
    # (sem silêncios) e convertido de volta para o tempo do corte original.
    has_cam = scene.kind == "screen_with_webcam" and bool(scene.webcam and scene.activity_track and scene.full_track)
    pace_words = retention.remap_words(_rebase_words(words_json, start_time, end_time), keep)
    pace = retention.pace_scene(
        polish.out_duration_raw(clip_len), pace_words, peaks_out, long_form,
        has_face=has_cam or scene.kind == "talking_head",
        has_screen=has_cam or scene.kind == "screen_only",
    )
    src_states = [(retention.unmap_time(a, keep), retention.unmap_time(b, keep), st) for a, b, st in pace]
    polish.punch_amount = 0.0   # o próprio ritmo (zoom/close/cortes) já quebra o padrão a cada 2-4s
    info["timeline"] = [
        {"t": round(dynamic_editor.ramp_time(a, plan.ramps), 1), "view": retention.PACE_LABELS.get(st, st)} for a, _, st in pace
    ]
    info["edit_log"] = retention.edit_log(pace)
    info["interrupts"] = max(len(pace) - 1, 0) + len(plan.cuts) + len(plan.events)

    if has_cam:
        position = None if template.get("position_explicit") else "bottom_third"
        subtitle_engine.generate_ass_subtitles(caption_words, ass_path, template, hook_text, position=position, credit_text=credit_on_screen, **ass_kw)
        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
        cam = scene.webcam
        video_composer.render_screen_with_webcam(
            src, start_time, end_time,
            face_tracker.build_ffmpeg_crop_expression(scene.activity_track),
            face_tracker.build_ffmpeg_crop_expression(scene.full_track),
            (cam.x, cam.y, cam.w, cam.h),
            ass_path, output_path, progress_color=progress_color, polish=polish,
            states=src_states, zoom_y=scene.activity_y,
        )
        return output_path, info

    track = scene.activity_track if scene.kind == "screen_only" else scene.face_track
    if scene.kind == "screen_only" and scene.full_track:
        track = scene.full_track
    if track is None:
        track = face_tracker.compute_dynamic_crop(src, start_time, end_time)
    # Rosto enorme no original (câmera colada): abre o quadro (cabeça +
    # ombros + respiro) e encaixa sobre fundo desfocado, em vez de esticar.
    fit_aspect = None
    if scene.kind == "talking_head" and scene.face_boxes:
        fh = sorted(b[3] for b in scene.face_boxes)[len(scene.face_boxes) // 2]
        if fh > 0.30:
            wide = face_tracker.widen_track(track, min(fh / 0.22, 1.9))
            if wide is not track:
                track = wide
                fit_aspect = track.crop_width / track.crop_height
                dyn_cfg["zoom_cap"] = min(dyn_cfg.get("zoom_cap", 1.1), 1.06)
                info["framing"] = f"aberto (rosto {fh:.0%} da altura -> quadro {fit_aspect:.2f})"
    kind_map = {"talk_close": "close", "screen_zoom": "detail"}
    zoom_windows = [(a, b, kind_map[st]) for a, b, st in src_states if st in kind_map
                    and not (st == "talk_close" and dyn_cfg.get("zoom_cap", 2.0) < 1.12)]
    # Legenda inteligente: vai para a faixa que tampa menos rosto/ação
    # (MediaPipe + movimento por linha), dentro da safe zone do Shorts.
    smart_pos = None
    if not template.get("position_explicit"):
        smart_pos, costs = face_tracker.caption_position(scene)
        if fit_aspect:
            smart_pos = "bottom_third"   # rosto ocupa o quadro do meio; legenda embaixo
        info["caption_position"] = {"position": smart_pos, "costs": costs}
    subtitle_engine.generate_ass_subtitles(
        caption_words, ass_path, template, hook_text, position=smart_pos, credit_text=credit_on_screen, **ass_kw,
    )
    report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
    video_composer.render_smart_face_crop(
        src, start_time, end_time, face_tracker.build_ffmpeg_crop_expression(track), ass_path, output_path,
        progress_color=progress_color, polish=polish,
        zoom_windows=[] if fit_aspect else zoom_windows, zoom_y=scene.activity_y, fit_aspect=fit_aspect,
    )
    return output_path, info


def _render_podcast_split(
    clip_id, download_result, src, start_time, end_time, keep, scene, plan, caption_words, words,
    template, hook_text, credit_on_screen, ass_kw, ass_path, output_path, progress_color, polish, pct, info,
    seed: int, out_dir: str, name: str,
):
    """Estilo das referências: locutor + B-roll contextual dos trailers,
    alternando locutor / split / B-roll a cada ~1,7s (linha do tempo final),
    num único passe de FFmpeg. Sem biblioteca de B-roll: devolve None e o
    corte segue no layout normal."""
    picker = broll_library.Picker(seed)
    if not picker.shots:
        return None
    clip_len = end_time - start_time
    states_out = broll_library.plan_states(words, plan.out_len, seed)
    # linha do tempo final -> tempo do corte original (o select vem depois)
    states_src = []
    for a, b, st, text in states_out:
        sa = retention.unmap_time(a, keep)
        sb = retention.unmap_time(b, keep) if b < plan.out_len - 0.01 else clip_len
        if sb - sa > 0.05:
            states_src.append((sa, sb, st, text))
    if not states_src:
        return None
    # faixa de B-roll na mesma linha do tempo do corte original
    pieces: list[tuple[float, object]] = []
    cursor = 0.0
    for sa, sb, st, text in states_src:
        # Faixa SEMPRE preenchida (também nos planos de locutor e nos silêncios que
        # saem): se a troca de plano e a faixa desalinharem por um instante, aparece
        # outra cena do trailer, nunca uma janela preta.
        if sa > cursor + 0.01:
            pieces.append((sa - cursor, picker.pick("", sa - cursor)))
        pieces.append((sb - sa, picker.pick(text, sb - sa)))
        cursor = sb
    if cursor < clip_len - 0.01:
        pieces.append((clip_len - cursor, picker.pick("", clip_len - cursor)))
    track = broll_library.build_track(
        pieces, os.path.join(out_dir, f"{name}_broll.mp4"), video_composer.intermediate_codec_args(),
    )
    face = scene.face_track or face_tracker.compute_dynamic_crop(src, start_time, end_time)
    half = face_tracker.widen_track(face, (video_composer.TARGET_WIDTH / (video_composer.TARGET_HEIGHT / 2)) / (9 / 16))
    subtitle_engine.generate_ass_subtitles(
        caption_words, ass_path, template, hook_text, position="center", credit_text=credit_on_screen, **ass_kw,
    )
    report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
    video_composer.render_podcast_split(
        src, start_time, end_time, face_tracker.build_ffmpeg_crop_expression(face),
        face_tracker.build_ffmpeg_crop_expression(half), track,
        [(a, b, st) for a, b, st, _ in states_src], ass_path, output_path,
        progress_color=progress_color, polish=polish, watermark=os.getenv("CHANNEL_WATERMARK") or None,
        punch_windows=[w for k, w in enumerate((a, b) for a, b, st, _ in states_src if st == "face") if k % 2 == 1],
    )
    labels = {"face": "Locutor", "split": "Locutor + B-roll", "broll": "B-roll"}
    info["timeline"] = [{"t": round(a, 1), "view": labels[st]} for a, _, st, _ in states_out]
    info["interrupts"] = len(states_out) - 1
    info["broll_shots"] = sorted({p[1].id for p in pieces if p[1] is not None})
    return output_path, info


def _render_dark_tech(
    clip_id, src, start_time, end_time, keep, scene, plan, caption_words, template, hook_text,
    credit_on_screen, ass_kw, ass_path, output_path, progress_color, polish, pct, info,
    seed: int, out_dir: str, name: str, title: str, words: list[dict] | None = None,
):
    """Skill motion-video-builder (Dark Tech / Builder): locutor numa janela de
    cantos arredondados sobre fundo grafite com grade, blocos modulares e
    badges; B-roll dos trailers alterna na janela e no PIP no ritmo do
    podcast_split (~1,5-2 s); punch-in 100%/114% alternado no locutor.
    Camadas gráficas: Playwright (uma captura por corte). Vídeo: FFmpeg, 1 passe."""
    from modules import dark_tech

    picker = broll_library.Picker(seed)
    if not picker.shots:
        return None
    clip_len = end_time - start_time
    states_out = broll_library.plan_states(words or caption_words, plan.out_len, seed)
    states_src = []
    for a, b, st, text in states_out:
        sa = retention.unmap_time(a, keep)
        sb = retention.unmap_time(b, keep) if b < plan.out_len - 0.01 else clip_len
        if sb - sa > 0.05:
            states_src.append((sa, sb, st, text))
    if not states_src:
        return None
    pieces: list[tuple[float, object]] = []
    cursor = 0.0
    for sa, sb, st, text in states_src:
        # Faixa SEMPRE preenchida (também nos planos de locutor e nos silêncios que
        # saem): se a troca de plano e a faixa desalinharem por um instante, aparece
        # outra cena do trailer, nunca uma janela preta.
        if sa > cursor + 0.01:
            pieces.append((sa - cursor, picker.pick("", sa - cursor)))
        pieces.append((sb - sa, picker.pick(text, sb - sa)))
        cursor = sb
    if cursor < clip_len - 0.01:
        pieces.append((clip_len - cursor, picker.pick("", clip_len - cursor)))
    track = broll_library.build_track(
        pieces, os.path.join(out_dir, f"{name}_broll.mp4"), video_composer.intermediate_codec_args(),
    )
    face = scene.face_track or face_tracker.compute_dynamic_crop(src, start_time, end_time)
    square = face_tracker.widen_track(face, 1.0 / (9 / 16))      # janela 960x960 (1:1)
    # punch-in em um a cada dois planos de locutor (variedade sem efeito brega)
    face_states = [(a, b) for a, b, st, _ in states_src if st in ("face", "split")]
    punch = [w for k, w in enumerate(face_states) if k % 2 == 1]
    label = (title or "").strip() or "GTA 6"
    layers = dark_tech.build_layers(label[:60], "GTA 6", dark_tech.category_for(label), os.path.join(out_dir, f"{name}_dt"))
    subtitle_engine.generate_ass_subtitles(
        caption_words, ass_path, template, hook_text, position="below_window", credit_text=credit_on_screen, **ass_kw,
    )
    report_progress(clip_id, status="rendering_ffmpeg", progress_pct=pct[1])
    video_composer.render_dark_tech(
        src, start_time, end_time, face_tracker.build_ffmpeg_crop_expression(square), track,
        [(a, b, st) for a, b, st, _ in states_src], punch, layers, ass_path, output_path,
        progress_color=template.get("progress_color"), polish=polish,
    )
    labels = {"face": "Locutor (janela)", "split": "Locutor + PIP B-roll", "broll": "B-roll + PIP locutor"}
    info["timeline"] = [{"t": round(a, 1), "view": labels[st]} for a, _, st, _ in states_out]
    info["interrupts"] = len(states_out) - 1 + len(punch)
    info["broll_shots"] = sorted({p[1].id for p in pieces if p[1] is not None})
    info["style"] = "dark_tech"
    return output_path, info


def _keep_kwargs(cfg: dict) -> dict:
    """Folgas do corte de pausas que o preset define (retenção: pausa <= 0,15 s); os demais usam o padrão."""
    return {k: cfg[k] for k in ("merge_gap", "pre_pad", "post_pad") if k in cfg}


def _caption_emphasis(caption_words: list[dict], events: list[dict]) -> dict[int, int]:
    """Cada ênfase do plano marca a palavra da legenda mais próxima no tempo
    (funciona também com legenda traduzida, que tem outros índices)."""
    out: dict[int, int] = {}
    for e in events:
        best, dist = None, 0.45
        for i, w in enumerate(caption_words):
            d = abs(w["start_ms"] / 1000 - e["t"])
            if d < dist and i not in out:
                best, dist = i, d
        if best is not None:
            out[best] = e["strength"]
    return out


def _voice_peak_db(voice_rms: list[tuple[float, float]]) -> float:
    """Pico de voz = 7dB acima da mediana da fala (grito, risada, ênfase)."""
    voiced = sorted(db for _, db in voice_rms if db > -45)
    if not voiced:
        return 0.0
    return max(voiced[int(len(voiced) * 0.92)], voiced[len(voiced) // 2] + 7.0)


def _render_auto_clip(
    clip_id: str,
    download_result: downloader.DownloadResult,
    words_json: list[dict],
    start_time: float,
    end_time: float,
    hook_text: str,
    layout_mode: str,
    template: dict,
    broll_picker: _BRollPicker,
    segments: list[dict] | None = None,
    viral_score: int | None = None,
    keep_pauses: bool = False,
    background_upload: bool = False,
    teaser_abs: tuple[float, float] | None = None,
) -> None:
    """Renderiza UM clip (usado pelo Multiplicador, pelo Modo Longo e pelo
    re-render do editor). Com `segments`, renderiza cada bloco e junta com
    transição suave (Modo Vídeos Longos). Ao final, publica o Mapa de
    Retenção (hook, tela x rosto, score)."""
    clip_dir = os.path.join(download_result.job_dir, "clips", clip_id)
    os.makedirs(clip_dir, exist_ok=True)
    final_path = os.path.join(clip_dir, "final.mp4")

    # Regra dos 3 segundos + final em loop (sem despedida).
    min_len = viral_brain.CLIP_MODES["long" if segments else "short"]["min"]
    if segments:
        s0, _ = retention.tighten_hook_and_outro(words_json, segments[0]["start_time"], segments[0]["end_time"], 5)
        segments = [{**segments[0], "start_time": s0}, *segments[1:]]
        _, e_last = retention.tighten_hook_and_outro(words_json, segments[-1]["start_time"], segments[-1]["end_time"], 5)
        segments[-1] = {**segments[-1], "end_time": e_last}
        start_time = segments[0]["start_time"]
    else:
        new_start, new_end = retention.tighten_hook_and_outro(words_json, start_time, end_time, min_len * 0.8)
        if _final_len(words_json, new_start, new_end) >= SHORT_MIN_OUT or not words_json:
            start_time, end_time = new_start, new_end
    first_words = _rebase_words(words_json, start_time, start_time + 1.5)
    hook_clean = bool(first_words) and retention._clean(first_words[0]["word"]) not in retention._OPENERS

    infos: list[dict] = []
    if segments:
        # Vídeo longo: 16:9 horizontal, UM passe de FFmpeg (sem tracking/zoompan).
        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=60)
        info = long_horizontal.render(
            download_result.video_path, words_json, [(s["start_time"], s["end_time"]) for s in segments],
            final_path, os.path.join(clip_dir, "long"), title=hook_text,
        )
        print(f"[long] {info['duration_out']:.0f}s em {info['timings']}")
        infos.append(info)
    elif segments and len(segments) > 1:
        parts = []
        span = 25 / len(segments)
        for i, seg in enumerate(segments):
            lo = int(55 + i * span)
            path, info = _render_segment(
                clip_id, download_result, words_json, seg["start_time"], seg["end_time"],
                hook_text if i == 0 else "",  # banner do gancho só na abertura
                layout_mode, template, broll_picker, clip_dir, f"block_{i:02d}", pct=(lo, lo + 1),
                long_form=True,
            )
            parts.append(path)
            infos.append(info)
        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=82)
        video_composer.concat_with_crossfade(parts, final_path)
    else:
        rendered, info = _render_segment(
            clip_id, download_result, words_json, start_time, end_time, hook_text,
            layout_mode, template, broll_picker, clip_dir, "segment",
            long_form=bool(segments), keep_pauses=keep_pauses, teaser_abs=teaser_abs,
        )
        infos.append(info)
        os.replace(rendered, final_path)

    rmap = _build_retention_map(infos, hook_clean, viral_score)
    cr = rmap["copyright"]
    try:
        # Confere o MP4 final: se ainda sobrar música, o corte fica BLOQUEADO.
        # Áudio masterizado (voz + jogo) ANTES dos SFX sintetizados: boom/whoosh
        # próprios não são música de terceiros e davam falso positivo de bateria.
        # já saiu só com a voz: não gasta outro Demucs (o vídeo longo tem minutos de áudio)
        checks = [audio_master.recheck_file(i["master_audio"]) for i in infos
                  if i.get("master_audio") and not (i.get("copyright") or {}).get("music_removed")]
        if not checks and all((i.get("copyright") or {}).get("music_removed") for i in infos):
            checks = [(0.0, "só voz (trilha removida)", False)]
        f_pct, f_reason, f_risky = max(checks, key=lambda c: c[0]) if checks else audio_master.recheck_file(final_path)
        cr["final_check_pct"] = f_pct
        if f_risky:
            cr.update({"risky": True, "music_removed": False, "risk_pct": max(cr["risk_pct"], f_pct),
                       "reason": f"áudio final ainda tem música: {f_reason}"})
    except Exception as exc:  # noqa: BLE001
        print(f"[copyright] recheck falhou: {exc}")
    report_progress(
        clip_id, progress_pct=86, retention_map=rmap, copyright_risk_pct=cr["risk_pct"],
        copyright_reason=cr["reason"], copyright_risky=cr["risky"], music_removed=cr["music_removed"],
    )
    if not segments and words_json and rmap["validation"]["duration_s"] < MIN_ACCEPTABLE_OUT:
        raise RuntimeError(
            f"Corte descartado: só {rmap['validation']['duration_s']}s de conteúdo depois de tirar os silêncios "
            f"(mínimo {MIN_ACCEPTABLE_OUT:.0f}s). Ajuste início/fim no editor ou use um vídeo com mais fala."
        )

    report_progress(clip_id, status="generating_thumb", progress_pct=90)
    thumbnail_path = os.path.join(clip_dir, "thumbnail.jpg")
    thumb_end = segments[0]["end_time"] if segments else end_time
    if segments:
        long_horizontal.thumbnail(download_result.video_path, (start_time + thumb_end) / 2, hook_text, thumbnail_path)
    else:
        thumbnail_and_publisher.generate_thumbnail_for_clip(
            download_result.video_path, start_time, thumb_end, hook_text, thumbnail_path
        )
    _finalize_and_upload(clip_id, final_path, thumbnail_path, background=background_upload)


CROSSFADE_S = 0.35


def _build_retention_map(infos: list[dict], hook_clean: bool, viral_score: int | None) -> dict:
    """Junta os dados de cada bloco na linha do tempo final do clip."""
    timeline: list[dict] = []
    words_out: list[dict] = []
    offset = 0.0
    for i, info in enumerate(infos):
        for item in info["timeline"]:
            t = round(item["t"] + offset, 1)
            if not timeline or timeline[-1]["view"] != item["view"]:
                timeline.append({"t": t, "view": item["view"]})
        words_out += info["words_out"]
        offset += info["duration_out"] - (CROSSFADE_S if i < len(infos) - 1 else 0)
    duration = max(offset, 0.1)
    silence = sum(i["silence_removed_s"] for i in infos)
    interrupts = sum(i["interrupts"] for i in infos)
    hook = " ".join(w["word"] for w in words_out if w["start_ms"] < 3000)[:160]
    ducking: list[dict] = []
    off = 0.0
    for i, info in enumerate(infos):
        ducking += [{"start": round(d["start"] + off, 1), "end": round(d["end"] + off, 1)} for d in info.get("ducking", [])]
        off += info["duration_out"] - (CROSSFADE_S if i < len(infos) - 1 else 0)
    rmap = retention.RetentionMap(
        hook=hook, timeline=timeline, silence_removed_s=silence, pattern_interrupts=interrupts,
        score=retention.estimate_retention_score(words_out[: 10_000], duration, silence, interrupts, hook_clean, viral_score),
    )
    log: list[str] = []
    off = 0.0
    for i, info in enumerate(infos):
        if i == 0:
            log += info.get("edit_log", [])
        else:
            log += [f"(bloco {i + 1}, +{int(off // 60):02d}:{int(off % 60):02d}) {line}" for line in info.get("edit_log", [])]
        off += info["duration_out"] - (CROSSFADE_S if i < len(infos) - 1 else 0)
    validation = {
        "duration_s": round(duration, 1),
        "min_required_s": 480 if len(infos) > 1 else SHORT_MIN_OUT,
        "duration_ok": duration >= (480 if len(infos) > 1 else MIN_ACCEPTABLE_OUT),
        "hook_sentence": _sentence_at(words_out, first=True),
        "payoff_sentence": _sentence_at(words_out, first=False),
    }
    return {
        **rmap.as_dict(),
        "validation": validation,
        "edit_log": log,
        "duration_s": round(duration, 1),
        "audio_ducking": ducking,
        "voice_separated": all(i.get("voice_separated") for i in infos),
        "copyright": _merge_copyright(infos),
    }


def _merge_copyright(infos: list[dict]) -> dict:
    """Pior bloco manda: o clip é arriscado se algum bloco tiver música não removida."""
    crs = [i["copyright"] for i in infos if i.get("copyright")]
    if not crs:
        return {"risk_pct": 0.0, "reason": "", "risky": False, "music_removed": False}
    worst = max(crs, key=lambda c: c["risk_pct"])
    risky = any(c["risky"] for c in crs)
    removed = risky and all(c["music_removed"] for c in crs if c["risky"])
    return {"risk_pct": worst["risk_pct"], "reason": worst["reason"], "risky": risky, "music_removed": removed}


def _copyright_bed() -> str | None:
    """Trilha livre para o lugar da original (COPYRIGHT_MUSIC_BED=1): primeiro
    arquivo de assets/music (CC0 / music_library baixada para lá)."""
    if os.getenv("COPYRIGHT_MUSIC_BED", "0") in ("0", "false", "no", ""):
        return None
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "music")
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac"))) if os.path.isdir(folder) else []
    return os.path.join(folder, files[0]) if files else None


# ---------------------------------------------------------------------------
# Ajuste fino dos cortes ao fim/início das frases
# ---------------------------------------------------------------------------
SENTENCE_GAP_MS = 600
SNAP_WINDOW_S = 4.0


def _sentence_bounds(words: list[dict]) -> tuple[list[float], list[float]]:
    """Inícios e fins de frase pela pontuação do Whisper ou por pausas > 0,6s."""
    starts, ends = [], []
    for i, w in enumerate(words):
        prev = words[i - 1] if i else None
        nxt = words[i + 1] if i + 1 < len(words) else None
        if prev is None or prev["word"].rstrip().endswith((".", "!", "?")) or w["start_ms"] - prev["end_ms"] > SENTENCE_GAP_MS:
            starts.append(w["start_ms"] / 1000)
        if nxt is None or w["word"].rstrip().endswith((".", "!", "?")) or nxt["start_ms"] - w["end_ms"] > SENTENCE_GAP_MS:
            ends.append(w["end_ms"] / 1000)
    return starts, ends


def _snap_window(words: list[dict], start: float, end: float, duration: float) -> tuple[float, float]:
    """Arco narrativo: o início RECUA até o começo da frase (setup completo) e
    o fim AVANÇA até o fim da frase (payoff completo). Nunca corta um
    raciocínio no meio para "chegar perto" de um timestamp."""
    if not words:
        return start, end
    starts, ends = _sentence_bounds(words)
    back = [s for s in starts if start - SNAP_WINDOW_S * 2 <= s <= start + 0.3]
    fwd = [e for e in ends if end - 0.3 <= e <= end + SNAP_WINDOW_S * 2 and e > start + 5]
    if back:
        start = max(back)          # o início de frase mais próximo ANTES do ponto pedido
    if fwd:
        end = min(fwd)             # o fim de frase mais próximo DEPOIS do ponto pedido
    return max(0.0, start - 0.15), min(duration or end + 0.4, end + 0.4)


SHORT_MIN_OUT = 30.0     # duração FINAL mínima (depois de cortar silêncios)
SHORT_MAX_OUT = 170.0    # teto do Short (< 3 min com margem); o arco decide a duração
SHORT_BODY_MAX = 172.0   # rede de segurança: corpo + cold open sempre < 3 min
MIN_ACCEPTABLE_OUT = 30.0


def _final_len(words: list[dict], start: float, end: float) -> float:
    return retention.kept_duration(retention.keep_intervals(words, start, end))


def _fit_narrative_window(words: list[dict], start: float, end: float, duration: float) -> tuple[float, float, float]:
    """Trava de duração aplicada na duração FINAL (o corte de silêncios pode
    transformar 30s brutos em 10s). Enquanto o vídeo editado tiver menos de
    35s, expande frase a frase: contexto anterior (setup) e reação/conclusão
    posterior (payoff), alternando. Se passar de 90s, recua o fim para o fim
    de frase anterior. Retorna (início, fim, duração final)."""
    start, end = _snap_window(words, start, end, duration)
    if not words:
        return start, end, end - start
    starts, ends = _sentence_bounds(words)
    out = _final_len(words, start, end)
    grow_back = False                       # começa pegando a conclusão (payoff), depois o setup
    guard = 0
    while out < SHORT_MIN_OUT and guard < 200:
        guard += 1
        prev_s = [s for s in starts if s < start - 0.2]
        next_e = [e for e in ends if e > end + 0.2]
        if not prev_s and not next_e:
            break
        if (grow_back and prev_s) or not next_e:
            start = max(0.0, max(prev_s) - 0.15)
        else:
            end = min(duration or next_e[0] + 0.4, min(next_e) + 0.4)
        grow_back = not grow_back
        out = _final_len(words, start, end)
    while out > SHORT_MAX_OUT:
        earlier = [e for e in ends if start + 5 < e < end - 0.5]
        if not earlier:
            break
        end = max(earlier) + 0.4
        out = _final_len(words, start, end)
    return start, end, out


def _sentence_at(words_out: list[dict], first: bool) -> str:
    """Primeira (hook) ou última (payoff) frase do corte final, para provar
    que ele começa e termina num pensamento completo."""
    if not words_out:
        return ""
    seq = words_out if first else list(reversed(words_out))
    picked = []
    for i, w in enumerate(seq):
        if not first and i > 0 and w["word"].rstrip().endswith((".", "!", "?")):
            break
        picked.append(w["word"])
        if first and w["word"].rstrip().endswith((".", "!", "?")):
            break
        if len(picked) >= 40:
            break
    return " ".join(picked if first else reversed(picked))


def _fit_long_blocks(blocks: list[dict], words: list[dict], duration: float) -> list[dict]:
    """Garante 8-10 min no Modo Longo, mesmo quando o LLM erra a soma:
    vídeo curto vira um bloco só; blocos insuficientes crescem para os lados
    (pegando o contexto vizinho); excesso é cortado no último bloco."""
    lo, hi = viral_brain.CLIP_MODES["long"]["min"], viral_brain.CLIP_MODES["long"]["max"]
    if duration <= hi:
        return [{"start_time": 0.0, "end_time": duration, "summary": "Vídeo completo"}]
    if not blocks or sum(b["end_time"] - b["start_time"] for b in blocks) < 60:
        # LLM falhou: janela contínua de 9 min a partir da primeira fala.
        first = words[0]["start_ms"] / 1000 if words else 0.0
        start = min(first, duration - (lo + hi) / 2)
        blocks = [{"start_time": start, "end_time": start + (lo + hi) / 2, "summary": ""}]

    def total() -> float:
        return sum(b["end_time"] - b["start_time"] for b in blocks)

    while total() < lo:
        grew = False
        for i, b in enumerate(blocks):
            left_limit = blocks[i - 1]["end_time"] if i else 0.0
            right_limit = blocks[i + 1]["start_time"] if i + 1 < len(blocks) else duration
            need = (lo - total()) / 2 + 1
            new_s, new_e = max(left_limit, b["start_time"] - need), min(right_limit, b["end_time"] + need)
            if new_s < b["start_time"] or new_e > b["end_time"]:
                b["start_time"], b["end_time"], grew = new_s, new_e, True
            if total() >= lo:
                break
        if not grew:
            break

    while total() > hi and len(blocks) > 1 and blocks[-1]["end_time"] - blocks[-1]["start_time"] <= total() - hi:
        blocks.pop()
    if total() > hi:
        blocks[-1]["end_time"] -= total() - hi

    snapped = []
    for b in blocks:
        s, e = _snap_window(words, b["start_time"], b["end_time"], duration)
        if snapped and s < snapped[-1]["end_time"]:
            s = snapped[-1]["end_time"]
        if e - s >= 5:
            snapped.append({**b, "start_time": round(s, 2), "end_time": round(e, 2)})
    return snapped


def _overlap_ratio(a: tuple[float, float], b: tuple[float, float]) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    return inter / max(1e-6, min(a[1] - a[0], b[1] - b[0]))


def _select_windows(
    candidates: list[dict], duration: float, max_clips: int, words: list[dict] | None = None
) -> list[tuple[dict, float, float]]:
    """Ordena por viral_score, normaliza para 30-60s, ajusta às frases e
    descarta cortes que se sobrepõem mais de 50% a um já escolhido."""
    limits = viral_brain.CLIP_MODES["short"]
    chosen: list[tuple[dict, float, float]] = []
    rejected: list[tuple[dict, dict]] = []
    # Trechos que a IA marcou como desconexos ficam por último (só entram se faltar corte).
    ordered = sorted(candidates, key=lambda c: (c.get("self_contained") is not False, c.get("viral_score", 0)), reverse=True)
    for cand in ordered:
        try:
            start, end = _clamp_clip_window(
                cand["start_time"], cand["end_time"], duration, min_len=limits["min"], max_len=limits["max"]
            )
        except (KeyError, TypeError, ValueError):
            continue
        start, end, out = _fit_narrative_window(words or [], start, end, duration)
        if words:
            # Validação estrita PROMESSA -> ENTREGA (LLM lê o texto literal; até 3
            # tentativas estendendo início/fim). Sem entrega dentro do teto: descarta.
            arc = viral_brain.validate_arc(words, start, end, limits["min"], limits["max"])
            cand["arc_check"] = arc
            if not arc["ok"]:
                rejected.append((cand, arc))
                continue
            start, end = max(0.0, arc["start"] - 0.15), min(duration or arc["end"] + 0.4, arc["end"] + 0.4)
            out = _final_len(words, start, end)
            if arc.get("title"):
                cand["title"] = arc["title"]            # título = o que o corte entrega
                cand["hook_text"] = arc["title"]        # banner do gancho promete o que o corte entrega
            if arc.get("hook"):
                cand["teaser_abs"] = arc["hook"]        # cold open = a entrega do próprio corte
            cand["viral_score"] = round((int(cand.get("viral_score") or 50) + arc["score"]) / 2)
        if out < MIN_ACCEPTABLE_OUT:
            continue                       # nem expandindo dá 30s de conteúdo: descarta
        if cand.get("self_contained") is False:
            cand["viral_score"] = min(int(cand.get("viral_score") or 0), 60)
        if any(_overlap_ratio((start, end), (s, e)) > 0.5 for _, s, e in chosen):
            continue
        chosen.append((cand, start, end))
        if len(chosen) >= max_clips:
            break
    for cand, arc in rejected:
        print(f"[select] descartado {cand.get('start_time')}-{cand.get('end_time')}: {arc['reason']}")
    return chosen


@celery_app.task(name="tasks.process_auto_clipper", bind=True)
def process_auto_clipper(
    self,
    clip_id: str,
    project_id: str,
    source_id: str,
    source_url: str,
    layout_mode: str,
    b_roll_category: str | None = None,
    subtitle_style: dict | None = None,
    max_clips: int = 5,
    clip_mode: str = "short",
    **_,
):
    template = subtitle_engine.resolve_template(subtitle_style)
    max_clips = max(1, min(int(max_clips or 5), MAX_CLIPS_LIMIT))

    try:
        report_progress(clip_id, status="downloading", progress_pct=5)
        # Curto: baixa só o áudio agora; o vídeo vem depois, só dos trechos
        # escolhidos pela IA (download_section). Longo precisa do vídeo inteiro.
        if clip_mode == "long":
            download_result = downloader.download_source_video(source_url, job_id=source_id)
        else:
            download_result = downloader.download_source_audio(source_url, job_id=source_id)
        _report_source_meta(clip_id, source_id, download_result)

        report_progress(clip_id, status="transcribing", progress_pct=20)
        # Solta o Whisper ao sair: a IA local roda 100% na GPU (sem isso ~15% vai para CPU).
        with gpu_lifecycle.gpu_stage("transcricao", release=[gpu_lifecycle.release_whisper]):
            transcription = transcriber.transcribe_audio(download_result.audio_path)
            words_json = transcriber.words_to_json(transcription)
        report_progress(clip_id, progress_pct=35, transcript_word_json=words_json, source_id=source_id)

        report_progress(clip_id, status="analyzing_ai", progress_pct=45)
        if clip_mode == "long":
            _run_long_mode(
                clip_id, download_result, words_json, layout_mode, template,
                _BRollPicker(b_roll_category, download_result.job_dir),
            )
            return
        if not words_json:
            # Sem fala (só música, gameplay sem narração): vídeo curto vira um corte
            # inteiro, com edição e áudio tratados mas sem legenda; longo não dá para
            # escolher momentos sem transcrição.
            duration = download_result.duration or 0
            if 0 < duration < MIN_ACCEPTABLE_OUT:
                raise RuntimeError(
                    f"Vídeo curto demais ({duration:.0f}s) e sem fala: o mínimo de um corte é {MIN_ACCEPTABLE_OUT:.0f}s."
                )
            if not 0 < duration <= NO_SPEECH_MAX_S:
                raise RuntimeError(
                    "Não encontrei fala neste vídeo (só música/som do jogo). O Auto-Clipper escolhe os "
                    "momentos pela fala: use um vídeo com narração ou um vídeo curto (até 2 min)."
                )
            if download_result.partial:   # corte do vídeo inteiro: baixa tudo
                download_result = downloader.download_source_video(source_url, job_id=source_id)
                duration = download_result.duration or duration
            name = (download_result.title or "Corte")[:50]
            candidates = [{
                "start_time": 0.0, "end_time": duration, "viral_score": 50, "title": name,
                "hook_text": "", "description": f"{name} {viral_brain.DEFAULT_CTA}",
                "viral_reasoning": "Vídeo sem fala: corte do vídeo inteiro.",
            }]
            windows = [(candidates[0], 0.0, duration)]
        else:
            # Cortes = capítulos completos de assunto (setup -> entrega por construção);
            # o caminho antigo (momentos soltos + validate_arc) só se não sair nenhum.
            windows = viral_brain.select_topic_windows(words_json, download_result.duration, max_clips)
            candidates = [c for c, _, _ in windows]
            if not windows:
                candidates = viral_brain.find_viral_moments(words_json, transcription.full_text, max_clips=max_clips)
                windows = _select_windows(candidates, download_result.duration, max_clips, words_json)
            if not windows:
                windows = _fallback_windows(candidates, download_result, words_json)
        if not windows:
            raise RuntimeError("A IA não retornou nenhum corte válido para este vídeo")
        viral_brain.unload_models()   # libera VRAM/RAM do LLM antes do Demucs e do render
    except Exception as exc:  # noqa: BLE001 - falha antes da multiplicação derruba o job inteiro
        report_progress(clip_id, status="failed", error_log=str(exc))
        raise

    clip_ids = [clip_id] + [
        supabase_client.create_clip_row(project_id, source_id, layout_mode, subtitle_style)
        for _ in windows[1:]
    ]
    credit = downloader.credit_line(download_result)
    for cid, (cand, start, end) in zip(clip_ids, windows):
        if credit and credit not in (cand.get("description") or ""):
            cand["description"] = f"{(cand.get('description') or '').rstrip()}\n\n{credit}"[:2200]
        report_progress(
            cid,
            progress_pct=55,
            title=cand.get("title"),
            description=cand.get("description"),
            hook_text=cand.get("hook_text"),
            viral_score=cand.get("viral_score"),
            viral_reasoning=cand.get("viral_reasoning"),
            start_time=start,
            end_time=end,
        )

    broll_picker = _BRollPicker(b_roll_category, download_result.job_dir)
    for cid, (cand, start, end) in zip(clip_ids, windows):
        hook = cand.get("hook_text") or cand.get("title") or ""
        try:
            report_progress(cid, status="downloading", progress_pct=56)
            sec, off = downloader.download_section(download_result, start, end)
            sec_words = words_json if not off else [
                {**w, "start_ms": w["start_ms"] - int(off * 1000), "end_ms": w["end_ms"] - int(off * 1000)}
                for w in words_json
            ]
            _render_auto_clip(
                cid, sec, sec_words, start - off, end - off, hook, layout_mode, template, broll_picker,
                viral_score=cand.get("viral_score"), keep_pauses=bool(cand.get("keep_pauses")),
                background_upload=True,
                teaser_abs=(cand["teaser_abs"][0] - off, cand["teaser_abs"][1] - off) if cand.get("teaser_abs") else None,
            )
        except Exception as exc:  # noqa: BLE001 - isola a falha de um corte
            report_progress(cid, status="failed", error_log=str(exc))
    _wait_uploads()


def _run_long_mode(
    clip_id: str,
    download_result: downloader.DownloadResult,
    words_json: list[dict],
    layout_mode: str,
    template: dict,
    broll_picker: _BRollPicker,
) -> None:
    """Modo Vídeos Longos: um único vídeo de 8-10 min feito de blocos lógicos
    em ordem cronológica, unidos com transição suave."""
    duration = download_result.duration or (words_json[-1]["end_ms"] / 1000 if words_json else 0)
    plan = viral_brain.plan_long_video(words_json, duration)
    blocks = _fit_long_blocks(plan.get("blocks") or [], words_json, duration)
    if not blocks:
        raise RuntimeError("Não foi possível montar os blocos do vídeo longo")

    hook = plan.get("hook_text") or plan.get("title") or ""
    report_progress(
        clip_id,
        progress_pct=55,
        title=plan.get("title"),
        description=plan.get("description"),
        hook_text=hook,
        viral_reasoning=" → ".join(b["summary"] for b in blocks if b.get("summary"))[:1000] or None,
        start_time=blocks[0]["start_time"],
        end_time=blocks[-1]["end_time"],
        segments_json=blocks,
    )
    _render_auto_clip(
        clip_id, download_result, words_json, blocks[0]["start_time"], blocks[-1]["end_time"],
        hook, layout_mode, template, broll_picker, segments=blocks,
    )


@celery_app.task(name="tasks.process_rerender_clip", bind=True)
def process_rerender_clip(
    self,
    clip_id: str,
    start_time: float | None = None,
    end_time: float | None = None,
    words: list[dict] | None = None,
    hook_text: str | None = None,
    subtitle_style: dict | None = None,
    layout_mode: str | None = None,
    b_roll_category: str | None = None,
    **_,
):
    """Re-renderiza um clip existente com ajustes do editor: novo início/fim,
    palavras da legenda editadas, outro template ou layout."""
    try:
        clip, source = supabase_client.get_clip_with_source(clip_id)
        if not source or not source.get("source_url"):
            raise RuntimeError("Clip sem vídeo de origem — só clips do Auto-Clipper podem ser re-renderizados")

        report_progress(clip_id, status="downloading", progress_pct=10)
        download_result = downloader.download_source_video(source["source_url"], job_id=source["id"])

        words_json = words if words else (source.get("transcript_word_json") or [])
        start = float(start_time if start_time is not None else clip["start_time"])
        end = float(end_time if end_time is not None else clip["end_time"])
        start, end = max(0.0, start), min(end, download_result.duration or end)
        if end - start < 3:
            raise RuntimeError("O corte precisa ter pelo menos 3 segundos")

        style = subtitle_style if subtitle_style is not None else (clip.get("subtitle_style_json") or {})
        layout = layout_mode or clip["layout_mode"]
        hook = hook_text if hook_text is not None else (clip.get("hook_text") or "")

        # Vídeo longo editado em blocos: mantém os blocos, salvo se o editor mudou início/fim.
        segments = clip.get("segments_json") if start_time is None and end_time is None else None
        report_progress(clip_id, progress_pct=40, start_time=start, end_time=end, hook_text=hook)
        _render_auto_clip(
            clip_id,
            download_result,
            words_json,
            start,
            end,
            hook,
            layout,
            subtitle_engine.resolve_template(style),
            _BRollPicker(b_roll_category, download_result.job_dir),
            segments=segments or None,
            viral_score=clip.get("viral_score"),
        )
    except Exception as exc:  # noqa: BLE001
        report_progress(clip_id, status="failed", error_log=str(exc))
        raise


@celery_app.task(name="tasks.process_faceless_generator", bind=True)
def process_faceless_generator(
    self,
    clip_id: str,
    project_id: str,
    script_topic: str,
    voice_profile_id: str | None = None,
    voice_profile: dict | None = None,
    b_roll_category: str | None = None,
    subtitle_style: dict | None = None,
    **_,
):
    """Roteiro IA -> narração clonada -> B-Roll + zoom -> legendas -> thumbnail."""
    job_dir = os.path.join(settings.media_worker_tmp_dir, clip_id)
    os.makedirs(job_dir, exist_ok=True)
    template = subtitle_engine.resolve_template(subtitle_style)

    try:
        report_progress(clip_id, status="analyzing_ai", progress_pct=10)
        with gpu_lifecycle.gpu_stage("roteiro_ia", release=[gpu_lifecycle.release_llm]):
            script = viral_brain.generate_faceless_script(script_topic)
        hook = script.get("hook") or script_topic
        report_progress(clip_id, progress_pct=25, title=script_topic, hook_text=hook)

        if voice_profile_id and not voice_profile:
            voice_profile = supabase_client.get_voice_profile(voice_profile_id)
            if voice_profile and voice_profile.get("sample_storage_path"):
                sample_local_path = os.path.join(job_dir, "voice_sample.wav")
                supabase_client.download_from_storage(
                    "voice_samples", voice_profile["sample_storage_path"], sample_local_path
                )
                voice_profile["sample_storage_path"] = sample_local_path

        report_progress(clip_id, status="cloning_voice", progress_pct=40)
        narration_path = os.path.join(job_dir, "narration.wav")
        with gpu_lifecycle.gpu_stage("narracao_tts", release=[gpu_lifecycle.release_tts]):
            voice_cloner.synthesize_narration(script["full_script"], narration_path, voice_profile)

        report_progress(clip_id, status="transcribing", progress_pct=55)
        # Whisper sai da VRAM antes do render: o NVENC precisa do espaço.
        with gpu_lifecycle.gpu_stage("transcricao", release=[gpu_lifecycle.release_whisper]):
            narration_transcription = transcriber.transcribe_audio(narration_path, language="pt")
            words_json = transcriber.words_to_json(narration_transcription)
        ass_path = os.path.join(job_dir, "subtitles.ass")
        subtitle_engine.generate_ass_subtitles(words_json, ass_path, template, hook)

        broll_local_path = _BRollPicker(b_roll_category, job_dir).pick()

        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=75)
        render_output_path = os.path.join(job_dir, "final.mp4")
        video_composer.render_faceless_broll(
            broll_local_path, narration_path, ass_path, render_output_path, progress_color=_progress_color(template)
        )

        report_progress(clip_id, status="generating_thumb", progress_pct=90)
        thumbnail_path = os.path.join(job_dir, "thumbnail.jpg")
        best_frame = thumbnail_and_publisher.extract_best_expression_frame(broll_local_path, 0, 5)
        thumbnail_and_publisher.generate_thumbnail(best_frame, hook, thumbnail_path)

        _finalize_and_upload(clip_id, render_output_path, thumbnail_path)

    except Exception as exc:  # noqa: BLE001
        report_progress(clip_id, status="failed", error_log=str(exc))
        raise


@celery_app.task(name="tasks.process_dubbing_translator", bind=True)
def process_dubbing_translator(
    self, clip_id: str, project_id: str, source_id: str, source_url: str, subtitle_style: dict | None = None, **_
):
    """Baixa, transcreve, re-narra com o timbre original clonado, legenda,
    renderiza em smart_face_crop e gera thumbnail."""
    template = subtitle_engine.resolve_template(subtitle_style)
    try:
        report_progress(clip_id, status="downloading", progress_pct=5)
        download_result = downloader.download_source_video(source_url, job_id=source_id)
        _report_source_meta(clip_id, source_id, download_result)

        report_progress(clip_id, status="transcribing", progress_pct=25)
        with gpu_lifecycle.gpu_stage("transcricao", release=[gpu_lifecycle.release_whisper]):
            transcription = transcriber.transcribe_audio(download_result.audio_path)
            words_json = transcriber.words_to_json(transcription)
        report_progress(clip_id, progress_pct=35, transcript_word_json=words_json, source_id=source_id)

        clip_dir = os.path.join(download_result.job_dir, "clips", clip_id)
        os.makedirs(clip_dir, exist_ok=True)

        report_progress(clip_id, status="analyzing_ai", progress_pct=40, title="Dublagem PT-BR")
        if transcription.language == "pt":
            translated_text = transcription.full_text
        else:
            with gpu_lifecycle.gpu_stage("traducao_ia", release=[gpu_lifecycle.release_llm]):
                translated_text = viral_brain.translate_to_portuguese(transcription.full_text)

        report_progress(clip_id, status="cloning_voice", progress_pct=50)
        # Amostra de 12s a partir da primeira fala, para clonar o timbre original.
        first_word_s = words_json[0]["start_ms"] / 1000 if words_json else 0.0
        speaker_sample = voice_cloner.prepare_speaker_sample(
            download_result.audio_path, os.path.join(clip_dir, "speaker.wav"), start_s=first_word_s
        )
        dubbed_audio_path = os.path.join(clip_dir, "dubbed_pt.wav")
        with gpu_lifecycle.gpu_stage("narracao_tts", release=[gpu_lifecycle.release_tts]):
            voice_cloner.synthesize_narration(
                translated_text,
                dubbed_audio_path,
                {"engine": "xtts_v2", "language": "pt-BR", "sample_storage_path": speaker_sample},
            )

        # Legenda a partir do áudio DUBLADO (os tempos do original não batem com o PT).
        report_progress(clip_id, status="transcribing", progress_pct=60)
        with gpu_lifecycle.gpu_stage("transcricao", release=[gpu_lifecycle.release_whisper]):
            dubbed_words = transcriber.words_to_json(transcriber.transcribe_audio(dubbed_audio_path, language="pt"))
        ass_path = os.path.join(clip_dir, "subtitles.ass")
        subtitle_engine.generate_ass_subtitles(dubbed_words, ass_path, template)

        full_duration = download_result.duration or 60.0

        report_progress(clip_id, status="tracking_faces", progress_pct=65)
        crop_result = face_tracker.compute_dynamic_crop(download_result.video_path, 0, full_duration)
        crop_expr = face_tracker.build_ffmpeg_crop_expression(crop_result)

        report_progress(clip_id, status="rendering_ffmpeg", progress_pct=78)
        render_output_path = os.path.join(clip_dir, "final.mp4")
        video_composer.render_smart_face_crop(
            download_result.video_path, 0, full_duration, crop_expr, ass_path, render_output_path,
            progress_color=_progress_color(template),
        )
        dubbed_final_path = os.path.join(clip_dir, "final_dubbed.mp4")
        _mux_dubbed_audio(render_output_path, dubbed_audio_path, dubbed_final_path)

        report_progress(clip_id, status="generating_thumb", progress_pct=90)
        thumbnail_path = os.path.join(clip_dir, "thumbnail.jpg")
        thumbnail_and_publisher.generate_thumbnail_for_clip(
            download_result.video_path, 0, min(full_duration, 10.0), " ".join(translated_text.split()[:8]), thumbnail_path
        )

        _finalize_and_upload(clip_id, dubbed_final_path, thumbnail_path)

    except Exception as exc:  # noqa: BLE001
        report_progress(clip_id, status="failed", error_log=str(exc))
        raise


def _clamp_clip_window(
    start_time: float,
    end_time: float,
    video_duration: float,
    min_len: float = 30.0,
    max_len: float = 90.0,
) -> tuple[float, float]:
    """Normaliza o corte sugerido pelo LLM para 30-90s dentro do vídeo real.
    Modelos pequenos frequentemente devolvem trechos de poucos segundos ou
    tempos fora do vídeo; expandimos a partir do centro sugerido.
    """
    duration = video_duration if video_duration and video_duration > 0 else max(float(end_time), min_len)
    start_time, end_time = float(start_time), float(end_time)
    if end_time < start_time:
        start_time, end_time = end_time, start_time

    target_len = min(max(end_time - start_time, min_len), max_len, duration)
    center = (start_time + end_time) / 2
    start_time = max(0.0, center - target_len / 2)
    end_time = start_time + target_len
    if end_time > duration:
        end_time = duration
        start_time = max(0.0, duration - target_len)

    return start_time, end_time


def _mux_dubbed_audio(video_path: str, dubbed_audio_path: str, output_path: str) -> None:
    """Substitui a faixa de áudio do vídeo renderizado pela narração dublada."""
    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-i", dubbed_audio_path,
        "-map", "0:v", "-map", "1:a",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        output_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou ao mixar áudio dublado: {result.stderr[-2000:]}")


TEMP_MAX_AGE_HOURS = 24
UPLOAD_MAX_AGE_DAYS = 7


@celery_app.task(name="tasks.cleanup_temp_files")
def cleanup_temp_files(max_age_hours: float = TEMP_MAX_AGE_HOURS) -> dict:
    """Apaga da pasta temporária do worker os jobs sem uso há mais de 24h
    (vídeo baixado, áudio, renders intermediários). Os clipes finais já estão
    no Supabase Storage; se um re-render precisar do vídeo de origem, ele é
    baixado de novo. Sem isso o disco do Docker cresce a cada job."""
    import shutil
    import time

    root = settings.media_worker_tmp_dir
    cutoff = time.time() - max_age_hours * 3600
    upload_cutoff = time.time() - UPLOAD_MAX_AGE_DAYS * 86400
    removed, freed = 0, 0
    entries = [os.path.join(root, n) for n in (os.listdir(root) if os.path.isdir(root) else []) if n != "uploads"]
    up = os.path.join(root, "uploads")
    # Vídeos enviados do PC ficam 7 dias (permitem re-render/variações sem reenviar).
    entries += [os.path.join(up, n) for n in (os.listdir(up) if os.path.isdir(up) else [])]
    for path in entries:
        limit = upload_cutoff if os.path.dirname(path) == up else cutoff
        try:
            # Última modificação de QUALQUER arquivo dentro: job em andamento nunca é apagado.
            newest = os.path.getmtime(path)
            size = 0
            for base, _, files in os.walk(path):
                for f in files:
                    fp = os.path.join(base, f)
                    st = os.stat(fp)
                    newest = max(newest, st.st_mtime)
                    size += st.st_size
            if newest > limit:
                continue
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
            removed += 1
            freed += size
        except OSError as exc:
            print(f"[cleanup] não removi {path}: {exc}")
    print(f"[cleanup] {removed} itens removidos, {freed / 1e9:.2f} GB liberados")
    return {"removed": removed, "freed_gb": round(freed / 1e9, 2)}


@celery_app.task(name="tasks.process_multiply_clip", bind=True)
def process_multiply_clip(
    self,
    clip_id: str,
    count: int = 5,
    templates: list[str] | None = None,
    layouts: list[str] | None = None,
    positions: list[str] | None = None,
    b_roll_category: str | None = None,
    **_,
):
    """Multiplicador (Scale): transforma UM corte pronto em N variações, cada
    uma com headline, gancho, descrição, template de legenda, posição e
    layout diferentes. Cada variação vira um clip novo no mesmo projeto."""
    _RENDER_CACHE.clear()
    count = max(1, min(int(count or 5), MAX_VARIATIONS))
    templates = [t for t in (templates or []) if t in subtitle_engine.TEMPLATES] or list(subtitle_engine.TEMPLATES)
    layouts = [l for l in (layouts or []) if l in ("smart_face_crop", "split_screen")] or ["smart_face_crop"]
    positions = [p for p in (positions or []) if p in subtitle_engine.VALID_POSITIONS] or [None]

    clip, source = supabase_client.get_clip_with_source(clip_id)
    if not source or not source.get("source_url"):
        raise RuntimeError("Só clips do Auto-Clipper podem ser multiplicados")
    download_result = downloader.download_source_video(source["source_url"], job_id=source["id"])
    words_json = source.get("transcript_word_json") or []
    segments = clip.get("segments_json") or None
    start, end = float(clip["start_time"]), float(clip["end_time"])
    excerpt = " ".join(w["word"] for w in words_json if start * 1000 <= w["start_ms"] < end * 1000)
    with gpu_lifecycle.gpu_stage("variacoes_ia", release=[gpu_lifecycle.release_llm]):
        variants = viral_brain.generate_variations(excerpt, clip.get("title") or "Corte", count)
    credit = downloader.credit_line(download_result)
    for v in variants:
        if credit and credit not in v["description"]:
            v["description"] = f"{v['description'].rstrip()}\n\n{credit}"[:2200]

    broll_picker = _BRollPicker(b_roll_category, download_result.job_dir)
    for i, v in enumerate(variants):
        template_id = templates[i % len(templates)]
        layout = layouts[(i // len(templates)) % len(layouts)]
        position = positions[i % len(positions)]
        style = {"template": template_id, **({"position": position} if position else {})}
        new_id = supabase_client.create_clip_row(clip["project_id"], clip.get("source_id"), layout, style)
        report_progress(
            new_id, progress_pct=10, title=v["title"], description=v["description"], hook_text=v["hook_text"],
            viral_score=clip.get("viral_score"),
            viral_reasoning=f"Variação {i + 1}/{count} · ângulo: {v.get('angle') or '—'} · template {template_id}",
            start_time=start, end_time=end, segments_json=segments,
        )
        try:
            _render_auto_clip(
                new_id, download_result, words_json, start, end, v["hook_text"], layout,
                subtitle_engine.resolve_template(style), broll_picker,
                segments=segments, viral_score=clip.get("viral_score"), background_upload=True,
            )
        except Exception as exc:  # noqa: BLE001 - uma variação falhar não para as outras
            if layout == "split_screen" and "b_roll" in str(exc).lower():
                exc = RuntimeError("Split-Screen precisa de vídeos na Biblioteca de B-Roll")
            report_progress(new_id, status="failed", error_log=str(exc))
    _wait_uploads()
    _RENDER_CACHE.clear()


BROLL_CATEGORIES = ("GTA 6", "Subway Surfers", "Minecraft", "Satisfying", "Other")
BROLL_MAX_BYTES = 48 * 1024 * 1024   # limite de upload do Supabase (plano grátis: 50 MB)
BROLL_MAX_SECONDS = 180


@celery_app.task(name="tasks.import_to_broll")
def import_to_broll(urls: list[str], category: str = "Other") -> dict:
    """ViceScrap -> Biblioteca de B-Roll: baixa cada vídeo, tira o áudio,
    reduz para 720p cabendo em 48 MB (até 3 min) e cadastra na biblioteca."""
    import uuid as _uuid

    category = category if category in BROLL_CATEGORIES else "Other"
    client = supabase_client.get_client()
    ok, failed = 0, []
    for url in urls:
        job = f"scrap_{_uuid.uuid4().hex[:10]}"
        try:
            dl = downloader.download_source_video(url, job_id=job)
            duration = min(dl.duration or BROLL_MAX_SECONDS, BROLL_MAX_SECONDS)
            out = os.path.join(dl.job_dir, "broll.mp4")
            _make_broll(dl.video_path, out, duration)
            path = f"scrap/{job}.mp4"
            supabase_client.upload_to_storage(B_ROLLS_BUCKET, path, out, "video/mp4")
            client.table("b_roll_library").insert({
                "title": (dl.title or url)[:200], "category": category,
                "storage_path": path, "duration": round(duration, 2),
            }).execute()
            ok += 1
        except Exception as exc:  # noqa: BLE001 - um vídeo ruim não para o lote
            failed.append({"url": url, "error": str(exc)[:300]})
    print(f"[import_to_broll] {ok} importados, {len(failed)} falharam: {failed}")
    return {"imported": ok, "failed": failed}



def _make_broll(src: str, out: str, duration: float, max_bytes: int | None = BROLL_MAX_BYTES) -> None:
    """B-Roll: sem áudio, até 720p/30fps; com max_bytes, a taxa de bits cabe no limite."""
    kbps = int(min(4000, max_bytes * 8 / 1000 / max(duration, 1) * 0.92)) if max_bytes else 3000
    r = subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", src, "-t", f"{duration:.2f}", "-an",
        "-vf", "scale='min(1280,iw)':-2,fps=30", "-c:v", "libx264", "-preset", "veryfast",
        "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-movflags", "+faststart", out,
    ], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-500:])


def _safe_name(text: str) -> str:
    import re as _re
    return (_re.sub(r"[^A-Za-z0-9À-ÿ _.-]+", "", text or "video").strip() or "video")[:80]


@celery_app.task(name="tasks.download_to_pc")
def download_to_pc(urls: list[str]) -> dict:
    """ViceScrap -> PC: baixa os vídeos em MP4 para C:\\ViceScale\\downloads\\<data>."""
    import datetime as _dt
    import shutil
    import uuid as _uuid

    day_dir = os.path.join(DOWNLOADS_DIR, _dt.date.today().isoformat())
    os.makedirs(day_dir, exist_ok=True)
    ok, failed = 0, []
    for url in urls:
        job = f"dl_{_uuid.uuid4().hex[:10]}"
        try:
            dl = downloader.download_source_video(url, job_id=job)
            dest = os.path.join(day_dir, f"{_safe_name(dl.title)}_{job[-4:]}.mp4")
            shutil.copy(dl.video_path, dest)
            shutil.rmtree(dl.job_dir, ignore_errors=True)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            failed.append({"url": url, "error": str(exc)[:300]})
    print(f"[download_to_pc] {ok} baixados em {day_dir}, {len(failed)} falharam")
    return {"downloaded": ok, "folder": day_dir, "failed": failed}


PACK_DEFAULT_QUERIES = [
    "GTA 6 gameplay", "GTA 6 trailer 4k", "GTA 6 Vice City", "GTA 6 cars", "GTA 6 beach",
    "GTA 6 night city", "GTA 6 police chase", "GTA 6 map", "GTA 6 Lucia Jason", "GTA 6 nature",
]


@celery_app.task(name="tasks.build_broll_pack")
def build_broll_pack(queries: list[str] | None = None, per_query: int = 6, category: str = "GTA 6",
                     clip_seconds: float = 90.0) -> dict:
    """Pack de vídeos: busca cada termo (ViceScrap/YouTube), baixa os mais vistos,
    converte em B-Roll (sem áudio, 720p, até clip_seconds) e guarda NO PC
    (C:\\ViceScale\\broll_pack). Cadastra na Biblioteca com o crédito do autor.
    Fica fora do Supabase: o plano grátis tem só 1 GB de armazenamento."""
    import shutil
    import uuid as _uuid
    from modules import scraper

    category = category if category in BROLL_CATEGORIES else "Other"
    client = supabase_client.get_client()
    existing = {r["title"] for r in client.table("b_roll_library").select("title").execute().data}
    cat_dir = os.path.join(PACK_DIR, _safe_name(category).replace(" ", "_"))
    os.makedirs(cat_dir, exist_ok=True)
    ok, failed = 0, []
    for q in queries or PACK_DEFAULT_QUERIES:
        try:
            items = scraper.search(q, "youtube", limit=per_query * 2)
        except Exception as exc:  # noqa: BLE001
            failed.append({"query": q, "error": str(exc)[:200]})
            continue
        taken = 0
        for it in items:
            if taken >= per_query:
                break
            if (it.get("duration") or 0) > 1800:   # pula lives/vídeos gigantes
                continue
            title = f"{(it.get('title') or q)[:150]} — créditos: {it.get('uploader') or 'autor original'}"
            if title in existing:
                continue
            job = f"pack_{_uuid.uuid4().hex[:10]}"
            try:
                dl = downloader.download_source_video(it["url"], job_id=job)
                dur = min(dl.duration or clip_seconds, clip_seconds)
                name = f"{job}.mp4"
                _make_broll(dl.video_path, os.path.join(cat_dir, name), dur, max_bytes=None)
                shutil.rmtree(dl.job_dir, ignore_errors=True)
                rel = f"{os.path.basename(cat_dir)}/{name}"
                client.table("b_roll_library").insert({
                    "title": title[:200], "category": category,
                    "storage_path": f"{LOCAL_PACK_PREFIX}{rel}", "duration": round(dur, 2),
                }).execute()
                existing.add(title)
                ok += 1
                taken += 1
            except Exception as exc:  # noqa: BLE001
                failed.append({"url": it["url"], "error": str(exc)[:200]})
    print(f"[build_broll_pack] {ok} vídeos no pack, {len(failed)} falhas")
    return {"added": ok, "failed": failed}



@celery_app.task(name="tasks.repost_videos")
def repost_videos(
    urls: list[str],
    language: str = "pt-BR",
    credit: bool = True,
    schedule: dict | None = None,
    project_name: str | None = None,
) -> dict:
    """ViceRepost: cada link vira um clip pronto (9:16, legenda traduzida pela
    IA, crédito ao autor) num projeto "ViceRepost". Com `schedule`
    ({per_day, start_date, from_hour, to_hour}), já agenda no YouTube Shorts."""
    import shutil
    import uuid as _uuid
    from modules import repost

    client = supabase_client.get_client()
    project = client.table("projects").insert({
        "name": project_name or f"ViceRepost {datetime_now_label()}",
        "project_type": "auto_clipper", "status": "processing",
    }).execute().data[0]
    done: list[dict] = []
    failed: list[dict] = []
    for url in urls:
        job = f"repost_{_uuid.uuid4().hex[:10]}"
        clip_id = None
        try:
            meta = repost.fetch_meta(url)
            source = client.table("source_media").insert({"project_id": project["id"], "source_url": url,
                                                          "title": meta["title"][:200]}).execute().data[0]
            clip_id = supabase_client.create_clip_row(project["id"], source["id"], "smart_face_crop", {})
            report_progress(clip_id, status="downloading", progress_pct=10)
            dl = downloader.download_source_video(url, job_id=job)
            report_progress(clip_id, status="analyzing_ai", progress_pct=40)
            caption = repost.build_caption(meta, language, credit)
            report_progress(clip_id, status="rendering_ffmpeg", progress_pct=60,
                            title=caption["title"], description=caption["description"], hook_text=caption["title"])
            out = os.path.join(dl.job_dir, "repost.mp4")
            handle = (meta.get("uploader_id") or meta.get("uploader") or "").lstrip("@")
            duration = repost.to_vertical(dl.video_path, out, credit_text=f"créditos: @{handle}" if credit and handle else None)
            thumb = os.path.join(dl.job_dir, "thumbnail.jpg")
            thumbnail_and_publisher.generate_thumbnail_for_clip(out, 0, min(duration, 8), caption["title"], thumb)
            report_progress(clip_id, start_time=0, end_time=round(duration, 2),
                            viral_reasoning=f"Repost de {meta['uploader']} ({meta['platform']}), legenda traduzida para {language}.")
            _finalize_and_upload(clip_id, out, thumb)
            done.append({"clip_id": clip_id, **caption})
            shutil.rmtree(dl.job_dir, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001 - um post ruim não para o lote
            failed.append({"url": url, "error": str(exc)[:300]})
            if clip_id:
                report_progress(clip_id, status="failed", error_log=str(exc)[:2000])

    scheduled = 0
    if schedule and done:
        taken = [
            datetime_parse(r["scheduled_for"]) for r in
            client.table("scheduled_posts").select("scheduled_for").eq("status", "pending").execute().data
            if r.get("scheduled_for")
        ]
        slots = repost.schedule_slots(len(done), int(schedule.get("per_day", 3)), schedule.get("start_date"),
                                      int(schedule.get("from_hour", 12)), int(schedule.get("to_hour", 21)), taken)
        rows = [{"clip_id": d["clip_id"], "platform": "youtube_shorts", "status": "pending", "hashtags": [],
                 "caption": d["description"], "scheduled_for": t.astimezone().isoformat()} for d, t in zip(done, slots)]
        if rows:
            client.table("scheduled_posts").insert(rows).execute()
            scheduled = len(rows)
    client.table("projects").update({"status": "completed" if done else "failed"}).eq("id", project["id"]).execute()
    print(f"[repost] {len(done)} prontos, {scheduled} agendados, {len(failed)} falharam: {failed}")
    return {"project_id": project["id"], "done": len(done), "scheduled": scheduled, "failed": failed}


def datetime_now_label() -> str:
    from datetime import datetime as _dt
    return _dt.now().strftime("%d/%m %H:%M")


def datetime_parse(value: str):
    from datetime import datetime as _dt
    return _dt.fromisoformat(value.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


@celery_app.task(name="tasks.run_repost_rules")
def run_repost_rules() -> dict:
    """Repost automático: para cada regra ativa, busca a fonte (perfil,
    hashtag ou termo), pega os posts novos acima do mínimo de views e reposta
    com tradução + crédito, agendando no ritmo da regra. Respeita o limite
    diário de cada regra e nunca reposta o mesmo link duas vezes."""
    from datetime import date
    from modules import repost, scraper

    rules = repost.load_rules()
    today = date.today().isoformat()
    total = 0
    for rule in rules:
        if not rule.get("enabled"):
            continue
        used = rule.get("count_today", 0) if rule.get("day") == today else 0
        room = int(rule.get("max_per_day", 3)) - used
        if room <= 0:
            continue
        try:
            items = scraper.search(rule["query"], rule.get("platform", "youtube"), limit=30)
        except Exception as exc:  # noqa: BLE001
            rule["last_error"] = str(exc)[:300]
            continue
        seen = set(rule.get("seen", []))
        fresh = [it["url"] for it in items
                 if it["url"] not in seen and (it.get("views") or 0) >= int(rule.get("min_views", 0))][:room]
        if not fresh:
            rule["last_run"] = datetime_now_label()
            continue
        repost_videos.delay(
            fresh, rule.get("language", "pt-BR"), True,
            {"per_day": rule.get("max_per_day", 3), "from_hour": rule.get("from_hour", 12), "to_hour": rule.get("to_hour", 21)},
            f"Repost automático: {rule['query']}",
        )
        rule["seen"] = (list(seen) + fresh)[-500:]
        rule["day"], rule["count_today"] = today, used + len(fresh)
        rule["last_run"], rule["last_error"] = datetime_now_label(), None
        total += len(fresh)
    repost.save_rules(rules)
    return {"queued": total}



FALLBACK_SHORT_SOURCE_S = 180.0


def _fallback_windows(
    candidates: list[dict], download_result: downloader.DownloadResult, words: list[dict]
) -> list[tuple[dict, float, float]]:
    """Nenhum trecho tem 30s de FALA (trailer, gameplay com pouca narração):
    em vez de falhar, gera o corte mantendo as pausas, porque nelas está a ação.
    - vídeo de até 3 min: o vídeo inteiro (até 90s);
    - vídeo maior: o melhor momento da IA, ajustado para 35-90s."""
    duration = download_result.duration or (words[-1]["end_ms"] / 1000 if words else 0)
    if duration < MIN_ACCEPTABLE_OUT:
        return []
    best = max(candidates, key=lambda c: c.get("viral_score", 0)) if candidates else {}
    name = (best.get("title") or download_result.title or "Corte")[:50]
    cand = {
        **best,
        "title": name,
        "viral_score": min(int(best.get("viral_score") or 55), 70),
        "description": best.get("description") or f"{name} {viral_brain.DEFAULT_CTA}",
        "viral_reasoning": "Pouca fala no vídeo: corte mantendo as pausas (a ação na tela segura o ritmo).",
        "keep_pauses": True,
    }
    if duration <= FALLBACK_SHORT_SOURCE_S:
        return [(cand, 0.0, min(duration, SHORT_MAX_OUT))]
    try:
        start, end = _clamp_clip_window(best["start_time"], best["end_time"], duration,
                                        min_len=SHORT_MIN_OUT, max_len=SHORT_MAX_OUT)
    except (KeyError, TypeError, ValueError):
        start, end = 0.0, min(duration, 60.0)
    start, end = _snap_window(words, start, end, duration)
    return [(cand, start, min(end, start + SHORT_MAX_OUT))]



@celery_app.task(name="tasks.build_post_pack")
def build_post_pack(start_iso: str, end_iso: str) -> dict:
    """Pacote da semana: baixa os vídeos agendados no período para
    C:\\ViceScale\\downloads\\pacote_<início>, numerados na ordem dos horários,
    + roteiro.md / roteiro.csv (título, descrição, data e hora) e um .txt por
    vídeo para colar no YouTube Studio ao programar."""
    import csv
    import re
    from datetime import datetime

    client = supabase_client.get_client()
    posts = (
        client.table("scheduled_posts")
        .select("id, scheduled_for, caption, platform, viral_clips(title, output_storage_path, retention_map)")
        .eq("status", "pending").gte("scheduled_for", start_iso).lte("scheduled_for", end_iso)
        .order("scheduled_for").execute().data
    ) or []
    start_local = datetime.fromisoformat(start_iso.replace("Z", "+00:00")).astimezone(_BRT)
    folder = os.path.join("/downloads", f"pacote_{start_local:%Y-%m-%d}")
    os.makedirs(folder, exist_ok=True)
    rows, md = [], [f"# Pacote de postagem — a partir de {start_local:%d/%m/%Y}", "",
                    "No YouTube Studio: Criar > Enviar vídeos > selecione os MP4 desta pasta (até 15 por vez).",
                    "Para cada vídeo: cole título e descrição do .txt de mesmo número e, em Visibilidade,",
                    "escolha Programar com a data e a hora abaixo.", ""]
    for n, post in enumerate(posts, start=1):
        clip = post.get("viral_clips") or {}
        if not clip.get("output_storage_path"):
            continue
        cr = (clip.get("retention_map") or {}).get("copyright") or {}
        if cr.get("risky") and not cr.get("music_removed"):
            print(f"[post_pack] pulado (risco de copyright, música não removida): {clip.get('title')!r}")
            continue
        when = datetime.fromisoformat(post["scheduled_for"].replace("Z", "+00:00")).astimezone(_BRT)
        title = (clip.get("title") or "Corte")[:100]
        safe = re.sub(r'[\\/:*?"<>|]+', "", title)[:60].strip() or "corte"
        base = f"{n:02d} - {when:%d-%m %Hh%M} - {safe}"
        supabase_client.download_from_storage(RENDERED_CLIPS_BUCKET, clip["output_storage_path"], os.path.join(folder, f"{base}.mp4"))
        desc = post.get("caption") or title
        with open(os.path.join(folder, f"{base}.txt"), "w", encoding="utf-8") as f:
            f.write(f"TÍTULO:\n{title}\n\nDESCRIÇÃO:\n{desc}\n\nPROGRAMAR PARA: {when:%d/%m/%Y às %H:%M}\n")
        rows.append({"numero": n, "data": f"{when:%d/%m/%Y}", "hora": f"{when:%H:%M}", "titulo": title,
                     "descricao": desc, "arquivo": f"{base}.mp4", "post_id": post["id"]})
        md += [f"## {n:02d}. {when:%d/%m %H:%M} — {title}", "", desc, "", f"Arquivo: `{base}.mp4`", ""]
    with open(os.path.join(folder, "roteiro.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    with open(os.path.join(folder, "roteiro.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["numero", "data", "hora", "titulo", "descricao", "arquivo", "post_id"], delimiter=";")
        w.writeheader()
        w.writerows(rows)
    win_folder = "C:\\ViceScale\\downloads\\" + os.path.basename(folder)
    print(f"[post_pack] {len(rows)} vídeos em {win_folder}")
    return {"count": len(rows), "folder": win_folder, "post_ids": [r["post_id"] for r in rows]}
