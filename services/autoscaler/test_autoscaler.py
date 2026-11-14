"""Testes do autoscaler (sem AWS e sem Redis reais).

    pip install fakeredis boto3 redis
    python test_autoscaler.py
"""
import json

import fakeredis

import autoscaler as a
from autoscaler import NOOP, START, STOP, Autoscaler, Config, decide

CFG = Config(instance_id="i-123", region="us-east-1", redis_url="redis://x",
             idle_minutes=10, min_uptime_minutes=8, max_uptime_hours=8, start_backoff_s=300)
T0 = 1_000_000.0


def d(state, work=0, now=T0, last_busy=T0, launch=None, nxt=0.0):
    return decide(state, work, now, last_busy, launch, nxt, CFG)[0]


# ------------------------------------------------------------ decide()
assert d("stopped", work=0) == NOOP
assert d("stopped", work=3) == START
assert d("stopped", work=3, nxt=T0 + 100) == NOOP, "respeita backoff depois de falhar ao ligar"
assert d("pending", work=3) == NOOP and d("stopping", work=0) == NOOP
assert d("terminated", work=5) == NOOP
# ligada e trabalhando: nunca desliga, mesmo com ociosidade antiga
assert d("running", work=1, last_busy=T0 - 9999, launch=T0 - 3600) == NOOP
# aquecendo: não desliga antes do uptime mínimo
assert d("running", work=0, last_busy=T0 - 9999, launch=T0 - 5 * 60) == NOOP
# ociosa pouco tempo: espera
assert d("running", work=0, last_busy=T0 - 5 * 60, launch=T0 - 3600) == NOOP
# ociosa >= 10 min: desliga
assert d("running", work=0, last_busy=T0 - 11 * 60, launch=T0 - 3600) == STOP
# trava de custo vence até com trabalho
assert d("running", work=4, last_busy=T0, launch=T0 - 9 * 3600) == STOP
print("decide OK")


# ------------------------------------------------------------ Redis
def msg(task, rkey="gpu"):
    return {"body": "x", "headers": {"task": task},
            "properties": {"delivery_info": {"exchange": "", "routing_key": rkey}, "delivery_tag": task}}


def add_unacked(r, tag, message, rkey="gpu"):
    r.hset("unacked", tag, json.dumps([message, "", rkey]))
    r.zadd("unacked_index", {tag: 1})


r = fakeredis.FakeRedis(decode_responses=True)
assert a.gpu_work(r, "gpu") == 0
r.lpush("gpu", json.dumps(msg("t1")))
r.lpush("gpu\x06\x163", json.dumps(msg("t2")))      # prioridade 3
r.lpush("control", json.dumps(msg("c1", "control")))  # outra fila: não conta
add_unacked(r, "tag-g", msg("t3"))
add_unacked(r, "tag-c", msg("c2", "control"), "control")  # unacked de outra fila: não conta
r.hset("unacked", "tag-bad", "isto-nao-e-json")           # lixo: ignorado
assert a.gpu_pending(r, "gpu") == 2
assert a.gpu_work(r, "gpu") == 3
print("contagem OK")

moved = a.requeue_orphans(r, "gpu")
assert moved == 1
assert r.hget("unacked", "tag-g") is None and r.zscore("unacked_index", "tag-g") is None
assert r.hget("unacked", "tag-c") is not None, "não mexe em unacked de outra fila"
assert r.llen("gpu") == 2
# rpush = vai para o fim da lista, que é onde o BRPOP consome primeiro (como o kombu faz)
nxt = json.loads(r.lrange("gpu", -1, -1)[0])
assert nxt["headers"]["task"] == "t3" and nxt["headers"]["redelivered"] is True
assert nxt["properties"]["delivery_info"]["redelivered"] is True
# prioridade preservada: mensagem de prioridade 5 volta para a lista do passo 3
hi = msg("hi"); hi["properties"]["priority"] = 5
add_unacked(r, "tag-hi", hi)
a.requeue_orphans(r, "gpu")
assert r.llen("gpu\x06\x163") == 2 and any(
    json.loads(x)["headers"]["task"] == "hi" for x in r.lrange("gpu\x06\x163", 0, -1))
print("requeue OK")


# ------------------------------------------------------------ tick() ponta a ponta com EC2 falsa
class FakeEc2:
    def __init__(self, state, launch=None, start_error=None):
        self.state, self.launch, self.start_error = state, launch, start_error
        self.calls = []

    def describe(self):
        return self.state, self.launch

    def start(self):
        self.calls.append("start")
        if self.start_error:
            raise self.start_error
        self.state = "pending"

    def stop(self):
        self.calls.append("stop")
        self.state = "stopping"


# parada + job na fila -> liga
r = fakeredis.FakeRedis(decode_responses=True)
r.lpush("gpu", json.dumps(msg("t1")))
ec2 = FakeEc2("stopped")
s = Autoscaler(CFG, r, ec2)
assert s.tick(now=T0) == START and ec2.calls == ["start"]

# spot sem capacidade: erro -> backoff, não martela a API
from botocore.exceptions import ClientError

err = ClientError({"Error": {"Code": "InsufficientInstanceCapacity", "Message": "x"}}, "StartInstances")
ec2 = FakeEc2("stopped", start_error=err)
s = Autoscaler(CFG, r, ec2)
assert s.tick(now=T0) == NOOP and ec2.calls == ["start"]
assert s.tick(now=T0 + 60) == NOOP and ec2.calls == ["start"], "dentro do backoff não tenta de novo"
ec2.start_error = None
assert s.tick(now=T0 + 301) == START and ec2.calls == ["start", "start"]
print("start/backoff OK")

# spot reclamado no meio de um job: instância parada com job órfão -> devolve e religa
r = fakeredis.FakeRedis(decode_responses=True)
add_unacked(r, "tag-9", msg("t9"))
ec2 = FakeEc2("stopped")
s = Autoscaler(CFG, r, ec2)
assert s.tick(now=T0) == START
assert r.llen("gpu") == 1 and r.hlen("unacked") == 0
print("órfão após interrupção OK")

# ligada, fila vazia: desliga só depois de 10 min ociosa e aquecida
r = fakeredis.FakeRedis(decode_responses=True)
ec2 = FakeEc2("running", launch=T0 - 3600)
s = Autoscaler(CFG, r, ec2)
s.last_busy = T0
assert s.tick(now=T0 + 5 * 60) == NOOP
assert s.tick(now=T0 + 11 * 60) == STOP and ec2.calls == ["stop"]
print("idle->stop OK")

# job em andamento (unacked) mantém ligada e renova o relógio de ociosidade
r = fakeredis.FakeRedis(decode_responses=True)
add_unacked(r, "tag-run", msg("tr"))
ec2 = FakeEc2("running", launch=T0 - 3600)
s = Autoscaler(CFG, r, ec2)
s.last_busy = T0 - 9999
assert s.tick(now=T0) == NOOP and s.last_busy == T0
r.hdel("unacked", "tag-run")
assert s.tick(now=T0 + 5 * 60) == NOOP, "relógio recomeçou quando o job acabou"
assert s.tick(now=T0 + 10 * 60) == STOP
print("trabalhando OK")

# dry-run nunca chama a AWS
r = fakeredis.FakeRedis(decode_responses=True)
r.lpush("gpu", json.dumps(msg("t1")))
ec2 = FakeEc2("stopped")
s = Autoscaler(Config(**{**CFG.__dict__, "dry_run": True}), r, ec2)
assert s.tick(now=T0) == START and ec2.calls == []
print("dry-run OK")
print("TODOS OS TESTES PASSARAM")
