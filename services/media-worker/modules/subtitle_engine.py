"""Módulo 6: Motor de legendas dinâmicas estilo Hormozi/TikTok + templates.

Gera arquivos .ass (Advanced SubStation Alpha) a partir dos timestamps por
palavra do transcriber.py. Agrupa palavras por linha, aplica pop-in e
destaca a palavra ativa no exato milissegundo em que é falada. Cada
template define fonte, cores, posição, caixa alta, banner de gancho no
topo e barra de progresso (esta aplicada pelo video_composer.py).
"""
import os
from dataclasses import dataclass

TEMPLATES: dict[str, dict] = {
    "hormozi_pink": {
        "label": "Hormozi Rosa Neon",
        "font": "Montserrat ExtraBold",
        "font_size": 92,
        "base_color": "#FFFFFF",
        "highlight_color": "#FF14A6",
        "words_per_chunk": 3,
        "position": "bottom_third",
        "uppercase": True,
        "hook_banner": True,
        "hook_bg": "#FF14A6",
        "progress_bar": True,
        "progress_color": "#FF14A6",
    },
    "gta_vice_city": {
        "label": "GTA Vice City",
        "font": "Anton",
        "font_size": 100,
        "base_color": "#FFFFFF",
        "highlight_color": "#00F0FF",
        "words_per_chunk": 2,
        "position": "center",
        "uppercase": True,
        "hook_banner": True,
        "hook_bg": "#FF2E88",
        "progress_bar": True,
        "progress_color": "#00F0FF",
    },
    "mrbeast_yellow": {
        "label": "MrBeast Amarelo",
        "font": "Anton",
        "font_size": 104,
        "base_color": "#FFFFFF",
        "highlight_color": "#FFE600",
        "words_per_chunk": 2,
        "position": "center",
        "uppercase": True,
        "hook_banner": True,
        "hook_bg": "#E10600",
        "progress_bar": False,
        "progress_color": "#FFE600",
    },
    "gta_green_money": {
        "label": "Dinheiro Verde",
        "font": "Montserrat ExtraBold",
        "font_size": 88,
        "base_color": "#FFFFFF",
        "highlight_color": "#00FF66",
        "words_per_chunk": 3,
        "position": "bottom_third",
        "uppercase": False,
        "hook_banner": True,
        "hook_bg": "#0A7A32",
        "progress_bar": True,
        "progress_color": "#00FF66",
    },
    "minimal_clean": {
        "label": "Minimalista",
        "font": "Montserrat",
        "font_size": 72,
        "base_color": "#FFFFFF",
        "highlight_color": "#FFFFFF",
        "words_per_chunk": 4,
        "position": "bottom_third",
        "uppercase": False,
        "hook_banner": False,
        "hook_bg": "#000000",
        "progress_bar": False,
        "progress_color": "#FFFFFF",
    },
}

DEFAULT_TEMPLATE_ID = "hormozi_pink"

# Compatibilidade com o seletor antigo do frontend (só a cor da palavra ativa).
_LEGACY_HIGHLIGHTS = {"pink": "#FF14A6", "yellow": "#FFE600", "green": "#00FF66"}

HOOK_DURATION_MS = 3500


def resolve_template(style: dict | None) -> dict:
    """Converte `subtitle_style_json` (vindo do frontend) no template final."""
    style = style or {}
    template = dict(TEMPLATES.get(style.get("template", DEFAULT_TEMPLATE_ID), TEMPLATES[DEFAULT_TEMPLATE_ID]))
    legacy = style.get("highlight_color_name")
    if legacy in _LEGACY_HIGHLIGHTS:
        template["highlight_color"] = _LEGACY_HIGHLIGHTS[legacy]
    # Posição escolhida pelo usuário (para a legenda não tampar algo importante).
    if style.get("captions") in ("auto", "on", "off"):
        template["captions"] = style["captions"]
    if style.get("position") in VALID_POSITIONS:
        template["position"] = style["position"]
        template["position_explicit"] = True
    return template


VALID_POSITIONS = ("top", "center", "bottom_third")


def hex_to_ass(hex_color: str, alpha: str = "00") -> str:
    """#RRGGBB -> &HAABBGGRR (formato de cor do ASS)."""
    h = hex_color.lstrip("#")
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def hex_to_ffmpeg(hex_color: str) -> str:
    return "0x" + hex_color.lstrip("#").upper()


@dataclass
class WordChunk:
    words: list[dict]
    start_ms: int
    end_ms: int


def _format_ass_timestamp(ms: int) -> str:
    ms = max(0, int(ms))
    cs = ms // 10
    hours, cs = divmod(cs, 360000)
    minutes, cs = divmod(cs, 6000)
    seconds, cs = divmod(cs, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def _clean_word(word: str, uppercase: bool) -> str:
    word = word.replace("{", "").replace("}", "").replace("\\", "").strip()
    return word.upper() if uppercase else word


def _group_words(words: list[dict], words_per_chunk: int) -> list[WordChunk]:
    chunks: list[WordChunk] = []
    for i in range(0, len(words), words_per_chunk):
        group = words[i : i + words_per_chunk]
        if group:
            chunks.append(WordChunk(words=group, start_ms=group[0]["start_ms"], end_ms=group[-1]["end_ms"]))
    return chunks


def _render_word(word: str, is_active: bool, highlight_color: str) -> str:
    if not is_active:
        return word
    pop = r"\t(0,80,\fscx115\fscy115)\t(80,160,\fscx100\fscy100)"
    return f"{{{pop}\\c{highlight_color}}}{word}{{\\r}}"


def generate_ass_subtitles(
    words: list[dict],
    output_path: str,
    template: dict | None = None,
    hook_text: str | None = None,
    position: str | None = None,
    credit_text: str | None = None,
) -> str:
    """Gera o .ass completo. `words` já deve estar relativo ao início do corte.
    `position` sobrescreve a do template (ex: "center" no split-screen, para
    a legenda ficar exatamente na divisória entre os dois vídeos).
    """
    template = template or TEMPLATES[DEFAULT_TEMPLATE_ID]
    position = position or template["position"]
    highlight = hex_to_ass(template["highlight_color"])
    base = hex_to_ass(template["base_color"])

    if position == "center":
        alignment, margin_v = 5, 0
    elif position == "divider":
        # Layout tela+webcam: centrada na divisória (y=1260), sem tampar o código nem o rosto.
        alignment, margin_v = 2, 590
    elif position == "top":
        alignment, margin_v = 8, 260
    else:
        alignment, margin_v = 2, 380
    # Legenda no topo: o banner do gancho desce para não sobrepor.
    hook_alignment, hook_margin = (2, 300) if position == "top" else (8, 230)

    header = f"""[Script Info]
Title: ViceScale Dynamic Subtitles
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{template["font"]},{template["font_size"]},{base},&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,7,3,{alignment},60,60,{margin_v},1
Style: Credit,{template["font"]},30,&H40FFFFFF,&H000000FF,&H80000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,7,36,36,36,1
Style: Hook,{template["font"]},70,&H00FFFFFF,&H000000FF,{hex_to_ass(template["hook_bg"])},{hex_to_ass(template["hook_bg"])},1,0,0,0,100,100,0,0,3,18,0,{hook_alignment},80,80,{hook_margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = [header]

    if credit_text:
        # Crédito ao criador original no canto superior, o vídeo inteiro.
        lines.append(f"Dialogue: 2,{_format_ass_timestamp(0)},9:59:59.00,Credit,,0,0,0,,{credit_text}\n")

    if template["hook_banner"] and hook_text:
        hook = _clean_word(hook_text, uppercase=True)
        lines.append(
            f"Dialogue: 1,{_format_ass_timestamp(0)},{_format_ass_timestamp(HOOK_DURATION_MS)},"
            f"Hook,,0,0,0,,{{\\fad(150,250)}}{hook}\n"
        )

    for chunk in _group_words(words, template["words_per_chunk"]):
        texts = [_clean_word(w["word"], template["uppercase"]) for w in chunk.words]
        for active_idx, active_word in enumerate(chunk.words):
            # Mantém o chunk na tela até a próxima palavra começar (sem "piscar").
            end_ms = (
                chunk.words[active_idx + 1]["start_ms"]
                if active_idx + 1 < len(chunk.words)
                else active_word["end_ms"]
            )
            text = " ".join(_render_word(t, i == active_idx, highlight) for i, t in enumerate(texts))
            lines.append(
                f"Dialogue: 0,{_format_ass_timestamp(active_word['start_ms'])},{_format_ass_timestamp(end_ms)},"
                f"Default,,0,0,0,,{text}\n"
            )

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return output_path
