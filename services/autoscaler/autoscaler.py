"""Autoscaler da GPU: liga a EC2 quando há jobs na fila `gpu` e desliga quando ociosa.

Roda 24/7 na stack de controle (Oracle), ao lado do Redis do Celery:

    fila `gpu` com jobs (ou jobs em execução) + instância parada  -> start_instances
    sem jobs há IDLE_MINUTES e instância já aquecida              -> stop_instances
    ligada há mais de MAX_UPTIME_HOURS                            -> stop_instances (trava de custo)

Detalhe que importa: o Celery roda com `acks_late`. Uma mensagem em execução fica no
hash `unacked` do Redis. Se a EC2 morrer (spot reclamado, stop forçado), o Redis não
sabe e só devolve a mensagem após o `visibility_timeout` (4 h). Por isso, com a
instância PARADA (nenhum worker vivo), este serviço devolve essas mensagens à fila.

Só usa o que a política IAM de docs/aws-iam-policy.json permite:
ec2:DescribeInstances, ec2:StartInstances e ec2:StopInstances nessa instância.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import boto3
import redis
from botocore.exceptions import BotoCoreError, ClientError

log = logging.getLogger("autoscaler")

NOOP, START, STOP = "noop", "start", "stop"
# kombu (transport Redis) guarda cada prioridade numa lista própria: "<fila>", e
# "<fila>\x06\x16<prio>" para as prioridades 3, 6 e 9.
_PRIORITY_SUFFIXES = ("", "\x06\x163", "\x06\x166", "\x06\x169")


@dataclass(frozen=True)
class Config:
    instance_id: str
    region: str
    redis_url: str
    queue: str = "gpu"
    poll_s: float = 30.0
    idle_minutes: float = 10.0
    # Boot + carga de modelos: não desliga antes disso, mesmo sem job visível.
    min_uptime_minutes: float = 8.0
    # Trava de custo: um job travado não pode queimar o crédito.
    max_uptime_hours: float = 8.0
    start_backoff_s: float = 300.0
    dry_run: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        def need(name: str) -> str:
            value = os.getenv(name, "").strip()
            if not value:
                raise SystemExit(f"Variável obrigatória ausente: {name}")
            return value

        return cls(
            instance_id=need("EC2_INSTANCE_ID"),
            region=need("AWS_REGION"),
            redis_url=need("REDIS_URL"),
            queue=os.getenv("GPU_QUEUE", "gpu"),
            poll_s=float(os.getenv("POLL_SECONDS", "30")),
            idle_minutes=float(os.getenv("IDLE_MINUTES", "10")),
            min_uptime_minutes=float(os.getenv("MIN_UPTIME_MINUTES", "8")),
            max_uptime_hours=float(os.getenv("MAX_UPTIME_HOURS", "8")),
            start_backoff_s=float(os.getenv("START_BACKOFF_SECONDS", "300")),
            dry_run=os.getenv("DRY_RUN", "0") == "1",
        )


# ---------------------------------------------------------------- decisão (pura)

def decide(
    state: str,
    gpu_work: int,
    now: float,
    last_busy: float,
    launch_time: float | None,
    next_start_allowed: float,
    cfg: Config,
) -> tuple[str, str]:
    """Devolve (ação, motivo). Sem I/O: fácil de testar.

    `state`: estado da EC2 (pending, running, stopping, stopped, shutting-down, terminated).
    `gpu_work`: jobs na fila `gpu` + jobs em execução (não confirmados).
    `last_busy`/`launch_time`/`now`: epoch em segundos.
    """
    if state == "stopped":
        if gpu_work <= 0:
            return NOOP, "parada e sem jobs"
        if now < next_start_allowed:
            return NOOP, f"aguardando backoff ({next_start_allowed - now:.0f}s) após falha ao ligar"
        return START, f"{gpu_work} job(s) na fila gpu"

    if state in ("pending", "stopping"):
        return NOOP, f"instância em transição ({state})"

    if state in ("shutting-down", "terminated"):
        return NOOP, f"INSTÂNCIA {state.upper()}: não dá para religar, verifique o EC2_INSTANCE_ID"

    if state != "running":
        return NOOP, f"estado desconhecido: {state}"

    uptime = (now - launch_time) if launch_time else 0.0
    if uptime > cfg.max_uptime_hours * 3600:
        return STOP, f"trava de custo: ligada há {uptime / 3600:.1f} h (limite {cfg.max_uptime_hours} h)"
    if gpu_work > 0:
        return NOOP, f"trabalhando ({gpu_work} job(s))"
    if uptime < cfg.min_uptime_minutes * 60:
        return NOOP, "aquecendo (boot e modelos)"
    idle_s = now - last_busy
    if idle_s >= cfg.idle_minutes * 60:
        return STOP, f"ociosa há {idle_s / 60:.0f} min"
    return NOOP, f"ociosa há {idle_s / 60:.1f} min (desliga com {cfg.idle_minutes:.0f})"


# ---------------------------------------------------------------- Redis / Celery

def _queue_key(queue: str, message: dict) -> str:
    """Lista Redis da prioridade da mensagem (kombu: passos 0, 3, 6 e 9)."""
    try:
        priority = max(min(int(message["properties"]["priority"]), 9), 0)
    except (TypeError, ValueError, KeyError):
        priority = 0
    step = max(s for s in (0, 3, 6, 9) if s <= priority)
    return queue if step == 0 else f"{queue}\x06\x16{step}"


def gpu_pending(r: redis.Redis, queue: str) -> int:
    """Jobs esperando na fila (todas as prioridades)."""
    return sum(int(r.llen(queue + suffix)) for suffix in _PRIORITY_SUFFIXES)


def _unacked_for_queue(r: redis.Redis, queue: str) -> list[tuple[str, dict]]:
    """Mensagens entregues a um worker e ainda não confirmadas, desta fila."""
    out: list[tuple[str, dict]] = []
    for tag, raw in r.hgetall("unacked").items():
        try:
            message, _exchange, routing_key = json.loads(raw)
        except (ValueError, TypeError):
            log.warning("entrada ilegível em 'unacked' (tag %s): ignorada", tag)
            continue
        if routing_key == queue:
            out.append((tag, message))
    return out


def gpu_work(r: redis.Redis, queue: str) -> int:
    return gpu_pending(r, queue) + len(_unacked_for_queue(r, queue))


def requeue_orphans(r: redis.Redis, queue: str) -> int:
    """Devolve à fila as mensagens em execução de um worker que não existe mais.

    Reproduz o que o próprio kombu faz ao restaurar (kombu/transport/redis.py,
    `_do_restore_message`): marca `redelivered`, usa a lista da prioridade da mensagem e
    `rpush` (a mensagem é a próxima a ser consumida, pois o consumo é por BRPOP).

    SÓ chame com a instância parada: com um worker vivo, isso duplicaria jobs."""
    restored = 0
    for tag, message in _unacked_for_queue(r, queue):
        try:
            message["headers"]["redelivered"] = True
            message["properties"]["delivery_info"]["redelivered"] = True
        except (KeyError, TypeError):
            pass
        pipe = r.pipeline()
        pipe.rpush(_queue_key(queue, message), json.dumps(message))
        pipe.hdel("unacked", tag)
        pipe.zrem("unacked_index", tag)
        pipe.execute()
        restored += 1
    return restored


# ---------------------------------------------------------------- EC2

class Ec2Gpu:
    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._ec2 = boto3.client("ec2", region_name=cfg.region)

    def describe(self) -> tuple[str, float | None]:
        resp = self._ec2.describe_instances(InstanceIds=[self._cfg.instance_id])
        instances = [i for res in resp["Reservations"] for i in res["Instances"]]
        if not instances:
            return "terminated", None
        inst = instances[0]
        launch: datetime | None = inst.get("LaunchTime")
        return inst["State"]["Name"], (launch.astimezone(timezone.utc).timestamp() if launch else None)

    def start(self) -> None:
        self._ec2.start_instances(InstanceIds=[self._cfg.instance_id])

    def stop(self) -> None:
        self._ec2.stop_instances(InstanceIds=[self._cfg.instance_id])


# ---------------------------------------------------------------- laço principal

class Autoscaler:
    def __init__(self, cfg: Config, r: redis.Redis, ec2: Ec2Gpu) -> None:
        self.cfg, self.r, self.ec2 = cfg, r, ec2
        self.last_busy = time.time()
        self.next_start_allowed = 0.0
        self._last_logged: tuple[str, str] | None = None

    def tick(self, now: float | None = None) -> str:
        """Um ciclo. Devolve a ação executada (útil nos testes)."""
        now = time.time() if now is None else now
        state, launch = self.ec2.describe()

        if state == "stopped":
            moved = requeue_orphans(self.r, self.cfg.queue)  # nenhum worker vivo: seguro
            if moved:
                log.warning("instância parada com %d job(s) órfão(s): devolvidos à fila", moved)

        work = gpu_work(self.r, self.cfg.queue)
        if work > 0:
            self.last_busy = now

        action, reason = decide(state, work, now, self.last_busy, launch, self.next_start_allowed, self.cfg)
        if (state, reason) != self._last_logged or action != NOOP:
            log.info("estado=%s trabalho=%d -> %s (%s)", state, work, action, reason)
            self._last_logged = (state, reason)

        if action == NOOP:
            return NOOP
        if self.cfg.dry_run:
            log.info("[dry-run] %s %s", action, self.cfg.instance_id)
            return action
        try:
            if action == START:
                self.ec2.start()
            else:
                self.ec2.stop()
        except (ClientError, BotoCoreError) as exc:
            # Típico no spot: InsufficientInstanceCapacity. Tenta de novo depois do backoff.
            log.error("falha ao executar %s: %s", action, exc)
            if action == START:
                self.next_start_allowed = now + self.cfg.start_backoff_s
            return NOOP
        return action

    def run(self, stop: threading.Event) -> None:
        log.info("autoscaler ativo: instância=%s região=%s fila=%s ocioso=%.0f min dry_run=%s",
                 self.cfg.instance_id, self.cfg.region, self.cfg.queue, self.cfg.idle_minutes, self.cfg.dry_run)
        while not stop.is_set():
            try:
                self.tick()
            except (redis.RedisError, ClientError, BotoCoreError) as exc:
                log.error("ciclo falhou (tento de novo em %.0fs): %s", self.cfg.poll_s, exc)
            stop.wait(self.cfg.poll_s)
        log.info("autoscaler encerrado")


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config.from_env()
    r = redis.Redis.from_url(cfg.redis_url, decode_responses=True, socket_timeout=15,
                             health_check_interval=30)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    Autoscaler(cfg, r, Ec2Gpu(cfg)).run(stop)


if __name__ == "__main__":
    main()
