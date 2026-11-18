"""Engenharia de retenção: hook limpo, corte de silêncios/hesitações,
direção tela x rosto, quebras de padrão e mapa de retenção por corte.

Tudo aqui trabalha sobre os timestamps word-level do faster-whisper, então
os cortes de silêncio e a legenda ficam sincronizados por construção:
calculamos os intervalos que FICAM, e o FFmpeg (select/aselect) remove o
resto; a legenda é remapeada para a nova linha do tempo.
"""
import re
from dataclasses import dataclass, field

MAX_PAUSE_S = 0.30      # respiros maiores que isso são removidos (sem amputar fim de palavra)
PRE_PAD_S = 0.08        # Audio-Safe Cut: folga mínima antes da 1ª palavra do bloco
POST_PAD_S = 0.12       # e depois da última (finais de vogal/sílabas átonas)
MERGE_GAP_S = 0.35      # pausa real entre palavras abaixo disso nunca é cortada
SPEECH_PAD_S = 0.12     # respiro antes/depois de cada fala (o micro-fade de 0,1s não come sílabas)
FACE_MIN_S = 1.5        # menor tomada de rosto (menos que isso vira "piscada")
HOOK_FACE_S = 2.5       # o hook (0-3s) abre no rosto: conexão imediata
OUTRO_FACE_S = 2.0      # conclusão forte fecha no rosto
IDLE_ACTIVITY = 0.0015  # fração de pixels mudando abaixo disso = tela parada

_FILLER_RE = re.compile(r"^(é{2,}|ée+|ah+n*|ãh+|ahn+|hum+|hm+|uh+m*|eh+|err+|ã+)$")
_OPENERS = {
    "então", "pessoal", "galera", "fala", "olá", "oi", "bom", "bem", "e", "aí", "ai",
    "beleza", "gente", "tudo", "bom?", "certo", "ok", "okay", "vamos", "lá", "hoje", "eu", "vou",
}
_OUTRO_RE = re.compile(
    r"\b(valeu|tchau|falou|até a próxima|até mais|até logo|inscreva|deixa (o|seu) like|"
    r"ativa o sininho|é isso aí|é isso pessoal|obrigad[oa] por assistir)\b"
)


def _clean(word: str) -> str:
    return re.sub(r"[^\wáàâãéêíóôõúç?]", "", word.lower())


def is_filler(w: dict) -> bool:
    """Hesitações ("ééé", "ahn", "hum"). Um "é" isolado só conta como
    hesitação quando o Whisper marca reticências ou ele é arrastado (>0,4s),
    porque "é" também é verbo."""
    raw = w["word"].strip().lower()
    token = _clean(raw)
    if _FILLER_RE.match(token):
        return True
    return token == "é" and (raw.endswith("...") or w["end_ms"] - w["start_ms"] > 400)


def tighten_hook_and_outro(words: list[dict], start: float, end: float, min_len: float) -> tuple[float, float]:
    """Regra dos 3 segundos: pula cumprimentos/aberturas lentas ("então
    pessoal", "fala galera") no início. Loop: corta a despedida do final
    ("valeu", "inscreva-se") para o corte acabar no ápice da conclusão."""
    inside = [w for w in words if start * 1000 <= w["start_ms"] < end * 1000]
    if not inside:
        return start, end

    i = 0
    while i < len(inside) - 1 and inside[i]["start_ms"] / 1000 - start < 4 and (
        _clean(inside[i]["word"]) in _OPENERS or is_filler(inside[i])
    ):
        i += 1
    # Só aplica se sobrou uma frase de verdade (não um corte que começa no vazio).
    if 0 < i < len(inside) and inside[i]["start_ms"] / 1000 - start < 4:
        start = max(start, inside[i]["start_ms"] / 1000 - SPEECH_PAD_S)

    tail_text = " ".join(w["word"] for w in inside[-25:]).lower()
    m = None
    for m in _OUTRO_RE.finditer(tail_text):
        pass
    if m:
        # Recua até o fim da frase anterior à despedida.
        cut_word_idx = len(tail_text[: m.start()].split())
        tail = inside[-25:]
        before = tail[: max(cut_word_idx, 0)]
        enders = [w for w in before if w["word"].rstrip().endswith((".", "!", "?"))]
        candidate = (enders[-1] if enders else (before[-1] if before else None))
        if candidate and candidate["end_ms"] / 1000 - start >= min_len * 0.8:
            end = candidate["end_ms"] / 1000 + 0.25
    return start, end


ACTION_LEVEL = 0.03     # fração de pixels mudando acima disso = ação na tela (jogada, combate)


def _has_action(activity: list[tuple[float, float]] | None, a: float, b: float) -> bool:
    return bool(activity) and any(a <= t <= b and level >= ACTION_LEVEL for t, level in activity)


_RETAKE_CUE_RE = re.compile(
    r"^(deixa eu (falar|repetir|come[çc]ar) de novo|vou (repetir|falar de novo)|pera[ií]?|calma[, ]+calma|"
    r"n[ãa]o[, ]+(pera|calma|espera)|corta (essa|isso))$", re.IGNORECASE,
)


def _norm(word: str) -> str:
    return re.sub(r"[^\wà-ú]", "", word.lower())


def retake_intervals(words: list[dict], start: float, end: float, ngram: int = 3,
                     max_gap_s: float = 8.0) -> list[tuple[float, float]]:
    """Falsos começos e retakes (skill motion-video-builder, 1.2): quando as
    mesmas `ngram` palavras reaparecem logo adiante ("o GTA 6 vai... o GTA 6
    vai sair em 2026"), o trecho do primeiro take até o começo do segundo sai —
    fica só o ÚLTIMO take. Pedidos explícitos ("deixa eu falar de novo",
    "pera") também saem. Intervalos relativos ao início do corte."""
    ws = [w for w in words if start * 1000 <= w["start_ms"] < end * 1000 and not is_filler(w)]
    toks = [_norm(w["word"]) for w in ws]
    cut: list[tuple[float, float]] = []
    i = 0
    while i < len(ws) - ngram:
        key = toks[i:i + ngram]
        if all(len(t) > 0 for t in key):
            for j in range(i + 1, min(i + 20, len(ws) - ngram + 1)):
                if (ws[j]["start_ms"] - ws[i]["start_ms"]) / 1000 > max_gap_s:
                    break
                if toks[j:j + ngram] == key:
                    a = ws[i]["start_ms"] / 1000 - start - 0.03
                    b = ws[j]["start_ms"] / 1000 - start - 0.03
                    if 0.25 < b - a <= max_gap_s:
                        cut.append((max(0.0, a), b))
                        i = j - 1
                    break
        i += 1
    # pedidos explícitos de refazer (2 a 5 palavras seguidas)
    for k in range(len(ws)):
        for n in (5, 4, 3, 2):
            phrase = " ".join(w["word"] for w in ws[k:k + n]).strip(" ,.!?").lower()
            if k + n <= len(ws) and _RETAKE_CUE_RE.match(phrase):
                cut.append((max(0.0, ws[k]["start_ms"] / 1000 - start - 0.03), ws[k + n - 1]["end_ms"] / 1000 - start + 0.05))
                break
    return sorted(cut)


def audible_gaps(wav_path: str, start: float, end: float, hop_s: float = 0.05,
                 over_floor_db: float = 10.0) -> list[tuple[float, float]]:
    """Trechos com som relevante (risada, reação, respiração dramática):
    RMS > piso de ruído da gravação + 10 dB (skill 1.2), relativos ao corte.
    Usado para NÃO cortar essas pausas às cegas por limiar fixo."""
    try:
        import numpy as np
        import soundfile as sf

        info = sf.info(wav_path)
        sr = info.samplerate
        data, _ = sf.read(wav_path, start=int(start * sr), stop=int(end * sr), dtype="float32", always_2d=True)
    except Exception:  # noqa: BLE001 - sem áudio legível: não protege nada
        return []
    mono = data.mean(axis=1)
    hop = max(int(hop_s * sr), 1)
    n = len(mono) // hop
    if n < 4:
        return []
    frames = mono[: n * hop].reshape(n, hop)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)
    floor = float(np.percentile(db, 10))
    # piso + 10 dB (skill) e perto do nível da fala: risada/reação, não chiado nem trilha de fundo
    thr = max(floor + over_floor_db, float(np.percentile(db, 60)) - 12.0)
    loud = db > thr
    out, s0 = [], None
    for k, on in enumerate(loud):
        if on and s0 is None:
            s0 = k
        elif not on and s0 is not None:
            out.append((s0 * hop_s, k * hop_s))
            s0 = None
    if s0 is not None:
        out.append((s0 * hop_s, n * hop_s))
    return out


def _audible_ratio(audible: list[tuple[float, float]] | None, a: float, b: float) -> float:
    if not audible or b <= a:
        return 0.0
    cov = sum(max(0.0, min(b, y) - max(a, x)) for x, y in audible)
    return cov / (b - a)


PROTECT_GAP_MAX_S = 1.2   # pausa com som (risada/reação) até isso fica; mais longa é cortada


def keep_intervals(
    words: list[dict], start: float, end: float, activity: list[tuple[float, float]] | None = None,
    max_pause: float = MAX_PAUSE_S, pad: float = SPEECH_PAD_S,
    audible: list[tuple[float, float]] | None = None,
    merge_gap: float = MERGE_GAP_S, pre_pad: float = PRE_PAD_S, post_pad: float = POST_PAD_S,
) -> list[tuple[float, float]]:
    """Intervalos (relativos ao início do corte) que FICAM no vídeo: a fala,
    sem pausas > 0,3s nem hesitações. Pausa na fala COM ação na tela (a
    jogada explodindo enquanto o criador fica quieto) é mantida; pausa sem
    ação (loading, caminhada vazia, tela parada) é cortada.

    `max_pause`/`pad` menores = jump cuts mais agressivos (intensidade
    dynamic/insane do dynamic_editor: tira até os respiros entre frases).
    `merge_gap` (pausa natural que nunca é cortada) e `pre_pad`/`post_pad` (folga
    mínima antes/depois de cada fala) vêm do preset "retencao": entre duas falas
    sobram no máximo pre_pad + post_pad de silêncio, sem engolir o fim das vogais."""
    SPEECH_PAD = pad
    ws = [w for w in words if start * 1000 <= w["start_ms"] < end * 1000 and not is_filler(w)]
    span = end - start
    if not ws:
        return [(0.0, span)]
    out: list[list[float]] = []
    last_end = 0.0
    for w in ws:
        ws_ = w["start_ms"] / 1000 - start
        we_ = min(w["end_ms"], end * 1000) / 1000 - start
        s = max(0.0, ws_ - max(SPEECH_PAD, pre_pad))
        e = min(span, we_ + max(SPEECH_PAD, post_pad))
        if e <= s:
            continue
        gap = s - out[-1][1] if out else 0.0
        word_gap = ws_ - last_end if out else 0.0
        last_end = we_
        gap_ok = out and (
            word_gap < merge_gap  # fusão: pausa curta entre falas fica contínua
            or gap <= max_pause - 2 * SPEECH_PAD or _has_action(activity, out[-1][1], s)
            # risada/reação audível na pausa (acima do piso de ruído): não corta
            or (gap <= PROTECT_GAP_MAX_S and _audible_ratio(audible, out[-1][1], s) >= 0.5)
        )
        if gap_ok:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a > 0.05] or [(0.0, span)]


IMPACT_HIGH = 0.06   # fração de pixels mudando que caracteriza um impacto (batida, explosão, tiro)
IMPACT_QUIET = 0.03  # ...depois de um trecho mais calmo que isso


def impact_times(
    activity: list[tuple[float, float]] | None, min_gap: float = 2.0, quiet_window: float = 0.6,
) -> list[float]:
    """Instantes (tempo relativo ao corte) em que a tela passa de calma para
    movimento brusco: batida de carro, explosão, tiro, queda. Só a borda de
    subida conta, e dois impactos ficam separados por pelo menos `min_gap`."""
    if not activity:
        return []
    out: list[float] = []
    for i, (t, level) in enumerate(activity):
        if level < IMPACT_HIGH:
            continue
        before = [lv for tt, lv in activity[:i] if t - quiet_window <= tt < t]
        if before and max(before) >= IMPACT_QUIET:
            continue   # já estava agitado: não é um impacto novo
        if not out or t - out[-1] >= min_gap:
            out.append(round(t, 3))
    return out


def map_time(t: float, intervals: list[tuple[float, float]]) -> float:
    """Tempo no corte original -> tempo no vídeo já sem os silêncios."""
    acc = 0.0
    for a, b in intervals:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


def remap_words(words_rel: list[dict], intervals: list[tuple[float, float]]) -> list[dict]:
    """Legenda na nova linha do tempo; hesitações removidas somem da legenda."""
    out = []
    for w in words_rel:
        if is_filler(w):
            continue
        s = map_time(w["start_ms"] / 1000, intervals)
        e = map_time(w["end_ms"] / 1000, intervals)
        if e - s > 0.02:
            out.append({**w, "start_ms": int(s * 1000), "end_ms": int(e * 1000)})
    return out


import re as _re
import subprocess as _sp

# Fala de vinheta/abertura/encerramento/patrocínio: a frase inteira sai do corte.
JUNK_SPEECH_RE = _re.compile(
    r"(fala,? galera|e a[ií],? galera|ol[áa],? galera|veio galera|bem[- ]vindos? (ao|a) (canal|mais um)|"
    r"se inscrev|inscreva|ativ[ae] o sininho|deixa (o|seu) like|deix[ae] (o )?joinha|link na descri|"
    r"patroc[ií]n|cupom|c[óo]digo promocional|esse v[íi]deo [ée] (um )?oferecimento|"
    r"at[ée] a pr[óo]xima|valeu,? galera|tchau,? galera|fui!|beijo,? galera|segue (a gente|l[áa]) no)",
    _re.IGNORECASE,
)


def _parse_detect(stderr: str, key_start: str, key_end: str, span: float) -> list[tuple[float, float]]:
    out, cur = [], None
    for line in stderr.splitlines():
        m = _re.search(key_start + r":\s*([\d.]+)", line)
        if m:
            cur = float(m.group(1))
        m = _re.search(key_end + r":\s*([\d.]+)", line)
        if m and cur is not None:
            out.append((cur, float(m.group(1))))
            cur = None
    if cur is not None:
        out.append((cur, span))
    return out


def _ffmpeg_detect(src: str, start: float, end: float, vf: str, key_start: str, key_end: str) -> list[tuple[float, float]]:
    r = _sp.run(["ffmpeg", "-hide_banner", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", src,
                 "-vf", vf, "-an", "-f", "null", "-"], capture_output=True, text=True)
    out, cur = [], None
    for line in r.stderr.splitlines():
        m = _re.search(key_start + r":\s*([\d.]+)", line)
        if m:
            cur = float(m.group(1))
        m = _re.search(key_end + r":\s*([\d.]+)", line)
        if m and cur is not None:
            out.append((cur, float(m.group(1))))
            cur = None
    if cur is not None:
        out.append((cur, end - start))
    return out


def junk_intervals(src: str, start: float, end: float, words: list[dict]) -> list[tuple[float, float, str]]:
    """Trechos para jogar fora (relativos ao corte): tela preta (blackdetect),
    tela congelada/vinheta parada (freezedetect) e frases de abertura,
    encerramento, branding ou patrocínio. Retorna (a, b, motivo)."""
    junk: list[tuple[float, float, str]] = []
    try:
        # UM decode para os dois detectores (5 fps em 160px bastam para tela preta/parada)
        r = _sp.run(["ffmpeg", "-hide_banner", "-hwaccel", "auto",
                     "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", src, "-vf",
                     "fps=5,scale=160:-2,blackdetect=d=0.25:pix_th=0.12,freezedetect=n=-55dB:d=1.6",
                     "-an", "-f", "null", "-"], capture_output=True, text=True)
        for a, b in _parse_detect(r.stderr, "black_start", "black_end", end - start):
            junk.append((a, b, "tela preta"))
        for a, b in _parse_detect(r.stderr, "lavfi.freezedetect.freeze_start", "lavfi.freezedetect.freeze_end", end - start):
            junk.append((a, b, "tela parada"))
    except Exception as exc:  # noqa: BLE001 - detecção é melhoria
        print(f"[retention] blackdetect/freezedetect falhou: {exc}")
    # frases de vinheta: a frase toda (pontuação ou pausa > 0,6s)
    ws = [w for w in words if start * 1000 <= w["start_ms"] < end * 1000]
    sent: list[dict] = []
    for i, w in enumerate(ws):
        sent.append(w)
        nxt = ws[i + 1] if i + 1 < len(ws) else None
        if nxt is None or w["word"].rstrip().endswith((".", "!", "?")) or nxt["start_ms"] - w["end_ms"] > 600:
            text = " ".join(x["word"].strip() for x in sent)
            if JUNK_SPEECH_RE.search(text):
                junk.append((sent[0]["start_ms"] / 1000 - start - 0.1, sent[-1]["end_ms"] / 1000 - start + 0.15,
                             f"vinheta: {text[:60]}"))
            sent = []
    return [(max(0.0, a), min(end - start, b), why) for a, b, why in junk if b - a > 0.15]


def subtract_intervals(keep: list[tuple[float, float]], junk: list[tuple[float, float, str]],
                       min_piece: float = 0.25) -> list[tuple[float, float]]:
    out = list(keep)
    for ja, jb, _ in junk:
        nxt = []
        for a, b in out:
            if jb <= a or ja >= b:
                nxt.append((a, b))
                continue
            if ja - a >= min_piece:
                nxt.append((a, ja))
            if b - jb >= min_piece:
                nxt.append((jb, b))
        out = nxt
    return out


def cap_at_sentence(keep: list[tuple[float, float]], words_rel: list[dict], max_total: float) -> list[tuple[float, float]]:
    """Teto duro de duração, cortando no fim da última frase que cabe (nunca
    no meio de uma palavra). `words_rel` em tempo relativo ao corte (ms)."""
    if kept_duration(keep) <= max_total:
        return keep
    # tempo de saída -> tempo do corte
    acc, limit_src = 0.0, keep[-1][1]
    for a, b in keep:
        if acc + (b - a) >= max_total:
            limit_src = a + (max_total - acc)
            break
        acc += b - a
    ends = [w["end_ms"] / 1000 for w in words_rel
            if w["end_ms"] / 1000 <= limit_src and w["word"].rstrip().endswith((".", "!", "?"))]
    any_end = [w["end_ms"] / 1000 for w in words_rel if w["end_ms"] / 1000 <= limit_src]
    cut = ends[-1] + 0.25 if ends and limit_src - ends[-1] < 15 else ((any_end[-1] + 0.2) if any_end else limit_src)
    cut = min(cut, limit_src)
    out = []
    for a, b in keep:
        if a >= cut:
            break
        out.append((a, min(b, cut)))
    return out


def kept_duration(intervals: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in intervals)


def select_expr(intervals: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in intervals)


def face_windows(
    activity: list[tuple[float, float]], clip_len: float, min_idle_s: float = 2.0
) -> list[tuple[float, float]]:
    """Direção de câmera para tela + webcam (tempos relativos ao corte):
    - hook (0-2,5s) e conclusão (últimos 2s) no ROSTO: conexão humana;
    - tela parada por >= 2s enquanto a pessoa fala = momento de explicação
      ou reação -> ROSTO; volta para a TELA assim que a ação recomeça."""
    wins: list[list[float]] = [[0.0, min(HOOK_FACE_S, clip_len)]]
    run_start = None
    for t, level in activity:
        if level < IDLE_ACTIVITY:
            run_start = t if run_start is None else run_start
        else:
            if run_start is not None and t - run_start >= min_idle_s:
                wins.append([run_start + 0.3, t])
            run_start = None
    if run_start is not None and clip_len - run_start >= min_idle_s:
        wins.append([run_start + 0.3, clip_len])
    if clip_len > HOOK_FACE_S + OUTRO_FACE_S + 3:
        wins.append([clip_len - OUTRO_FACE_S, clip_len])

    wins.sort()
    merged: list[list[float]] = []
    for a, b in wins:
        if merged and a - merged[-1][1] < FACE_MIN_S:  # tela por < 1,5s não vale o corte
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(round(a, 2), round(b, 2)) for a, b in merged if b - a >= FACE_MIN_S]


@dataclass
class RetentionMap:
    hook: str
    timeline: list[dict] = field(default_factory=list)   # [{"t": 0.0, "view": "Rosto"}, ...]
    silence_removed_s: float = 0.0
    pattern_interrupts: int = 0
    score: int = 0

    def as_dict(self) -> dict:
        return {
            "hook": self.hook,
            "timeline": self.timeline,
            "silence_removed_s": round(self.silence_removed_s, 1),
            "pattern_interrupts": self.pattern_interrupts,
            "retention_score": self.score,
        }


def build_timeline(
    clip_len_out: float, faces_out: list[tuple[float, float]], base_view: str
) -> list[dict]:
    """Sequência [Tela]/[Rosto] na linha do tempo FINAL."""
    if base_view != "Tela":
        return [{"t": 0.0, "view": base_view}]
    tl, cursor = [], 0.0
    for a, b in faces_out:
        if a > cursor + 0.05:
            tl.append({"t": round(cursor, 1), "view": "Tela"})
        tl.append({"t": round(a, 1), "view": "Rosto"})
        cursor = b
    if cursor < clip_len_out - 0.05:
        tl.append({"t": round(cursor, 1), "view": "Tela"})
    return tl


def estimate_retention_score(
    words_out: list[dict], duration_out: float, silence_removed_s: float, interrupts: int,
    hook_clean: bool, viral_score: int | None,
) -> int:
    """Score heurístico 0-100: densidade de fala, ritmo (quebras de padrão a
    cada 3-5s), hook sem enrolação, silêncio cortado e o score viral da IA."""
    if duration_out <= 0:
        return 0
    wps = len(words_out) / duration_out
    density = min(wps / 2.8, 1.0) * 30                      # 2,8 palavras/s = ritmo de short
    ideal_interrupts = max(duration_out / 4.0, 1)
    rhythm = min(interrupts / ideal_interrupts, 1.0) * 20
    hook = 15 if hook_clean else 5
    tight = min(silence_removed_s / max(duration_out * 0.08, 0.5), 1.0) * 10
    ai = (viral_score if viral_score is not None else 60) * 0.25
    return int(max(0, min(100, round(density + rhythm + hook + tight + ai))))


# ---------------------------------------------------------------------------
# Diretor de cena: 100% Gameplay x Reação no Rosto x Híbrido
# ---------------------------------------------------------------------------
STATE_LABELS = {
    "full": "100% Gameplay",
    "face": "Reação no Rosto",
    "hybrid": "Híbrido",
}
GAMEPLAY_HIGH = 0.06    # ação intensa (clutch, combate, mira)
TUTORIAL_HIGH = 0.012   # em tutorial, "ação" é digitação/rolagem


def direct_scene(
    clip_len: float,
    activity: list[tuple[float, float]],
    words_rel: list[dict],
    voice_rms: list[tuple[float, float]],
    is_gameplay: bool,
    step: float = 0.5,
) -> list[tuple[float, float, str]]:
    """Decide, a cada 0,5s, entre 3 estados (tempos relativos ao corte):

    - full   : ação intensa na tela -> tela cheia, SEM webcam (imersão);
    - face   : hook sem ação, grito/risada/susto (pico de voz), conclusão,
               ou tela parada em tutorial -> close no rosto;
    - hybrid : comentário contínuo com ação leve -> tela + webcam
               (PiP em zona morta no gameplay, empilhado no tutorial).

    Trechos de um estado com menos de 1,5s são absorvidos pelo vizinho
    (sem "piscar"), e a troca de estado conta como quebra de padrão.
    """
    high = GAMEPLAY_HIGH if is_gameplay else TUTORIAL_HIGH
    acts = sorted(activity)

    def act_at(t: float) -> float:
        near = [lv for tt, lv in acts if abs(tt - t) <= 0.5]
        return max(near) if near else 0.0

    spans = [(w["start_ms"] / 1000 - 0.3, w["end_ms"] / 1000 + 0.3) for w in words_rel]

    def speaking(t: float) -> bool:
        return any(a <= t <= b for a, b in spans)

    # Reação = pico de voz BEM acima da fala normal (grito, risada, susto),
    # não qualquer fala alta: >= 7dB acima da mediana de quando há voz.
    voiced = sorted(db for _, db in voice_rms if db > -45)
    if voiced:
        median = voiced[len(voiced) // 2]
        peak_db = max(voiced[int(len(voiced) * 0.92)], median + 7.0)
    else:
        peak_db = 0.0
    peaks: list[float] = []
    for t_peak, db in voice_rms:
        if db >= peak_db and (not peaks or t_peak - peaks[-1] >= 4.0):  # no máx. 1 reação a cada 4s
            peaks.append(t_peak)

    states: list[tuple[float, str]] = []
    reaction_until = -1.0
    t = 0.0
    while t < clip_len:
        a = act_at(t)
        if t >= HOOK_FACE_S and t > reaction_until and any(0 <= t - p < step for p in peaks):
            reaction_until = t + 2.0          # segura a reação ~2s
        if t < HOOK_FACE_S:
            state = "full" if a >= high else "face"
        elif t <= reaction_until:
            state = "face"
        elif t >= clip_len - OUTRO_FACE_S and clip_len > 8:
            state = "face"                    # fecha no ápice da reação -> loop
        elif a >= high:
            state = "full"
        elif not is_gameplay and a < IDLE_ACTIVITY and speaking(t):
            state = "face"                    # tutorial: tela parada + explicação
        else:
            state = "hybrid"
        states.append((t, state))
        t += step

    runs: list[list] = []
    for tt, st in states:
        if runs and runs[-1][2] == st:
            runs[-1][1] = tt + step
        else:
            runs.append([tt, tt + step, st])
    merged: list[list] = []
    for r in runs:
        if merged and (r[1] - r[0] < FACE_MIN_S or merged[-1][2] == r[2]):
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    if merged:
        merged[-1][1] = clip_len
    return [(round(a, 2), round(b, 2), s) for a, b, s in merged]


def map_states(states: list[tuple[float, float, str]], intervals: list[tuple[float, float]], gameplay: bool) -> list[dict]:
    """Timeline final [{"t", "view"}] já na linha do tempo sem silêncios."""
    out = []
    for a, b, s in states:
        label = STATE_LABELS[s] if gameplay or s != "full" else "Tela Cheia"
        if s == "hybrid" and not gameplay:
            label = "Tela + Webcam"
        ta = map_time(a, intervals)
        if map_time(b, intervals) - ta < 0.2:
            continue
        if not out or out[-1]["view"] != label:
            out.append({"t": round(ta, 1), "view": label})
    return out


# ---------------------------------------------------------------------------
# Hard-Cut Pacing: alternância "absurda" desacoplada da fala
# ---------------------------------------------------------------------------
# A voz conduz o vídeo inteiro (voice-over); a IMAGEM alterna por ritmo e
# por ênfase, não por "está falando". Estados:
#   face        -> webcam em tela cheia (abre frases: J-cut visual)
#   face_close  -> close-up no rosto + shake (punchlines, reações, gritos)
#   clean       -> tela 100% limpa, sem webcam, voz por cima
#   clean_zoom  -> tela limpa com zoom 25% na região onde a ação acontece
# Nenhum enquadramento fica parado mais de ~4s (Shorts) / ~8s (vídeo longo).

PACE_LABELS = {
    "hook": "Webcam: Hook",
    "face": "Webcam",
    "face_close": "Webcam Close-up: Reação",
    "clean": "Sem Webcam + Voz",
    "clean_zoom": "Sem Webcam + Voz: Zoom na Ação",
    "split": "Metade Gameplay + Metade Webcam",
    # vídeo sem webcam sobreposta (só rosto, ou só tela)
    "talk": "Rosto",
    "talk_close": "Close-up: Ênfase",
    "screen": "Tela Cheia + Voz",
    "screen_zoom": "Tela + Zoom no Detalhe",
}

EMPHASIS_WORDS = {
    "olha", "olhem", "nossa", "caramba", "absurdo", "absurda", "mano", "deus", "acredito", "insano",
    "insana", "impossível", "sério", "mentira", "socorro", "incrível", "bizarro", "surreal", "ridículo",
    "genial", "pqp", "porra", "caralho", "vish", "eita", "uau", "nunca", "jamais", "simplesmente",
}


def unmap_time(t_out: float, intervals: list[tuple[float, float]]) -> float:
    """Inverso de map_time: tempo no vídeo editado -> tempo no corte original."""
    acc = 0.0
    for a, b in intervals:
        if t_out <= acc + (b - a):
            return a + (t_out - acc)
        acc += b - a
    return intervals[-1][1] if intervals else t_out


def emphasis_times(words_out: list[dict], peaks_out: list[float]) -> list[float]:
    """Momentos de ênfase na linha do tempo final: exclamação/pergunta,
    palavras de reação ("caramba", "absurdo", "olha"...) e picos de voz."""
    times = list(peaks_out)
    for w in words_out:
        raw = w["word"].strip()
        if raw.endswith(("!", "?")) or _clean(raw).rstrip("?") in EMPHASIS_WORDS:
            times.append(w["start_ms"] / 1000)
    times.sort()
    out: list[float] = []
    for t in times:
        if not out or t - out[-1] >= 2.0:
            out.append(t)
    return out


def pace_scene(
    out_len: float,
    words_out: list[dict],
    peaks_out: list[float],
    long_form: bool,
    has_face: bool = True,
    has_screen: bool = True,
) -> list[tuple[float, float, str]]:
    """Planeja a alternância na linha do tempo FINAL (já sem silêncios).

    Ping-pong de retenção: abre no rosto (hook) -> tela limpa enquanto a
    explicação/ação acontece (alternando com zoom no detalhe) -> corte seco
    para close no rosto nas palavras de ênfase -> volta para a tela. Shorts:
    blocos de 2-4s; vídeo longo: a tela respira mais (4-8s) e o rosto aparece
    só nos picos, para não cansar a vista.
    """
    import random as _random

    if out_len <= 0:
        return []
    rnd = _random.Random(int(out_len * 1000))
    rotation: list[str]
    if has_face and has_screen:
        FACE, CLOSE, CLEAN, ZOOM = "face", "face_close", "clean", "clean_zoom"
        rotation = [CLEAN, ZOOM, "split"]          # tela limpa -> zoom -> metade/metade
    elif has_face:
        FACE, CLOSE, CLEAN, ZOOM = "talk", "talk_close", "talk", "talk_close"
        rotation = [CLEAN, ZOOM]
    else:
        FACE, CLOSE, CLEAN, ZOOM = "screen", "screen_zoom", "screen", "screen_zoom"
        rotation = [CLEAN, ZOOM]

    block = (4.0, 8.0) if long_form else (2.0, 3.6)
    face_len = 1.5
    emph = [e for e in emphasis_times(words_out, peaks_out) if 1.5 < e < out_len - 1.0]
    sentence_starts = sorted(
        w["start_ms"] / 1000 for i, w in enumerate(words_out)
        if i and words_out[i - 1]["word"].rstrip().endswith((".", "!", "?"))
    )

    segs: list[list] = []

    def add(a: float, b: float, st: str) -> None:
        a, b = max(a, 0.0), min(b, out_len)
        while segs and a < segs[-1][1]:            # corte seco: o novo plano manda
            segs[-1][1] = a
            if segs[-1][1] - segs[-1][0] < 0.4:
                segs.pop()
        if b - a < 0.4:
            if segs:
                segs[-1][1] = max(segs[-1][1], b)
            return
        if segs and segs[-1][2] == st:
            segs[-1][1] = b
        else:
            segs.append([a, b, st])

    hook_end = min(2.0, out_len)
    add(0.0, hook_end, "hook" if has_face else ZOOM)
    t, clean_streak, rot = hook_end, 0, 0
    outro = 1.5 if out_len > 8 else 0.0
    while t < out_len - outro - 0.05:
        nxt = next((e for e in emph if e >= t - 0.05), None)
        if nxt is not None and nxt - t < 0.6:
            add(t, nxt + face_len, CLOSE)                      # corte seco na punchline
            t, clean_streak = nxt + face_len, 0
            continue
        length = rnd.uniform(*block)
        end = min(t + length, out_len - outro, (nxt - 0.15) if nxt else out_len)
        # J-cut visual: depois de 2 blocos de tela, abre a próxima frase no rosto.
        start_face = next((s for s in sentence_starts if t <= s <= t + 1.0), None)
        if clean_streak >= 2 and start_face is not None and has_face and (nxt is None or nxt - t > face_len + 1.5):
            if not long_form or rnd.random() < 0.35:
                add(t, start_face + face_len, FACE)
                t, clean_streak = start_face + face_len, 0
                continue
        add(t, max(end, t + 0.6), rotation[rot % len(rotation)])
        rot += 1                                               # quebra de padrão: gira o rodízio
        clean_streak += 1
        t = max(end, t + 0.6)
    if outro:
        add(out_len - outro, out_len, CLOSE if has_face else ZOOM)  # fecha na reação -> loop
    segs[-1][1] = out_len
    return [(round(a, 2), round(b, 2), st) for a, b, st in segs]


def edit_log(segments: list[tuple[float, float, str]]) -> list[str]:
    """Roteiro de alternância: "00:00-00:02 [Webcam: Hook]"."""
    def mmss(x: float) -> str:
        return f"{int(x // 60):02d}:{int(x % 60):02d}"
    return [f"{mmss(a)}-{mmss(b)} [{PACE_LABELS.get(st, st)}]" for a, b, st in segments]
