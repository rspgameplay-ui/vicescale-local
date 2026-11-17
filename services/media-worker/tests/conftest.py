"""Ambiente dos testes unitários do Media Worker.

Roda sem GPU, sem modelos e sem rede: as bibliotecas pesadas (Whisper, MediaPipe)
viram stubs e toda chamada ao Supabase passa por um cliente falso em memória.
Instalação: `pip install -r requirements-dev.txt`; execução: `pytest` nesta pasta.
"""
import os
import sys
import types
from unittest.mock import MagicMock

WORKER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

os.environ.setdefault("WORKER_WEBHOOK_SECRET", "segredo-de-teste")
os.environ.setdefault("WORKER_WEBHOOK_URL", "http://webhook.test/functions/v1/worker-webhook")
os.environ.setdefault("SUPABASE_URL", "http://supabase.test")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "service-role-de-teste")
os.environ.setdefault("CELERY_BROKER_URL", "memory://")
os.environ.setdefault("CELERY_RESULT_BACKEND", "cache+memory://")
os.environ.setdefault("WORKER_ROLE", "all")

# Só os módulos que não existem no ambiente de teste viram stub.
for _name in ("faster_whisper", "mediapipe"):
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = MagicMock(name=_name)

import pytest  # noqa: E402


class FakeQuery:
    """Imita o query builder do supabase-py: registra a chamada e devolve `data`."""

    def __init__(self, client: "FakeSupabase", table: str):
        self.client = client
        self.call: dict = {"table": table, "op": "select", "filters": []}

    def select(self, *columns, **_kwargs):
        self.call.setdefault("columns", columns)
        return self

    def update(self, payload: dict):
        self.call.update(op="update", payload=payload)
        return self

    def insert(self, payload):
        self.call.update(op="insert", payload=payload)
        return self

    def delete(self):
        self.call["op"] = "delete"
        return self

    def _filter(self, kind: str, column: str, value):
        self.call["filters"].append((kind, column, value))
        return self

    def eq(self, column, value):
        return self._filter("eq", column, value)

    def lt(self, column, value):
        return self._filter("lt", column, value)

    def lte(self, column, value):
        return self._filter("lte", column, value)

    def in_(self, column, value):
        return self._filter("in", column, list(value))

    def limit(self, *_args):
        return self

    def single(self):
        self.call["single"] = True
        return self

    def execute(self):
        self.client.calls.append(self.call)
        data = self.client.respond(self.call)
        return types.SimpleNamespace(data=data)


class FakeSupabase:
    """`responses` é uma lista de (predicado, dados); o primeiro que casar responde."""

    def __init__(self):
        self.calls: list[dict] = []
        self.responses: list = []

    def on(self, table: str, op: str, data, where=None):
        self.responses.append((lambda c: c["table"] == table and c["op"] == op and (where is None or where(c)), data))

    def respond(self, call: dict):
        for predicate, data in self.responses:
            if predicate(call):
                return data(call) if callable(data) else data
        return []

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self, name)

    def updates(self, table: str) -> list[dict]:
        return [c for c in self.calls if c["table"] == table and c["op"] == "update"]


@pytest.fixture
def fake_supabase(monkeypatch):
    import supabase_client

    client = FakeSupabase()
    monkeypatch.setattr(supabase_client, "get_client", lambda: client)
    return client
