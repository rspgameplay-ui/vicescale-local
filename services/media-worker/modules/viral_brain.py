"""Módulo 3: Detector de cortes virais & roteirista IA via Ollama local.

Conecta ao Ollama (http://localhost:11434/api/generate) usando llama3.1 ou
qwen2.5 com resposta forçada em JSON (`format: "json"`), sem depender de
nenhuma API paga/fechada.
"""
import json
import re

import httpx

from config import settings

OLLAMA_GENERATE_URL = f"{settings.ollama_base_url}/api/generate"


class ViralBrainError(Exception):
    pass


import os as _os

# Modelo maior só para a SELEÇÃO de cortes e títulos (qualidade do arco);
# cai para o modelo padrão (3b) se não estiver instalado ou der OOM/timeout.
ANALYSIS_MODEL = _os.getenv("OLLAMA_MODEL_ANALYSIS", "qwen2.5:7b")
_analysis_ok: bool | None = None


def _analysis_model() -> str | None:
    global _analysis_ok
    if _analysis_ok is None:
        try:
            tags = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=10).json().get("models", [])
            _analysis_ok = any(m.get("name", "").startswith(ANALYSIS_MODEL) for m in tags)
        except Exception:  # noqa: BLE001
            _analysis_ok = False
        print(f"[viral_brain] modelo de análise {ANALYSIS_MODEL}: {'ok' if _analysis_ok else 'indisponível, usando ' + settings.ollama_model}")
    return ANALYSIS_MODEL if _analysis_ok else None


def _call_analysis(prompt: str) -> dict:
    """_call_ollama com o modelo de análise; erro/OOM/timeout -> modelo padrão."""
    global _analysis_ok
    model = _analysis_model()
    if model:
        try:
            return _call_ollama(prompt, model=model, timeout=300.0)
        except Exception as exc:  # noqa: BLE001
            print(f"[viral_brain] {model} falhou ({exc}); voltando para {settings.ollama_model}")
            _analysis_ok = False
    return _call_ollama(prompt)


def unload_models() -> None:
    """Tira os modelos da VRAM/RAM (keep_alive 0) antes do Demucs/render."""
    for m in {ANALYSIS_MODEL, settings.ollama_model}:
        try:
            httpx.post(OLLAMA_GENERATE_URL, json={"model": m, "keep_alive": 0}, timeout=30)
        except Exception:  # noqa: BLE001
            pass


def _call_ollama(prompt: str, model: str | None = None, timeout: float = 600.0) -> dict:
    # O Ollama corta silenciosamente o que passa de num_ctx (padrão 4096
    # tokens): sem isso, a IA só "vê" o começo de vídeos longos. ~3 chars/token
    # em PT-BR, mais folga para a resposta.
    num_ctx = int(min(max(len(prompt) / 3 + 1500, 4096), 12288))
    payload = {
        "model": model or settings.ollama_model,
        "prompt": prompt,
        "format": "json",
        "stream": False,
        # num_predict: modelos pequenos em modo JSON às vezes entram em loop
        # gerando espaços até encher o contexto (15+ min e timeout). 2000
        # tokens sobram para 8 cortes com título/descrição.
        "options": {"temperature": 0.4, "num_ctx": num_ctx, "num_predict": 4096, "repeat_penalty": 1.15},
    }
    last_exc: Exception | None = None
    for attempt in range(2):  # 1 nova tentativa se a IA cair ou demorar demais
        try:
            response = httpx.post(OLLAMA_GENERATE_URL, json=payload, timeout=timeout)
            response.raise_for_status()
            break
        except httpx.HTTPError as exc:
            last_exc = exc
    else:
        raise ViralBrainError(f"Falha ao chamar Ollama em {OLLAMA_GENERATE_URL}: {last_exc}") from last_exc

    raw_response = response.json().get("response", "")
    try:
        return json.loads(raw_response)
    except json.JSONDecodeError as exc:
        repaired = _repair_truncated_json(raw_response)
        if repaired is not None:
            return repaired
        raise ViralBrainError(f"Ollama retornou JSON inválido: {raw_response[:500]}") from exc


def _repair_truncated_json(raw: str):
    """Resposta cortada no meio (limite de tokens): aproveita os itens que já
    vieram completos. Ex.: '{"clips": [{...}, {...}, {"start_ti' vira os 2 primeiros."""
    raw = raw.strip()
    ends = [i for i, ch in enumerate(raw) if ch == "}"]
    for i in reversed(ends[-60:]):
        for tail in ("]}", "}", "]}}", ""):
            try:
                data = json.loads(raw[: i + 1] + tail)
            except json.JSONDecodeError:
                continue
            if isinstance(data, (dict, list)) and data:
                return data
    return None


def _group_words_into_lines(words: list[dict], line_seconds: float = 8.0) -> str:
    """Agrupa palavras em linhas de ~8s com um único timestamp, reduzindo o
    prompt em ~10x em relação a um timestamp por palavra."""
    lines: list[str] = []
    current: list[str] = []
    line_start_ms = None
    for w in words:
        if line_start_ms is None:
            line_start_ms = w["start_ms"]
        current.append(w["word"])
        if w["end_ms"] - line_start_ms >= line_seconds * 1000:
            lines.append(f"[{line_start_ms / 1000:.0f}s] {' '.join(current)}")
            current, line_start_ms = [], None
    if current and line_start_ms is not None:
        lines.append(f"[{line_start_ms / 1000:.0f}s] {' '.join(current)}")
    return "\n".join(lines)


TITLE_MAX_CHARS = 50
DEFAULT_CTA = "Siga para mais conteúdos como este."

# Faixas de duração por modo (segundos).
CLIP_MODES = {
    "short": {"min": 30.0, "max": 170.0},   # Shorts: o arco decide; teto < 3 min (margem)
    "long": {"min": 300.0, "max": 480.0},   # vídeo: 5 a 8 min
}

METADATA_RULES = f"""Regras dos METADADOS de cada corte:
- "title": hook para redes sociais com 25 a {TITLE_MAX_CHARS} caracteres, que gere curiosidade ou mostre um benefício
  claro (ex.: "O detalhe do mapa de GTA 6 que ninguém viu"). NUNCA uma palavra solta ou genérica ("Rockstar", "GTA 6").
- "hook_text": headline de 6 a 10 palavras (cabe em 2 linhas) com QUEBRA DE EXPECTATIVA: uma promessa que o corte
  cumpre, nunca um título genérico (ex.: "ELE ACHOU QUE ERA FÁCIL FUGIR NO GTA 6..."). Só fatos do próprio trecho.
- IDIOMA: "title", "description" e "hook_text" SEMPRE em português do Brasil, mesmo que o vídeo esteja em
  inglês ou outro idioma (traduza e adapte, sem deixar frases no idioma original).
- "description": legenda pronta para YouTube Shorts / Reels / TikTok, em português: 1 a 2 frases resumindo
  o que é tratado no trecho + uma chamada para ação (CTA) sutil + 3 a 5 hashtags relevantes no final."""


def _shorten_title(title: str, limit: int = TITLE_MAX_CHARS) -> str:
    """Garante o limite de caracteres cortando na última palavra inteira."""
    title = " ".join(str(title or "").split()).strip(" -:|")
    if len(title) <= limit:
        return title
    cut = title[:limit + 1].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    # não termina pendurado em artigo/preposição ("...ENTREVISTA OFICIAL COM A")
    words = cut.split()
    while len(words) > 3 and words[-1].lower() in {"a", "o", "as", "os", "com", "de", "da", "do", "das", "dos", "e",
                                                    "para", "pra", "no", "na", "em", "um", "uma", "que", "por"}:
        words.pop()
    cut = " ".join(words).rstrip(" ,.;:-")
    return cut or title[:limit]


def normalize_metadata(item: dict, fallback_text: str = "") -> dict:
    """Título <= 50 caracteres e descrição sempre com CTA (o LLM pequeno
    nem sempre respeita o formato)."""
    title = _shorten_title(item.get("title") or item.get("hook_text") or fallback_text[:80] or "Corte")
    hook = _shorten_title(item.get("hook_text") or "")
    if len(title) < 15 and len(hook) >= 15:
        # Título fraco ("Rockstar", "GTA 6"): o gancho do corte rende um título melhor.
        title = hook[:1].upper() + hook[1:].lower() if hook.isupper() else hook
    description = " ".join(str(item.get("description") or "").split())
    if not description:
        summary = (item.get("viral_reasoning") or item.get("hook_text") or fallback_text[:160]).strip()
        description = f"{summary} {DEFAULT_CTA}".strip()
    elif not any(k in description.lower() for k in ("siga", "comente", "salve", "compartilhe", "inscreva", "segue", "confira", "curta", "ative", "acompanhe", "follow", "subscribe")):
        # CTA antes das hashtags, que ficam sempre no fim da legenda.
        cut = description.find("#")
        body, tags = (description[:cut].rstrip(), " " + description[cut:]) if cut > 0 else (description.rstrip(), "")
        description = f"{body} {DEFAULT_CTA}{tags}"
    item["title"] = title
    item["description"] = description[:2200]  # limite de legenda do TikTok/Instagram
    return item


def _extract_list(result: dict | list, key: str) -> list:
    """Modelos pequenos às vezes devolvem a lista solta ou com outra chave."""
    if isinstance(result, list):
        return result
    return result.get(key) or next((v for v in result.values() if isinstance(v, list)), [])


def find_viral_moments(words: list[dict], full_text: str, clip_mode: str = "short", max_clips: int = 8) -> list[dict]:
    """Modo Clipes Curtos/Highlights: 3 a 8 "momentos de ouro" de 30-60s.

    `words` é a lista word-level produzida pelo transcriber.py — usamos os
    timestamps reais para ancorar start_time/end_time retornados pelo LLM.
    """
    limits = CLIP_MODES["short"]
    transcript_with_timestamps = _group_words_into_lines(words)
    video_end_s = words[-1]["end_ms"] / 1000 if words else 0

    prompt = f"""Você é um editor de vídeos virais especialista em TikTok/Shorts/Reels.
Analise a transcrição abaixo (reunião, aula, podcast ou live; cada linha começa com o segundo em que é falada)
e identifique de 3 a {min(max(max_clips + 2, 3), 10)} "momentos de ouro": trechos com uma ideia completa, uma revelação, uma dica prática
ou um ponto alto da discussão. O vídeo tem {video_end_s:.0f} segundos.

Regras OBRIGATÓRIAS dos cortes:
- Cada corte dura entre {limits['min']:.0f} e {limits['max']:.0f} segundos.
- start_time e end_time são segundos usando os timestamps das linhas abaixo.
- REGRA DOS 3 SEGUNDOS: start_time cai exatamente na frase de maior impacto, curiosidade ou tensão do trecho.
  Nunca comece em cumprimento, "então pessoal", "fala galera" ou introdução lenta.
- LOOP: termine no ápice da conclusão, numa frase completa, SEM despedidas ("valeu", "inscreva-se", "até a próxima"),
  para o final emendar no começo e estimular o replay.
- Uma única ideia central por corte, ritmo alto, sem trechos de silêncio ou enrolação.
- ARCO NARRATIVO OBRIGATÓRIO: (1) setup — começa no início de uma frase/pergunta/jogada que apresenta o
  assunto; (2) desenvolvimento — a explicação ou a ação completa; (3) payoff — termina na resposta, na
  reação ou na conclusão. Nunca comece com o raciocínio já em andamento nem termine antes dele fechar.
- "self_contained": true SOMENTE se alguém que nunca viu o vídeo entende o corte sozinho. Trechos
  desconexos ficam false e com viral_score baixo (nunca 85+).
- Em GAMEPLAY/live: comece no clímax da tensão ("olha o que aconteceu...", no meio da jogada, numa reação forte)
  e foque no momento épico, engraçado ou de choque; título e hashtags no nicho do jogo.
- Não repita o mesmo assunto em dois cortes.

{METADATA_RULES}

Transcrição com timestamps:
{transcript_with_timestamps}

Responda ESTRITAMENTE em JSON no seguinte formato, sem nenhum texto adicional:
{{
  "clips": [
    {{
      "start_time": <segundos, float>,
      "end_time": <segundos, float>,
      "viral_score": <inteiro 0-100>,
      "title": "<hook de até {TITLE_MAX_CHARS} caracteres>",
      "description": "<resumo + CTA sutil + hashtags>",
      "hook_text": "<frase de gancho para os primeiros 3 segundos>",
      "viral_reasoning": "<por que prende a atenção, no máximo 12 palavras>",
      "self_contained": <true ou false>
    }}
  ]
}}"""

    raw = _extract_list(_call_ollama(prompt), "clips")

    clips = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        try:
            c["start_time"] = float(c["start_time"])
            c["end_time"] = float(c["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        try:
            c["viral_score"] = max(0, min(100, int(float(c.get("viral_score", 50)))))
        except (TypeError, ValueError):
            c["viral_score"] = 50
        clips.append(normalize_metadata(c))

    if not clips:
        raise ViralBrainError("A IA não retornou nenhum corte válido. Tente um vídeo mais longo ou com mais fala.")
    return clips


def _sentences(words: list[dict], gap_ms: int = 600) -> list[dict]:
    """Frases pela pontuação do Whisper ou por pausa > 0,6s: {start, end, text}."""
    out: list[dict] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or w["word"].rstrip().endswith((".", "!", "?")) or nxt["start_ms"] - w["end_ms"] > gap_ms:
            out.append({"start": cur[0]["start_ms"] / 1000, "end": cur[-1]["end_ms"] / 1000,
                        "text": " ".join(x["word"].strip() for x in cur)})
            cur = []
    return out


# Promessa/setup: o corte que contém uma dessas frases TEM que conter a entrega.
PROMISE_RE = re.compile(
    r"(vou (te |lhes? |voc[êe]s? )?(mostrar|contar|explicar|falar)|vamos (ver|descobrir|falar)|"
    r"a resposta [ée]|o motivo [ée]|a raz[ãa]o [ée]|descubra|sabe por ?qu[êe]|olha (s[óo]|isso)|"
    r"\b(\d+|duas|tr[êe]s|quatro|cinco|seis|sete|dez) (coisas|motivos|raz[õo]es|detalhes|segredos|dicas|mudan[çc]as)\b|"
    r"\bprimeir[oa]( coisa)?\b|o que (ningu[ée]m|poucos) (sabe|percebeu)|antes de (tudo|mais nada)|"
    r"a grande (novidade|quest[ãa]o)|isso muda tudo)",
    re.IGNORECASE,
)
# Fim ruim: pergunta, reticências ou frase que só abre o próximo assunto.
_BAD_END_RE = re.compile(r"(\?\s*$|\.\.\.\s*$|…\s*$)")
_BAD_END_START_RE = re.compile(
    r"^(e a[ií]|s[óo] que|e tamb[ée]m|tipo assim)\b",
    re.IGNORECASE,
)


# Só as promessas FORTES impedem um fim (palavras comuns como "primeiro" não).
_STRONG_PROMISE_RE = re.compile(
    r"(vou (te |lhes? |voc[êe]s? )?(mostrar|contar|explicar)|a resposta [ée]|o motivo [ée]|a raz[ãa]o [ée]|"
    r"descubra|sabe por ?qu[êe]|vamos (ver|descobrir))",
    re.IGNORECASE,
)


def _bad_ending(sentence: str) -> bool:
    """Fim que deixa o espectador no ar: pergunta, reticências, "e aí...",
    promessa forte ainda não cumprida ou fragmento de 1-2 palavras."""
    s = sentence.strip()
    return bool(_BAD_END_RE.search(s) or _BAD_END_START_RE.match(s) or _STRONG_PROMISE_RE.search(s)
                or len(s.split()) < 3)


def _locate_arc(sents: list[dict], i0: int, max_len: float, back_s: float = 20.0) -> tuple[int, int, int] | None:
    """Mostra ~20s antes e até `max_len` depois do ponto escolhido e pede ao
    LLM os índices: onde o assunto começa, onde ele é ENTREGUE (payoff) e a
    última frase que fecha. Retorna (i, j) absolutos ou None (sem entrega)."""
    lo = i0
    while lo > 0 and sents[i0]["start"] - sents[lo - 1]["start"] <= back_s:
        lo -= 1
    hi = i0
    while hi + 1 < len(sents) and sents[hi + 1]["end"] - sents[i0]["start"] <= max_len:
        hi += 1
    listing = "\n".join(f"[{k - lo}] ({sents[k]['start'] - sents[lo]['start']:.0f}s) {sents[k]['text'][:200]}"
                        for k in range(lo, hi + 1))
    prompt = f"""Você monta Shorts a partir de um vídeo. Frases numeradas (com o segundo em que começam).
O assunto escolhido começa perto da frase [{i0 - lo}].

{listing}

Encontre o ARCO COMPLETO desse assunto:
- start_sentence: a frase que APRESENTA o assunto (o setup) — pode ser um pouco antes de [{i0 - lo}].
- payoff_sentence: a frase que ENTREGA o que foi prometido/perguntado: a resposta, a revelação, o número,
  a conclusão, a opinião final sobre o assunto.
- payoff_clarity: 0 a 10, o quanto essa frase realmente responde/conclui o assunto (0 = nunca é respondido).
- end_sentence: a última frase do corte (>= payoff_sentence), uma AFIRMAÇÃO que fecha o raciocínio;
  nunca uma pergunta, nunca "e aí...", nunca o começo de outro assunto.

Responda SOMENTE em JSON: {{"start_sentence": int, "payoff_sentence": int, "end_sentence": int, "payoff_clarity": int}}"""
    try:
        r = _call_analysis(prompt)
        si = int(r.get("start_sentence", i0 - lo)) + lo
        pi = int(r.get("payoff_sentence", -1))
        ei = int(r.get("end_sentence", pi)) + lo
        clarity = int(float(r.get("payoff_clarity", 5)))
    except Exception as exc:  # noqa: BLE001
        print(f"[viral_brain] _locate_arc falhou: {exc}")
        return None
    if pi < 0 or clarity < 5:
        return None
    pi = max(lo, min(pi + lo, hi))
    si = max(lo, min(si, i0 + 2, pi))
    ei = max(pi, min(ei, hi))
    while ei + 1 <= hi and _bad_ending(sents[ei]["text"]):
        ei += 1
    if sents[ei]["end"] - sents[si]["start"] > max_len:
        return None
    return si, ei, clarity


def validate_arc(words: list[dict], start: float, end: float, min_len: float, max_len: float,
                 max_attempts: int = 3) -> dict:
    """Validação estrita do arco PROMESSA -> ENTREGA de um corte.

    1. O LLM lê o TEXTO LITERAL do corte e responde JSON {has_setup,
       has_payoff, standalone, ends_on_conclusion, score, hook_sentence,
       title}. Reprovado se qualquer flag for false.
    2. Heurística independente: o corte não pode terminar em pergunta,
       reticências, conectivo ("e aí", "então", "mas"...) ou numa promessa;
       se o texto promete algo ("vou mostrar", "3 coisas", "o motivo é"...),
       o LLM tem que confirmar a entrega.
    3. Reprovado: recua o início (falta setup) e/ou avança o fim até a
       próxima frase conclusiva, e valida de novo (até `max_attempts`).
       Se não couber em `max_len`, o candidato é DESCARTADO (ok=False).

    Retorna {ok, start, end, reason, title, score, hook: (a, b) | None,
    flags, attempts}; start/end sempre em limites de frase."""
    sents = _sentences(words)
    inside = [i for i, s in enumerate(sents) if s["end"] > start + 0.3 and s["start"] < end - 0.3]
    fail = {"ok": False, "start": start, "end": end, "reason": "", "title": "", "score": 0, "hook": None,
            "flags": {}, "attempts": 0}
    if not inside:
        return {**fail, "reason": "sem frases no trecho"}
    i, j = inside[0], inside[-1]
    # 1ª etapa (seleção, mais confiável num LLM pequeno que um sim/não):
    # o LLM aponta onde o assunto é apresentado e onde ele é ENTREGUE.
    located = _locate_arc(sents, i, max_len)
    if located is None:
        return {**fail, "reason": "LLM não achou a entrega desse assunto em até "
                f"{max_len:.0f}s", "attempts": 1}
    i, j, clarity = located
    best_located = (i, j)
    last_reason = ""
    for attempt in range(1, max_attempts + 1):
        # fim ruim pela heurística: avança até uma frase conclusiva antes de gastar LLM
        while j + 1 < len(sents) and _bad_ending(sents[j]["text"]) and sents[j + 1]["end"] - sents[i]["start"] <= max_len:
            j += 1
        # curto demais: completa frase a frase (sem gastar tentativa do LLM)
        grow_back = False
        while sents[j]["end"] - sents[i]["start"] < min_len and (i > 0 or j + 1 < len(sents)):
            if (grow_back and i > 0) or j + 1 >= len(sents):
                i -= 1
            else:
                j += 1
            grow_back = not grow_back
        dur = sents[j]["end"] - sents[i]["start"]
        if dur > max_len:
            if attempt > 1 and best_located:
                i, j = best_located              # a extensão estourou: volta ao arco localizado
                dur = sents[j]["end"] - sents[i]["start"]
            else:
                return {**fail, "attempts": attempt, "reason": f"entrega não cabe em {max_len:.0f}s ({last_reason})"}
        listing = "\n".join(f"[{k - i}] {sents[k]['text'][:260]}" for k in range(i, j + 1))
        promise = bool(PROMISE_RE.search(" ".join(sents[k]["text"] for k in range(i, j + 1))))
        prompt = f"""Você é editor-chefe de Shorts. Abaixo está o TEXTO LITERAL de um corte (frases numeradas, {dur:.0f}s).
Avalie com rigor, como um espectador que NUNCA viu o vídeo original:

{listing}

- has_setup: a frase [0] apresenta o assunto sozinha (não começa com "isso", "ele", "aí", resposta a algo de fora).
- has_payoff: o corte ENTREGA o que promete — a resposta, a revelação, a conclusão ou a reação.
  Se alguma frase promete algo ("vou mostrar", "o motivo é", "3 coisas", pergunta), a entrega TEM que estar no texto.
- standalone: dá para entender tudo sem o resto do vídeo.
- ends_on_conclusion: a ÚLTIMA frase fecha o raciocínio (afirmação/conclusão), não é pergunta, gancho, "e aí..." nem começo de outro assunto.
- score: 0-100, o quanto prende e satisfaz quem assiste.
- hook_sentence: índice da frase de MAIOR impacto do próprio corte (de preferência a revelação/entrega), para virar o cold open.
- title: título de até {TITLE_MAX_CHARS} caracteres que descreve EXATAMENTE o que o corte entrega (nada que ele não mostre).

Responda SOMENTE em JSON: {{"has_setup": bool, "has_payoff": bool, "standalone": bool, "ends_on_conclusion": bool,
"score": int, "hook_sentence": int, "title": "...", "reason": "<até 15 palavras>"}}"""
        try:
            r = _call_analysis(prompt)
        except Exception as exc:  # noqa: BLE001
            print(f"[viral_brain] validate_arc falhou: {exc}")
            return {**fail, "start": sents[i]["start"], "end": sents[j]["end"], "attempts": attempt,
                    "reason": "LLM indisponível"}
        flags = {k: bool(r.get(k)) for k in ("has_setup", "has_payoff", "standalone", "ends_on_conclusion")}
        last_reason = str(r.get("reason", ""))[:160]
        bad_end = _bad_ending(sents[j]["text"])
        # Entrega e fechamento são obrigatórios (a queixa do usuário: "promete e
        # não chega lá"); setup/standalone: basta um (o LLM pequeno é pessimista).
        passed = flags["has_payoff"] and flags["ends_on_conclusion"] and (flags["has_setup"] or flags["standalone"])
        # entrega apontada com clareza alta na 1ª etapa + o revisor confirma a entrega OU o fechamento
        passed = passed or (clarity >= 7 and (flags["has_payoff"] or flags["ends_on_conclusion"]))
        if passed and not bad_end:
            try:
                h = i + max(0, min(int(r.get("hook_sentence", 0)), j - i))
            except (TypeError, ValueError):
                h = j
            hook = (sents[h]["start"], sents[h]["end"]) if sents[h]["start"] - sents[i]["start"] >= 4.0 else None
            try:
                score = max(0, min(100, int(float(r.get("score", 60)))))
            except (TypeError, ValueError):
                score = 60
            # folga de respiração: início 0,3s antes e fim 0,5s depois (sem invadir a frase vizinha),
            # para nunca comer o começo/fim da fala (Whisper marca palavras um pouco apertado)
            lead = max(0.0, min(0.3, sents[i]["start"] - (sents[i - 1]["end"] if i > 0 else 0.0) - 0.05))
            tail = 0.5 if j + 1 >= len(sents) else max(0.0, min(0.5, sents[j + 1]["start"] - sents[j]["end"] - 0.05))
            return {"ok": True, "start": sents[i]["start"] - lead, "end": sents[j]["end"] + tail, "reason": last_reason,
                    "title": _shorten_title(str(r.get("title") or "").strip()) if r.get("title") else "",
                    "score": score, "hook": hook, "flags": flags, "attempts": attempt, "promise": promise}
        # conserta e tenta de novo
        if not flags["has_setup"] and i > 0:
            i -= 1
        if not (flags["has_payoff"] and flags["ends_on_conclusion"]) or bad_end or not flags["standalone"]:
            target = sents[j]["end"] + 25.0          # até ~25s a mais por tentativa
            while j + 1 < len(sents) and sents[j + 1]["end"] <= target:
                j += 1
            while j + 1 < len(sents) and _bad_ending(sents[j]["text"]):
                j += 1
    return {**fail, "start": sents[i]["start"], "end": sents[j]["end"], "attempts": max_attempts,
            "reason": f"sem entrega/fechamento após {max_attempts} tentativas ({last_reason})"}


# ---------------------------------------------------------------------------
# Cortes por CAPÍTULO de assunto (arco completo por construção)
# ---------------------------------------------------------------------------
def _chunks(sents: list[dict], target_s: float = 18.0) -> list[dict]:
    """Agrupa frases em blocos de ~18s (sempre em fronteira de frase)."""
    out, cur = [], []
    for s in sents:
        cur.append(s)
        if cur[-1]["end"] - cur[0]["start"] >= target_s:
            out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "sents": cur,
                        "text": " ".join(x["text"] for x in cur)})
            cur = []
    if cur:
        out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "sents": cur,
                    "text": " ".join(x["text"] for x in cur)})
    return out


def chapterize(words: list[dict], batch: int = 14) -> list[dict]:
    """Divide o vídeo em CAPÍTULOS de assunto: o LLM só rotula blocos de ~18s
    ("novo assunto?" + rótulo curto) — tarefa fácil até para um modelo de 3B —
    e blocos seguidos do mesmo assunto viram um capítulo. Um capítulo tem
    setup, desenvolvimento e entrega por construção (o criador abre e fecha
    o assunto antes de mudar)."""
    chunks = _chunks(_sentences(words))
    if not chunks:
        return []
    labels: list[tuple[bool, str]] = []
    prev_label = ""
    for b0 in range(0, len(chunks), batch):
        group = chunks[b0:b0 + batch]
        listing = "\n".join(f"[{k}] {c['text'][:420]}" for k, c in enumerate(group))
        prompt = f"""Trechos seguidos de um vídeo sobre GTA 6, em ordem. O assunto do trecho anterior a [0] era: "{prev_label or 'início do vídeo'}".
Para CADA trecho diga se ele COMEÇA um assunto novo (true) ou continua o assunto anterior (false), e dê um rótulo curto (3 a 6 palavras) do assunto.
Abertura do canal ("fala galera", "se inscreve") e encerramento contam como assunto próprio com rótulo "vinheta".
ANÚNCIO/PUBLICIDADE (patrocinador, curso, escola, faculdade, app, cupom, desconto, "link na descrição") também é rótulo "vinheta".

{listing}

Responda SOMENTE em JSON: {{"items": [{{"i": 0, "new_topic": bool, "label": "..."}}, ...]}}"""
        try:
            # Rotular blocos é tarefa fácil: o 3B cabe inteiro na GPU e responde em
            # segundos (o 7B divide CPU/GPU e levava minutos só nesta etapa).
            items = {int(x.get("i", -1)): x for x in _extract_list(_call_ollama(prompt), "items") if isinstance(x, dict)}
        except Exception as exc:  # noqa: BLE001
            print(f"[viral_brain] chapterize falhou no lote {b0}: {exc}")
            items = {}
        for k in range(len(group)):
            it = items.get(k, {})
            lab = str(it.get("label") or prev_label or "assunto")[:60]
            labels.append((bool(it.get("new_topic", k == 0 and b0 == 0)), lab))
            prev_label = lab
    chapters: list[dict] = []
    for c, (new, lab) in zip(chunks, labels):
        if new or not chapters:
            chapters.append({"label": lab, "chunks": [c]})
        else:
            chapters[-1]["chunks"].append(c)
    for ch in chapters:
        ch["start"], ch["end"] = ch["chunks"][0]["start"], ch["chunks"][-1]["end"]
        ch["sents"] = [s for c in ch["chunks"] for s in c["sents"]]
    return chapters


_BAD_START_RE = re.compile(
    r"^(ou seja|isso|isto|esse|essa|e a[ií]|a[ií]|e |mas |por[ée]m|porque|ent[ãa]o|tipo|t[áa] |olha|n[ée]|que |inclusive|al[ée]m disso|"
    r"bom,? galera|bom,|enfim|s[óo] foi|fora (isso|v[áa]rias)|mesmo a[ií])",
    re.IGNORECASE,
)
# fins proibidos no fechamento do capítulo: transição, anúncio do próximo tópico, despedida
_CHAPTER_BAD_END_RE = re.compile(
    r"(vamos falar|vou (mencionar|falar|mostrar)|olha aqui|antes de|agora (vamos|eu)|pr[óo]ximo (t[óo]pico|assunto)|"
    r"valeu|falou|tamo junto|at[ée] a pr[óo]xima|fui|se inscrev|deixa (o|seu) like|bora l[áa]|"
    r"tudo bem|pensei nisso|comentou sobre isso|falou sobre isso|bem interessante|muito interessante|"
    r"como eu (disse|falei)|enfim|[ée] isso a[ií]|vou deixar|a gente v[êe]|vamos? ver|daqui a pouco|"
    r"e v[áa]rios outros|entre outros|e por a[ií] vai|"
    r"depois eu|mais pra frente|no pr[óo]ximo|outro v[íi]deo|coment[aá] a[ií]|me conta)",
    re.IGNORECASE,
)


def _bad_start(sentence: str) -> bool:
    s = sentence.strip()
    # começa em minúscula = continuação de frase cortada pela pausa
    return bool(_BAD_START_RE.match(s)) or len(s.split()) < 4 or (s[:1].isalpha() and s[:1].islower())


def _clean_title(title: str, fallback: str) -> str:
    """Título sem hashtags no meio (as hashtags vão na descrição)."""
    t = " ".join(w for w in str(title).split() if not w.startswith("#")).strip(" -:|")
    return _shorten_title(t or fallback.upper())


_SPANISH_RE = re.compile(r"\b(venta|una|es la|los|las|el juego|precio|lanzamiento|tambi[ée]n|porque no)\b", re.IGNORECASE)


def _verify_title(title: str, text: str, payoff: str, fallback: str) -> str:
    """Título fiel: PT-BR e sem nomes/fatos fora do texto literal. Um LLM
    confere; reprovado, refaz a partir da frase de entrega."""
    title = _clean_title(title, fallback)
    prompt = f"""TEXTO LITERAL de um corte:
{text[:3000]}

TÍTULO proposto: "{title}"

O título está em português do Brasil, SEM erro de ortografia (ex.: "PIEÇAS" e "CHEIAM" estão errados), E só usa nomes, números e fatos que aparecem no texto acima?
Se não, escreva um título novo em MAIÚSCULAS (até {TITLE_MAX_CHARS} caracteres), no estilo dos Shorts de sucesso:
pergunta direta ou afirmação forte, ex.: "ULTIMATE EDITION É UMA ARMADILHA?!", "O PREÇO DO GTA 6 É O SEGUINTE",
"A POLÍCIA DO GTA 6 SABE TUDO?!",
em português do Brasil, baseado nesta frase de entrega: "{payoff[:300]}".
Responda SOMENTE em JSON: {{"faithful": bool, "title": "<o título final>"}}"""
    try:
        r = _call_analysis(prompt)
        final = str(r.get("title") or title) if not r.get("faithful", True) else title
        final = " ".join(w for w in final.split() if not w.startswith("#")).upper()
        if len(final) > TITLE_MAX_CHARS:
            # passou de 50: o LLM encurta (nunca cortar no meio de palavra)
            r2 = _call_analysis(
                f'Encurte este título para no MÁXIMO {TITLE_MAX_CHARS} caracteres, mantendo o sentido, em MAIÚSCULAS, '
                f'português do Brasil, no estilo direto de Shorts ("É O SEGUINTE...", "É UMA ARMADILHA?!", '
                f'pergunta direta): "{final}". Responda SOMENTE em JSON: {{"title": "..."}}'
            )
            final = str(r2.get("title") or final).upper()
        final = _clean_title(final, fallback)
    except Exception:  # noqa: BLE001
        final = title
    if _SPANISH_RE.search(final):
        final = _clean_title(fallback, fallback)
    return final


PREFERRED_MAX_S = 75.0     # referências: 22-55s; capítulo maior vira a sua melhor ideia única


def _best_single_idea(sents: list[dict], min_len: float, target: tuple[float, float] = (25.0, 60.0)) -> list[dict] | None:
    """Capítulo longo: o LLM escolhe UMA ideia completa de ~25-60s dentro dele
    (começa apresentando, termina na entrega). Fronteiras sempre de frase."""
    t0 = sents[0]["start"]
    listing = "\n".join(f"[{k}] ({s['start'] - t0:.0f}s) {s['text'][:220]}" for k, s in enumerate(sents))
    prompt = f"""Trecho de um vídeo sobre GTA 6 (frases numeradas, com o segundo em que começam):

{listing}

Escolha UMA única ideia completa para um Short de {target[0]:.0f} a {target[1]:.0f} segundos:
a mais forte/surpreendente (revelação, opinião polêmica, número, comparação). Ela deve COMEÇAR numa frase que
apresenta o assunto sozinha e TERMINAR na frase que entrega a resposta/conclusão dessa ideia (afirmação, sem pergunta).
Responda SOMENTE em JSON: {{"start_sentence": int, "end_sentence": int}}"""
    try:
        r = _call_analysis(prompt)
        a, b = int(r.get("start_sentence", 0)), int(r.get("end_sentence", len(sents) - 1))
    except Exception:  # noqa: BLE001
        return None
    a = max(0, min(a, len(sents) - 1))
    b = max(a, min(b, len(sents) - 1))
    while a < b and _bad_start(sents[a]["text"]):
        a += 1
    while b > a and (_bad_ending(sents[b]["text"]) or _CHAPTER_BAD_END_RE.search(sents[b]["text"])):
        b -= 1
    dur = sents[b]["end"] - sents[a]["start"]
    return sents[a:b + 1] if min_len <= dur <= target[1] * 1.6 else None


def _trim_chapter(ch: dict, min_len: float, max_len: float) -> tuple[int, int] | None:
    """Fronteiras finais do capítulo: tira a cauda que termina em pergunta,
    promessa ou "e aí..." e, se passar do teto, fecha no último bloco que cabe
    terminando numa frase conclusiva. Retorna índices de frase (i, j)."""
    sents = ch["sents"]
    i, j = 0, len(sents) - 1
    # início que depende de algo dito antes ("ou seja", "isso", "e aí", "porque"...)
    while i < min(3, j) and _bad_start(sents[i]["text"]):
        i += 1
    while j > i and sents[j]["end"] - sents[i]["start"] > max_len:
        j -= 1
    punctuated = sum(s["text"].rstrip().endswith((".", "!", "?")) for s in sents) >= len(sents) * 0.5
    while j > i and (_bad_ending(sents[j]["text"]) or _CHAPTER_BAD_END_RE.search(sents[j]["text"])
                     # frase cortada pela pausa (sem ponto final, ex.: "...que tinham o nome de Project")
                     or (punctuated and not sents[j]["text"].rstrip().endswith((".", "!")))
                     or len(sents[j]["text"].split()) < 5):
        j -= 1
    if sents[j]["end"] - sents[i]["start"] < min_len:
        return None
    return i, j


_AD_RE = re.compile(
    r"(patrocin|publicidade|parceir[oa] do (canal|v[íi]deo)|cupom|desconto|link na descri|link aqui|"
    r"alunos|escola de|faculdade|curso|matr[íi]cula|empregad[oa]s|baixe o app|use o c[óo]digo|frete gr[áa]tis)",
    re.IGNORECASE,
)


_HOOKY_RE = re.compile(
    r"(revel|confirm|oficial|pre[çc]o|custo|vaz|data|lan[çc]amento|pol[íi]cia|mapa|personagem|segredo|nunca|"
    r"primeir|maior|melhor|pior|vai ter|n[ãa]o vai|insano|absurdo|bilh|milh|d[óo]lar|reais|real|trailer|"
    r"rockstar|ps5|xbox|pc|online|edi[çc][ãa]o|ultimate|pr[ée]-venda)",
    re.IGNORECASE,
)


def _prescore(sents: list[dict]) -> float:
    """Triagem barata (sem LLM) para decidir quais capítulos vale avaliar:
    duração no alcance das referências, números e palavras de gancho."""
    dur = sents[-1]["end"] - sents[0]["start"]
    text = " ".join(s["text"] for s in sents)
    score = 30.0 if 30 <= dur <= 75 else 15.0 if dur <= 120 else 5.0
    score += 10.0 if re.search(r"\d", text) else 0.0
    score += min(15.0, 3.0 * len(_HOOKY_RE.findall(text)))
    score += 5.0 if any("?" in s["text"] for s in sents[:2]) else 0.0
    return score


def select_topic_windows(words: list[dict], duration: float, max_clips: int, min_len: float = 30.0,
                         max_len: float = 170.0) -> list[tuple[dict, float, float]]:
    """Cortes = capítulos completos (30-170s), avaliados pelo LLM com o texto
    literal: entrega obrigatória, título fiel ao conteúdo e frase de entrega
    para o cold open. Retorna [(cand, início, fim)] ordenado por score.

    Velocidade: antes o 7B avaliava TODOS os capítulos (4-7 chamadas cada, 2-5 min
    por vídeo). Agora uma triagem sem LLM ordena os capítulos e o 7B avalia só os
    melhores, parando quando já tem cortes suficientes; título e gancho são
    conferidos só nos cortes finais."""
    chapters = [c for c in chapterize(words) if "vinheta" not in c["label"].lower()]
    # Publicidade que o LLM não rotulou: fora (ex.: anúncio de escola de tecnologia no meio do vídeo).
    chapters = [c for c in chapters if len(_AD_RE.findall(" ".join(x["text"] for x in c["sents"]))) < 2]
    pool: list[tuple[float, dict, list[dict]]] = []
    for ch in chapters:
        bounds = _trim_chapter(ch, min_len, max_len)
        if bounds:
            i, j = bounds
            sents = ch["sents"][i:j + 1]
            pool.append((_prescore(sents), ch, sents))
    pool.sort(key=lambda x: -x[0])
    budget = max_clips * 2 + 2          # no máximo isso de capítulos vai para o 7B
    scored: list[tuple[dict, float, float]] = []
    for evaluated, (_, ch, sents) in enumerate(pool):
        if evaluated >= budget or len(scored) > max_clips:
            break
        if sents[-1]["end"] - sents[0]["start"] > PREFERRED_MAX_S:
            # 1ª tentativa 25-60s; capítulo muito longo: 2ª tentativa 40-90s
            sents = (_best_single_idea(sents, min_len) or
                     (_best_single_idea(sents, min_len, (40.0, 90.0)) if sents[-1]["end"] - sents[0]["start"] > 100 else None)
                     or sents)
        listing = "\n".join(f"[{k}] {s['text'][:260]}" for k, s in enumerate(sents))
        dur = sents[-1]["end"] - sents[0]["start"]
        prompt = f"""Você é editor-chefe de Shorts de GTA 6. TEXTO LITERAL de um corte ({dur:.0f}s) sobre "{ch['label']}":

{listing}

Avalie como um espectador que nunca viu o vídeo:
- payoff_sentence: índice da frase que ENTREGA a informação principal (resposta, revelação, número, opinião final); -1 se não houver.
- ends_on_conclusion: a última frase fecha o assunto (true/false).
- score: 0-100, o quanto prende e satisfaz.
- title: título PROVOCATIVO em MAIÚSCULAS (pergunta ou afirmação forte, até {TITLE_MAX_CHARS} caracteres) que o corte REALMENTE entrega, baseado na frase de entrega; SEM hashtags. Ex.: "ULTIMATE EDITION É UMA ARMADILHA?!".
- hook_text: frase curta (até 8 palavras) para o gancho na tela, fiel ao conteúdo.
REGRAS DO TÍTULO E DO GANCHO: sempre em PORTUGUÊS DO BRASIL; só nomes, números e fatos que aparecem
LITERALMENTE no texto acima; nada inventado.

Responda SOMENTE em JSON: {{"payoff_sentence": int, "ends_on_conclusion": bool, "score": int, "title": "...", "hook_text": "..."}}"""
        try:
            r = _call_analysis(prompt)
            pi = int(r.get("payoff_sentence", -1))
            score = max(0, min(100, int(float(r.get("score", 50)))))
        except Exception as exc:  # noqa: BLE001
            print(f"[viral_brain] avaliação do capítulo falhou: {exc}")
            continue
        if pi < 0 or pi >= len(sents):
            print(f"[topics] sem entrega: {ch['label']} ({dur:.0f}s)")
            continue
        # se a entrega está no fim e o LLM diz que não fecha, mantém até a entrega + 1 frase
        if not r.get("ends_on_conclusion") and pi + 1 < len(sents) - 1:
            sents = sents[:pi + 2]
            while len(sents) > pi + 1 and (_bad_ending(sents[-1]["text"]) or _CHAPTER_BAD_END_RE.search(sents[-1]["text"])):
                sents.pop()
            if sents[-1]["end"] - sents[0]["start"] < min_len:
                continue
        hook = (sents[pi]["start"], sents[pi]["end"]) if sents[pi]["start"] - sents[0]["start"] >= 4.0 else None
        cand = {
            "start_time": sents[0]["start"], "end_time": sents[-1]["end"], "viral_score": score,
            "title": _clean_title(r.get("title") or "", ch["label"]),
            "hook_text": _clean_title(r.get("hook_text") or "", ch["label"])[:80],
            "description": f"{_clean_title(r.get('title') or '', ch['label'])} {DEFAULT_CTA} #gta6 #gta #gtavi",
            "viral_reasoning": f"capítulo: {ch['label']}",
            "self_contained": True, "teaser_abs": hook,
            "arc_check": {"ok": True, "reason": f"capítulo '{ch['label']}', entrega na frase {pi}",
                          "payoff": sents[pi]["text"][:200], "flags": {"ends_on_conclusion": bool(r.get("ends_on_conclusion"))}},
        }
        cand["_verify"] = (" ".join(x["text"] for x in sents), sents[pi]["text"], ch["label"])
        scored.append((cand, max(0.0, sents[0]["start"] - 0.15),
                       min(duration or sents[-1]["end"] + 0.4, sents[-1]["end"] + 0.4)))
    scored.sort(key=lambda x: -x[0].get("viral_score", 0))
    final: list[tuple[dict, float, float]] = []
    for cand, a, b in scored[:max_clips]:
        # título e gancho conferidos (PT-BR, fiéis ao texto) só para quem vai ser renderizado
        text, payoff, label = cand.pop("_verify")
        title = _verify_title(cand.get("title") or "", text, payoff, label)
        cand["title"] = title
        cand["description"] = f"{title} {DEFAULT_CTA} #gta6 #gta #gtavi"
        if cand.get("hook_text"):
            cand["hook_text"] = _verify_title(cand["hook_text"], text, payoff, title)[:80]
        final.append((normalize_metadata(cand), a, b))
    for cand, _, _ in scored[max_clips:]:
        cand.pop("_verify", None)
    return final


def plan_long_video(words: list[dict], video_duration_s: float) -> dict:
    """Modo Vídeos Longos (8-10 min): divide o vídeo em blocos lógicos
    (capítulos) e escolhe os que formam uma narrativa coesa, descartando
    enrolação, silêncio e desvios de assunto.

    Retorna {"title", "description", "hook_text", "blocks": [{start_time,
    end_time, summary}]}. Os blocos vêm em ordem cronológica, para não
    perder o fio da explicação técnica.
    """
    limits = CLIP_MODES["long"]
    transcript_with_timestamps = _group_words_into_lines(words, line_seconds=12.0)

    prompt = f"""Você é um editor de vídeo especialista em conteúdo técnico e educacional.
A transcrição abaixo tem {video_duration_s:.0f} segundos (cada linha começa com o segundo em que é falada).
Monte UMA versão editada de {limits['min'] / 60:.0f} a {limits['max'] / 60:.0f} minutos que conte a explicação
completa, com começo, meio e fim.

Regras OBRIGATÓRIAS:
- Divida o conteúdo em 3 a 8 blocos lógicos (cada bloco = um passo ou ideia da explicação).
- Blocos em ORDEM CRONOLÓGICA, sem sobreposição; cada bloco começa e termina em frase completa.
- Descarte enrolação, pausas longas, repetições, avisos e desvios de assunto.
- A soma das durações dos blocos deve ficar entre {limits['min']:.0f} e {limits['max']:.0f} segundos.
- O primeiro bloco deve abrir com o problema ou a promessa do vídeo (gancho).

{METADATA_RULES}

Transcrição com timestamps:
{transcript_with_timestamps}

Responda ESTRITAMENTE em JSON no seguinte formato, sem nenhum texto adicional:
{{
  "title": "<hook de até {TITLE_MAX_CHARS} caracteres>",
  "description": "<resumo + CTA sutil + hashtags>",
  "hook_text": "<frase de gancho para os primeiros 3 segundos>",
  "blocks": [
    {{"start_time": <segundos>, "end_time": <segundos>, "summary": "<o que este bloco explica>"}}
  ]
}}"""

    result = _call_ollama(prompt)
    plan = result if isinstance(result, dict) else {}
    blocks = []
    for b in _extract_list(plan, "blocks") if plan else []:
        try:
            s, e = float(b["start_time"]), float(b["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        s, e = max(0.0, min(s, e)), min(max(s, e), video_duration_s)
        if e - s >= 15:
            blocks.append({"start_time": s, "end_time": e, "summary": str(b.get("summary") or "")})

    blocks.sort(key=lambda b: b["start_time"])
    merged: list[dict] = []
    for b in blocks:  # remove sobreposições que o modelo pequeno às vezes gera
        if merged and b["start_time"] < merged[-1]["end_time"]:
            merged[-1]["end_time"] = max(merged[-1]["end_time"], b["end_time"])
        else:
            merged.append(b)

    plan["blocks"] = merged
    return normalize_metadata(plan, fallback_text=" ".join(w["word"] for w in words[:60]))


def translate_to_portuguese(text: str, max_chunk_chars: int = 1500) -> str:
    """Traduz para português do Brasil com o LLM local, em blocos (modelos
    pequenos perdem qualidade com textos longos de uma vez só)."""
    sentences = [s.strip() for s in text.replace("\n", " ").split(". ") if s.strip()]
    chunks, current = [], ""
    for s in sentences:
        if current and len(current) + len(s) > max_chunk_chars:
            chunks.append(current)
            current = ""
        current = f"{current} {s}." if current else f"{s}."
    if current:
        chunks.append(current)

    translated = []
    for chunk in chunks:
        prompt = f"""Traduza o texto abaixo para português do Brasil, natural e falado, como numa dublagem.
Mantenha o sentido e o tom. Não adicione comentários.

Texto:
{chunk}

Responda ESTRITAMENTE em JSON: {{"traducao": "<texto traduzido>"}}"""
        result = _call_ollama(prompt)
        out = result.get("traducao") if isinstance(result, dict) else None
        if not out:
            raise ViralBrainError("O LLM não retornou a tradução")
        translated.append(str(out).strip())
    return " ".join(translated)


def generate_faceless_script(topic: str, style: str = "curiosidades de GTA 6") -> dict:
    """Gera um roteiro original ultra-retentivo para vídeos faceless.

    Estrutura: Gancho (primeiros 3s) -> Desenvolvimento -> Loop Infinito no final.
    """
    prompt = f"""Você é um roteirista especialista em vídeos virais faceless de curta duração.
Crie um roteiro original e ultra-retentivo sobre o tema: "{topic}", no estilo "{style}".

O roteiro deve ter exatamente 3 partes:
1. Gancho: uma frase de impacto para os primeiros 3 segundos, que prenda a atenção imediatamente.
2. Desenvolvimento: o corpo da narrativa, informativo e dinâmico, com 100-200 palavras.
3. Loop infinito: uma frase final que conecta de volta ao gancho, incentivando a pessoa a assistir de novo.

Responda ESTRITAMENTE em JSON no seguinte formato, sem nenhum texto adicional:
{{
  "hook": "<frase de gancho>",
  "development": "<corpo do roteiro>",
  "loop_ending": "<frase final que conecta ao gancho>",
  "full_script": "<roteiro completo concatenado, pronto para narração TTS>"
}}"""

    result = _call_ollama(prompt)
    if not isinstance(result, dict):
        raise ViralBrainError("Ollama não retornou um roteiro faceless válido")
    if not result.get("full_script"):
        parts = [result.get("hook"), result.get("development"), result.get("loop_ending")]
        result["full_script"] = " ".join(str(p).strip() for p in parts if p)
    if len(result["full_script"].split()) < 20:
        raise ViralBrainError("O roteiro gerado ficou curto demais — tente um tema mais específico")
    return result


def generate_variations(excerpt: str, base_title: str, count: int) -> list[dict]:
    """Multiplicador: N headlines diferentes para o MESMO corte, cada uma com
    um ângulo (curiosidade, benefício, polêmica, número, pergunta, urgência...),
    para testar o que performa melhor. Sempre devolve `count` itens."""
    angles = ["curiosidade", "benefício claro", "polêmica", "número/lista", "pergunta", "urgência",
              "contraste antes/depois", "erro comum", "segredo", "desafio"]
    prompt = f"""Você é um copywriter de vídeos curtos virais (TikTok/Reels/Shorts) em português do Brasil.
O trecho abaixo vai ser postado {count} vezes com headlines DIFERENTES para teste A/B.
Título atual: "{base_title}"

Trecho falado:
{excerpt[:3000]}

Crie {count} variações. Cada uma usa um ângulo diferente desta lista, em ordem: {", ".join(angles)}.
{METADATA_RULES}
- "hook_text": frase de gancho curta (máx. 8 palavras) que aparece na tela nos primeiros 3 segundos.

Responda ESTRITAMENTE em JSON: {{"variations": [{{"angle": "...", "title": "...", "hook_text": "...", "description": "..."}}]}}"""
    try:
        raw = _extract_list(_call_ollama(prompt), "variations")
    except ViralBrainError:
        raw = []
    out = [normalize_metadata(v, fallback_text=excerpt) for v in raw if isinstance(v, dict) and (v.get("title") or v.get("hook_text"))]
    while len(out) < count:  # modelo pequeno às vezes devolve menos: completa sem travar o job
        i = len(out)
        out.append(normalize_metadata({"title": base_title, "hook_text": base_title}, fallback_text=excerpt))
        out[-1]["title"] = _shorten_title(f"{base_title} #{i + 1}")
    return out[:count]


_PT_MARKERS = {"de", "que", "não", "nao", "é", "e", "o", "a", "os", "as", "para", "com", "uma", "um", "eu", "você",
               "voce", "isso", "do", "da", "no", "na", "se", "mas", "por", "mais", "tem", "tá", "ta", "muito", "aqui"}


def is_portuguese(words: list[dict]) -> bool:
    """Heurística rápida (sem estado): proporção de palavras-função do português."""
    tokens = [w["word"].strip(".,!?;:\"'").lower() for w in words[:400] if w.get("word")]
    if len(tokens) < 8:
        return True
    return sum(t in _PT_MARKERS for t in tokens) / len(tokens) >= 0.10


def _phrases(words: list[dict], max_words: int = 9) -> list[list[dict]]:
    out, cur = [], []
    for w in words:
        cur.append(w)
        if w["word"].rstrip().endswith((".", "!", "?", ",")) or len(cur) >= max_words:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def translate_caption_words(words: list[dict], target: str = "português do Brasil") -> list[dict]:
    """Legenda traduzida e sincronizada: traduz frase a frase (lotes de 25,
    em JSON) e distribui as palavras traduzidas no tempo de cada frase original,
    proporcional ao tamanho de cada palavra. Se a IA falhar num lote, aquele
    trecho fica no idioma original (o corte nunca falha por causa disso)."""
    if not words or is_portuguese(words):
        return words
    phrases = _phrases(words)
    out: list[dict] = []
    for i in range(0, len(phrases), 25):
        batch = phrases[i:i + 25]
        lines = [" ".join(w["word"] for w in ph) for ph in batch]
        numbered = "\n".join(f"{n + 1}. {t}" for n, t in enumerate(lines))
        prompt = f"""Traduza cada linha abaixo para {target}, como legenda de vídeo curto (natural, curta, coloquial).
Não traduza nomes próprios nem "GTA". Mantenha EXATAMENTE {len(lines)} linhas, na mesma ordem.

{numbered}

Responda ESTRITAMENTE em JSON: {{"lines": ["tradução da linha 1", "tradução da linha 2", ...]}}"""
        try:
            translated = _extract_list(_call_ollama(prompt), "lines")
        except ViralBrainError:
            translated = []
        if len(translated) != len(batch):
            translated = [None] * len(batch)
        for ph, tr in zip(batch, translated):
            if not tr or not isinstance(tr, str):
                out.extend(ph)
                continue
            new_words = tr.split()
            start, end = ph[0]["start_ms"], ph[-1]["end_ms"]
            total = sum(len(x) + 1 for x in new_words) or 1
            t = start
            for x in new_words:
                dur = (end - start) * (len(x) + 1) / total
                out.append({"word": x, "start_ms": int(t), "end_ms": int(t + dur), "probability": 1.0})
                t += dur
    return out


# ---------------------------------------------------------------------------
# Ênfase da edição dinâmica: palavras-chave do roteiro (Ollama local)
# ---------------------------------------------------------------------------
EMPHASIS_EMOJIS = ("🔥", "😱", "💰", "🤯", "🚨", "👀", "💥", "😂", "🚗", "🔫", "✅", "❌", "⚠️", "🏆", "💀", "❤️")


def pick_emphasis_words(text: str, max_words: int = 8) -> list[dict]:
    """Pede ao Ollama as palavras de maior impacto do trecho (números,
    valores, nomes, palavras de choque) e um emoji para cada uma.

    Retorna [{"word": "milhões", "emoji": "💰", "strength": 1|2}]. Em caso de
    falha da IA, devolve [] e o dynamic_editor usa a heurística local."""
    text = " ".join(text.split())[:3500]
    if len(text.split()) < 5:
        return []
    emojis = " ".join(EMPHASIS_EMOJIS)
    prompt = f"""Você é editor de vídeos curtos virais (TikTok/Shorts) sobre GTA 6.
Leia a fala abaixo e escolha até {max_words} PALAVRAS ÚNICAS (exatamente como aparecem no texto)
que merecem ênfase visual: números, valores em dinheiro, nomes, palavras de choque,
exagero, revelação ou a punchline. Evite palavras comuns (artigos, verbos de ligação).

Para cada uma, escolha 1 emoji desta lista: {emojis}
strength=2 para as 2 ou 3 mais fortes (punchline/choque), strength=1 para o resto.

FALA:
{text}

Responda ESTRITAMENTE em JSON: {{"keywords": [{{"word": "palavra", "emoji": "🔥", "strength": 2}}]}}"""
    try:
        raw = _extract_list(_call_ollama(prompt), "keywords")
    except ViralBrainError as exc:
        print(f"[viral_brain] palavras-chave via Ollama falharam: {exc}")
        return []
    out: list[dict] = []
    seen: set[str] = set()
    lowered = text.lower()
    for item in raw:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word", "")).strip().strip(".,!?;:\"'").lower()
        if not word or word in seen or len(word) < 2 or word not in lowered:
            continue
        emoji = item.get("emoji") if item.get("emoji") in EMPHASIS_EMOJIS else None
        try:
            strength = 2 if int(item.get("strength", 1)) >= 2 else 1
        except (TypeError, ValueError):
            strength = 1
        seen.add(word)
        out.append({"word": word, "emoji": emoji, "strength": strength})
    return out[:max_words]
