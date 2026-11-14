"""Teste do vídeo longo 16:9 sem tocar no Supabase (só lê a transcrição).

    docker exec vicescale_media_worker_celery python scripts/test_long_render.py <youtube_id> <source.mp4>

Planeja os blocos como o Modo Longo (viral_brain.plan_long_video +
tasks._fit_long_blocks), renderiza com long_horizontal e imprime duração,
tempo de cada etapa e a razão render/duração. Saída em /tmp/vicescale/_long_test/.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import supabase_client  # noqa: E402
import tasks  # noqa: E402
from modules import long_horizontal, viral_brain  # noqa: E402


def main() -> None:
    vid, src = sys.argv[1], sys.argv[2]
    out_dir = "/tmp/vicescale/_long_test"
    os.makedirs(out_dir, exist_ok=True)
    row = (supabase_client.get_client().table("source_media").select("transcript_word_json, duration")
           .ilike("source_url", f"%{vid}%").not_.is_("transcript_word_json", "null").limit(1).execute().data)[0]
    words = row["transcript_word_json"]
    duration = float(row.get("duration") or words[-1]["end_ms"] / 1000)
    t0 = time.time()
    plan = viral_brain.plan_long_video(words, duration)
    blocks = tasks._fit_long_blocks(plan.get("blocks") or [], words, duration)
    viral_brain.unload_models()
    t_plan = time.time() - t0
    segs = [(b["start_time"], b["end_time"]) for b in blocks]
    print(f"{len(blocks)} blocos, bruto {sum(b - a for a, b in segs):.0f}s, planejamento {t_plan:.0f}s", flush=True)
    t1 = time.time()
    info = long_horizontal.render(src, words, segs, os.path.join(out_dir, "long.mp4"), os.path.join(out_dir, "work"),
                                  title=plan.get("hook_text") or plan.get("title") or "")
    t_render = time.time() - t1
    long_horizontal.thumbnail(src, segs[0][0] + 5, plan.get("title") or "", os.path.join(out_dir, "thumb.jpg"))
    rep = {"title": plan.get("title"), "duration_out_s": info["duration_out"], "render_s": round(t_render, 1),
           "ratio": round(t_render / max(info["duration_out"], 1), 2), "planning_s": round(t_plan, 1),
           "timings": info["timings"], "copyright": info["copyright"], "edit_log": info["edit_log"]}
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    json.dump(rep, open(os.path.join(out_dir, "report.json"), "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
