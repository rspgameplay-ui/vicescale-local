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
# Copyright (Content ID): fração de energia "musical" (drums+bass+melodia
# sustentada do stem other) acima disso = risco. 0-1, configurável no .env.
# Rígido de propósito: falso positivo (tirar música à toa) custa pouco; um claim custa o vídeo.
COPYRIGHT_MUSIC_THRESHOLD = float(os.getenv("COPYRIGHT_MUSIC_THRESHOLD", "0.05"))
COPYRIGHT_AUTOFIX = os.getenv("COPYRIGHT_AUTOFIX", "1") not in ("0", "false", "no")
_model = None


@dataclass
class MasteredAudio:
    path: str
    separated: bool
    voice_rms: list[tuple[float, float]] = field(default_factory=list)   # (t relativo ao corte, dBFS)
    ducking: list[tuple[float, float]] = field(default_factory=list)     # janelas onde o jogo foi abaixado
    music_risk_pct: float = 0.0          # 0-100: quanto do áudio é música
    music_risk_reason: str = ""
    music_removed: bool = False          # trilha original tirada do corte
    music_risky: bool = False            # acima do limite de Content ID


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


def separate_stems(audio: np.ndarray, cache_path: str | None = None) -> dict[str, np.ndarray]:
    """Demucs uma vez só: {'vocals','drums','bass','other'} [2, n]. Com
    cache_path (.npz no job dir) reaproveita entre renders do mesmo trecho."""
    if cache_path and os.path.exists(cache_path):
        try:
            with np.load(cache_path) as z:
                stems = {k: z[k] for k in z.files}
            if stems and next(iter(stems.values())).shape[1] == audio.shape[1]:
                return stems
        except Exception as exc:  # noqa: BLE001 - cache corrompido: refaz
            print(f"[audio_master] cache de stems inválido ({exc}); refazendo")
    stems = _separate_all(audio)
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = cache_path + ".tmp.npz"
        np.savez(tmp, **{k: v.astype(np.float32) for k, v in stems.items()})
        os.replace(tmp, cache_path)
    return stems


def music_risk(stems: dict[str, np.ndarray], threshold: float = COPYRIGHT_MUSIC_THRESHOLD) -> tuple[float, str, bool]:
    """Risco de Content ID pela energia dos stems. Música = drums + bass + a
    parte TONAL/sustentada do 'other' (som de jogo é ruidoso e impulsivo;
    trilha é estável). Retorna (pct 0-100, motivo, arriscado?)."""
    def energy(x: np.ndarray) -> float:
        return float(np.mean(x.astype(np.float64) ** 2) + 1e-12)

    def frames_active(x: np.ndarray, ref_db: float) -> float:
        mono = x.mean(0)
        hop = SAMPLE_RATE // 4
        n = max(len(mono) // hop, 1)
        db = np.array([20 * np.log10(np.sqrt(np.mean(mono[i * hop:(i + 1) * hop] ** 2)) + 1e-9) for i in range(n)])
        return float(np.mean(db > ref_db))

    e = {k: energy(v) for k, v in stems.items()}
    total = sum(e.values())
    other = stems.get("other")
    sustained = 0.0
    if other is not None:
        # estabilidade do envelope: música tem RMS contínuo (baixo coef. de variação)
        mono = other.mean(0)
        hop = SAMPLE_RATE // 10
        n = max(len(mono) // hop, 1)
        rms = np.array([np.sqrt(np.mean(mono[i * hop:(i + 1) * hop] ** 2)) for i in range(n)]) + 1e-9
        cv = float(np.std(rms) / np.mean(rms))
        sustained = max(0.0, min(1.0, 1.2 - cv))   # cv ~0.2 música, >1.2 ruído de jogo
    rhythmic = (e.get("drums", 0) + e.get("bass", 0)) / total
    melodic = e.get("other", 0) / total * sustained
    share = min(1.0, rhythmic + 0.6 * melodic)
    coverage = frames_active(stems["drums"] + stems["bass"], -42.0) if "drums" in stems and "bass" in stems else 0.0
    score = share * (0.5 + 0.5 * coverage)
    risky = score >= threshold
    reason = (f"música {score * 100:.0f}% (bateria+baixo {rhythmic * 100:.0f}% da energia, melodia sustentada "
              f"{melodic * 100:.0f}%, batida presente em {coverage * 100:.0f}% do trecho; limite {threshold * 100:.0f}%)")
    return round(score * 100, 1), reason, risky


def recheck_file(path: str) -> tuple[float, str, bool]:
    """Confere o áudio FINAL já renderizado (o que vai ao ar)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", path], capture_output=True, text=True)
    dur = float(r.stdout.strip() or 0) or 600.0
    return music_risk(separate_stems(_read_pcm(path, 0.0, dur)))


def _separate(audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    stems = _separate_all(audio)
    voice = stems["vocals"]
    return voice, sum(v for k, v in stems.items() if k != "vocals")


def _separate_all(audio: np.ndarray) -> dict[str, np.ndarray]:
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
        # Os pesos (~320 MB) não ficam na VRAM: o NVENC e a IA local vêm logo depois.
        _model.to("cpu")
        torch.cuda.empty_cache()
    sources = sources * std + mean
    return {name: sources[i].numpy() for i, name in enumerate(_model.sources)}


def release_gpu() -> None:
    """Tira o Demucs da GPU (o modelo continua em RAM e volta sozinho quando preciso)."""
    if _model is None:
        return
    import torch

    _model.to("cpu")
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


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
    stems_cache: str | None = None,
    strip_music: bool | None = None,
    music_bed: str | None = None,
    sample_check: bool = False,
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
    risk_pct, risk_reason, removed, risky = 0.0, "", False, False
    if separate and sample_check and audio.shape[1] > SAMPLE_RATE * 150 and strip_music is not True:
        # Vídeo longo: mede música em 6 amostras de 15s (Demucs em ~90s em vez
        # do áudio inteiro). Sem música: dispensa a separação (só cadeia de voz).
        n = audio.shape[1]
        win = SAMPLE_RATE * 15
        picks = [audio[:, int(p * (n - win)):int(p * (n - win)) + win] for p in (0.05, 0.22, 0.4, 0.58, 0.76, 0.93)]
        try:
            s_pct, s_reason, s_risky = music_risk(separate_stems(np.concatenate(picks, axis=1)))
        except Exception as exc:  # noqa: BLE001
            print(f"[audio_master] amostragem falhou, separando tudo: {exc}")
            s_risky = True
        if not s_risky:
            separate = False
            risk_pct, risk_reason = s_pct, f"amostragem (6x15s): {s_reason}"
    if separate and audio.shape[1] > SAMPLE_RATE:
        try:
            stems = separate_stems(audio, stems_cache)
            voice = stems["vocals"]
            risk_pct, risk_reason, risky = music_risk(stems)
            # strip_music: True força, False nunca, None = automático pelo risco
            removed = bool(strip_music) if strip_music is not None else (risky and COPYRIGHT_AUTOFIX)
            if removed:
                # Sem trilha NENHUMA no corte inteiro: só a voz fica. A melodia
                # vive no 'other' e o Content ID reconhece até ela baixinha.
                game = voice * 0
            else:
                game = sum(v for k, v in stems.items() if k != "vocals")
            _write_wav(voice_path, voice)
            _write_wav(game_path, game)
            separated = True
        except Exception as exc:  # noqa: BLE001 - sem separação o corte ainda sai
            print(f"[audio_master] separação falhou, seguindo sem ducking: {exc}")
    if not separated:
        voice = audio
        _write_wav(voice_path, audio)

    voice_rms = _rms_series(voice)
    if separated and removed and music_bed and os.path.exists(music_bed):
        # trilha livre (music_library / assets/music) em loop, com ducking na voz
        _run([
            "ffmpeg", "-y", "-v", "error", "-i", voice_path, "-i", game_path,
            "-stream_loop", "-1", "-i", music_bed, "-filter_complex",
            f"[0:a]{VOICE_CHAIN},asplit=3[v][key][key2];[1:a]{GAME_CHAIN}[g];[g][key]{DUCKING}[gd];"
            f"[2:a]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,volume=-16dB[b];[b][key2]{DUCKING}[bd];"
            f"[v][gd][bd]amix=inputs=3:normalize=0:weights=1 0.85 0.7:duration=first[m]",
            "-map", "[m]", mixed_path,
        ])
        ducking = _active_windows(voice_rms, VOICE_ACTIVE_DB)
    elif separated:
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

    return MasteredAudio(final_path, separated, voice_rms, ducking, risk_pct, risk_reason, removed, risky)
