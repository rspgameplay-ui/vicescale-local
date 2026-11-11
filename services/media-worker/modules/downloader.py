"""Módulo 1: Ingestão multiplataforma sem marca d'água.

Usa `yt-dlp` para baixar vídeos do YouTube, TikTok, Twitch, Kick ou Instagram
Reels na melhor qualidade MP4 disponível, e extrai a faixa de áudio em WAV
16kHz mono (formato ideal de entrada para o faster-whisper).
"""
import json
import os
import subprocess
import uuid
from dataclasses import dataclass

import yt_dlp

from config import settings


@dataclass
class DownloadResult:
    video_path: str
    audio_path: str
    title: str
    duration: float
    job_dir: str
    uploader: str = ""        # canal/autor original (crédito)
    webpage_url: str = ""
    platform: str = ""


def _save_meta(out_dir: str, info: dict) -> dict:
    meta = {
        "title": info.get("title") or "",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "uploader_id": info.get("uploader_id") or info.get("channel_handle") or "",
        "webpage_url": info.get("webpage_url") or "",
        "platform": (info.get("extractor_key") or "").replace("Tab", ""),
    }
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return meta


def _load_meta(out_dir: str) -> dict:
    try:
        with open(os.path.join(out_dir, "meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def credit_line(result: "DownloadResult") -> str:
    """Crédito ao criador original (vazio para vídeo enviado do PC)."""
    if not result.uploader:
        return ""
    handle = result.uploader if result.uploader.startswith("@") else f"@{result.uploader}"
    plat = result.platform or "YouTube"
    return f"🎥 Créditos: {handle} ({plat})" + (f" — {result.webpage_url}" if result.webpage_url else "")


class DownloadError(Exception):
    pass


def _job_dir(job_id: str) -> str:
    path = os.path.join(settings.media_worker_tmp_dir, job_id)
    os.makedirs(path, exist_ok=True)
    return path


def download_source_video(source_url: str, job_id: str | None = None) -> DownloadResult:
    """Baixa o vídeo de origem (YouTube/TikTok/Twitch/Kick/Instagram) via yt-dlp.

    Retorna o caminho do MP4 final (bestvideo+bestaudio remuxado) e metadados.
    """
    job_id = job_id or str(uuid.uuid4())
    out_dir = _job_dir(job_id)
    output_template = os.path.join(out_dir, "source.%(ext)s")

    cached_video = os.path.join(out_dir, "source.mp4")
    cached_audio = os.path.join(out_dir, "audio_16k_mono.wav")
    if os.path.exists(cached_video) and os.path.exists(cached_audio):
        meta = _load_meta(out_dir)
        if not meta and source_url.startswith("http"):
            # Baixado antes de existir o registro do autor: busca só os metadados (rápido).
            try:
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
                    meta = _save_meta(out_dir, ydl.extract_info(source_url, download=False))
            except Exception:  # noqa: BLE001 - sem metadados o corte sai só sem crédito
                meta = {}
        return DownloadResult(
            video_path=cached_video,
            audio_path=cached_audio,
            title=meta.get("title", ""),
            duration=_probe_duration(cached_video),
            job_dir=out_dir,
            uploader=meta.get("uploader_id") or meta.get("uploader", ""),
            webpage_url=meta.get("webpage_url", ""),
            platform=meta.get("platform", ""),
        )

    if source_url.startswith(UPLOAD_SCHEME):
        return _use_uploaded_file(source_url, out_dir)

    ydl_opts = {
        # Prioriza explicitamente o codec H.264 (avc1): é o único que o
        # OpenCV (face_tracker.py / thumbnail_and_publisher.py) decodifica
        # de forma confiável. VP9/AV1 (comuns em uploads recentes do
        # YouTube) renderizam bem via FFmpeg puro, mas falham silenciosamente
        # no cv2.VideoCapture. Cai pro melhor disponível se não houver avc1.
        "format": (
            "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
            "best[vcodec^=avc1]/"
            "bv*+ba/b"
        ),
        "outtmpl": output_template,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        "postprocessors": [
            {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
        ],
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(source_url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc)
        if not any(k in msg for k in ("Sign in", "age", "cookies", "login", "private")):
            raise DownloadError(f"Falha ao baixar {source_url}: {exc}") from exc
        # Restrição de idade / login: usa a sessão do YouTube salva pelo conectar-redes.ps1.
        info = _download_with_session(source_url, ydl_opts, msg)

    video_path = os.path.join(out_dir, "source.mp4")
    if not os.path.exists(video_path):
        # yt-dlp pode ter mantido a extensão original quando o remux falhou
        candidates = [f for f in os.listdir(out_dir) if f.startswith("source.")]
        if not candidates:
            raise DownloadError("yt-dlp não produziu nenhum arquivo de saída")
        video_path = os.path.join(out_dir, candidates[0])

    audio_path = extract_audio_wav(video_path, out_dir)
    meta = _save_meta(out_dir, info)

    return DownloadResult(
        video_path=video_path,
        audio_path=audio_path,
        title=info.get("title", "untitled"),
        duration=float(info.get("duration") or 0.0),
        job_dir=out_dir,
        uploader=meta.get("uploader_id") or meta.get("uploader", ""),
        webpage_url=meta.get("webpage_url", ""),
        platform=meta.get("platform", ""),
    )


def _download_with_session(source_url: str, ydl_opts: dict, original_error: str) -> dict:
    from modules.scraper import _cookies_file

    platform = "instagram_reels" if "instagram.com" in source_url else "tiktok" if "tiktok.com" in source_url else "youtube_shorts"
    cookies = _cookies_file(platform)
    if not cookies:
        raise DownloadError(
            "Este vídeo exige login (restrição de idade ou privado). Conecte sua conta com o "
            "conectar-redes.ps1 e tente de novo."
        )
    try:
        with yt_dlp.YoutubeDL({**ydl_opts, "cookiefile": cookies}) as ydl:
            return ydl.extract_info(source_url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(
            "O YouTube bloqueou o download mesmo com a sua conta logada (vídeo com restrição de idade). "
            f"Detalhe: {str(exc)[:300]}"
        ) from exc
    finally:
        if os.path.exists(cookies):
            os.remove(cookies)


UPLOAD_SCHEME = "upload://"
UPLOADS_DIR_NAME = "uploads"


def uploads_dir() -> str:
    path = os.path.join(settings.media_worker_tmp_dir, UPLOADS_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def _video_codec(path: str) -> str:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True,
    )
    return r.stdout.strip()


def _use_uploaded_file(source_url: str, out_dir: str) -> DownloadResult:
    """Vídeo enviado do PC (upload://<id>__<nome>). Celulares gravam em HEVC,
    que o OpenCV não lê com confiança: nesse caso convertemos para H.264."""
    file_id = os.path.basename(source_url[len(UPLOAD_SCHEME):])
    uploaded = os.path.join(uploads_dir(), file_id)
    if not os.path.exists(uploaded):
        raise DownloadError("Arquivo enviado não encontrado (uploads expiram em 7 dias). Envie o vídeo de novo.")
    video_path = os.path.join(out_dir, "source.mp4")
    if _video_codec(uploaded) == "h264" and uploaded.lower().endswith(".mp4"):
        if not os.path.exists(video_path):
            os.link(uploaded, video_path)  # mesmo volume: sem cópia, sem espaço extra
    else:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", uploaded, "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", video_path],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            raise DownloadError(f"Não consegui converter o vídeo enviado: {r.stderr[-1000:]}")
    audio_path = extract_audio_wav(video_path, out_dir)
    name = file_id.split("__", 1)[-1]
    return DownloadResult(
        video_path=video_path,
        audio_path=audio_path,
        title=os.path.splitext(name)[0].replace("_", " ")[:200],
        duration=_probe_duration(video_path),
        job_dir=out_dir,
    )


def _probe_duration(path: str) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def extract_audio_wav(video_path: str, out_dir: str) -> str:
    """Extrai a faixa de áudio em WAV 16kHz mono PCM, formato ideal para o Whisper."""
    audio_path = os.path.join(out_dir, "audio_16k_mono.wav")
    cmd = [
        "ffmpeg",
        "-y",
        "-i", video_path,
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        audio_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise DownloadError(f"ffmpeg falhou ao extrair áudio: {result.stderr}")
    return audio_path
