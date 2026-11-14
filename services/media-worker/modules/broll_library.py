"""B-roll CONTEXTUAL de GTA 6 para o estilo "podcast_split".

Biblioteca local montada por scripts/build_broll_library.py a partir dos
trailers oficiais (só vídeo, sem áudio):
  /broll_pack/gta6/shots.json  [{id, file, start, end}]
  /broll_pack/gta6/tags.json   {shot_id: ["carro", "policia", ...]}

O que é falado escolhe a imagem: palavras da fala -> tags (dicionário) ->
plano com aquela tag, sem repetir plano no mesmo corte. Sem tag que bata,
entra um plano "geral" (paisagem/Vice City) ainda não usado.
"""
import json
import os
import random
import re
import subprocess
from dataclasses import dataclass

PACK = os.getenv("BROLL_PACK_DIR", "/broll_pack")
LIB = os.path.join(PACK, "gta6")
W, H, FPS = 1080, 1920, 30
BUILD_WORKERS = 3   # peças da faixa de B-roll montadas em paralelo
MIN_PIECE_BYTES_PER_S = 60_000   # abaixo disso a peça é quase só preto (fade do trailer)

# tag -> palavras faladas que pedem essa imagem
TAG_WORDS: dict[str, str] = {
    "carro": r"carr|ve[íi]cul|dirig|corrida|moto|pneu|garagem|tunad|velocidade|estrada|rodovia",
    "policia": r"pol[íi]cia|policial|polici|procurad|persegui|viatura|preso|pris[ãa]o|crime|algema|estrela",
    "dinheiro": r"dinheiro|pre[çc]o|custo|custa|d[óo]lar|real|reais|bilh|milh|vend|pr[ée]-venda|compra|edi[çc][ãa]o|pagar|caro|barato|lucro|or[çc]amento",
    "posto": r"gasolina|combust[íi]vel|posto|abastec",
    "personagem": r"lucia|l[úu]cia|jason|protagonista|personagem|casal|bonnie|clyde|npc|pessoa",
    "praia": r"praia|mar\b|oceano|areia|barco|lancha|leonida|keys",
    "cidade": r"vice city|cidade|mapa|pr[ée]dio|rua|bairro|miami|florida|fl[óo]rida",
    "arma": r"arma|tiro|atir|pistola|fuzil|assalto|roubo|roubar|heist|banco",
    "festa": r"festa|boate|balada|m[úu]sica|dan[çc]a|clube",
    "natureza": r"p[âa]ntano|jacar[ée]|floresta|animal|bicho|campo|interior",
    "rockstar": r"rockstar|take[- ]?two|trailer|lan[çc]amento|an[úu]ncio|desenvolv|est[úu]dio|empresa",
    "acao": r"explos|fuga|fugir|pancada|briga|caos|ins[ae]n|loucura|absurdo",
}
_TAG_RE = {t: re.compile(p, re.IGNORECASE) for t, p in TAG_WORDS.items()}


@dataclass
class Shot:
    id: str
    path: str
    start: float
    end: float
    tags: list[str]


def load() -> list[Shot]:
    try:
        with open(os.path.join(LIB, "shots.json"), encoding="utf-8") as f:
            shots = json.load(f)
    except OSError:
        return []
    try:
        with open(os.path.join(LIB, "tags.json"), encoding="utf-8") as f:
            tags = json.load(f)
    except OSError:
        tags = {}
    out = []
    for s in shots:
        t = tags.get(s["id"], [])
        if "lixo" in t:             # logo, texto, tela preta: nunca entra
            continue
        out.append(Shot(s["id"], os.path.join(PACK, s["file"]), s["start"], s["end"], t or ["geral"]))
    return out


def tags_for(text: str) -> list[str]:
    return [t for t, rx in _TAG_RE.items() if rx.search(text)]


class Picker:
    def __init__(self, seed: int):
        self.shots = load()
        self.used: set[str] = set()
        self.rnd = random.Random(seed)

    def pick(self, text: str, min_len: float) -> Shot | None:
        if not self.shots:
            return None
        wanted = tags_for(text)
        pool = [s for s in self.shots if s.id not in self.used and s.end - s.start >= min_len * 0.6]
        if not pool:
            self.used.clear()
            pool = [s for s in self.shots if s.end - s.start >= min_len * 0.6] or self.shots
        match = [s for s in pool if set(s.tags) & set(wanted)]
        shot = self.rnd.choice(match or [s for s in pool if "geral" in s.tags or "cidade" in s.tags] or pool)
        self.used.add(shot.id)
        return shot


def plan_states(words_out: list[dict], out_len: float, seed: int, block: tuple[float, float] = (1.4, 2.0)
                ) -> list[tuple[float, float, str, str]]:
    """Direção do estilo podcast_split (linha do tempo FINAL): troca de plano
    a cada ~1,4-2s, sempre no início de uma palavra. Estados:
      face  = locutor em tela cheia (gancho e reações),
      split = locutor em cima + B-roll embaixo (base, ~50%),
      broll = B-roll em tela cheia (pontua frases-chave com imagem que bate).
    Retorna [(a, b, estado, texto falado no trecho)]."""
    rnd = random.Random(seed)
    starts = [w["start_ms"] / 1000 for w in words_out]
    cuts = [0.0]
    t = 0.0
    while True:
        t += rnd.uniform(*block)
        if t >= out_len - 0.8:
            break
        near = [s for s in starts if abs(s - t) <= 0.35]
        t = min(near, key=lambda s: abs(s - t)) if near else t
        if t - cuts[-1] >= 1.0:
            cuts.append(t)
    cuts.append(out_len)
    out: list[tuple[float, float, str, str]] = []
    prev = ""
    for k, (a, b) in enumerate(zip(cuts, cuts[1:])):
        text = " ".join(w["word"] for w in words_out if a <= w["start_ms"] / 1000 < b)
        if k == 0:
            st = "face"                                   # gancho: rosto, conexão
        elif b >= out_len - 0.01:
            st = "face"                                   # reação/fecho no rosto
        elif tags_for(text) and prev != "broll" and rnd.random() < 0.7:
            st = "broll"                                  # a fala pede imagem
        else:
            st = rnd.choices(["split", "face", "broll"], weights=[0.55, 0.2, 0.25])[0]
            if st == prev and st != "split":
                st = "split"
        out.append((a, b, st, text))
        prev = st
    return out


_CROP_CACHE: dict[str, str] = {}
_BROKEN: set[str] = set()     # planos que falharam ao decodificar (arquivo truncado)


def _letterbox_crop(path: str) -> str:
    """Trailer em cinemascope tem tarja preta: tira antes de ampliar para 9:16
    (senão o B-roll vertical vira metade preto). cropdetect em 3 pontos."""
    if path in _CROP_CACHE:
        return _CROP_CACHE[path]
    best = ""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True)
        dur = float(r.stdout.strip() or 0)
        areas = []
        for f in (0.3, 0.5, 0.7):
            r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{dur * f:.1f}", "-t", "1.5", "-i", path,
                                "-vf", "cropdetect=24:2:0", "-an", "-f", "null", "-"], capture_output=True, text=True)
            m = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", r.stderr)
            if m:
                areas.append(tuple(int(x) for x in m[-1]))
        if areas:
            w, h, x, y = max(areas, key=lambda a: a[0] * a[1])   # o maior quadro útil
            best = f"crop={w}:{h}:{x}:{y},"
    except Exception as exc:  # noqa: BLE001
        print(f"[broll] cropdetect falhou em {path}: {exc}")
    _CROP_CACHE[path] = best
    return best


def build_track(pieces: list[tuple[float, Shot | None]], out_path: str, encoder: list[str]) -> str:
    """Concatena os planos escolhidos em UMA faixa 1080x1920 sem áudio, na
    linha do tempo do corte (cada peça = duração do segmento). Plano mais
    curto que o segmento é desacelerado (setpts) em vez de congelar."""
    # Uma peça por FFmpeg (1 entrada só: memória constante, peça quebrada vira
    # preto em vez de derrubar o corte) + concat demuxer sem recodificar.
    work = out_path + "_pieces"
    os.makedirs(work, exist_ok=True)
    # Quadros por peça pelo arredondamento CUMULATIVO: arredondar cada peça
    # sozinha acumulava até ~0,5 s de deriva em 30+ peças e a faixa saía do
    # sincronismo com as trocas de plano (janela preta por um instante).
    frames, t = [], 0.0
    for dur, _ in pieces:
        frames.append(max(int(round((t + dur) * FPS)) - int(round(t * FPS)), 1))
        t += dur

    def _encode_from(shot: Shot, dur: float, piece: str, nframes: int) -> bool:
        """True se a peça saiu com imagem (não quebrada e não preta)."""
        avail = max(shot.end - shot.start, 0.3)
        take = min(avail, dur)
        speed = take / dur                  # < 1 = câmera lenta suave
        vf = (f"{_letterbox_crop(shot.path)}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"setpts=(PTS-STARTPTS)/{speed:.4f},fps={FPS},trim=duration={dur:.3f},setpts=PTS-STARTPTS,"
              f"setsar=1,format=yuv420p")
        # Muitos planos dos trailers começam/terminam num fade do preto: se a peça sai
        # quase uniforme (arquivo minúsculo), tenta mais adiante dentro do mesmo plano.
        spare = max(avail - take, 0.0)
        for offset in (0.0, spare * 0.5, spare, avail * 0.4):
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{shot.start + offset:.3f}",
                                "-t", f"{take + 0.05:.3f}", "-i", shot.path, "-vf", vf, "-an",
                                "-frames:v", str(nframes), *encoder, piece],
                               capture_output=True, text=True)
            if r.returncode != 0 or not os.path.exists(piece) or os.path.getsize(piece) <= 1000:
                print(f"[broll] plano {shot.id} quebrado: {r.stderr[-300:]}")
                _BROKEN.add(shot.id)
                return False
            if os.path.getsize(piece) >= MIN_PIECE_BYTES_PER_S * max(dur, 0.5):
                return True
        _BROKEN.add(shot.id)   # escuro do começo ao fim: não volta a ser escolhido
        return False

    def _make(k: int) -> str:
        _, shot = pieces[k]
        nframes = frames[k]
        dur = nframes / FPS
        piece = os.path.join(work, f"p{k:03d}.mp4")
        ok = False
        if shot is not None:
            # o plano escolhido e, se ele for escuro/quebrado, até 3 substitutos da biblioteca
            rnd = random.Random(k)
            others = [x for x in load() if x.id != shot.id and x.end - x.start >= dur * 0.6]
            for cand in [shot] + rnd.sample(others, min(3, len(others))):
                if cand.id not in _BROKEN and _encode_from(cand, dur, piece, nframes):
                    ok = True
                    break
        if not ok:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"color=c=black:s={W}x{H}:r={FPS}:d={dur:.3f}", "-vf", "setsar=1,format=yuv420p",
                            "-frames:v", str(nframes), *encoder, piece], check=True,
                           capture_output=True)
        return piece

    # Peças independentes: 3 FFmpeg em paralelo (12 núcleos; a RTX aceita várias
    # sessões NVENC). A ordem da lista final é a dos índices, não a de término.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=BUILD_WORKERS) as pool:
        files = list(pool.map(_make, range(len(pieces))))
    listf = os.path.join(work, "list.txt")
    with open(listf, "w") as f:
        f.writelines(f"file '{p}'\n" for p in files)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", listf, "-c", "copy",
                        "-an", out_path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"faixa de B-roll falhou: {r.stderr[-1500:]}")
    return out_path
