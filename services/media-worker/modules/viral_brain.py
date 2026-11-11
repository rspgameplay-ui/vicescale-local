"""Módulo 3: Detector de cortes virais & roteirista IA via Ollama local.

Conecta ao Ollama (http://localhost:11434/api/generate) usando llama3.1 ou
qwen2.5 com resposta forçada em JSON (`format: "json"`), sem depender de
nenhuma API paga/fechada.
"""
import json

import httpx

from config import settings

OLLAMA_GENERATE_URL = f"{settings.ollama_base_url}/api/generate"


class ViralBrainError(Exception):
    pass


def _call_ollama(prompt: str, model: str | None = None) -> dict:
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
            response = httpx.post(OLLAMA_GENERATE_URL, json=payload, timeout=600.0)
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
    "short": {"min": 35.0, "max": 90.0},
    "long": {"min": 480.0, "max": 600.0},
}

METADATA_RULES = f"""Regras dos METADADOS de cada corte:
- "title": hook para redes sociais com 25 a {TITLE_MAX_CHARS} caracteres, que gere curiosidade ou mostre um benefício
  claro (ex.: "O detalhe do mapa de GTA 6 que ninguém viu"). NUNCA uma palavra solta ou genérica ("Rockstar", "GTA 6").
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
