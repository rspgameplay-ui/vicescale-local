"""Teste OFFLINE da seleção de cortes (sem render, sem GPU além do Ollama).

    docker exec vicescale_media_worker_celery python scripts/test_clip_selection.py <video_id> [<video_id> ...] [--n 2]

Lê source_media.transcript_word_json do Supabase, roda find_viral_moments +
_select_windows (validate_arc estrito) e imprime, por corte: início/fim,
duração bruta e final, primeira e última frase, título, hook e por que passou.
Também lista os candidatos descartados. Saída em /tmp/vicescale/clip_selection.json.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import supabase_client  # noqa: E402
import tasks  # noqa: E402
from modules import viral_brain  # noqa: E402


def _sentence_at(words, t, first=True):
    sents = viral_brain._sentences(words)
    if first:
        s = next((s for s in sents if s["end"] > t + 0.3), None)
    else:
        s = next((s for s in reversed(sents) if s["end"] <= t + 0.05), None)
    return s["text"] if s else ""


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 2
    ids = [a for a in args if not a.isdigit()]
    client = supabase_client.get_client()
    report = []
    for vid in ids:
        rows = (client.table("source_media").select("id, title, source_url, duration, transcript_word_json")
                .ilike("source_url", f"%{vid}%").order("created_at", desc=True).limit(5).execute().data) or []
        row = next((r for r in rows if r.get("transcript_word_json")), None)
        if not row:
            print(f"\n=== {vid}: sem transcrição no banco")
            continue
        words = row["transcript_word_json"]
        duration = float(row.get("duration") or words[-1]["end_ms"] / 1000)
        full = " ".join(w["word"] for w in words)
        print(f"\n=== {vid} | {row.get('title')} | {duration:.0f}s | {len(words)} palavras", flush=True)
        chosen = viral_brain.select_topic_windows(words, duration, n)
        cands = [c for c, _, _ in chosen]
        for cand, s, e in chosen:
            arc = cand.get("arc_check") or {}
            item = {
                "video": vid, "start": round(s, 1), "end": round(e, 1), "raw_s": round(e - s, 1),
                "final_s": round(tasks._final_len(words, s, e), 1),
                "first": _sentence_at(words, s, True)[:200], "last": _sentence_at(words, e, False)[:200],
                "title": cand.get("title"), "hook": arc.get("hook"), "score": cand.get("viral_score"),
                "flags": arc.get("flags"), "attempts": arc.get("attempts"), "promise": arc.get("promise"),
                "why": arc.get("reason"),
            }
            report.append(item)
            print(json.dumps(item, ensure_ascii=False, indent=1), flush=True)
        rej = [c for c in cands if isinstance(c.get("arc_check"), dict) and not c["arc_check"].get("ok")]
        for c in rej:
            print(f"  descartado {c['start_time']:.0f}-{c['end_time']:.0f}s: {c['arc_check'].get('reason')}")
            report.append({"video": vid, "rejected": True, "start": c["start_time"], "end": c["end_time"],
                           "why": c["arc_check"].get("reason")})
    with open("/tmp/vicescale/clip_selection.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
