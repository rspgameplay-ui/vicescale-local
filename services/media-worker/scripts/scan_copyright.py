"""Varre os clips `completed` e mede o risco de copyright (música) no MP4
renderizado — o áudio que de fato iria para o ar.

Uso (dentro do container do worker):
    docker exec vicescale_media_worker_celery python scripts/scan_copyright.py [--write]

Com --write grava `retention_map.copyright` em cada clip (o agendador e o
pacote de postagem passam a respeitar o bloqueio). Sem --write só imprime.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import supabase_client  # noqa: E402
from config import settings  # noqa: E402,F401
from modules import audio_master, downloader  # noqa: E402

BUCKET = "rendered_clips"


def main() -> None:
    write = "--write" in sys.argv
    client = supabase_client.get_client()
    clips = (
        client.table("viral_clips").select("id, title, output_storage_path, retention_map")
        .eq("status", "completed").order("created_at").execute().data
    ) or []
    report = []
    with tempfile.TemporaryDirectory() as tmp:
        for clip in clips:
            path = clip.get("output_storage_path")
            if not path:
                report.append({"id": clip["id"], "title": clip.get("title"), "error": "sem arquivo renderizado"})
                continue
            local = os.path.join(tmp, f"{clip['id']}.mp4")
            try:
                supabase_client.download_from_storage(BUCKET, path, local)
                dur = downloader._probe_duration(local)
                audio = audio_master._read_pcm(local, 0.0, dur or 600.0)
                stems = audio_master.separate_stems(audio)
                pct, reason, risky = audio_master.music_risk(stems)
            except Exception as exc:  # noqa: BLE001
                report.append({"id": clip["id"], "title": clip.get("title"), "error": str(exc)[:300]})
                continue
            finally:
                if os.path.exists(local):
                    os.remove(local)
            row = {"id": clip["id"], "title": clip.get("title"), "risk_pct": pct, "risky": risky, "reason": reason}
            report.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if write:
                rmap = clip.get("retention_map") or {}
                rmap["copyright"] = {"risk_pct": pct, "reason": reason, "risky": risky, "music_removed": False}
                client.table("viral_clips").update({"retention_map": rmap}).eq("id", clip["id"]).execute()
    risky = [r for r in report if r.get("risky")]
    print(f"\n{len(report)} clips analisados, {len(risky)} com risco:")
    for r in risky:
        print(f"  - {r['title']!r} ({r['risk_pct']}%) {r['id']}")
    with open("/tmp/vicescale/copyright_scan.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
