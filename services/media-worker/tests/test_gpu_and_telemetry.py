"""Ciclo de vida da GPU e telemetria do /health."""
import sys
import types

import fakeredis
import pytest
from fastapi.testclient import TestClient

import main
import telemetry
import webhook_client
from modules import gpu_lifecycle


@pytest.fixture
def redis_mem(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(telemetry, "_client", client)
    monkeypatch.setattr(telemetry, "_last_gpu_publish", 0.0)
    return client


def test_stage_runs_releases_in_order_even_on_failure(redis_mem, monkeypatch):
    monkeypatch.setattr(gpu_lifecycle, "vram_snapshot", lambda: {"used_mb": 900, "total_mb": 4096, "util_pct": 10})
    calls = []
    with pytest.raises(RuntimeError), gpu_lifecycle.gpu_stage("etapa", release=[lambda: calls.append("a"), lambda: calls.append("b")]):
        raise RuntimeError("falha na etapa")
    assert calls == ["a", "b"]
    assert redis_mem.llen("vicescale:stage:etapa") == 1          # tempo registrado mesmo com erro
    assert telemetry.snapshot()["gpu"]["used_mb"] == 900


def test_a_failing_release_does_not_hide_the_others(redis_mem):
    calls = []

    def broken():
        raise ValueError("driver")

    with gpu_lifecycle.gpu_stage("etapa", release=[broken, lambda: calls.append("ok")]):
        pass
    assert calls == ["ok"]


def test_release_helpers_only_touch_loaded_modules(monkeypatch):
    """No papel `control` os módulos pesados não existem: liberar é um no-op, sem importar nada."""
    monkeypatch.delitem(sys.modules, "modules.transcriber", raising=False)
    monkeypatch.delitem(sys.modules, "modules.voice_cloner", raising=False)
    gpu_lifecycle.release_whisper()
    gpu_lifecycle.release_tts()
    assert "modules.transcriber" not in sys.modules and "modules.voice_cloner" not in sys.modules


def test_release_all_calls_every_model(monkeypatch):
    called = []
    for mod, fn in [("transcriber", "release_gpu"), ("viral_brain", "unload_models"),
                    ("audio_master", "release_gpu"), ("voice_cloner", "release_model")]:
        fake = types.SimpleNamespace(**{fn: (lambda m=mod: called.append(m))})
        monkeypatch.setitem(sys.modules, f"modules.{mod}", fake)
    gpu_lifecycle.release_all()
    assert called == ["transcriber", "viral_brain", "audio_master", "voice_cloner"]


def test_xtts_release_drops_the_model():
    from modules import voice_cloner

    voice_cloner._xtts_model = object()
    voice_cloner.release_model()
    assert voice_cloner._xtts_model is None


def test_vram_snapshot_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(gpu_lifecycle, "_NVIDIA_SMI", None)
    assert gpu_lifecycle.vram_snapshot() is None


def test_render_average_keeps_only_recent_samples(redis_mem):
    for i in range(telemetry.RENDER_KEEP + 10):
        telemetry.record_render(100.0 if i < 10 else 40.0)      # os 10 mais antigos saem da janela
    snap = telemetry.snapshot()
    assert snap["avg_render_s"] == 40.0 and snap["renders_sampled"] == telemetry.RENDER_KEEP


def test_gpu_publish_is_throttled(redis_mem, monkeypatch):
    reads = []
    monkeypatch.setattr(gpu_lifecycle, "vram_snapshot", lambda: reads.append(1) or {"used_mb": 1, "total_mb": 2, "util_pct": 3})
    telemetry.publish_gpu(force=True)
    telemetry.publish_gpu()
    telemetry.publish_gpu()
    assert len(reads) == 1 and 0 < redis_mem.ttl(telemetry.GPU_KEY) <= telemetry.GPU_TTL_S


def test_telemetry_survives_redis_outage(monkeypatch):
    class Down:
        def __getattr__(self, _name):
            raise ConnectionError("redis fora do ar")

    monkeypatch.setattr(telemetry, "_client", Down())
    telemetry.record_render(12.0)
    snap = telemetry.snapshot()
    assert snap["gpu"] is None and snap["avg_render_s"] is None and snap["disk"]["free_gb"] >= 0


def test_render_clock_runs_from_tracking_to_completed(redis_mem, monkeypatch):
    now = {"t": 100.0}
    fake_time = types.SimpleNamespace(monotonic=lambda: now["t"], sleep=lambda _s: None)
    monkeypatch.setattr(webhook_client, "time", fake_time)
    monkeypatch.setattr(telemetry, "publish_gpu", lambda *a, **k: None)
    webhook_client._render_started.clear()
    webhook_client._track_render_time("c1", {"status": "tracking_faces"})
    now["t"] = 130.0
    webhook_client._track_render_time("c1", {"status": "rendering_ffmpeg"})   # não reinicia o relógio
    now["t"] = 160.0
    webhook_client._track_render_time("c1", {"status": "completed"})
    assert redis_mem.lrange(telemetry.RENDER_KEY, 0, -1) == ["60.00"]
    assert webhook_client._render_started == {}


def test_health_exposes_telemetry(redis_mem, monkeypatch):
    monkeypatch.setattr(main, "_queue_depths", lambda: {"control": 0, "gpu": 0})
    telemetry.record_render(30.0)
    body = TestClient(main.app).get("/health").json()
    assert body["telemetry"]["avg_render_s"] == 30.0 and "disk" in body["telemetry"]
