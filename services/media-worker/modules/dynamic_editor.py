"""Edição dinâmica "cara de edição profissional" para os cortes virais.

Trabalha na linha do tempo FINAL do corte (já sem silêncios) e produz um
`DynamicPlan` que o video_composer transforma em filtros FFmpeg reais e o
audio final recebe SFX/música. Três intensidades: clean / dynamic / insane.

O que o plano contém:
- jump cuts: remoção agressiva de pausas (parâmetros para retention.keep_intervals)
  + micro-cortes de enquadramento a cada 2-4s (punch-in / punch-out alternado),
  sincronizados com batidas (librosa) quando há música/batida no áudio;
- ênfase: palavras-chave do Ollama (fallback heurístico) -> zoom-punch rápido,
  shake leve, flash, palavra gigante colorida na legenda, emoji (PNG via
  Pillow + Noto Color Emoji) e SFX (whoosh/boom/ding/pop) da biblioteca local;
- dinâmica: Ken Burns contínuo, flash de transição nos micro-cortes, speed ramp
  (acelera trechos de ação sem fala rumo ao pico) com áudio em atempo;
- gancho: zoom-out de abertura, texto grande e "cold open" (o pico de energia
  do corte é exibido nos 1-3s iniciais antes do começo);
- polimento: color grade (LUT .cube opcional ou curvas/eq), sharpen leve,
  vinheta (insane) e loop no fim (crossfade para o primeiro quadro).
"""
from __future__ import annotations

import os
import random
import re
import subprocess
from dataclasses import dataclass, field

import numpy as np

from modules import sfx

FPS = 30
W, H = 1080, 1920
ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")
MUSIC_DIR = os.environ.get("MUSIC_DIR", os.path.join(ASSETS_DIR, "music"))
LUT_DIR = os.environ.get("LUT_DIR", os.path.join(ASSETS_DIR, "luts"))
EMOJI_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
)

# ---------------------------------------------------------------------------
# Presets de intensidade
# ---------------------------------------------------------------------------
INTENSITIES: dict[str, dict] = {
    "clean": {
        "label": "Clean",
        "max_pause": 0.60, "pad": 0.25,            # pausas naturais; folga de 250 ms evita comer início/fim de fala
        "framing": False, "block": (3.5, 5.0), "zooms": (1.0,),
        "kenburns": 0.035,                          # zoom total ao longo do corte
        "punch": 0.06, "shake_px": 0, "flash": 0.0, "flash_min_strength": 3,
        "giant_words": 3, "emoji_max": 0, "event_gap": 2.5,
        "sfx": False, "sfx_on_cuts": False,
        "ramps": 0, "ramp_speed": 1.0,
        "beat_snap": False, "cold_open": False, "loop": False,
        "hook_zoom": 0.0, "hook_big": False, "transition_flash": 0.0,
        "grade": "soft", "sharpen": 0.35, "vignette": False, "music": False,
    },
    "dynamic": {
        "label": "Dynamic",
        "max_pause": 0.22, "pad": 0.08,
        "framing": True, "block": (2.4, 3.8), "zooms": (1.0, 1.10, 1.04, 1.14),
        "kenburns": 0.05,
        "punch": 0.12, "shake_px": 0, "flash": 0.22, "flash_min_strength": 2,
        "giant_words": 6, "emoji_max": 0, "event_gap": 1.8,
        "sfx": True, "sfx_on_cuts": False,
        "ramps": 1, "ramp_speed": 1.6,
        "beat_snap": True, "cold_open": False, "loop": False,
        "hook_zoom": 0.14, "hook_big": True, "transition_flash": 0.0,
        "grade": "vivid", "sharpen": 0.5, "vignette": False, "music": True,
    },
    "insane": {
        "label": "Insane",
        "max_pause": 0.15, "pad": 0.06,
        "framing": True, "block": (2.6, 4.2), "zooms": (1.0, 1.12, 1.05, 1.18, 1.0, 1.10),
        "kenburns": 0.07,
        "punch": 0.16, "shake_px": 6, "flash": 0.18, "flash_min_strength": 2,
        "giant_words": 7, "emoji_max": 1, "event_gap": 1.8,
        "sfx": True, "sfx_on_cuts": True,
        "ramps": 3, "ramp_speed": 2.0,
        "beat_snap": True, "cold_open": False, "loop": False,
        "hook_zoom": 0.18, "hook_big": True, "transition_flash": 0.10,
        "grade": "punchy", "sharpen": 0.65, "vignette": True, "music": True,
    },
}
# Estilo podcast_split: o ritmo vem das TROCAS DE PLANO (locutor / split /
# B-roll a cada ~1,7s), não de zoom/shake/flash.
INTENSITIES["podcast"] = {
    **INTENSITIES["dynamic"], "label": "Podcast",
    "max_pause": 0.22, "pad": 0.08,
    "framing": False, "zooms": (1.0,), "kenburns": 0.0,
    "punch": 0.0, "shake_px": 0, "flash": 0.0, "flash_min_strength": 9,
    "giant_words": 0, "emoji_max": 0, "event_gap": 3.0,
    "sfx": True, "sfx_on_cuts": False, "ramps": 0, "ramp_speed": 1.0,
    "beat_snap": False, "cold_open": False, "loop": False,
    "hook_zoom": 0.0, "hook_big": True, "transition_flash": 0.0,
    "grade": "soft", "sharpen": 0.4, "vignette": False, "music": False,
}
# Fast-track (lançamento/hype): troca visual a cada 2,0-2,5 s alternando
# 100% e punch-in de 115%, gancho seco e loop do fim para o início.
INTENSITIES["fasttrack"] = {
    **INTENSITIES["dynamic"], "label": "Fast-track",
    "max_pause": 0.35, "pad": 0.08,
    "framing": True, "block": (2.0, 2.5), "zooms": (1.0, 1.15),
    "kenburns": 0.0, "punch": 0.15, "flash": 0.0, "transition_flash": 0.0,
    "ramps": 0, "cold_open": False, "loop": True,
    "hook_zoom": 0.15, "hook_big": True,
}
# Engenharia de Retenção (5 camadas): 1) cold open com o pico do FINAL do corte e
# loop de volta ao gancho; 2) pausas <= 0,15 s e um estímulo visual a cada 2-3 s;
# 3) split 40% facecam / 60% gameplay com punch-in de 112-122% por região;
# 4) legenda karaokê (template gta_retencao); 5) riser/sub-bass/pop. Sem flash,
# ramp, shake nem música (copyright). Fora do split 40/60 (rosto em tela cheia,
# só gameplay) o punch-in vira zoom do quadro inteiro (ver adapt_for_layout).
INTENSITIES["retencao"] = {
    **INTENSITIES["dynamic"], "label": "Retenção (5 camadas)",
    # Entre duas falas sobram pre_pad + post_pad = 0,13 s (<= 0,15 s); post_pad >= 0,05 s
    # protege o fim das vogais (o Whisper costuma fechar a palavra um pouco cedo).
    "max_pause": 0.15, "pad": 0.05, "merge_gap": 0.15, "pre_pad": 0.05, "post_pad": 0.08,
    "framing": False, "block": (2.0, 3.0), "zooms": (1.0,), "kenburns": 0.0,
    "punch": 0.22, "shake_px": 0, "flash": 0.0, "flash_min_strength": 9, "transition_flash": 0.0,
    "giant_words": 6, "giant_captions": False, "emoji_max": 0, "event_gap": 1.5,
    "sfx": True, "sfx_on_cuts": False, "sfx_style": "retention",
    "ramps": 0, "ramp_speed": 1.0, "beat_snap": False,
    "cold_open": True, "cold_open_from": "end", "cold_open_len": (1.5, 2.5), "loop": True,
    "hook_zoom": 0.0, "hook_big": True,
    "grade": "vivid", "sharpen": 0.5, "vignette": False, "music": False,
    "region_punch": True, "punch_range": (1.12, 1.22), "punch_hold": 0.55, "stimulus_gap": 3.0,
    "alt_zooms": (1.0, 1.12, 1.0, 1.18, 1.0, 1.22),
}
DEFAULT_INTENSITY = "clean"   # sem cold open/ramp/flash: mantém a ordem e o contexto original da fala


def adapt_for_layout(cfg: dict, stack: bool) -> dict:
    """O punch-in por região só existe no split 40/60. Em qualquer outro layout
    (rosto em tela cheia, só gameplay) a mesma troca de estímulo a cada 2-3 s
    vem do zoom do quadro inteiro, alternando 100% e 112-122%."""
    if not cfg.get("region_punch") or stack:
        return cfg
    return {**cfg, "region_punch": False, "framing": True, "zooms": cfg.get("alt_zooms", cfg["zooms"])}


def resolve_intensity(name: str | None, overrides: dict | None = None) -> dict:
    key = name if name in INTENSITIES else DEFAULT_INTENSITY
    cfg = {**INTENSITIES[key], "name": key}
    for k, v in (overrides or {}).items():
        if k in cfg:
            cfg[k] = v
    return cfg


GRADES = {
    # curvas em S + saturação: "cara de edição" sem estourar pele
    "soft": "eq=contrast=1.04:saturation=1.10:gamma=0.99",
    "vivid": "curves=master='0/0 0.22/0.19 0.5/0.5 0.78/0.82 1/1',eq=contrast=1.06:saturation=1.22",
    "punchy": (
        "curves=master='0/0.02 0.20/0.15 0.5/0.5 0.80/0.86 1/1',"
        "colorbalance=rs=-0.04:gs=-0.01:bs=0.05:rh=0.05:gh=0.01:bh=-0.04,"
        "eq=contrast=1.09:saturation=1.30"
    ),
}

# ---------------------------------------------------------------------------
# Palavras-chave e eventos de ênfase
# ---------------------------------------------------------------------------
_MONEY = re.compile(r"(dinheiro|grana|milh|bilh|mil\b|reais|dólar|dolar|\$|r\$|money|cash|grátis|gratis)")
_SHOCK = {"absurdo", "absurda", "insano", "insana", "impossível", "surreal", "bizarro", "socorro", "mentira",
          "caramba", "nossa", "inacreditável", "chocante", "louco", "loucura", "nunca", "jamais", "proibido"}
_FUNNY = {"kkk", "kkkk", "kkkkk", "haha", "hahaha", "rindo", "engraçado"}
_CARS = {"carro", "carros", "moto", "lamborghini", "ferrari", "corrida", "carrão"}
_GUNS = {"arma", "armas", "tiro", "tiros", "fuzil", "pistola", "polícia", "policia", "assalto", "roubo"}
# Sound design da retenção: a polícia pede riser de tensão ANTES de aparecer; batida/queda/explosão pedem sub-bass.
_POLICE = {"polícia", "policia", "policial", "policiais", "viatura", "viaturas", "sirene", "perseguição", "perseguicao"}
_IMPACT = {"bateu", "bati", "batida", "bateram", "colisão", "colisao", "colidiu", "capotou", "capotei", "explodiu",
           "explosão", "explosao", "explodir", "crash", "atropelou", "caiu", "despencou", "voou", "tiro", "tiros"}
_STOP = {"que", "de", "da", "do", "e", "o", "a", "os", "as", "um", "uma", "pra", "para", "com", "no", "na",
         "é", "foi", "ser", "tem", "isso", "esse", "essa", "mas", "se", "eu", "você", "ele", "ela", "não", "sim"}


def _norm(word: str) -> str:
    return re.sub(r"[^\wáàâãéêíóôõúç$]", "", word.lower())


def _auto_emoji(token: str) -> str:
    if _MONEY.search(token) or token.isdigit():
        return "💰" if _MONEY.search(token) else "🤯"
    if token in _SHOCK:
        return "😱"
    if token in _FUNNY:
        return "😂"
    if token in _CARS:
        return "🚗"
    if token in _GUNS:
        return "🚨"
    return "🔥"


def heuristic_keywords(words: list[dict], max_words: int = 8) -> list[dict]:
    """Fallback local quando o Ollama não responde: números/valores, palavras
    de choque, exclamações e palavras longas raras do trecho."""
    from modules.retention import EMPHASIS_WORDS

    freq: dict[str, int] = {}
    for w in words:
        freq[_norm(w["word"])] = freq.get(_norm(w["word"]), 0) + 1
    scored: list[tuple[float, str]] = []
    for w in words:
        tok = _norm(w["word"])
        if len(tok) < 2 or tok in _STOP:
            continue
        s = 0.0
        if any(ch.isdigit() for ch in tok) or _MONEY.search(tok):
            s += 3
        if tok in EMPHASIS_WORDS or tok in _SHOCK:
            s += 3
        if w["word"].strip().endswith("!"):
            s += 2
        if len(tok) >= 8 and freq.get(tok, 0) == 1:
            s += 1
        if s:
            scored.append((s, tok))
    out, seen = [], set()
    for s, tok in sorted(scored, key=lambda x: -x[0]):
        if tok in seen:
            continue
        seen.add(tok)
        out.append({"word": tok, "emoji": _auto_emoji(tok), "strength": 2 if s >= 3 else 1})
        if len(out) >= max_words:
            break
    return out


def find_keywords(words: list[dict], max_words: int = 8, use_llm: bool = True) -> list[dict]:
    if use_llm and words:
        from modules import viral_brain

        found = viral_brain.pick_emphasis_words(" ".join(w["word"] for w in words), max_words)
        if found:
            for k in found:
                k["emoji"] = k.get("emoji") or _auto_emoji(k["word"])
            if len(found) < max_words // 2:
                seen = {_norm(k["word"]) for k in found}
                found += [h for h in heuristic_keywords(words, max_words) if _norm(h["word"]) not in seen][: max_words - len(found)]
            return found
    return heuristic_keywords(words, max_words)


# ---------------------------------------------------------------------------
# Speed ramp (linha do tempo final)
# ---------------------------------------------------------------------------
def plan_ramps(words_out: list[dict], out_len: float, cfg: dict) -> list[tuple[float, float, float]]:
    """Acelera trechos SEM fala que ficaram no corte por terem ação na tela
    (pausas longas preservadas por retention.keep_intervals): o clássico
    "speed ramp" rumo ao próximo pico. Nunca mexe em fala."""
    if cfg["ramps"] <= 0 or len(words_out) < 2:
        return []
    gaps = []
    for prev, nxt in zip(words_out, words_out[1:]):
        a, b = prev["end_ms"] / 1000 + 0.12, nxt["start_ms"] / 1000 - 0.12
        if b - a >= 0.7 and a >= 2.0 and b <= out_len - 1.0:
            gaps.append((b - a, a, b))
    chosen = sorted(sorted(gaps, reverse=True)[: cfg["ramps"]], key=lambda g: g[1])
    return [(round(a, 3), round(b, 3), float(cfg["ramp_speed"])) for _, a, b in chosen]


def ramp_time(t: float, ramps: list[tuple[float, float, float]]) -> float:
    """Tempo antes do ramp -> tempo depois do ramp."""
    out = t
    for a, b, s in ramps:
        out -= (1 - 1 / s) * min(max(t - a, 0.0), b - a)
    return out


def ramp_words(words: list[dict], ramps: list[tuple[float, float, float]]) -> list[dict]:
    if not ramps:
        return words
    return [{**w, "start_ms": int(ramp_time(w["start_ms"] / 1000, ramps) * 1000),
             "end_ms": int(ramp_time(w["end_ms"] / 1000, ramps) * 1000)} for w in words]


def setpts_expr(ramps: list[tuple[float, float, float]]) -> str:
    terms = "".join(f"-{1 - 1 / s:.4f}*clip(T-{a:.3f},0,{b - a:.3f})" for a, b, s in ramps)
    return f"setpts='(T{terms})/TB'"


def apply_audio_ramps(src_wav: str, ramps: list[tuple[float, float, float]], out_wav: str) -> str:
    """Mesmo ramp no áudio (atempo mantém o tom), peças com micro-fade."""
    if not ramps:
        return src_wav
    pieces, cur = [], 0.0
    for a, b, s in ramps:
        if a > cur:
            pieces.append((cur, a, 1.0))
        pieces.append((a, b, s))
        cur = b
    pieces.append((cur, None, 1.0))
    n = len(pieces)
    g = f"[0:a]asplit={n}" + "".join(f"[p{i}]" for i in range(n)) + ";"
    for i, (a, b, s) in enumerate(pieces):
        end = f":end={b:.3f}" if b is not None else ""
        tempo = f",atempo={s:.3f}" if s != 1.0 else ""
        g += f"[p{i}]atrim=start={a:.3f}{end},asetpts=PTS-STARTPTS{tempo},afade=t=in:d=0.02[q{i}];"
    g += "".join(f"[q{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[out]"
    _ff(["ffmpeg", "-y", "-v", "error", "-i", src_wav, "-filter_complex", g, "-map", "[out]", out_wav])
    return out_wav


# ---------------------------------------------------------------------------
# Batidas (librosa) e música
# ---------------------------------------------------------------------------
def detect_beats(path: str, offset: float = 0.0, duration: float | None = None) -> list[float]:
    """Tempos das batidas (s) com librosa.beat_track; sem librosa, onsets por
    fluxo espectral simples em numpy."""
    try:
        import librosa

        y, sr = librosa.load(path, sr=22050, mono=True, offset=offset, duration=duration)
        if len(y) < sr:
            return []
        _, frames = librosa.beat.beat_track(y=y, sr=sr, units="frames")
        return [round(float(t), 3) for t in librosa.frames_to_time(frames, sr=sr)]
    except ImportError:
        pass
    audio = sfx.read_audio(path, 22050).mean(0)
    s = int(offset * 22050)
    audio = audio[s: s + int((duration or 1e9) * 22050)]
    hop, win = 512, 2048
    if len(audio) < win * 4:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(audio, win)[::hop] * np.hanning(win)
    spec = np.abs(np.fft.rfft(frames, axis=1))
    flux = np.maximum(np.diff(spec, axis=0), 0).sum(1)
    thr = np.convolve(flux, np.ones(16) / 16, "same") * 1.5
    peaks = [i for i in range(1, len(flux) - 1) if flux[i] > thr[i] and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]]
    out: list[float] = []
    for i in peaks:
        t = (i + 1) * hop / 22050
        if not out or t - out[-1] >= 0.25:
            out.append(round(t, 3))
    return out


def pick_music(seed: int) -> str | None:
    if not os.path.isdir(MUSIC_DIR):
        return None
    files = sorted(f for f in os.listdir(MUSIC_DIR) if f.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac")))
    return os.path.join(MUSIC_DIR, random.Random(seed).choice(files)) if files else None


# ---------------------------------------------------------------------------
# Plano
# ---------------------------------------------------------------------------
@dataclass
class DynamicPlan:
    cfg: dict
    out_len: float                                     # duração final (depois do ramp)
    ramps: list[tuple[float, float, float]] = field(default_factory=list)
    framing: list[tuple[float, float, float]] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)   # ênfases {t, word, emoji, strength}
    cuts: list[float] = field(default_factory=list)    # micro-cortes de enquadramento
    beats: list[float] = field(default_factory=list)
    flashes: list[tuple[float, float, float]] = field(default_factory=list)   # (t, força, duração)
    sfx_events: list[dict] = field(default_factory=list)
    emoji_overlays: list[dict] = field(default_factory=list)                   # {png, t0, t1, y}
    teaser: tuple[float, float] | None = None          # cold open (tempo final)
    # Punch-in por região do split 40/60: {t0, t1, region: "face"|"game", factor, why} (tempo final)
    region_punches: list[dict] = field(default_factory=list)
    music_path: str | None = None
    lut_path: str | None = None
    overlay_input_index: int = 0

    @property
    def name(self) -> str:
        return self.cfg["name"]

    def summary(self) -> dict:
        return {
            "intensity": self.name,
            "micro_cuts": len(self.cuts),
            "emphasis": [{"t": round(e["t"], 2), "word": e["word"], "emoji": e.get("emoji")} for e in self.events],
            "speed_ramps": [{"start": a, "end": b, "speed": s} for a, b, s in self.ramps],
            "beats_used": len(self.beats),
            "sfx": len(self.sfx_events),
            "cold_open": list(self.teaser) if self.teaser else None,
            "region_punches": [{"t": round(p["t0"], 2), "region": p["region"], "factor": p["factor"]}
                               for p in self.region_punches],
            "loop": bool(self.cfg["loop"]),
            "music": os.path.basename(self.music_path) if self.music_path else None,
        }


def _snap(t: float, candidates: list[float], tol: float) -> float:
    best = min(candidates, key=lambda c: abs(c - t), default=None)
    return best if best is not None and abs(best - t) <= tol else t


def plan_events(words: list[dict], keywords: list[dict], peaks: list[float], out_len: float, cfg: dict) -> list[dict]:
    kw = {_norm(k["word"]): k for k in keywords if _norm(k.get("word", ""))}
    cands: list[dict] = []
    for i, w in enumerate(words):
        tok = _norm(w["word"])
        k = kw.get(tok) or next((v for key, v in kw.items() if len(key) >= 4 and tok.startswith(key)), None)
        if k:
            cands.append({"t": w["start_ms"] / 1000, "word": w["word"].strip(), "idx": i,
                          "emoji": k.get("emoji"), "strength": k.get("strength", 1)})
    for p in peaks:   # grito/risada sem palavra-chave por perto vira ênfase leve
        if not any(abs(c["t"] - p) < 0.8 for c in cands):
            near = min(words, key=lambda w: abs(w["start_ms"] / 1000 - p), default=None)
            if near and abs(near["start_ms"] / 1000 - p) < 0.5:
                cands.append({"t": near["start_ms"] / 1000, "word": near["word"].strip(),
                              "idx": words.index(near), "emoji": None, "strength": 1})
    cands = [c for c in cands if 0.4 <= c["t"] <= out_len - 0.4]
    cands.sort(key=lambda c: (-c["strength"], c["t"]))
    picked: list[dict] = []
    for c in cands:
        if all(abs(c["t"] - p["t"]) >= cfg["event_gap"] for p in picked):
            picked.append(c)
        if len(picked) >= cfg["giant_words"]:
            break
    return sorted(picked, key=lambda c: c["t"])


def plan_framing(out_len: float, words: list[dict], beats: list[float], cfg: dict, seed: int) -> tuple[list, list]:
    """Micro-cortes de enquadramento a cada 2-4s (punch-in/punch-out alternado),
    encaixados no início de palavra ou numa batida próxima."""
    if not cfg["framing"] or out_len < 4:
        return [(0.0, out_len, cfg["zooms"][0])], []
    rnd = random.Random(seed)
    starts = [w["start_ms"] / 1000 for w in words]
    cuts: list[float] = []
    t = 0.0
    while True:
        t += rnd.uniform(*cfg["block"])
        if t >= out_len - 1.2:
            break
        snapped = _snap(t, beats, 0.3) if cfg["beat_snap"] and beats else t
        if snapped == t:
            snapped = _snap(t, starts, 0.45)
        if cuts and snapped - cuts[-1] < 1.2:
            continue
        cuts.append(round(snapped, 3))
        t = snapped
    zooms = cfg["zooms"]
    edges = [0.0, *cuts, out_len]
    framing = [(edges[i], edges[i + 1], zooms[i % len(zooms)]) for i in range(len(edges) - 1)]
    return framing, cuts


def plan_teaser(events: list[dict], words: list[dict], peaks: list[float], out_len: float) -> tuple[float, float] | None:
    """Cold open: o momento de maior energia (ênfase forte / pico de voz) depois
    dos 4s iniciais, 1,2-2,6s, cortado em fronteira de palavra."""
    if out_len < 15 or not words:
        return None
    pool = [e["t"] for e in events if e["strength"] >= 2] or [e["t"] for e in events] or peaks
    pool = [t for t in pool if 4.0 <= t <= out_len - 3.0]
    if not pool:
        return None
    p = pool[0] if len(pool) == 1 else max(pool, key=lambda t: sum(abs(t - q) < 1.5 for q in peaks))
    before = [w for w in words if w["start_ms"] / 1000 <= p - 0.35]
    a = before[-1]["start_ms"] / 1000 - 0.05 if before and p - before[-1]["start_ms"] / 1000 < 1.0 else p - 0.35
    after = [w for w in words if w["end_ms"] / 1000 >= a + 1.2]
    b = min(after[0]["end_ms"] / 1000 + 0.08, a + 2.6) if after else a + 1.8
    b = min(b, out_len - 0.5)
    return (round(max(a, 0.0), 3), round(b, 3)) if b - a >= 1.0 else None


def plan_teaser_end(
    words: list[dict], peaks: list[float], events: list[dict], out_len: float,
    length: tuple[float, float] = (1.5, 2.5),
) -> tuple[float, float] | None:
    """Cold open da retenção: o maior pico emocional (grito, susto, risada, batida)
    da PARTE FINAL do corte, 1,5-2,5 s, aberto em fronteira de palavra. Esse trecho
    vai para os primeiros 2 s e o corte volta ao início da narrativa (whoosh/impacto)."""
    lo, hi = length
    if out_len < 12 or not words:
        return None
    tail_from = out_len * 0.55
    last = out_len - 0.8
    pool = [t for t in peaks if tail_from <= t <= last]
    pool += [e["t"] for e in events if e["strength"] >= 2 and tail_from <= e["t"] <= last]
    if not pool:
        return None
    # vários picos juntos = grito/risada longa: é o momento de mais energia; no empate, o PRIMEIRO
    # pico do grupo, para o cold open pegar o grito inteiro e não só o final dele
    p = max(pool, key=lambda t: (sum(abs(t - q) < 1.5 for q in peaks), -t))
    before = [w for w in words if w["start_ms"] / 1000 <= p - 0.2]
    a = before[-1]["start_ms"] / 1000 - 0.05 if before and p - before[-1]["start_ms"] / 1000 < 1.0 else p - 0.2
    a = max(a, 0.0)
    ends = [w["end_ms"] / 1000 + 0.06 for w in words if a + lo <= w["end_ms"] / 1000 + 0.06 <= a + hi]
    b = min(ends[0] if ends else a + (lo + hi) / 2, out_len - 0.3)
    return (round(a, 3), round(b, 3)) if b - a >= lo - 0.2 else None


def plan_region_punches(
    words: list[dict], events: list[dict], peaks: list[float], impacts: list[float],
    out_len: float, cfg: dict, seed: int = 0,
) -> list[dict]:
    """Punch-in de 112-122% POR REGIÃO do split 40/60 (tempo da linha do tempo final):

    - facecam: expressão forte (pico de voz, ênfase forte);
    - gameplay: impacto (palavra de batida/tiro/explosão ou salto brusco de movimento na tela);
    - "ritmo": se passar mais de `stimulus_gap` s sem estímulo, entra um punch alternando
      facecam/gameplay em início de palavra, então a imagem muda a cada 2-3 s."""
    lo, hi = cfg["punch_range"]
    hold, gap = cfg["punch_hold"], cfg["stimulus_gap"]
    rnd = random.Random(seed)
    starts = [w["start_ms"] / 1000 for w in words]
    picks: list[dict] = []

    def add(t: float, region: str, why: str) -> None:
        if 0.2 <= t <= out_len - hold - 0.1 and all(abs(t - p["t"]) >= 1.0 for p in picks):
            picks.append({"t": round(t, 3), "region": region, "why": why})

    for e in events:
        tok = _norm(e["word"])
        if tok in _IMPACT or tok in _CARS or tok in _GUNS:
            add(e["t"], "game", "impacto")
        elif e["strength"] >= 2:
            add(e["t"], "face", "expressão")
    for t in impacts:
        add(t, "game", "ação")
    for t in peaks:
        add(t, "face", "pico de voz")
    picks.sort(key=lambda p: p["t"])

    seq: list[dict] = []
    cur, last_region = 0.0, "game"
    for nxt in [*picks, {"t": out_len, "region": None}]:
        while nxt["t"] - cur > gap:
            t = _snap(cur + rnd.uniform(2.0, 2.8), starts, 0.4)
            t = min(max(t, cur + 1.2), nxt["t"] - 0.6)
            region = "face" if last_region == "game" else "game"
            seq.append({"t": round(t, 3), "region": region, "why": "ritmo"})
            last_region, cur = region, t
        if nxt["region"]:
            seq.append(nxt)
            last_region, cur = nxt["region"], nxt["t"]

    out = []
    for p in seq:
        factor = hi if p["why"] == "impacto" else lo + (hi - lo) * rnd.uniform(0.0, 0.6 if p["why"] == "ritmo" else 1.0)
        out.append({"t0": p["t"], "t1": round(min(p["t"] + hold, out_len), 3), "region": p["region"],
                    "factor": round(factor, 3), "why": p["why"]})
    return out


def build_plan(
    words_out: list[dict],
    peaks_out: list[float],
    out_len: float,
    cfg: dict,
    audio_wav: str,
    work_dir: str,
    seed: int = 0,
    keywords: list[dict] | None = None,
    long_form: bool = False,
    emoji_y: int = 1250,
    allow_teaser: bool = True,
    teaser_hint: tuple[float, float] | None = None,
    impacts_out: list[float] | None = None,
) -> tuple[DynamicPlan, list[dict], str]:
    """Monta o plano e o áudio final (ramp + SFX + música).

    Retorna (plano, palavras na nova linha do tempo, caminho do WAV final)."""
    os.makedirs(work_dir, exist_ok=True)
    if long_form:   # vídeo longo: dinâmica mais contida, sem ramp, sem cold open
        cfg = {**cfg, "ramps": 0, "cold_open": False, "loop": False, "region_punch": False,
               "block": (4.0, 7.0), "giant_words": min(cfg["giant_words"], 6)}

    ramps = plan_ramps(words_out, out_len, cfg)
    words = ramp_words(words_out, ramps)
    peaks = [ramp_time(p, ramps) for p in peaks_out]
    new_len = ramp_time(out_len, ramps)
    voice_wav = apply_audio_ramps(audio_wav, ramps, os.path.join(work_dir, "ramped.wav"))

    music = pick_music(seed) if cfg["music"] else None
    beats: list[float] = []
    if cfg["beat_snap"]:
        try:
            beats = detect_beats(music, 0.0, new_len) if music else detect_beats(voice_wav)
        except Exception as exc:  # noqa: BLE001 - sem batidas, os cortes caem em início de palavra
            print(f"[dynamic_editor] detecção de batidas falhou: {exc}")

    if keywords is None:
        keywords = find_keywords(words, max_words=max(cfg["giant_words"], 3)) if words else []
    events = plan_events(words, keywords, peaks, new_len, cfg)
    framing, cuts = plan_framing(new_len, words, beats, cfg, seed)
    lut = os.path.join(LUT_DIR, f"{cfg.get('lut')}.cube") if cfg.get("lut") else None

    plan = DynamicPlan(cfg=cfg, out_len=new_len, ramps=ramps, framing=framing, events=events, cuts=cuts,
                       beats=beats, music_path=music, lut_path=lut if lut and os.path.exists(lut) else None)

    # Flash: ênfases fortes (e todas no insane) + micro-cortes no insane.
    for e in events:
        if cfg["flash"] > 0 and e["strength"] >= min(cfg["flash_min_strength"], 2):
            if e["strength"] >= cfg["flash_min_strength"] or cfg["name"] == "insane":
                plan.flashes.append((e["t"], cfg["flash"], 0.16))
    if cfg["transition_flash"] > 0:
        plan.flashes += [(c, cfg["transition_flash"], 0.08) for c in cuts]

    if cfg.get("region_punch"):
        impacts = [ramp_time(t, ramps) for t in (impacts_out or [])]
        plan.region_punches = plan_region_punches(words, events, peaks, impacts, new_len, cfg, seed)

    # SFX: boom/ding nas ênfases, whoosh nos micro-cortes (insane), pop no emoji.
    if cfg["sfx"] and cfg.get("sfx_style") == "retention":
        # Retenção: riser de tensão que ESTOURA na palavra da polícia, sub-bass (boom) na
        # batida/impacto e pop sutil nas demais palavras-chave.
        for e in events:
            tok = _norm(e["word"])
            if tok in _POLICE:
                plan.sfx_events.append({"t": e["t"], "kind": "riser", "gain_db": -16.0})
            elif tok in _IMPACT or tok in _CARS:
                plan.sfx_events.append({"t": e["t"], "kind": "boom", "gain_db": -11.0})
            else:
                plan.sfx_events.append({"t": e["t"], "kind": "pop", "gain_db": -21.0})
        for p in plan.region_punches:
            if p["why"] in ("impacto", "ação") and all(abs(p["t0"] - s["t"]) > 0.4 for s in plan.sfx_events):
                plan.sfx_events.append({"t": p["t0"], "kind": "boom", "gain_db": -12.0})
    elif cfg["sfx"]:
        rot = ("ding", "pop", "whoosh")
        for i, e in enumerate(events):
            kind = "boom" if e["strength"] >= 2 else rot[i % len(rot)]
            plan.sfx_events.append({"t": e["t"], "kind": kind})
        if cfg["sfx_on_cuts"]:
            plan.sfx_events += [{"t": c, "kind": "whoosh", "gain_db": -19.0} for c in cuts
                                if all(abs(c - e["t"]) > 0.5 for e in events)]
        for a, b, _ in ramps:
            plan.sfx_events.append({"t": ramp_time(b, ramps), "kind": "riser", "gain_db": -20.0})

    if cfg["cold_open"] and allow_teaser and cfg.get("cold_open_from") == "end":
        # Retenção: o pico emocional da parte final abre o vídeo (não a "frase de entrega").
        plan.teaser = plan_teaser_end(words, peaks, events, new_len, cfg.get("cold_open_len", (1.5, 2.5)))
    elif cfg["cold_open"] and allow_teaser:
        hint = None
        if teaser_hint:
            # Cold open = o começo da frase de ENTREGA do próprio corte (o
            # espectador vê a promessa sendo cumprida e fica até ela chegar).
            a, b = ramp_time(teaser_hint[0], ramps), ramp_time(teaser_hint[1], ramps)
            if a >= 4.0 and b - a >= 0.8:
                ws = [w for w in words if w["start_ms"] / 1000 >= a - 0.05 and w["end_ms"] / 1000 <= a + 2.8]
                end_t = ws[-1]["end_ms"] / 1000 + 0.08 if ws else min(b, a + 2.4)
                hint = (round(max(a - 0.05, 0.0), 3), round(min(end_t, b + 0.1, new_len - 0.5), 3))
                if hint[1] - hint[0] < 1.0:
                    hint = None
        plan.teaser = hint or plan_teaser(events, words, peaks, new_len)

    if cfg["emoji_max"] > 0:
        plan.emoji_overlays = _emoji_overlays(events, cfg["emoji_max"], new_len, work_dir, emoji_y)

    final_wav = mix_audio(voice_wav, plan, os.path.join(work_dir, "dynamic_audio.wav"), seed)
    return plan, words, final_wav


# ---------------------------------------------------------------------------
# Áudio final: voz (já masterizada) + SFX + música com ducking
# ---------------------------------------------------------------------------
def mix_audio(voice_wav: str, plan: DynamicPlan, out_wav: str, seed: int) -> str:
    track = sfx.build_sfx_track(plan.sfx_events, plan.out_len + 1.0, os.path.join(os.path.dirname(out_wav), "sfx.wav"), seed)
    if not track and not plan.music_path:
        return voice_wav
    inputs = ["-i", voice_wav]
    g = "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[v][key];"
    mix = ["[v]"]
    if track:
        inputs += ["-i", track]
        g += "[1:a]aformat=sample_rates=48000:channel_layouts=stereo[s];"
        mix.append("[s]")
    if plan.music_path:
        idx = inputs.count("-i")
        inputs += ["-stream_loop", "-1", "-i", plan.music_path]
        # Música baixa (-24 dB) e ainda abaixa ~10 dB quando a voz entra.
        g += (f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration={plan.out_len:.3f},"
              f"volume=-24dB,afade=t=out:st={max(plan.out_len - 0.6, 0):.3f}:d=0.6[m];"
              f"[m][key]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[md];")
        mix.append("[md]")
    else:
        g += "[key]anullsink;"
    g += (f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,"
          f"alimiter=limit=0.89:attack=2:release=50:level=disabled,aresample=48000[out]")
    _ff(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", g, "-map", "[out]",
         "-t", f"{plan.out_len:.3f}", out_wav])
    return out_wav


# ---------------------------------------------------------------------------
# Vídeo: filtros sobre o quadro 1080x1920 composto (linha do tempo final)
# ---------------------------------------------------------------------------
def _pulse(tvar: str, t0: float, dur: float) -> str:
    """1 no instante t0 decaindo (quadrático) até 0 em t0+dur."""
    return f"if(between({tvar},{t0:.3f},{t0 + dur:.3f}),pow(1-({tvar}-{t0:.3f})/{dur:.3f},2),0)"


# O avaliador de expressões do FFmpeg não aguenta somas com centenas de pulsos:
# num vídeo longo (5-8 min) a soma estoura ("Cannot allocate memory" ao ler o
# filter_complex). Limita a no máximo 1 pulso a cada MIN_PULSE_GAP_S e MAX_PULSES no total.
MAX_PULSES = 36
MIN_PULSE_GAP_S = 6.0


def _thin(items: list, t_of) -> list:
    if len(items) <= MAX_PULSES and all(
            t_of(b) - t_of(a) >= 0.5 for a, b in zip(items, items[1:])):
        return items
    kept, last = [], -1e9
    for it in sorted(items, key=t_of):
        if t_of(it) - last >= MIN_PULSE_GAP_S:
            kept.append(it)
            last = t_of(it)
    if len(kept) > MAX_PULSES:
        step = len(kept) / MAX_PULSES
        kept = [kept[int(i * step)] for i in range(MAX_PULSES)]
    return kept


def _events(plan: DynamicPlan) -> list:
    return _thin(plan.events, lambda e: e["t"]) if plan.out_len > 90 else plan.events


def zoom_expression(plan: DynamicPlan) -> str:
    T = "(on/30)"
    cfg = plan.cfg
    base = f"{plan.framing[-1][2]:.3f}"
    for a, b, z in reversed(plan.framing[:-1]):
        base = f"if(lt({T},{b:.3f}),{z:.3f},{base})"
    expr = f"({base})*(1+{cfg['kenburns'] / max(plan.out_len, 1):.6f}*{T})"
    if cfg["hook_zoom"] > 0:
        expr += f"+{cfg['hook_zoom']:.3f}*{_pulse(T, 0.0, 1.1)}"
    for e in ([] if cfg.get("region_punch") else _events(plan)):   # split 40/60: o punch é por região
        amt = cfg["punch"] * (1.0 if e["strength"] >= 2 else 0.6)
        # punch rápido: entra em 2 quadros e solta em ~0,35s
        expr += f"+{amt:.3f}*{_pulse(T, e['t'], 0.38)}"
    for c in (_thin(plan.cuts, float) if plan.out_len > 90 else plan.cuts) if cfg["name"] == "insane" else []:
        expr += f"+0.05*{_pulse(T, c, 0.2)}"
    cap = cfg.get("zoom_cap")
    if cap:
        # rosto grande no quadro: nunca passa do zoom que ainda mostra cabeça + ombros
        expr = f"min({expr},{cap:.3f})"
    return expr


def _shake(plan: DynamicPlan, axis: str) -> str:
    px = plan.cfg["shake_px"]
    if px <= 0:
        return ""
    T = "(on/30)"
    f = "sin" if axis == "x" else "cos"
    terms = [f"{px * (1.0 if e['strength'] >= 2 else 0.6):.1f}*{f}({T}*{63 if axis == 'x' else 51})*{_pulse(T, e['t'], 0.35)}"
             for e in _events(plan)]
    return "+" + "+".join(terms) if terms else ""


def video_steps(plan: DynamicPlan) -> list[str]:
    """Filtros (encadeados por vírgula) aplicados logo depois do corte de silêncios."""
    steps: list[str] = []
    if plan.ramps:
        steps += [setpts_expr(plan.ramps), f"fps={FPS}"]
    if not plan.cfg.get("region_punch"):   # no split 40/60 o zoom já foi aplicado por região, antes do empilhamento
        z = zoom_expression(plan)
        steps.append(
            f"zoompan=z='{z}':"
            f"x='clip(iw/2-(iw/zoom/2){_shake(plan, 'x')},0,iw-iw/zoom)':"
            # ancorado na altura do rosto: o zoom não corta testa nem queixo
            f"y='clip(ih*{plan.cfg.get('zoom_anchor_y', 0.5):.3f}-(ih/zoom)*{plan.cfg.get('zoom_anchor_y', 0.5):.3f}"
            f"{_shake(plan, 'y')},0,ih-ih/zoom)':"
            f"d=1:s={W}x{H}:fps={FPS}"
        )
    if plan.lut_path:
        steps.append(f"lut3d=file='{plan.lut_path}'")
    else:
        steps.append(GRADES.get(plan.cfg["grade"], GRADES["soft"]))
    if plan.cfg["sharpen"] > 0:
        steps.append(f"unsharp=5:5:{plan.cfg['sharpen']:.2f}:5:5:0")
    if plan.cfg["vignette"]:
        steps.append("vignette=angle=PI/5")
    flashes = _thin(plan.flashes, lambda f: f[0]) if plan.out_len > 90 else plan.flashes
    if flashes:
        b = "+".join(f"{s:.2f}*{_pulse('t', t, d)}" for t, s, d in flashes)
        steps.append(f"eq=brightness='{b}':eval=frame")
    return steps


# ---------------------------------------------------------------------------
# Emojis (PNG colorido via Pillow + Noto Color Emoji)
# ---------------------------------------------------------------------------
def _emoji_font():
    from PIL import ImageFont

    for p in EMOJI_FONT_CANDIDATES:
        if os.path.exists(p):
            return ImageFont.truetype(p, 109)   # CBDT só aceita o tamanho nativo 109
    return None


def render_emoji(emoji: str, path: str, size: int = 220) -> str | None:
    from PIL import Image, ImageDraw

    font = _emoji_font()
    if font is None:
        print("[dynamic_editor] fonte Noto Color Emoji ausente; emojis desativados")
        return None
    glyph = emoji.replace("️", "")
    canvas = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).text((8, 8), glyph, font=font, embedded_color=True)
    bbox = canvas.getbbox()
    if not bbox:
        return None
    img = canvas.crop(bbox)
    img = img.resize((size, int(size * img.height / img.width)), Image.LANCZOS)
    img.save(path)
    return path


def _emoji_overlays(events: list[dict], max_n: int, out_len: float, work_dir: str, y: int) -> list[dict]:
    out: list[dict] = []
    # só ênfase forte (3) ganha emoji: raro e contextual
    with_emoji = [e for e in events if e.get("emoji") and e.get("strength", 1) >= 3]
    with_emoji.sort(key=lambda e: (-e["strength"], e["t"]))
    for i, e in enumerate(sorted(with_emoji[:max_n], key=lambda e: e["t"])):
        png = render_emoji(e["emoji"], os.path.join(work_dir, f"emoji_{i}.png"))
        if not png:
            break
        nxt = next((x["t"] for x in events if x["t"] > e["t"] + 0.1), out_len)
        out.append({"png": png, "t0": e["t"], "t1": min(e["t"] + 1.1, nxt - 0.05, out_len), "y": y})
    return out


def overlay_inputs(plan: DynamicPlan) -> list[str]:
    args: list[str] = []
    for ov in plan.emoji_overlays:
        args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{plan.out_len + 0.5:.2f}", "-i", ov["png"]]
    return args


def overlay_graph(plan: DynamicPlan, label: str) -> tuple[str, str]:
    """Emojis por cima da legenda, com "pulo" de entrada (sobe 60px em 0,2s)."""
    parts, cur = [], label
    for i, ov in enumerate(plan.emoji_overlays):
        idx = plan.overlay_input_index + i
        t0, t1 = ov["t0"], ov["t1"]
        parts.append(
            f"[{idx}:v]format=rgba[em{i}];"
            f"[{cur}][em{i}]overlay=x=(W-w)/2:y='{ov['y']}+60*{_pulse('t', t0, 0.2)}':"
            f"enable='between(t,{t0:.3f},{t1:.3f})':shortest=1[emo{i}]"
        )
        cur = f"emo{i}"
    return ";".join(parts), cur


# ---------------------------------------------------------------------------
# Pós-processo: cold open + gancho grande + loop
# ---------------------------------------------------------------------------
LOOP_S = 0.30


def finalize(body_path: str, plan: DynamicPlan, hook_ass: str | None, out_path: str, codec: list[str]) -> float:
    """Monta [teaser 1-3s com texto grande] + flash/whoosh + [corte] e fecha
    com crossfade para o primeiro quadro (loop perfeito no replay do Shorts).
    Retorna a duração final."""
    teaser, loop = plan.teaser, bool(plan.cfg["loop"])
    body_len = plan.out_len
    if not teaser and not loop:
        os.replace(body_path, out_path)
        return body_len
    inputs = ["-i", body_path]
    g, v, a = "", "[0:v]", "[0:a]"
    tl = 0.0
    if teaser:
        ta, tb = teaser
        tl = tb - ta
        inputs += ["-ss", f"{ta:.3f}", "-t", f"{tl:.3f}", "-i", body_path]
        sub = f",ass='{hook_ass.replace(chr(92), '/').replace(':', chr(92) + ':')}'" if hook_ass else ""
        g += (f"[1:v]setpts=PTS-STARTPTS,fps={FPS},settb=AVTB{sub}[tv];"
              f"[1:a]asetpts=PTS-STARTPTS,afade=t=out:st={max(tl - 0.06, 0):.3f}:d=0.06[ta];"
              f"[0:v]fps={FPS},settb=AVTB[bv];[0:a]afade=t=in:d=0.04[ba];"
              f"[tv][ta][bv][ba]concat=n=2:v=1:a=1[cv][ca0];")
        v, a = "[cv]", "[ca0]"
        # SFX do gancho: boom no primeiro quadro, whoosh na virada teaser -> corte.
        bi = inputs.count("-i")
        inputs += ["-i", sfx.sample_path("boom"), "-i", sfx.sample_path("whoosh")]
        g += (f"[{bi}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=-12dB[sb];"
              f"[{bi + 1}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=-13dB,"
              f"adelay={int(max(tl - 0.27, 0) * 1000)}|{int(max(tl - 0.27, 0) * 1000)}[sw];"
              f"{a}[sb][sw]amix=inputs=3:normalize=0:duration=first[ca];")
        a = "[ca]"
        if plan.cfg["flash"] > 0:
            g += f"{v}eq=brightness='{plan.cfg['flash']:.2f}*{_pulse('t', tl, 0.14)}':eval=frame[cvf];"
            v = "[cvf]"
    total = tl + body_len
    if loop and total > 6:
        hi = inputs.count("-i")
        head_ss = teaser[0] if teaser else 0.0
        inputs += ["-ss", f"{head_ss:.3f}", "-t", f"{LOOP_S + 0.1:.3f}", "-i", body_path]
        g += (f"{v}fps={FPS},settb=AVTB,format=yuv420p[lv];[{hi}:v]setpts=PTS-STARTPTS,fps={FPS},settb=AVTB,format=yuv420p[hv];"
              f"[lv][hv]xfade=transition=fade:duration={LOOP_S}:offset={total - LOOP_S:.3f}[xv];"
              f"{a}[{hi}:a]acrossfade=d={LOOP_S}:c1=tri:c2=tri[xa];")
        v, a = "[xv]", "[xa]"
        total = total + 0.1   # cabeça tem LOOP_S+0,1s; o xfade consome LOOP_S
    g += f"{v}null[fv];{a}alimiter=limit=0.89:level=disabled,aresample=48000[fa]"
    _ff(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", g, "-map", "[fv]", "-map", "[fa]",
         "-t", f"{total:.3f}", *codec, "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
         out_path])
    return total


def _ff(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"FFmpeg (dynamic_editor) falhou: {r.stderr[-3000:]}\ncmd: {' '.join(cmd)[:3000]}")
