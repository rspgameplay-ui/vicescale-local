"""Teste ponta a ponta do download parcial + copyright, sem tocar no Supabase.

    docker exec vicescale_media_worker_celery python scripts/test_partial_copyright.py <url> <início> <fim>

1. download_source_audio (só áudio + WAV 16k), 2. download_section do trecho,
3. render 'dynamic' do trecho e relatório de risco/remoção de música.
Saída em /tmp/vicescale/_copyright_test/.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tasks  # noqa: E402
from modules import downloader, subtitle_engine, transcriber, video_composer  # noqa: E402


def main() -> None:
    url, start, end = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    t0 = time.time()
    dl = downloader.download_source_audio(url, job_id="_copyright_test")
    t_audio = time.time() - t0
    print(f"áudio: partial={dl.partial} dur={dl.duration:.0f}s em {t_audio:.1f}s")
    words = transcriber.words_to_json(transcriber.transcribe_audio(dl.audio_path))
    transcriber.release_gpu()
    t1 = time.time()
    sec, off = downloader.download_section(dl, start, end)
    t_sec = time.time() - t1
    print(f"trecho: {sec.video_path} offset={off} dur={sec.duration:.1f}s em {t_sec:.1f}s "
          f"({os.path.getsize(sec.video_path) / 1e6:.1f} MB)")
    sw = [{**w, "start_ms": w["start_ms"] - int(off * 1000), "end_ms": w["end_ms"] - int(off * 1000)} for w in words]
    template = subtitle_engine.resolve_template({"template": "gta_vice_city", "intensity": "dynamic"})
    out_dir = os.path.join(sec.job_dir, "render")
    os.makedirs(out_dir, exist_ok=True)
    path, info = tasks._render_segment(
        "test-copyright", sec, sw, start - off, end - off, "TRAILER", "smart_face_crop", template, None, out_dir, "seg",
    )
    final = os.path.join(out_dir, "trailer_dynamic.mp4")
    os.replace(path, final)
    report = {"audio_s": round(t_audio, 1), "section_s": round(t_sec, 1), "file": final,
              "duration_s": round(video_composer._probe_duration(final), 1), "copyright": info["copyright"]}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
