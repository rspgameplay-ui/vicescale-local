"""Gerenciador do ciclo de vida da GPU (RTX 3050, 4 GB de VRAM).

Com 4 GB, dois modelos carregados ao mesmo tempo empurram um deles para a RAM
(lento) ou derrubam o job por falta de memória. A regra do pipeline é: cada etapa
carrega o seu modelo, trabalha e o solta ANTES de a próxima começar.

    with gpu_stage("transcricao", release=[release_whisper]):
        words = transcriber.transcribe_audio(...)

`gpu_stage` mede o tempo e a VRAM da etapa (aparecem no log como "[gpu]" e vão
para a telemetria do /health) e roda as liberações mesmo se a etapa falhar.
Nenhuma função daqui importa torch por conta própria: no papel `control` (sem
GPU) este módulo é inofensivo.
"""
import gc
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager

_NVIDIA_SMI = shutil.which("nvidia-smi")


def vram_snapshot() -> dict | None:
    """Uso atual da GPU ({used_mb, total_mb, util_pct}) ou None sem GPU/driver."""
    if not _NVIDIA_SMI:
        return None
    try:
        out = subprocess.run(
            [_NVIDIA_SMI, "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        used, total, util = (float(x) for x in out.stdout.strip().splitlines()[0].split(","))
        return {"used_mb": int(used), "total_mb": int(total), "util_pct": int(util)}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def free_torch_cache() -> None:
    """Devolve ao driver a VRAM que o PyTorch guarda em cache depois de um `del`."""
    gc.collect()
    torch = sys.modules.get("torch")   # só se alguém já carregou: nunca importa torch aqui
    if torch is None:
        return
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception as exc:  # noqa: BLE001 - liberar memória nunca derruba o job
        print(f"[gpu] empty_cache falhou: {exc}", flush=True)


def _call(module_name: str, func_name: str) -> None:
    """Chama modules.<module>.<func>() só se o módulo já estiver carregado."""
    module = sys.modules.get(f"modules.{module_name}")
    func = getattr(module, func_name, None) if module else None
    if func is None:
        return
    try:
        func()
    except Exception as exc:  # noqa: BLE001
        print(f"[gpu] {module_name}.{func_name} falhou: {exc}", flush=True)


def release_whisper() -> None:
    """faster-whisper (CTranslate2): apaga o modelo da VRAM."""
    _call("transcriber", "release_gpu")


def release_llm() -> None:
    """Ollama: `keep_alive: 0` descarrega o modelo na hora (sem esperar o OLLAMA_KEEP_ALIVE)."""
    _call("viral_brain", "unload_models")


def release_demucs() -> None:
    """Demucs: tira os pesos da GPU (voltam sozinhos na próxima separação)."""
    _call("audio_master", "release_gpu")


def release_tts() -> None:
    """XTTS-v2: solta o modelo (~2 GB de RAM; recarrega do disco na próxima narração)."""
    _call("voice_cloner", "release_model")


def release_all() -> None:
    """Fim de job: nada fica carregado enquanto o worker espera o próximo."""
    for release in (release_whisper, release_llm, release_demucs, release_tts):
        release()
    free_torch_cache()


@contextmanager
def gpu_stage(name: str, release: Iterable[Callable[[], None]] = ()) -> Iterator[None]:
    """Delimita uma etapa que usa a GPU; ao sair (com ou sem erro) roda `release`
    e limpa o cache do PyTorch, deixando a VRAM livre para a etapa seguinte."""
    before = vram_snapshot()
    started = time.monotonic()
    try:
        yield
    finally:
        for fn in release:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                print(f"[gpu] liberação de '{name}' falhou: {exc}", flush=True)
        free_torch_cache()
        elapsed = time.monotonic() - started
        after = vram_snapshot()
        vram = f" VRAM {before['used_mb']} -> {after['used_mb']} MB" if before and after else ""
        print(f"[gpu] {name}: {elapsed:.1f}s{vram}", flush=True)
        try:
            import telemetry

            telemetry.record_stage(name, elapsed)
            telemetry.publish_gpu(after, force=True)
        except Exception as exc:  # noqa: BLE001 - telemetria é opcional
            print(f"[gpu] telemetria falhou: {exc}", flush=True)
