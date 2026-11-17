"""O callback de progresso não pode perder o estado final de um corte."""
import httpx
import pytest

import webhook_client


class _Response:
    def __init__(self, status_code: int, text: str = ""):
        self.status_code = status_code
        self.text = text


@pytest.fixture
def posts(monkeypatch):
    """Substitui httpx.post por uma fila de respostas/exceções e zera as esperas."""
    queue: list = []
    sent: list[dict] = []

    def fake_post(url, json, headers, timeout):
        sent.append({"url": url, "json": json, "headers": headers})
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(webhook_client.httpx, "post", fake_post)
    monkeypatch.setattr(webhook_client.time, "sleep", lambda _s: None)
    return queue, sent


def test_sends_payload_with_secret(posts):
    queue, sent = posts
    queue.append(_Response(200))
    assert webhook_client.report_progress("clip-1", status="downloading", progress_pct=5) is True
    assert sent[0]["json"] == {"clip_id": "clip-1", "status": "downloading", "progress_pct": 5}
    assert sent[0]["headers"]["X-Worker-Secret"] == "segredo-de-teste"


def test_terminal_status_retries_until_accepted(posts):
    queue, sent = posts
    queue.extend([httpx.ConnectError("sem rede"), _Response(503), _Response(200)])
    assert webhook_client.report_progress("clip-1", status="completed", progress_pct=100) is True
    assert len(sent) == 3


def test_terminal_status_gives_up_after_limit(posts):
    queue, sent = posts
    queue.extend([_Response(502)] * 10)
    assert webhook_client.report_progress("clip-1", status="failed", error_log="x") is False
    assert len(sent) == webhook_client._TERMINAL_ATTEMPTS


def test_progress_update_retries_only_once(posts):
    queue, sent = posts
    queue.extend([_Response(500)] * 10)
    assert webhook_client.report_progress("clip-1", progress_pct=40) is False
    assert len(sent) == webhook_client._PROGRESS_ATTEMPTS


def test_client_error_is_not_retried(posts):
    """401/400 não se resolvem insistindo (segredo errado, payload inválido)."""
    queue, sent = posts
    queue.extend([_Response(401, "Unauthorized")] * 5)
    assert webhook_client.report_progress("clip-1", status="completed") is False
    assert len(sent) == 1


def test_network_failure_never_raises(posts):
    queue, _sent = posts
    queue.extend([httpx.ReadTimeout("lento")] * 10)
    assert webhook_client.report_progress("clip-1", status="completed") is False
