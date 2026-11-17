"""Autenticação e validação das rotas HTTP do worker."""
import pytest
from fastapi.testclient import TestClient

import main

SECRET = {"x-worker-secret": "segredo-de-teste"}
JOB = {
    "clip_id": "c1", "project_id": "p1", "source_id": "s1",
    "source_url": "https://youtu.be/abc", "layout_mode": "smart_face_crop",
}


@pytest.fixture
def sent(monkeypatch):
    """Captura o que iria para a fila do Celery, sem broker."""
    calls: list[tuple[str, dict]] = []

    class _Task:
        id = "task-123"

    def fake_send_task(name, kwargs=None, **_):
        calls.append((name, kwargs or {}))
        return _Task()

    monkeypatch.setattr(main.celery_app, "send_task", fake_send_task)
    return calls


@pytest.fixture
def client():
    return TestClient(main.app)


def test_health_is_public_and_reports_queue(client, monkeypatch):
    monkeypatch.setattr(main, "_queue_depths", lambda: {"control": 0, "gpu": 3})
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["redis"] is True and body["queues"]["gpu"] == 3


def test_health_degraded_without_redis(client, monkeypatch):
    monkeypatch.setattr(main, "_queue_depths", lambda: None)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded" and response.json()["redis"] is False


@pytest.mark.parametrize("headers", [{}, {"x-worker-secret": "errado"}, {"x-worker-secret": ""}])
def test_jobs_reject_missing_or_wrong_secret(client, sent, headers):
    assert client.post("/jobs/auto_clipper", json=JOB, headers=headers).status_code == 401
    assert sent == []


def test_unset_secret_fails_closed(client, sent, monkeypatch):
    """Sem segredo configurado a API recusa tudo (antes aceitava qualquer chamada)."""
    monkeypatch.setattr(main.settings, "worker_webhook_secret", "")
    assert client.post("/jobs/auto_clipper", json=JOB).status_code == 503
    assert client.get("/accounts").status_code == 503
    assert sent == []


def test_auto_clipper_is_enqueued(client, sent):
    response = client.post("/jobs/auto_clipper", json=JOB, headers=SECRET)
    assert response.status_code == 200 and response.json() == {"task_id": "task-123", "clip_id": "c1"}
    name, kwargs = sent[0]
    assert name == "tasks.process_auto_clipper"
    assert kwargs["max_clips"] == 5 and kwargs["clip_mode"] == "short"


@pytest.mark.parametrize("override", [{"max_clips": 9}, {"max_clips": 0}, {"clip_mode": "medio"}])
def test_auto_clipper_validates_limits(client, sent, override):
    assert client.post("/jobs/auto_clipper", json={**JOB, **override}, headers=SECRET).status_code == 422
    assert sent == []


def test_multiply_count_is_bounded(client, sent):
    assert client.post("/jobs/multiply_clip", json={"clip_id": "c1", "count": 21}, headers=SECRET).status_code == 422


def test_upload_roundtrip_and_path_traversal(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main.settings, "media_worker_tmp_dir", str(tmp_path))
    up = client.post("/uploads?filename=../../etc/meu video.mp4", content=b"dados", headers=SECRET)
    assert up.status_code == 200
    body = up.json()
    assert body["size"] == 5 and body["source_url"].startswith("upload://")
    assert "/" not in body["filename"] and ".." not in body["source_url"].split("__", 1)[0]

    file_id = body["source_url"][len("upload://"):]
    assert client.get(f"/uploads/{file_id}", headers=SECRET).content == b"dados"
    assert client.get(f"/uploads/{file_id}").status_code == 401
    assert client.get("/uploads/nao-existe.mp4", headers=SECRET).status_code == 404


def test_empty_upload_is_rejected(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main.settings, "media_worker_tmp_dir", str(tmp_path))
    assert client.post("/uploads", content=b"", headers=SECRET).status_code == 400
    assert list((tmp_path / "uploads").iterdir()) == []


def test_master_requires_valid_id(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "MASTERS_DIR", str(tmp_path))
    assert client.put("/masters/..%2Fx", content=b"v", headers=SECRET).status_code in (400, 404)
    ok = client.put("/masters/0a1b2c3d-aaaa-bbbb-cccc-000011112222", content=b"video", headers=SECRET)
    assert ok.status_code == 200
    assert (tmp_path / "0a1b2c3d-aaaa-bbbb-cccc-000011112222.mp4").read_bytes() == b"video"
    assert not list(tmp_path.glob("*.part"))


def test_source_fetch_rejects_non_http(client):
    assert client.post("/sources/fetch", json={"url": "file:///etc/passwd"}, headers=SECRET).status_code == 400
