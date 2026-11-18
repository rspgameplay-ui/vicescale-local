"""Módulo 1: Ingestão multiplataforma sem marca d'água.

Usa `yt-dlp` para baixar vídeos do YouTube, TikTok, Twitch, Kick ou Instagram
Reels na melhor qualidade MP4 disponível, e extrai a faixa de áudio em WAV
16kHz mono (formato ideal de entrada para o faster-whisper).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass, replace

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
    partial: bool = False     # só áudio baixado; vídeo vem por trecho (download_section)
    source_url: str = ""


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


SOURCE_MARKER = "source_url.txt"
_CACHE_FILES = ("source.mp4", "audio_16k_mono.wav")


def _write_source_marker(out_dir: str, source_url: str) -> None:
    try:
        with open(os.path.join(out_dir, SOURCE_MARKER), "w", encoding="utf-8") as fh:
            fh.write(source_url.strip())
    except OSError:
        pass


def _link_from_cache(source_url: str, out_dir: str) -> bool:
    """Procura outro job na pasta temporária com o mesmo vídeo de origem
    (marcador `source_url.txt`) e cria hardlinks de source.mp4 + WAV aqui.
    Os metadados (crédito do autor) são copiados junto."""
    root = settings.media_worker_tmp_dir
    url = source_url.strip()
    try:
        names = os.listdir(root)
    except OSError:
        return False
    for name in names:
        other = os.path.join(root, name)
        if os.path.abspath(other) == os.path.abspath(out_dir):
            continue
        marker = os.path.join(other, SOURCE_MARKER)
        try:
            with open(marker, encoding="utf-8") as fh:
                if fh.read().strip() != url:
                    continue
        except OSError:
            continue
        if not all(os.path.exists(os.path.join(other, f)) for f in _CACHE_FILES):
            continue
        try:
            for f in _CACHE_FILES:
                src, dst = os.path.join(other, f), os.path.join(out_dir, f)
                if not os.path.exists(dst):
                    os.link(src, dst)
                    # Renova o mtime: o cleanup de 24h olha a data dos arquivos.
                    os.utime(dst)
            # meta.json é regravado no lugar (_save_meta): cópia, não hardlink.
            meta_src = os.path.join(other, "meta.json")
            if os.path.exists(meta_src) and not os.path.exists(os.path.join(out_dir, "meta.json")):
                shutil.copyfile(meta_src, os.path.join(out_dir, "meta.json"))
            _write_source_marker(out_dir, url)
            return True
        except OSError:
            # Link falhou (outro filesystem/arquivo sumiu no meio): baixa normalmente.
            for f in _CACHE_FILES:
                try:
                    os.remove(os.path.join(out_dir, f))
                except OSError:
                    pass
            return False
    return False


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

    # Mesma URL já baixada por outro job (Multiplicador, re-render, novo corte do
    # mesmo vídeo): reaproveita via hardlink — zero download e zero espaço extra.
    if _link_from_cache(source_url, out_dir):
        return download_source_video(source_url, job_id)

    # Modo nuvem: plataformas como o YouTube barram IPs de datacenter ("confirme que não é
    # um robô"). Quem baixa é o PC (IP residencial) e a GPU recebe o arquivo pela rede privada.
    if source_url.startswith("http") and _control_enabled():
        return _download_via_control(source_url, out_dir)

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
    _write_source_marker(out_dir, source_url)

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


# ---------------------------------------------------------------------------
# Download parcial (Auto-Clipper): áudio primeiro, vídeo só dos trechos escolhidos
# ---------------------------------------------------------------------------
AUDIO_FILE = "source_audio.m4a"
SECTION_MARGIN_S = 2.0


def _find_cached(source_url: str, filename: str, out_dir: str) -> str | None:
    """Arquivo `filename` já baixado por outro job da mesma URL (marcador
    source_url.txt). Hardlink para cá; None se não houver."""
    root = settings.media_worker_tmp_dir
    url = source_url.strip()
    dst = os.path.join(out_dir, filename)
    if os.path.exists(dst):
        return dst
    try:
        names = os.listdir(root)
    except OSError:
        return None
    for name in names:
        other = os.path.join(root, name)
        if os.path.abspath(other) == os.path.abspath(out_dir):
            continue
        try:
            with open(os.path.join(other, SOURCE_MARKER), encoding="utf-8") as fh:
                if fh.read().strip() != url:
                    continue
        except OSError:
            continue
        src = os.path.join(other, filename)
        if not os.path.exists(src):
            continue
        try:
            os.link(src, dst)
            os.utime(dst)
            return dst
        except OSError:
            return None
    return None


def download_source_audio(source_url: str, job_id: str | None = None) -> DownloadResult:
    """Só o áudio (bestaudio) + WAV 16kHz: é tudo que a transcrição e o
    viral_brain precisam. Se o vídeo inteiro já estiver em cache (este job ou
    outro da mesma URL), devolve o resultado completo (partial=False)."""
    job_id = job_id or str(uuid.uuid4())
    out_dir = _job_dir(job_id)
    if not source_url.startswith("http") or _control_enabled():
        # Na nuvem o PC entrega o vídeo inteiro (não há download parcial por trecho na GPU).
        return download_source_video(source_url, job_id)
    if (os.path.exists(os.path.join(out_dir, "source.mp4")) and os.path.exists(os.path.join(out_dir, "audio_16k_mono.wav"))) \
            or _link_from_cache(source_url, out_dir):
        return download_source_video(source_url, job_id)

    audio_file = os.path.join(out_dir, AUDIO_FILE)
    wav = os.path.join(out_dir, "audio_16k_mono.wav")
    meta = _load_meta(out_dir)
    if _find_cached(source_url, AUDIO_FILE, out_dir) and (os.path.exists(wav) or _find_cached(source_url, "audio_16k_mono.wav", out_dir)):
        if not meta:
            src_meta = None
            for name in os.listdir(settings.media_worker_tmp_dir):
                cand = os.path.join(settings.media_worker_tmp_dir, name, "meta.json")
                if os.path.exists(cand) and _find_marker(name) == source_url.strip():
                    src_meta = cand
                    break
            if src_meta:
                shutil.copyfile(src_meta, os.path.join(out_dir, "meta.json"))
                meta = _load_meta(out_dir)
        _write_source_marker(out_dir, source_url)
        return DownloadResult(
            video_path="", audio_path=wav, title=meta.get("title", ""), duration=_probe_duration(audio_file),
            job_dir=out_dir, uploader=meta.get("uploader_id") or meta.get("uploader", ""),
            webpage_url=meta.get("webpage_url", ""), platform=meta.get("platform", ""),
            partial=True, source_url=source_url,
        )

    opts = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": os.path.join(out_dir, "source_audio.%(ext)s"),
        "noplaylist": True, "quiet": True, "no_warnings": True, "retries": 3,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(source_url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc)
        if not any(k in msg for k in ("Sign in", "age", "cookies", "login", "private")):
            raise DownloadError(f"Falha ao baixar o áudio de {source_url}: {exc}") from exc
        info = _download_with_session(source_url, opts, msg)
    got = [f for f in os.listdir(out_dir) if f.startswith("source_audio.")]
    if not got:
        raise DownloadError("yt-dlp não produziu o arquivo de áudio")
    if got[0] != AUDIO_FILE:
        # outro container (webm/opus): remuxa para .m4a não dá sempre; converte para AAC
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", os.path.join(out_dir, got[0]), "-vn",
                            "-c:a", "aac", "-b:a", "192k", audio_file], capture_output=True, text=True)
        if r.returncode != 0:
            raise DownloadError(f"ffmpeg falhou ao converter o áudio: {r.stderr[-800:]}")
        os.remove(os.path.join(out_dir, got[0]))
    extract_audio_wav(audio_file, out_dir)
    meta = _save_meta(out_dir, info)
    _write_source_marker(out_dir, source_url)
    return DownloadResult(
        video_path="", audio_path=wav, title=info.get("title", "untitled"),
        duration=float(info.get("duration") or 0.0) or _probe_duration(audio_file), job_dir=out_dir,
        uploader=meta.get("uploader_id") or meta.get("uploader", ""), webpage_url=meta.get("webpage_url", ""),
        platform=meta.get("platform", ""), partial=True, source_url=source_url,
    )


def _find_marker(job_name: str) -> str:
    try:
        with open(os.path.join(settings.media_worker_tmp_dir, job_name, SOURCE_MARKER), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def download_section(result: DownloadResult, start: float, end: float,
                     margin: float = SECTION_MARGIN_S) -> tuple[DownloadResult, float]:
    """Baixa só o trecho [start-margin, end+margin] do vídeo (yt-dlp
    download_ranges + force_keyframes_at_cuts: começa exatamente no corte).
    Retorna (DownloadResult apontando para o trecho, offset em segundos):
    tempos do vídeo original - offset = tempos dentro do trecho.
    Sem download parcial (vídeo inteiro já baixado), devolve (result, 0)."""
    if not result.partial:
        return result, 0.0
    a = max(0.0, start - margin)
    b = end + margin
    if result.duration:
        b = min(b, result.duration)
    name = f"section_{a:.1f}_{b:.1f}.mp4"
    path = os.path.join(result.job_dir, name)
    if not os.path.exists(path) and not _find_cached(result.source_url, name, result.job_dir):
        tmpl = os.path.join(result.job_dir, f"section_{a:.1f}_{b:.1f}.part.%(ext)s")
        opts = {
            "format": "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/best[vcodec^=avc1]/bv*+ba/b",
            "outtmpl": tmpl, "merge_output_format": "mp4", "noplaylist": True, "quiet": True,
            "no_warnings": True, "retries": 3,
            "download_ranges": yt_dlp.utils.download_range_func(None, [(a, b)]),
            "force_keyframes_at_cuts": True,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(result.source_url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            msg = str(exc)
            if not any(k in msg for k in ("Sign in", "age", "cookies", "login", "private")):
                raise DownloadError(f"Falha ao baixar o trecho {a:.0f}-{b:.0f}s: {exc}") from exc
            _download_with_session(result.source_url, opts, msg)
        got = [f for f in os.listdir(result.job_dir) if f.startswith(f"section_{a:.1f}_{b:.1f}.part.")]
        if not got:
            raise DownloadError(f"yt-dlp não produziu o trecho {a:.0f}-{b:.0f}s")
        os.replace(os.path.join(result.job_dir, got[0]), path)
    return replace(result, video_path=path, duration=_probe_duration(path), partial=False), a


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


def _control_enabled() -> bool:
    import control_link

    return control_link.enabled()


_FETCH_LOCK = threading.Lock()


def fetch_source_for_gpu(source_url: str) -> dict:
    """Roda no PC (stack de controle): baixa a URL com yt-dlp (IP residencial) e deixa o
    vídeo em uploads/, de onde a GPU o busca por `GET /uploads/<file_id>`. Reaproveita o
    arquivo se a mesma URL já foi baixada (os metadados ficam em `<file_id>.meta.json`)."""
    url = source_url.strip()
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    prefix = f"src-{key}__"
    root = uploads_dir()
    with _FETCH_LOCK:  # um download por vez: a mesma URL pedida duas vezes não baixa em dobro
        for name in os.listdir(root):
            meta_path = os.path.join(root, f"{name}.meta.json")
            if name.startswith(prefix) and not name.endswith(".meta.json") and os.path.exists(meta_path):
                os.utime(os.path.join(root, name))
                os.utime(meta_path)
                with open(meta_path, encoding="utf-8") as fh:
                    return {"file_id": name, "meta": json.load(fh)}

        job_id = f"fetch-{key}"
        result = download_source_video(url, job_id=job_id)
        meta = _load_meta(result.job_dir) or {"title": result.title}
        ext = os.path.splitext(result.video_path)[1] or ".mp4"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", meta.get("title") or "video")[:60].strip("_") or "video"
        file_id = f"{prefix}{safe}{ext}"
        dest = os.path.join(root, file_id)
        shutil.move(result.video_path, dest)  # mesmo volume: renomeia, sem cópia
        with open(os.path.join(root, f"{file_id}.meta.json"), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False)
        shutil.rmtree(result.job_dir, ignore_errors=True)  # a limpeza de temporários só roda na GPU
        return {"file_id": file_id, "meta": meta}


def _download_via_control(source_url: str, out_dir: str) -> DownloadResult:
    """Roda na GPU: pede o vídeo ao PC e o recebe pela rede privada."""
    import control_link

    try:
        info = control_link.request_source(source_url)
    except control_link.SourceRefused as exc:
        raise DownloadError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - PC desligado, rede privada fora do ar
        raise DownloadError(f"Não consegui pedir o vídeo ao PC: {exc}") from exc

    file_id, meta = info["file_id"], info.get("meta") or {}
    fetched = os.path.join(out_dir, f"fetched{os.path.splitext(file_id)[1] or '.mp4'}")
    try:
        control_link.fetch_upload(file_id, fetched)
    except Exception as exc:  # noqa: BLE001
        raise DownloadError(f"Não consegui receber o vídeo do PC: {exc}") from exc

    try:
        result = _build_from_uploaded(fetched, file_id, out_dir)
    finally:
        if os.path.exists(fetched):
            os.remove(fetched)  # source.mp4 (hardlink ou conversão) já tem o conteúdo

    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    _write_source_marker(out_dir, source_url)
    return replace(
        result,
        title=meta.get("title") or result.title,
        uploader=meta.get("uploader_id") or meta.get("uploader", ""),
        webpage_url=meta.get("webpage_url", ""),
        platform=meta.get("platform", ""),
    )


def _use_uploaded_file(source_url: str, out_dir: str) -> DownloadResult:
    """Vídeo enviado do PC (upload://<id>__<nome>). Celulares gravam em HEVC,
    que o OpenCV não lê com confiança: nesse caso convertemos para H.264."""
    file_id = os.path.basename(source_url[len(UPLOAD_SCHEME):])
    uploaded = os.path.join(uploads_dir(), file_id)
    if not os.path.exists(uploaded):
        # Na nuvem o upload fica no PC (stack de controle): o worker GPU o busca pela
        # rede privada e reaproveita o arquivo nos próximos jobs (até expirar).
        import control_link

        if not control_link.enabled():
            raise DownloadError("Arquivo enviado não encontrado (uploads expiram em 7 dias). Envie o vídeo de novo.")
        try:
            control_link.fetch_upload(file_id, uploaded)
        except control_link.UploadNotFound:
            raise DownloadError(
                "Arquivo enviado não encontrado (uploads expiram em 7 dias). Envie o vídeo de novo.") from None
        except Exception as exc:  # noqa: BLE001 - PC desligado, rede privada fora do ar
            raise DownloadError(f"Não consegui buscar o vídeo enviado no PC: {exc}") from exc
    return _build_from_uploaded(uploaded, file_id, out_dir)


def _stream_info(path: str) -> tuple[str, int, int, float]:
    """(codec, largura, altura, fps) do 1º stream de vídeo."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height,avg_frame_rate", "-of", "json", path],
        capture_output=True, text=True,
    )
    try:
        st = json.loads(r.stdout)["streams"][0]
        num, _, den = str(st.get("avg_frame_rate", "0/1")).partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
        return st.get("codec_name", ""), int(st.get("width", 0)), int(st.get("height", 0)), fps
    except (ValueError, KeyError, IndexError, ZeroDivisionError):
        return "", 0, 0, 0.0


# Codecs que o FFmpeg do composer decodifica direto, sem custo relevante.
_DIRECT_CODECS = {"h264", "hevc", "vp9", "av1"}


def _build_from_uploaded(uploaded: str, file_id: str, out_dir: str) -> DownloadResult:
    video_path = os.path.join(out_dir, "source.mp4")
    codec, w, h, fps = _stream_info(uploaded)
    light = codec in _DIRECT_CODECS and 0 < min(w, h) <= 1080 and 0 < fps <= 61
    if codec == "h264" and uploaded.lower().endswith(".mp4"):
        if not os.path.exists(video_path):
            os.link(uploaded, video_path)  # mesmo volume: sem cópia, sem espaço extra
    elif light:
        # Skip de proxy: até 1080p/60fps não recodifica (o render final já
        # recodifica uma vez); só troca o contêiner, copiando os streams.
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", uploaded, "-map", "0:v:0", "-map", "0:a:0?",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", video_path],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            raise DownloadError(f"Não consegui preparar o vídeo enviado: {r.stderr[-1000:]}")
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
