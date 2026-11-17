"""Agendador de publicações: novas tentativas, bloqueio por copyright e reaper."""
from datetime import datetime, timedelta, timezone

import publisher_tasks as pt


def _status_updates(client, table):
    return [c["payload"] for c in client.updates(table)]


def test_failure_reschedules_with_backoff(fake_supabase):
    fake_supabase.on("scheduled_posts", "select", [{"error_log": None}])
    before = datetime.now(timezone.utc)
    pt._handle_publish_failure("post-1", "Timeout no upload")
    payload = _status_updates(fake_supabase, "scheduled_posts")[0]
    assert payload["status"] == "pending"
    assert payload["error_log"].startswith("[tentativa 1/3] Timeout")
    retry_at = datetime.fromisoformat(payload["scheduled_for"])
    assert timedelta(minutes=9) < retry_at - before < timedelta(minutes=11)


def test_second_failure_doubles_the_wait(fake_supabase):
    fake_supabase.on("scheduled_posts", "select", [{"error_log": "[tentativa 1/3] Timeout"}])
    before = datetime.now(timezone.utc)
    pt._handle_publish_failure("post-1", "Timeout de novo")
    payload = _status_updates(fake_supabase, "scheduled_posts")[0]
    assert payload["error_log"].startswith("[tentativa 2/3]")
    assert datetime.fromisoformat(payload["scheduled_for"]) - before > timedelta(minutes=19)


def test_third_failure_is_final(fake_supabase):
    fake_supabase.on("scheduled_posts", "select", [{"error_log": "[tentativa 2/3] Timeout"}])
    pt._handle_publish_failure("post-1", "Timeout")
    payload = _status_updates(fake_supabase, "scheduled_posts")[0]
    assert payload["status"] == "failed" and payload["error_log"].startswith("[tentativa 3/3]")


def test_permanent_error_fails_immediately(fake_supabase):
    fake_supabase.on("scheduled_posts", "select", [{"error_log": None}])
    pt._handle_publish_failure("post-1", "Sessão expirou: rode conectar-redes.ps1")
    assert _status_updates(fake_supabase, "scheduled_posts")[0]["status"] == "failed"


def test_dispatch_is_off_without_auto_publish(fake_supabase, monkeypatch):
    monkeypatch.delenv("AUTO_PUBLISH", raising=False)
    assert pt.dispatch_due_posts() == 0
    assert fake_supabase.calls == []


def _due_post(**clip):
    return {"id": "post-1", "clip_id": "clip-1", "platform": "youtube_shorts", "caption": "legenda",
            "hashtags": ["gta6"], "account": None, "viral_clips": clip}


def test_dispatch_claims_and_enqueues(fake_supabase, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH", "1")
    fake_supabase.on("scheduled_posts", "select", [_due_post(output_storage_path="clip-1/final.mp4", title="Título")])
    fake_supabase.on("scheduled_posts", "update", [{"id": "post-1"}])
    queued = []
    monkeypatch.setattr(pt.process_scheduled_post, "delay", lambda **kw: queued.append(kw))
    assert pt.dispatch_due_posts() == 1
    assert queued[0]["output_storage_path"] == "clip-1/final.mp4" and queued[0]["title"] == "Título"
    claim = fake_supabase.updates("scheduled_posts")[0]
    assert claim["payload"] == {"status": "publishing"} and ("eq", "status", "pending") in claim["filters"]


def test_dispatch_skips_post_claimed_by_another_cycle(fake_supabase, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH", "1")
    fake_supabase.on("scheduled_posts", "select", [_due_post(output_storage_path="x.mp4")])
    fake_supabase.on("scheduled_posts", "update", [])   # ninguém reivindicado
    queued = []
    monkeypatch.setattr(pt.process_scheduled_post, "delay", lambda **kw: queued.append(kw))
    assert pt.dispatch_due_posts() == 0 and queued == []


def test_dispatch_blocks_copyright_risk(fake_supabase, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH", "1")
    risky = {"copyright": {"risky": True, "music_removed": False, "reason": "trilha do trailer"}}
    fake_supabase.on("scheduled_posts", "select", [_due_post(output_storage_path="x.mp4", retention_map=risky)])
    fake_supabase.on("scheduled_posts", "update", [{"id": "post-1"}])
    queued = []
    monkeypatch.setattr(pt.process_scheduled_post, "delay", lambda **kw: queued.append(kw))
    assert pt.dispatch_due_posts() == 0 and queued == []
    last = _status_updates(fake_supabase, "scheduled_posts")[-1]
    assert last["status"] == "pending" and "copyright" in last["error_log"]


def test_reaper_fails_stale_clips_and_closes_project(fake_supabase):
    fake_supabase.on("viral_clips", "update", [{"id": "clip-1", "project_id": "proj-1"}])
    fake_supabase.on("viral_clips", "select", [{"status": "failed"}, {"status": "completed"}])
    result = pt.reap_stale_jobs()
    assert result == {"clips": 1, "posts": 0}

    clip_update = fake_supabase.updates("viral_clips")[0]
    assert clip_update["payload"]["status"] == "failed"
    kinds = {f[0]: f for f in clip_update["filters"]}
    assert "queued" not in kinds["in"][2] and "completed" not in kinds["in"][2]
    cutoff = datetime.fromisoformat(kinds["lt"][2])
    age = datetime.now(timezone.utc) - cutoff
    assert timedelta(hours=3.9) < age < timedelta(hours=4.1)
    assert _status_updates(fake_supabase, "projects") == [{"status": "completed"}]


def test_reaper_keeps_project_open_while_clips_run(fake_supabase):
    fake_supabase.on("viral_clips", "update", [{"id": "clip-1", "project_id": "proj-1"}])
    fake_supabase.on("viral_clips", "select", [{"status": "failed"}, {"status": "rendering_ffmpeg"}])
    pt.reap_stale_jobs()
    assert fake_supabase.updates("projects") == []


def test_reaper_does_not_republish_stuck_posts(fake_supabase):
    fake_supabase.on("scheduled_posts", "update", [{"id": "post-1"}])
    assert pt.reap_stale_jobs() == {"clips": 0, "posts": 1}
    post_update = fake_supabase.updates("scheduled_posts")[0]
    assert post_update["payload"]["status"] == "failed"
    assert ("eq", "status", "publishing") in post_update["filters"]
