"""Monta a biblioteca LOCAL de B-roll de GTA 6 a partir dos trailers oficiais.

    docker exec vicescale_media_worker_celery python scripts/build_broll_library.py [youtube_id ...]

1. Baixa só o VÍDEO (sem áudio: B-roll nunca leva trilha) em /broll_pack/gta6/<id>.mp4.
2. Detecta as trocas de cena (FFmpeg `select=gt(scene,0.3)`), gera os planos
   (>= 1,2s) e um quadro do meio de cada plano.
3. Monta folhas de contato numeradas (/broll_pack/gta6/sheets/*.jpg) para
   etiquetar os planos (tags em /broll_pack/gta6/tags.json, ver broll_library.py).
Saída: /broll_pack/gta6/shots.json [{id, file, start, end}].
"""
import json
import os
import re
import subprocess
import sys

import yt_dlp

ROOT = "/broll_pack/gta6"
DEFAULT_IDS = ["QdBZY2fkU-0", "VQRLujxTm3c", "RiR77AI4uQ8", "8L0CzL2V72c"]
MIN_SHOT = 1.2


def download(vid: str) -> str:
    out = os.path.join(ROOT, f"{vid}.mp4")
    if os.path.exists(out):
        return out
    opts = {
        "format": "bestvideo[height<=1080][vcodec^=avc1]/bestvideo[height<=1080]",
        "outtmpl": os.path.join(ROOT, f"{vid}.%(ext)s"), "quiet": True, "no_warnings": True, "retries": 5,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
    got = [f for f in os.listdir(ROOT) if f.startswith(vid + ".") and not f.endswith(".part")]
    src = os.path.join(ROOT, got[0])
    if src != out:  # webm/vp9 -> H.264 sem áudio
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-an", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "20", out], check=True)
        os.remove(src)
    return out


def duration(path: str) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def scene_cuts(path: str) -> list[float]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-vf", "scale=320:-2,select='gt(scene,0.3)',showinfo",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    return [float(m.group(1)) for m in re.finditer(r"pts_time:([\d.]+)", r.stderr)]


def main() -> None:
    ids = sys.argv[1:] or DEFAULT_IDS
    os.makedirs(os.path.join(ROOT, "thumbs"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "sheets"), exist_ok=True)
    shots = []
    for vid in ids:
        path = download(vid)
        dur = duration(path)
        cuts = [0.0] + scene_cuts(path) + [dur]
        for a, b in zip(cuts, cuts[1:]):
            # pula vinheta/logo nos 2s finais e planos curtos demais
            if b - a < MIN_SHOT or a > dur - 2:
                continue
            sid = f"{vid}_{len([s for s in shots if s['file'].endswith(vid + '.mp4')]):03d}"
            thumb = os.path.join(ROOT, "thumbs", f"{sid}.jpg")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{(a + b) / 2:.2f}", "-i", path, "-frames:v", "1",
                            "-vf", "scale=320:-2", thumb], check=True)
            shots.append({"id": sid, "file": os.path.relpath(path, "/broll_pack"), "start": round(a + 0.1, 2),
                          "end": round(b - 0.1, 2)})
        print(f"{vid}: {dur:.0f}s, {len(cuts) - 2} trocas de cena", flush=True)
    with open(os.path.join(ROOT, "shots.json"), "w", encoding="utf-8") as f:
        json.dump(shots, f, indent=1)
    # folhas de contato 6x5 com o número do plano
    font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    for page in range(0, len(shots), 30):
        group = shots[page:page + 30]
        listf = os.path.join(ROOT, "sheets", f"list_{page:04d}.txt")
        with open(listf, "w") as f:
            for s in group:
                f.write(f"file '{os.path.join(ROOT, 'thumbs', s['id'] + '.jpg')}'\n")
        label = os.path.join(ROOT, "sheets", f"sheet_{page:04d}.jpg")
        draw = f"drawtext=fontfile={font}:text='%{{eif\\:n+{page}\\:d}}':x=6:y=6:fontsize=28:fontcolor=yellow:box=1:boxcolor=black@0.7"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listf,
                        "-vf", f"scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2,{draw},tile=6x5",
                        "-frames:v", "1", label], check=True)
    print(f"{len(shots)} planos; folhas em {ROOT}/sheets")


if __name__ == "__main__":
    main()
