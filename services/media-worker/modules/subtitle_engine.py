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
        "emphasis_color": "#FFE600",   # palavra-chave gigante (edição dinâmica)
        "intensity": "dynamic",
    },
    "podcast_split": {
        # Estilo das referências (cortes de podcast de GTA): locutor + B-roll
        # contextual empilhados, legenda de 2 palavras na emenda, branco com
        # contorno preto grosso e palavra-chave amarela; sem caixa, sem emoji.
        "label": "Podcast Split (referência)",
        "font": "Montserrat ExtraBold",
        "font_size": 86,
        "base_color": "#FFFFFF",
        "highlight_color": "#FFD400",
        "words_per_chunk": 2,
        "position": "center",
        "uppercase": True,
        "hook_banner": False,
        "hook_bg": "#000000",
        "progress_bar": False,
        "progress_color": "#FFD400",
        "emphasis_color": "#FF9F1A",
        "intensity": "podcast",
        "podcast_split": True,
    },
    "dark_tech": {
        # Skill motion-video-builder (Dark Tech / Builder): Anton condensada em
        # caixa alta, branco puro com a palavra ativa em Verde Neon, abaixo da
        # janela do locutor (safe zone do Shorts). Composição em dark_tech.py.
        "label": "Dark Tech / Builder",
        "font": "Anton",
        "font_size": 96,
        "base_color": "#FFFFFF",
        "highlight_color": "#00E65B",
        "words_per_chunk": 2,
        "position": "below_window",
        "uppercase": True,
        "hook_banner": False,
        "hook_bg": "#7B2CBF",
        "progress_bar": True,
        "progress_color": "#00E65B",
        "emphasis_color": "#00A8FF",
        "intensity": "podcast",
        "dark_tech": True,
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
        "emphasis_color": "#FF2E88",   # palavra-chave gigante (edição dinâmica)
        "intensity": "insane",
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
        "emphasis_color": "#00FF66",   # palavra-chave gigante (edição dinâmica)
        "intensity": "insane",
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
        "emphasis_color": "#FFE600",   # palavra-chave gigante (edição dinâmica)
        "intensity": "dynamic",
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
        "emphasis_color": "#FF14A6",   # palavra-chave gigante (edição dinâmica)
        "intensity": "clean",
    },
    "gta_hype": {
        # Fast-track de lançamento (motion-video-builder): blocos de 2 palavras,
        # 80 px, stroke preto de 4 px e palavra ativa em Amarelo Vibrante.
        "label": "GTA Hype (fast-track)",
        "font": "Anton",
        "font_size": 80,
        "outline": 4,
        "shadow": 2,
        "base_color": "#FFFFFF",
        "highlight_color": "#FFD60A",
        "words_per_chunk": 2,
        "position": "lower_safe",
        "position_fixed": True,
        "uppercase": True,
        "hook_banner": True,
        "hook_bg": "#00E65B",
        "progress_bar": True,
        "progress_color": "#00E65B",
        "emphasis_color": "#00E65B",
        "intensity": "fasttrack",
    },
    "gta_retencao": {
        # Engenharia de Retenção: split 40% facecam / 60% gameplay, legenda karaokê de
        # 3 palavras em Anton CAIXA ALTA na linha divisória (safe zone central), palavra
        # ativa em Amarelo Vibrante, contorno preto forte e headline de 2 linhas no cold open.
        "label": "GTA Retenção (5 camadas)",
        "font": "Anton",
        "font_size": 88,
        "outline": 6,
        "shadow": 2,
        "base_color": "#FFFFFF",
        "highlight_color": "#FFD60A",
        "words_per_chunk": 3,
        "position": "split_line",
        "position_fixed": True,
        "uppercase": True,
        "hook_banner": True,
        "hook_two_lines": True,
        "hook_bg": "#00E65B",
        "progress_bar": False,
        "progress_color": "#00E65B",
        "emphasis_color": "#00E65B",
        "intensity": "retencao",
        "retention_split": True,
        "split_ratio": 0.40,      # facecam 40% (topo) / gameplay 60% (base)
        "split_border": 4,        # px de borda entre as duas regiões
    },
}

DEFAULT_TEMPLATE_ID = "hormozi_pink"

# Compatibilidade com o seletor antigo do frontend (só a cor da palavra ativa).
_LEGACY_HIGHLIGHTS = {"pink": "#FF14A6", "yellow": "#FFE600", "green": "#00FF66"}

HOOK_DURATION_MS = 3500
_HOOK_POP = r"\fscx70\fscy70\t(0,140,\fscx112\fscy112)\t(140,260,\fscx100\fscy100)"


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
    elif template.get("position_fixed"):
        # Estilo com posição própria (gta_hype: y=68%): a posição automática não sobrescreve.
        template["position_explicit"] = True
    # Intensidade da edição dinâmica (clean/dynamic/insane) escolhida no Auto-Clipper/Editor.
    if style.get("intensity") in VALID_INTENSITIES:
        template["intensity"] = style["intensity"]
    if isinstance(style.get("dynamic"), dict):   # overrides finos (ex.: {"ramps": 0, "lut": "teal_orange"})
        template["dynamic"] = style["dynamic"]
    if isinstance(style.get("strip_music"), bool):  # copyright: True = re-render sem a trilha original
        template["strip_music"] = style["strip_music"]
    return template


VALID_INTENSITIES = ("clean", "dynamic", "insane", "fasttrack", "retencao")


VALID_POSITIONS = ("top", "center", "bottom_third", "lower_safe", "split_line")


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
    emphasis: dict[int, int] | None = None,
    hook_big: bool = False,
    tilt: bool = False,
) -> str:
    """Gera o .ass completo. `words` já deve estar relativo ao início do corte.
    `position` sobrescreve a do template (ex: "center" no split-screen, para
    a legenda ficar exatamente na divisória entre os dois vídeos).

    `emphasis` = {índice da palavra: força 1|2}: enquanto a palavra-chave é
    falada, o bloco some e ela aparece SOZINHA, gigante, na cor de ênfase,
    com pop-in elástico (e inclinação leve no insane). `hook_big` deixa o
    banner do gancho maior e com zoom de entrada.
    """
    emphasis = emphasis or {}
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
    elif position == "lower_safe":
        # Centro-inferior seguro: centro da linha em y=68% (1306 px), acima dos botões.
        alignment, margin_v = 2, 1920 - 1306 - template["font_size"] // 2
    elif position == "split_line":
        # Linha divisória do split (facecam em cima, gameplay embaixo): o centro do texto
        # fica em y = split_ratio * 1920 (768 px no 40/60), logo abaixo da zona de busca do app.
        alignment, margin_v = 8, int(1920 * template.get("split_ratio", 0.40)) - int(template["font_size"] * 0.6)
    elif position == "below_window":
        # Dark Tech: faixa logo abaixo da janela 960x960 (y 1500), longe dos botões do Shorts.
        alignment, margin_v = 8, 1545
    else:
        alignment, margin_v = 2, 380
    # Legenda no topo: o banner do gancho desce para não sobrepor.
    hook_alignment, hook_margin = (2, 300) if position == "top" else (8, 230)
    if position == "split_line":   # o banner do gancho fica na facecam, acima da divisória
        hook_alignment, hook_margin = 8, 160

    header = f"""[Script Info]
Title: ViceScale Dynamic Subtitles
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{template["font"]},{template["font_size"]},{base},&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,{template.get("outline", 7)},{template.get("shadow", 3)},{alignment},60,60,{margin_v},1
Style: Credit,{template["font"]},30,&H40FFFFFF,&H000000FF,&H80000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,7,36,36,36,1
Style: Emph,{template["font"]},{int(template["font_size"] * 1.65)},{hex_to_ass(template.get("emphasis_color", template["highlight_color"]))},&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,10,5,{alignment},40,40,{margin_v},1
Style: Hook,{template["font"]},{96 if hook_big else 70},&H00FFFFFF,&H000000FF,{hex_to_ass(template["hook_bg"])},{hex_to_ass(template["hook_bg"])},1,0,0,0,100,100,0,0,3,18,0,{hook_alignment},80,80,{hook_margin},1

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
            f"Hook,,0,0,0,,{{{_HOOK_POP if hook_big else ''}\\fad(150,250)}}{hook}\n"
        )

    gidx = 0
    for chunk in _group_words(words, template["words_per_chunk"]):
        texts = [_clean_word(w["word"], template["uppercase"]) for w in chunk.words]
        for active_idx, active_word in enumerate(chunk.words):
            word_idx, gidx = gidx, gidx + 1
            # Mantém o chunk na tela até a próxima palavra começar (sem "piscar").
            end_ms = (
                chunk.words[active_idx + 1]["start_ms"]
                if active_idx + 1 < len(chunk.words)
                else active_word["end_ms"]
            )
            if word_idx in emphasis:
                # Palavra-chave: sozinha, gigante, colorida, com pop elástico.
                strong = emphasis[word_idx] >= 2
                end_ms = max(end_ms, active_word["start_ms"] + 380)
                big = _clean_word(active_word["word"], True).strip(".,;:")
                rot = (r"\frz-4" if word_idx % 2 else r"\frz3") if tilt else ""
                peak = "128" if strong else "115"
                pop = rf"\fscx45\fscy45\t(0,90,\fscx{peak}\fscy{peak})\t(90,180,\fscx100\fscy100)"
                lines.append(
                    f"Dialogue: 0,{_format_ass_timestamp(active_word['start_ms'])},{_format_ass_timestamp(end_ms)},"
                    f"Emph,,0,0,0,,{{{pop}{rot}}}{big}\n"
                )
                continue
            text = " ".join(_render_word(t, i == active_idx, highlight) for i, t in enumerate(texts))
            lines.append(
                f"Dialogue: 0,{_format_ass_timestamp(active_word['start_ms'])},{_format_ass_timestamp(end_ms)},"
                f"Default,,0,0,0,,{text}\n"
            )

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return output_path


def generate_hook_ass(
    hook_text: str, output_path: str, template: dict, duration_s: float, two_lines: bool = False,
) -> str:
    """Texto GRANDE do cold open (1-3s iniciais): caixa alta, centralizado no
    terço superior, entra com zoom elástico e treme levemente no fim.
    `two_lines` (retenção): headline sempre em 2 linhas equilibradas (a partir de 3 palavras)."""
    hook = _clean_word(hook_text, uppercase=True)
    words = hook.split()
    # quebra em 2 linhas equilibradas para caber gigante em 1080px
    if len(words) > (2 if two_lines else 3):
        mid = (len(words) + 1) // 2
        hook = " ".join(words[:mid]) + r"\N" + " ".join(words[mid:])
    color = hex_to_ass(template.get("emphasis_color", template["highlight_color"]))
    size = 132 if len(hook_text) <= 22 else 112
    end = _format_ass_timestamp(int(duration_s * 1000))
    tags = r"{\fscx40\fscy40\t(0,120,\fscx118\fscy118)\t(120,240,\fscx100\fscy100)\1c" + color + "}"
    content = f"""[Script Info]
Title: ViceScale Cold Open
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Big,{template["font"]},{size},&H00FFFFFF,{color},&H00000000,&H78000000,1,0,0,0,100,100,0,0,1,11,6,8,50,50,330,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,{end},Big,,0,0,0,,{tags}{hook}
"""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)
    return output_path
