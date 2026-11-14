"""Biblioteca local de SFX para a edição dinâmica (whoosh, boom, ding, pop, riser).

Duas fontes, nesta ordem:
1. Arquivos do usuário em `SFX_DIR/<tipo>/*.wav|mp3|ogg` (ex.: packs CC0 do
   freesound/kenney/pixabay baixados manualmente). Um é sorteado por evento.
2. Síntese procedural com numpy (fallback sempre disponível, sem download
   e sem direitos autorais): ruído filtrado em varredura (whoosh), seno com
   queda de pitch + ruído grave (boom), parciais de sino (ding), clique
   curto (pop) e ruído crescente (riser). Gerado uma vez e cacheado em WAV.

`build_sfx_track` posiciona os eventos numa trilha estéreo 48 kHz com a
mesma duração do corte, pronta para ser mixada sob a voz.
"""
import os
import random
import subprocess
import wave

import numpy as np

SR = 48000
SFX_KINDS = ("whoosh", "boom", "ding", "pop", "riser")
SFX_DIR = os.environ.get("SFX_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "sfx"))
CACHE_DIR = os.environ.get("SFX_CACHE_DIR", "/tmp/vicescale/_sfx_cache")
_AUDIO_EXT = (".wav", ".mp3", ".ogg", ".flac")
_loaded: dict[str, np.ndarray] = {}

# Ganho por tipo (relativo à voz já em -14 LUFS): SFX é tempero, não protagonista.
DEFAULT_GAIN_DB = {"whoosh": -14.0, "boom": -11.0, "ding": -17.0, "pop": -15.0, "riser": -18.0}


def _env(n: int, attack: float, release: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    r = np.exp(-np.maximum(t - attack, 0) / max(release, 1e-4))
    return a * r


def _lowpass(x: np.ndarray, cutoff: np.ndarray | float) -> np.ndarray:
    """Passa-baixa de 1 polo com cutoff variável no tempo (varredura)."""
    cutoff = np.broadcast_to(np.asarray(cutoff, dtype=np.float64), x.shape)
    alpha = 1 - np.exp(-2 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += alpha[i] * (x[i] - acc)
        y[i] = acc
    return y


def _synth(kind: str, rng: np.random.Generator) -> np.ndarray:
    if kind == "whoosh":
        n = int(SR * 0.55)
        t = np.linspace(0, 1, n)
        noise = rng.standard_normal(n)
        sweep = 300 + 5200 * np.sin(np.pi * t) ** 2                # abre e fecha o filtro
        x = _lowpass(noise, sweep) - _lowpass(noise, sweep * 0.25)  # passa-banda móvel
        x *= np.sin(np.pi * t) ** 1.5
        pan = 0.5 + 0.45 * np.sin(np.pi * (t - 0.5))                # atravessa da esquerda p/ direita
        st = np.stack([x * (1 - pan), x * pan])
    elif kind == "boom":
        n = int(SR * 1.1)
        t = np.arange(n) / SR
        f = 38 + 90 * np.exp(-t / 0.08)                              # pitch cai rápido (impacto)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.003, 0.35)
        hit = _lowpass(rng.standard_normal(n), 900.0) * _env(n, 0.001, 0.05) * 0.8
        x = np.tanh((body + hit) * 2.2)                              # saturação dá "peso"
        st = np.stack([x, x])
    elif kind == "ding":
        n = int(SR * 1.0)
        t = np.arange(n) / SR
        x = sum(a * np.sin(2 * np.pi * 1318.5 * r * t) * np.exp(-t / d)
                for a, r, d in ((1.0, 1.0, 0.45), (0.5, 2.76, 0.2), (0.3, 5.4, 0.1), (0.2, 0.5, 0.6)))
        x *= _env(n, 0.002, 10.0)
        st = np.stack([x, x])
    elif kind == "pop":
        n = int(SR * 0.12)
        t = np.arange(n) / SR
        f = 900 * np.exp(-t / 0.02) + 220
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.001, 0.03)
        st = np.stack([x, x])
    elif kind == "riser":
        n = int(SR * 0.9)
        t = np.linspace(0, 1, n)
        noise = rng.standard_normal(n)
        x = _lowpass(noise, 200 + 7000 * t ** 2) * t ** 2
        x += 0.25 * np.sin(2 * np.pi * np.cumsum(200 + 800 * t ** 2) / SR) * t ** 2
        st = np.stack([x, x])
    else:
        raise ValueError(f"SFX desconhecido: {kind}")
    peak = float(np.max(np.abs(st))) or 1.0
    return (st / peak * 0.89).astype(np.float32)


def _write_wav(path: str, audio: np.ndarray, sr: int = SR) -> None:
    pcm = (np.clip(audio.T, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(audio.shape[0])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def read_audio(path: str, sr: int = SR) -> np.ndarray:
    """Qualquer áudio -> float32 [2, n] @ sr, via FFmpeg."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Falha ao ler áudio {path}: {r.stderr.decode(errors='ignore')[-500:]}")
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).T.copy()


def _user_files(kind: str) -> list[str]:
    d = os.path.join(SFX_DIR, kind)
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(_AUDIO_EXT))


def ensure_library() -> dict[str, str]:
    """Garante os WAVs sintetizados no cache e devolve {tipo: caminho}."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    out = {}
    rng = np.random.default_rng(1337)
    for kind in SFX_KINDS:
        path = os.path.join(CACHE_DIR, f"{kind}.wav")
        if not os.path.exists(path):
            _write_wav(path, _synth(kind, rng))
        out[kind] = path
    return out


def load(kind: str, rnd: random.Random | None = None) -> np.ndarray:
    files = _user_files(kind)
    path = (rnd or random).choice(files) if files else ensure_library()[kind]
    if path not in _loaded:
        _loaded[path] = read_audio(path)
    return _loaded[path]


def sample_path(kind: str) -> str:
    """Arquivo de um SFX (para mixar via FFmpeg, ex.: no pós-processo do gancho)."""
    files = _user_files(kind)
    return files[0] if files else ensure_library()[kind]


def build_sfx_track(
    events: list[dict], duration_s: float, out_path: str, seed: int = 0,
    gains_db: dict[str, float] | None = None,
) -> str | None:
    """events: [{"t": segundos, "kind": "whoosh", "gain_db": opcional}].
    O whoosh/riser é antecipado para o pico cair no tempo do evento."""
    if not events:
        return None
    rnd = random.Random(seed)
    n = int(duration_s * SR) + 1
    track = np.zeros((2, n), dtype=np.float32)
    gains = {**DEFAULT_GAIN_DB, **(gains_db or {})}
    for ev in events:
        kind = ev["kind"]
        clip = load(kind, rnd)
        lead = {"whoosh": 0.27, "riser": 0.85}.get(kind, 0.0)   # pico do som alinhado ao corte
        start = int(max(ev["t"] - lead, 0.0) * SR)
        if start >= n:
            continue
        seg = clip[:, : n - start]
        g = 10 ** (ev.get("gain_db", gains.get(kind, -15.0)) / 20)
        track[:, start:start + seg.shape[1]] += seg * g
    _write_wav(out_path, np.tanh(track))
    return out_path
