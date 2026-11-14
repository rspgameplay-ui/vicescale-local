# Rodar com: PYTHONPATH=/app python scripts/dispatch_local.py <url> [short|long] [template] [quantidade]
"""Dispara cortes direto no worker local, sem passar pela Edge Function.

Útil quando o túnel ngrok está fora do ar (a Edge Function no Supabase não
alcança o PC). Faz o mesmo que `dispatch-job`: cria projeto, source_media e o
primeiro viral_clip e manda a task para o Celery.

Uso (dentro do container):
    python scripts/dispatch_local.py <url> [short|long] [template] [quantidade]
"""
import sys

import supabase_client
from celery_app import celery_app


def dispatch(url: str, clip_mode: str = "short", template: str = "podcast_split", max_clips: int = 1,
             layout_mode: str = "smart_face_crop") -> dict:
    c = supabase_client.get_client()
    project = c.table("projects").insert({"name": url, "project_type": "auto_clipper", "status": "processing"}).execute().data[0]
    source = c.table("source_media").insert({"project_id": project["id"], "source_url": url}).execute().data[0]
    style = {"template": template}
    clip = c.table("viral_clips").insert({
        "project_id": project["id"], "source_id": source["id"], "layout_mode": layout_mode,
        "subtitle_style_json": style, "status": "queued", "progress_pct": 0,
    }).execute().data[0]
    job = {
        "clip_id": clip["id"], "project_id": project["id"], "source_id": source["id"], "source_url": url,
        "layout_mode": layout_mode, "subtitle_style": style, "max_clips": max_clips, "clip_mode": clip_mode,
    }
    task = celery_app.send_task("tasks.process_auto_clipper", kwargs=job)
    return {"clip_id": clip["id"], "project_id": project["id"], "task_id": task.id}


if __name__ == "__main__":
    args = sys.argv[1:]
    print(dispatch(args[0], *(args[1:3]), *( [int(args[3])] if len(args) > 3 else [] )))
