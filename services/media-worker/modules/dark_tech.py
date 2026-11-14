"""Estética Dark Tech / Builder para Shorts (skill motion-video-builder).

Composição híbrida e rápida:
- Camadas gráficas (fundo grafite com grade de 1 px + grão, blocos modulares
  roxo/ciano/âmbar alinhados à grade, badges em pílula, título condensado,
  seta curva verde em SVG, moldura da janela) são escritas em HTML/SVG/CSS e
  capturadas UMA vez por corte pelo Playwright como PNG (com transparência).
- O vídeo (locutor e B-roll) é composto pelo FFmpeg num único passe, com as
  janelas recortadas por máscara de cantos arredondados (video_composer).

Capturar o vídeo inteiro quadro a quadro no navegador seria ~20-50x mais
lento; aqui o navegador só desenha o que é estático (ou quase) e o FFmpeg
faz o resto na GPU.
"""
from __future__ import annotations

import html
import os
from dataclasses import dataclass

W, H = 1080, 1920
GRID = 60

# Paleta (FASE 2 da skill)
GRAPHITE = "#16181C"
PURPLE = "#7B2CBF"
GREEN = "#00E65B"
CYAN = "#00A8FF"
AMBER = "#E67E00"

# Janela principal (locutor / B-roll) e PIP — alinhadas à grade de 60 px.
MAIN = (60, 540, 960, 960)        # x, y, w, h
PIP = (660, 1200, 360, 360)
RADIUS_MAIN, RADIUS_PIP = 28, 24
CAPTION_TOP = 1530                # faixa da legenda, abaixo da janela (safe zone do Shorts)

FONT = "/usr/share/fonts/truetype/vicescale/Anton-Regular.ttf"
FONT_UI = "/usr/share/fonts/truetype/vicescale/Montserrat-ExtraBold.ttf"


@dataclass
class Layers:
    bg: str        # fundo opaco 1080x1920
    fg: str        # sobreposição transparente (moldura, seta, título, badges)
    mask_main: str
    mask_pip: str


def _css_common() -> str:
    return f"""
@font-face {{ font-family: Anton; src: url('file://{FONT}'); }}
@font-face {{ font-family: MontX; src: url('file://{FONT_UI}'); }}
html, body {{ margin: 0; width: {W}px; height: {H}px; overflow: hidden; }}
* {{ box-sizing: border-box; }}
"""


def _title_html(title: str) -> str:
    """Título em 2 linhas no máximo; a última palavra forte vai em ciano."""
    words = html.escape(title.upper()).split()
    if len(words) >= 3:
        words[-1] = f'<span style="color:{CYAN}">{words[-1]}</span>'
    return " ".join(words)


def _bg_html(title: str, badge: str, category: str) -> str:
    mx, my, mw, mh = MAIN
    blocks = [
        # (x, y, w, h, cor, opacidade) — tudo múltiplo de 60 (grade)
        (0, my - 60, 240, 240, PURPLE, 1.0),
        (mx + mw - 180, my + mh - 120, 240, 240, CYAN, 1.0),
        (0, 1620, 120, 120, AMBER, 0.95), (120, 1680, 60, 60, AMBER, 0.6),
        (60, 1740, 60, 60, AMBER, 0.35), (960, 300, 120, 60, PURPLE, 0.55),
        (1020, 240, 60, 60, GREEN, 0.5),
    ]
    blocks_html = "".join(
        f'<div style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
        f'background:{c};opacity:{o}"></div>' for x, y, w, h, c, o in blocks
    )
    # chip/CPU pixelado (SVG) no canto
    chip = f"""<svg style="position:absolute;left:900px;top:1620px" width="120" height="120" viewBox="0 0 12 12">
<rect x="3" y="3" width="6" height="6" fill="{PURPLE}"/><rect x="4" y="4" width="4" height="4" fill="#0f1013"/>
<rect x="5" y="5" width="2" height="2" fill="{GREEN}"/>
{''.join(f'<rect x="{x}" y="1" width="1" height="2" fill="{PURPLE}"/><rect x="{x}" y="9" width="1" height="2" fill="{PURPLE}"/>' for x in (4, 6, 8))}
{''.join(f'<rect x="1" y="{y}" width="2" height="1" fill="{PURPLE}"/><rect x="9" y="{y}" width="2" height="1" fill="{PURPLE}"/>' for y in (4, 6, 8))}
</svg>"""
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_css_common()}
body {{ background: {GRAPHITE}; }}
.grid {{ position:absolute; inset:0;
  background-image: linear-gradient(rgba(255,255,255,0.06) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(255,255,255,0.06) 1px, transparent 1px);
  background-size: {GRID}px {GRID}px; }}
.grain {{ position:absolute; inset:0; opacity:0.08; }}
.win {{ position:absolute; left:{mx}px; top:{my}px; width:{mw}px; height:{mh}px;
  border-radius:{RADIUS_MAIN}px; background:#0d0e10; }}
.pill {{ display:inline-block; padding:12px 26px; border-radius:12px; font-family:Anton; font-size:44px;
  letter-spacing:1px; color:#fff; margin-right:16px; }}
.title {{ position:absolute; left:60px; top:210px; width:900px; font-family:Anton; font-size:104px;
  line-height:1.0; color:#fff; text-transform:uppercase; }}
</style></head><body>
<div class="grid"></div>
<svg class="grain" width="{W}" height="{H}"><filter id="n"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch"/></filter>
<rect width="100%" height="100%" filter="url(#n)"/></svg>
{blocks_html}
{chip}
<div style="position:absolute;left:60px;top:110px">
  <span class="pill" style="background:{GREEN};color:#0b0c0e">{html.escape(badge.upper())}</span>
  <span class="pill" style="background:{PURPLE}">{html.escape(category.upper())}</span>
</div>
<div class="title">{_title_html(title)}</div>
<div class="win"></div>
</body></html>"""


def _fg_html() -> str:
    mx, my, mw, mh = MAIN
    px, py, pw, ph = PIP
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_css_common()}
body {{ background: transparent; }}
.frame {{ position:absolute; border:3px solid rgba(255,255,255,0.14); }}
.corner {{ position:absolute; width:46px; height:46px; border-color:{GREEN}; border-style:solid; }}
</style></head><body>
<div class="frame" style="left:{mx}px;top:{my}px;width:{mw}px;height:{mh}px;border-radius:{RADIUS_MAIN}px"></div>
<div class="corner" style="left:{mx - 12}px;top:{my - 12}px;border-width:6px 0 0 6px;border-top-left-radius:16px"></div>
<div class="corner" style="left:{mx + mw - 34}px;top:{my + mh - 34}px;border-width:0 6px 6px 0;border-bottom-right-radius:16px"></div>
<svg style="position:absolute;left:830px;top:400px" width="200" height="170" viewBox="0 0 200 170">
  <path d="M20 20 C 120 10, 175 60, 150 140" stroke="{GREEN}" stroke-width="10" fill="none" stroke-linecap="round"/>
  <path d="M125 120 L150 150 L172 116" stroke="{GREEN}" stroke-width="10" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
<!-- moldura do PIP (só aparece quando o PIP está ligado: o FFmpeg liga esta camada junto) -->
</body></html>"""


def _pip_frame_html() -> str:
    px, py, pw, ph = PIP
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_css_common()} body{{background:transparent}}</style></head><body>
<div style="position:absolute;left:{px - 6}px;top:{py - 6}px;width:{pw + 12}px;height:{ph + 12}px;
  border:6px solid {GREEN};border-radius:{RADIUS_PIP + 6}px"></div>
<div style="position:absolute;left:{px + 18}px;top:{py + ph - 62}px;padding:6px 14px;border-radius:8px;
  background:{PURPLE};font-family:Anton;font-size:30px;color:#fff">GTA VI</div>
</body></html>"""


def _mask_html(w: int, h: int, r: int) -> str:
    return f"""<!doctype html><html><head><style>html,body{{margin:0;width:{w}px;height:{h}px;background:#000}}</style></head>
<body><div style="width:{w}px;height:{h}px;border-radius:{r}px;background:#fff"></div></body></html>"""


def build_layers(title: str, badge: str, category: str, out_dir: str) -> Layers:
    """Desenha as camadas com o Chromium do container (Playwright) e salva em PNG."""
    from playwright.sync_api import sync_playwright

    os.makedirs(out_dir, exist_ok=True)
    jobs = {
        "bg": (_bg_html(title, badge, category), W, H, False),
        "fg": (_fg_html(), W, H, True),
        "pip_frame": (_pip_frame_html(), W, H, True),
        "mask_main": (_mask_html(MAIN[2], MAIN[3], RADIUS_MAIN), MAIN[2], MAIN[3], False),
        "mask_pip": (_mask_html(PIP[2], PIP[3], RADIUS_PIP), PIP[2], PIP[3], False),
    }
    paths = {}
    chromium = os.environ.get("CHROMIUM_PATH")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True, args=["--no-sandbox", "--allow-file-access-from-files"],
            executable_path=chromium if chromium and os.path.exists(chromium) else None,
        )
        try:
            for name, (doc, w, h, transparent) in jobs.items():
                page = browser.new_page(viewport={"width": w, "height": h})
                src = os.path.join(out_dir, f"{name}.html")
                with open(src, "w", encoding="utf-8") as f:
                    f.write(doc)
                page.goto(f"file://{src}")
                page.wait_for_timeout(250)  # fontes locais
                out = os.path.join(out_dir, f"{name}.png")
                page.screenshot(path=out, omit_background=transparent)
                page.close()
                paths[name] = out
        finally:
            browser.close()
    layers = Layers(bg=paths["bg"], fg=paths["fg"], mask_main=paths["mask_main"], mask_pip=paths["mask_pip"])
    layers.pip_frame = paths["pip_frame"]  # type: ignore[attr-defined]
    return layers


def category_for(text: str) -> str:
    """Badge roxo: categoria do assunto a partir do título/rótulo do capítulo."""
    t = text.lower()
    for keys, label in (
        (("preço", "preco", "custo", "pré-venda", "pre-venda", "ultimate", "edição", "edicao", "bilh", "dólar"), "PREÇO"),
        (("polícia", "policia", "procurado", "crime"), "GAMEPLAY"),
        (("pc", "ps5", "xbox", "console", "fps", "gráfico", "grafico"), "PLATAFORMAS"),
        (("lançamento", "lancamento", "data", "atras", "adiad", "demor"), "LANÇAMENTO"),
        (("personagem", "protagonista", "jason", "lucia", "lúcia", "cal "), "PERSONAGENS"),
        (("mapa", "vice city", "cidade", "leonida"), "MAPA"),
        (("online", "multiplayer"), "ONLINE"),
        (("trailer", "vaz", "rumor", "boato"), "RUMOR"),
    ):
        if any(k in t for k in keys):
            return label
    return "NOTÍCIA"
