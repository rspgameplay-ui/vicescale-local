"""Renderiza o mesmo trecho com cada intensidade da edição dinâmica
(clean / dynamic / insane) para conferir o resultado lado a lado.

Uso (dentro do container do worker):
    docker exec vicescale_media_worker_celery python scripts/test_dynamic_render.py \
        /tmp/vicescale/<job>/source.mp4 120 165 [smart_face_crop] [clean,dynamic,insane]

Saída: /tmp/vicescale/_dynamic_test/<intensidade>.mp4 + resumo JSON do plano.
Não grava nada no Supabase (o progresso usa um clip_id de teste, ignorado pelo webhook).
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tasks  # noqa: E402
from modules import downloader, subtitle_engine, transcriber, video_composer  # noqa: E402


def main() -> None:
    src, start, end = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    layout = sys.argv[4] if len(sys.argv) > 4 else "smart_face_crop"
    intensities = (sys.argv[5] if len(sys.argv) > 5 else "clean,dynamic,insane").split(",")
    out_dir = "/tmp/vicescale/_dynamic_test"
    os.makedirs(out_dir, exist_ok=True)

    wav = os.path.join(out_dir, "window_16k.wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-to", str(end), "-i", src,
                    "-ac", "1", "-ar", "16000", wav], check=True)
    words = [{**w, "start_ms": w["start_ms"] + int(start * 1000), "end_ms": w["end_ms"] + int(start * 1000)}
             for w in transcriber.words_to_json(transcriber.transcribe_audio(wav))]
    transcriber.release_gpu()
    print(f"{len(words)} palavras transcritas; NVENC={video_composer.NVENC}")

    dl = downloader.DownloadResult(video_path=src, audio_path=wav, title="teste", duration=end, job_dir=out_dir)
    report = {}
    for name in intensities:
        t0 = time.time()
        template_id = sys.argv[6] if len(sys.argv) > 6 else "gta_vice_city"
        template = subtitle_engine.resolve_template(
            {"template": template_id, **({"intensity": name} if name != "default" else {})})
        path, info = tasks._render_segment(
            f"test-dynamic-{name}", dl, words, start, end, "VOCÊ NÃO VAI ACREDITAR NISSO",
            layout, template, None, out_dir, f"seg_{name}",
        )
        final = os.path.join(out_dir, f"{name}.mp4")
        os.replace(path, final)
        dur = video_composer._probe_duration(final)
        report[name] = {"file": final, "duration_s": round(dur, 2), "render_s": round(time.time() - t0, 1),
                        "size_mb": round(os.path.getsize(final) / 1e6, 1), **info["dynamic_edit"]}
        print(json.dumps(report[name], ensure_ascii=False))
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
