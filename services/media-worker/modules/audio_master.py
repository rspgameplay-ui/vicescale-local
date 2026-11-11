"""Motor de áudio de estúdio para cada corte.

Pipeline (100% local/open-source):
1. Separação de fontes com Demucs (htdemucs): VOZ x JOGO/SISTEMA. Sem isso
   não há como baixar o jogo sob a voz, porque o vídeo traz um áudio só.
2. Voz: high-pass 80Hz, denoise, EQ (tira "embolado" em 250Hz, presença em
   3,5kHz, brilho em 10kHz), de-esser e compressor (nivela sussurro e grito).
3. Jogo: ducking por sidechain — quando a voz entra, o jogo cai ~12-18dB;
   no silêncio da voz, o som da gameplay volta inteiro.
4. Cortes de silêncio com micro-fades em CADA junção (sem áudio picotado).
5. Loudness final em -14 LUFS + limiter (pico <= -1,5 dBTP: nunca estoura no hype).

Se a separação falhar (memória, modelo indisponível), cai para o tratamento
do áudio inteiro como voz — o corte sai, só sem ducking.
"""
import os
import subprocess
import wave
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 44100
JOIN_FADE_S = 0.10            # micro-fade em cada entrada/saída/junção
VOICE_ACTIVE_DB = -38.0       # RMS da voz acima disso = criador falando
_model = None


@dataclass
class MasteredAudio:
    path: str
    separated: bool
    voice_rms: list[tuple[float, float]] = field(default_factory=list)   # (t relativo ao corte, dBFS)
    ducking: list[tuple[float, float]] = field(default_factory=list)     # janelas onde o jogo foi abaixado


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"FFmpeg (áudio) falhou: {r.stderr[-2000:]}")


def _read_pcm(src: str, start: float, end: float) -> np.ndarray:
    """Trecho do áudio como float32 [2, n] @ 44,1kHz, via pipe do FFmpeg."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", src,
         "-vn", "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"],
        capture_output=True,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="ignore")[-1000:])
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).T.copy()


def _write_wav(path: str, audio: np.ndarray) -> None:
    pcm = (np.clip(audio.T, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(audio.shape[0])
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


def _separate(audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Demucs htdemucs em CPU. Retorna (voz, resto). Lê/grava o áudio por
    conta própria (FFmpeg/wave) — o torchaudio novo não salva sem torchcodec."""
    global _model
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    if _model is None:
        _model = get_model("htdemucs")
        _model.eval()
    torch.set_num_threads(max(os.cpu_count() or 2, 2))
    wav = torch.from_numpy(audio)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        _model.to(device)
        with torch.no_grad():
            sources = apply_model(_model, ((wav - mean) / std)[None], device=device, split=True, overlap=0.1, progress=False)[0]
    except RuntimeError as exc:  # sem memória na GPU (4 GB): refaz em CPU
        if device == "cpu":
            raise
        print(f"[audio_master] Demucs na GPU falhou ({exc}); usando CPU")
        torch.cuda.empty_cache()
        _model.to("cpu")
        with torch.no_grad():
            sources = apply_model(_model, ((wav - mean) / std)[None], device="cpu", split=True, overlap=0.1, progress=False)[0]
    sources = sources.cpu()
    if device == "cuda":
        torch.cuda.empty_cache()
    sources = sources * std + mean
    vi = _model.sources.index("vocals")
    voice = sources[vi].numpy()
    rest = (sources.sum(0) - sources[vi]).numpy()
    return voice, rest


def _rms_series(audio: np.ndarray, step_s: float = 0.25) -> list[tuple[float, float]]:
    mono = audio.mean(0)
    hop = int(SAMPLE_RATE * step_s)
    out = []
    for i in range(0, max(len(mono) - hop, 1), hop):
        seg = mono[i:i + hop]
        rms = float(np.sqrt(np.mean(seg ** 2)) + 1e-9)
        out.append((round(i / SAMPLE_RATE, 2), round(20 * np.log10(rms), 1)))
    return out


def _active_windows(rms: list[tuple[float, float]], threshold_db: float, min_s: float = 0.5) -> list[tuple[float, float]]:
    wins, start = [], None
    for t, db in rms:
        if db > threshold_db:
            start = t if start is None else start
        elif start is not None:
            if t - start >= min_s:
                wins.append((start, t))
            start = None
    if start is not None and rms and rms[-1][0] - start >= min_s:
        wins.append((start, rms[-1][0]))
    return wins


VOICE_CHAIN = (
    "highpass=f=80,"
    "afftdn=nf=-30:tn=1,"                                   # ruído de fundo/ventoinha
    "equalizer=f=250:t=q:w=1.0:g=-2.5,"                     # tira o "embolado"
    "equalizer=f=3500:t=q:w=1.2:g=3,"                       # presença/inteligibilidade
    "highshelf=f=10000:g=2,"                                # brilho
    "deesser=i=0.45:m=0.5:f=0.5,"                           # suaviza os "S"
    "acompressor=threshold=-24dB:ratio=4:attack=4:release=120:makeup=5:knee=4"
)
# Ducking: com a voz presente o jogo cai ~12-18dB; sem voz ele volta (release 350ms).
GAME_CHAIN = "highpass=f=40,volume=-2dB"
DUCKING = "sidechaincompress=threshold=0.03:ratio=3.5:attack=10:release=220:knee=4"
FINAL_MASTER = "loudnorm=I=-14:TP=-1.5:LRA=9,alimiter=limit=0.84:attack=3:release=60:level=disabled,aresample=48000"


def master_clip_audio(
    src_video: str,
    start: float,
    end: float,
    keep: list[tuple[float, float]] | None,
    out_dir: str,
    separate: bool = True,
) -> MasteredAudio:
    """Gera o WAV final do corte (já sem os silêncios, com micro-fades,
    ducking e -14 LUFS), na mesma linha do tempo do vídeo editado."""
    os.makedirs(out_dir, exist_ok=True)
    audio = _read_pcm(src_video, start, end)
    voice_path = os.path.join(out_dir, "voice.wav")
    game_path = os.path.join(out_dir, "game.wav")
    mixed_path = os.path.join(out_dir, "mixed.wav")
    final_path = os.path.join(out_dir, "final_audio.wav")

    separated = False
    if separate and audio.shape[1] > SAMPLE_RATE:
        try:
            voice, game = _separate(audio)
            _write_wav(voice_path, voice)
            _write_wav(game_path, game)
            separated = True
        except Exception as exc:  # noqa: BLE001 - sem separação o corte ainda sai
            print(f"[audio_master] separação falhou, seguindo sem ducking: {exc}")
    if not separated:
        voice = audio
        _write_wav(voice_path, audio)

    voice_rms = _rms_series(voice)
    if separated:
        _run([
            "ffmpeg", "-y", "-v", "error", "-i", voice_path, "-i", game_path, "-filter_complex",
            f"[0:a]{VOICE_CHAIN},asplit=2[v][key];[1:a]{GAME_CHAIN}[g];"
            f"[g][key]{DUCKING}[gd];[v][gd]amix=inputs=2:normalize=0:weights=1 0.85[m]",
            "-map", "[m]", mixed_path,
        ])
        ducking = _active_windows(voice_rms, VOICE_ACTIVE_DB)
    else:
        _run(["ffmpeg", "-y", "-v", "error", "-i", voice_path, "-af", VOICE_CHAIN, mixed_path])
        ducking = []

    intervals = keep or [(0.0, end - start)]
    n = len(intervals)
    parts, labels = [], []
    for i, (a, b) in enumerate(intervals):
        f = min(JOIN_FADE_S, (b - a) / 4)
        parts.append(
            f"[s{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={f:.3f},afade=t=out:st={max(b - a - f, 0):.3f}:d={f:.3f}[c{i}]"
        )
        labels.append(f"[c{i}]")
    graph = (
        f"[0:a]asplit={n}{''.join(f'[s{i}]' for i in range(n))};" if n > 1 else "[0:a]anull[s0];"
    ) + ";".join(parts) + f";{''.join(labels)}concat=n={n}:v=0:a=1,{FINAL_MASTER}[out]"
    _run(["ffmpeg", "-y", "-v", "error", "-i", mixed_path, "-filter_complex", graph, "-map", "[out]", final_path])

    return MasteredAudio(final_path, separated, voice_rms, ducking)
