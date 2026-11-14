"""Módulo 8: Gerador de Capas IA & Auto-Post Multiplataforma.

Parte A (Thumbnails): extrai o frame de maior expressão facial do corte via
OpenCV + MediaPipe Face Mesh (abertura da boca/olhos como proxy de
intensidade de expressão), aplica saturação/contraste e desenha o Hook Text
com Pillow em fonte bold com contorno.

Parte B (Auto-Publisher): script Playwright (async) com contexto persistente
de navegador (`user_data_dir`) para automatizar o upload de vídeo + título +
hashtags no TikTok Studio, YouTube Studio (Shorts) e Instagram Reels.
"""
import os
import subprocess

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

# MediaPipe só é necessário para gerar thumbnails (worker GPU). A stack de
# controle (Oracle/arm64) importa este módulo só para publicar e não o instala.
try:
    import mediapipe as mp
    mp_face_mesh = mp.solutions.face_mesh
except ImportError:  # pragma: no cover - ambiente leve sem mediapipe
    mp = None
    mp_face_mesh = None

# Índices de landmarks do MediaPipe Face Mesh para abertura da boca/olhos
UPPER_LIP = 13
LOWER_LIP = 14
LEFT_EYE_TOP = 159
LEFT_EYE_BOTTOM = 145

THUMBNAIL_WIDTH = 1080
THUMBNAIL_HEIGHT = 1920

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/vicescale/Anton-Regular.ttf",
    "/usr/share/fonts/truetype/vicescale/Montserrat-ExtraBold.ttf",
    "C:/Windows/Fonts/impact.ttf",
    "/usr/share/fonts/truetype/msttcorefonts/Impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


class ThumbnailError(Exception):
    pass


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _expression_intensity_score(landmarks, frame_h: int) -> float:
    """Calcula um score simples de intensidade de expressão: distância
    vertical boca aberta + olho aberto, normalizada pela altura do frame.
    """
    mouth_open = abs(landmarks[LOWER_LIP].y - landmarks[UPPER_LIP].y) * frame_h
    eye_open = abs(landmarks[LEFT_EYE_BOTTOM].y - landmarks[LEFT_EYE_TOP].y) * frame_h
    return mouth_open * 1.5 + eye_open


def extract_best_expression_frame(
    video_path: str,
    start_time_s: float,
    end_time_s: float,
    sample_fps: float = 3.0,
) -> np.ndarray:
    """Varre o corte e retorna (como array BGR do OpenCV) o frame com a maior
    intensidade de expressão facial detectada — melhor candidato a thumbnail.
    """
    if mp_face_mesh is None:
        raise ThumbnailError("mediapipe não está instalado neste ambiente (use o worker GPU).")
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ThumbnailError(f"Não foi possível abrir o vídeo: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_step = max(int(fps / sample_fps), 1)
    start_frame = int(start_time_s * fps)
    end_frame = int(end_time_s * fps)
    frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    best_score = -1.0
    best_frame = None

    with mp_face_mesh.FaceMesh(
        max_num_faces=1, refine_landmarks=True, min_detection_confidence=0.5
    ) as mesh:
        frame_idx = start_frame
        while frame_idx < end_frame:
            ok, frame = cap.read()
            if not ok:
                break

            if (frame_idx - start_frame) % frame_step == 0:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = mesh.process(rgb)
                if result.multi_face_landmarks:
                    landmarks = result.multi_face_landmarks[0].landmark
                    score = _expression_intensity_score(landmarks, frame_h)
                    if score > best_score:
                        best_score = score
                        best_frame = frame.copy()

            frame_idx += 1

    cap.release()

    if best_frame is None:
        # Nenhum rosto detectado: tenta o frame do meio do corte e, se isso
        # também falhar (ex: start/end fora do range real do vídeo), cai
        # para o primeiro frame do arquivo como último recurso.
        for fallback_frame_idx in (int((start_frame + end_frame) / 2), 0):
            cap = cv2.VideoCapture(video_path)
            cap.set(cv2.CAP_PROP_POS_FRAMES, fallback_frame_idx)
            ok, frame = cap.read()
            cap.release()
            if ok:
                best_frame = frame
                break

        if best_frame is None:
            raise ThumbnailError("Não foi possível extrair nenhum frame do vídeo")

    return best_frame


def _draw_text_with_stroke(
    draw: ImageDraw.ImageDraw,
    position: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    stroke_fill: tuple[int, int, int] = (0, 0, 0),
    stroke_width: int = 8,
):
    draw.text(position, text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill, anchor="mm")


def generate_thumbnail(
    frame_bgr: np.ndarray,
    hook_text: str,
    output_path: str,
    saturation: float = 1.35,
    contrast: float = 1.15,
) -> str:
    """Aplica saturação/contraste e desenha o Hook Text em fonte bold com
    contorno + faixa de fundo semitransparente para legibilidade.
    """
    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    image = Image.fromarray(frame_rgb).convert("RGB")

    # Crop/scale para 1080x1920 cobrindo o quadro (mesma lógica do crop 9:16)
    image_ratio = image.width / image.height
    target_ratio = THUMBNAIL_WIDTH / THUMBNAIL_HEIGHT
    if image_ratio > target_ratio:
        new_height = image.height
        new_width = int(new_height * target_ratio)
    else:
        new_width = image.width
        new_height = int(new_width / target_ratio)
    left = (image.width - new_width) // 2
    top = (image.height - new_height) // 2
    image = image.crop((left, top, left + new_width, top + new_height)).resize(
        (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)
    )

    image = ImageEnhance.Color(image).enhance(saturation)
    image = ImageEnhance.Contrast(image).enhance(contrast)

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = 110
    font = _load_font(font_size)

    # Faixa semitransparente no terço superior para destacar o hook text
    band_height = 420
    draw.rectangle([(0, 0), (THUMBNAIL_WIDTH, band_height)], fill=(0, 0, 0, 140))

    max_width = THUMBNAIL_WIDTH - 120
    words = hook_text.upper().split()
    lines: list[str] = []
    current_line = ""
    for word in words:
        trial = f"{current_line} {word}".strip()
        if font.getlength(trial) <= max_width:
            current_line = trial
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    if current_line:
        lines.append(current_line)

    line_height = font_size + 20
    total_text_height = line_height * len(lines)
    start_y = (band_height - total_text_height) // 2 + line_height // 2

    for i, line in enumerate(lines):
        y = start_y + i * line_height
        _draw_text_with_stroke(
            draw, (THUMBNAIL_WIDTH // 2, y), line, font, fill=(255, 20, 147), stroke_fill=(0, 0, 0), stroke_width=10
        )

    composed = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    composed.save(output_path, format="JPEG", quality=92)
    return output_path


def generate_thumbnail_for_clip(
    video_path: str,
    start_time_s: float,
    end_time_s: float,
    hook_text: str,
    output_path: str,
) -> str:
    """Ponto de entrada único usado pelo tasks.py: extrai o melhor frame e
    gera a thumbnail final pronta para upload no bucket `thumbnails`.
    """
    best_frame = extract_best_expression_frame(video_path, start_time_s, end_time_s)
    return generate_thumbnail(best_frame, hook_text, output_path)


# =====================================================================
# PARTE B: AUTO-PUBLISHER (Playwright)
# =====================================================================

TIKTOK_UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
YOUTUBE_STUDIO_UPLOAD_URL = "https://studio.youtube.com"
INSTAGRAM_UPLOAD_URL = "https://www.instagram.com"

# Sessões salvas por scripts/login_social.py (pasta montada no container via /app).
BROWSER_SESSIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "browser_sessions")


class PublishError(Exception):
    pass


def session_path(platform: str, account: str | None = None) -> str:
    """Sessão salva: <rede>.json (conta principal) ou <rede>__<conta>.json."""
    name = f"{platform}__{account}" if account and account != "principal" else platform
    return os.path.join(BROWSER_SESSIONS_DIR, f"{name}.json")


def list_accounts() -> dict[str, list[str]]:
    """Contas conectadas por rede, a partir dos arquivos de sessão."""
    out: dict[str, list[str]] = {}
    if not os.path.isdir(BROWSER_SESSIONS_DIR):
        return out
    for f in sorted(os.listdir(BROWSER_SESSIONS_DIR)):
        if not f.endswith(".json"):
            continue
        base = f[:-5]
        platform, _, account = base.partition("__")
        out.setdefault(platform, []).append(account or "principal")
    return out


async def _open_context(playwright, platform: str, account: str | None = None):
    """Chromium headless já autenticado com a sessão salva pelo
    login_social.py (storage_state JSON: cookies + localStorage, portável
    entre o Windows onde você loga e o container Linux que publica)."""
    state_path = session_path(platform, account)
    if not os.path.exists(state_path):
        conta = f" (conta {account})" if account and account != "principal" else ""
        raise PublishError(
            f"Sem sessão salva para {platform}{conta}. No seu PC rode o conectar-redes.ps1"
            + (f" {platform} {account}" if account and account != "principal" else "")
        )
    chromium_path = os.environ.get("CHROMIUM_PATH")
    browser = await playwright.chromium.launch(
        headless=True,
        executable_path=chromium_path if chromium_path and os.path.exists(chromium_path) else None,
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    )
    context = await browser.new_context(
        storage_state=state_path, viewport={"width": 1366, "height": 900}, locale="pt-BR"
    )
    return browser, context


def _hashtag_line(hashtags: list[str]) -> str:
    return " ".join(f"#{h.lstrip('#')}" for h in hashtags if h.strip())


async def publish_to_tiktok(video_path: str, caption: str, hashtags: list[str], account: str | None = None) -> dict:
    """Upload de vídeo + legenda + hashtags no TikTok Studio."""
    from playwright.async_api import async_playwright

    full_caption = f"{caption} {_hashtag_line(hashtags)}".strip()

    async with async_playwright() as p:
        browser, context = await _open_context(p, "tiktok", account)
        try:
            page = await context.new_page()
            await page.goto(TIKTOK_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            if "login" in page.url:
                raise PublishError("Sessão do TikTok expirou. Rode o login_social.py de novo.")

            await page.locator("input[type='file']").first.set_input_files(video_path)
            await page.wait_for_selector("[data-e2e='video-preview'], .preview-container, video", timeout=180000)

            caption_box = page.locator("[data-e2e='caption-editor'], div[contenteditable='true']").first
            await caption_box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.type(full_caption)

            post_button = page.locator(
                "[data-e2e='post_video_button'], [data-e2e='post-button'], "
                "button:has-text('Postar'), button:has-text('Post')"
            ).first
            await post_button.wait_for(state="visible", timeout=120000)
            await post_button.click()
            await page.wait_for_timeout(8000)
            published_url = page.url
        finally:
            await browser.close()

    return {"platform": "tiktok", "status": "published", "published_url": published_url}


async def publish_to_youtube_shorts(
    video_path: str,
    title: str,
    description: str,
    hashtags: list[str],
    account: str | None = None,
) -> dict:
    """Upload de um Short no YouTube Studio."""
    from playwright.async_api import async_playwright

    full_description = f"{description}\n\n{_hashtag_line(hashtags)}".strip()

    async with async_playwright() as p:
        browser, context = await _open_context(p, "youtube_shorts", account)
        try:
            page = await context.new_page()
            await page.goto(YOUTUBE_STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            if "accounts.google.com" in page.url:
                raise PublishError("Sessão do YouTube expirou. Rode o login_social.py de novo.")

            await page.locator("ytcp-button#create-icon, #create-icon").first.click()
            await page.locator("tp-yt-paper-item#text-item-0, #text-item-0").first.click()
            await page.locator("input[type='file']").first.set_input_files(video_path)

            title_box = page.locator("#title-textarea #textbox, #textbox[aria-label*='title' i]").first
            await title_box.wait_for(state="visible", timeout=120000)
            await title_box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.type(title[:100])

            description_box = page.locator("#description-textarea #textbox, #textbox[aria-label*='description' i]").first
            await description_box.click()
            await page.keyboard.type(full_description[:5000])

            await page.locator("tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']").first.click()

            # Wizard: Detalhes -> Elementos -> Verificações -> Visibilidade
            for _ in range(3):
                await page.locator("#next-button").first.click()
                await page.wait_for_timeout(1500)

            await page.locator("tp-yt-paper-radio-button[name='PUBLIC']").first.click()
            await page.locator("#done-button").first.click()
            await page.wait_for_timeout(8000)

            link = page.locator("ytcp-video-info a").first
            published_url = (await link.get_attribute("href")) if await link.count() else page.url
        finally:
            await browser.close()

    return {"platform": "youtube_shorts", "status": "published", "published_url": published_url}


async def publish_to_instagram_reels(
    video_path: str,
    caption: str,
    hashtags: list[str],
    account: str | None = None,
) -> dict:
    """Upload de um Reel pela versão web do Instagram (sem API paga)."""
    from playwright.async_api import async_playwright

    full_caption = f"{caption} {_hashtag_line(hashtags)}".strip()

    async with async_playwright() as p:
        browser, context = await _open_context(p, "instagram_reels", account)
        try:
            page = await context.new_page()
            await page.goto(INSTAGRAM_UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            if "accounts/login" in page.url:
                raise PublishError("Sessão do Instagram expirou. Rode o login_social.py de novo.")

            await page.locator(
                "svg[aria-label='New post'], svg[aria-label='Nova publicação'], svg[aria-label='Criar']"
            ).first.click()
            await page.locator("input[type='file']").first.set_input_files(video_path)

            ok_button = page.locator("button:has-text('OK')")
            if await ok_button.count():
                await ok_button.first.click()

            # "Recortar" -> "Editar" -> "Legenda"
            for _ in range(2):
                await page.locator(
                    "div[role='button']:has-text('Next'), div[role='button']:has-text('Avançar')"
                ).first.click()
                await page.wait_for_timeout(2000)

            caption_box = page.locator("div[contenteditable='true']").first
            await caption_box.click()
            await page.keyboard.type(full_caption[:2200])

            await page.locator(
                "div[role='button']:has-text('Share'), div[role='button']:has-text('Compartilhar')"
            ).first.click()
            await page.wait_for_selector("text=/compartilhad|shared/i", timeout=300000)
            published_url = page.url
        finally:
            await browser.close()

    return {"platform": "instagram_reels", "status": "published", "published_url": published_url}


FACEBOOK_REELS_URL = "https://www.facebook.com/reels/create"


async def publish_to_facebook_reels(video_path: str, caption: str, hashtags: list[str], account: str | None = None) -> dict:
    """Upload de um Reel pelo criador web do Facebook (perfil ou página
    selecionada na sessão salva). O fluxo é: enviar arquivo -> Avançar ->
    Avançar -> descrição -> Publicar."""
    from playwright.async_api import async_playwright

    full_caption = f"{caption} {_hashtag_line(hashtags)}".strip()

    async with async_playwright() as p:
        browser, context = await _open_context(p, "facebook_reels", account)
        try:
            page = await context.new_page()
            await page.goto(FACEBOOK_REELS_URL, wait_until="domcontentloaded", timeout=60000)
            if "login" in page.url:
                raise PublishError("Sessão do Facebook expirou. Rode o login_social.py de novo.")

            await page.locator("input[type='file']").first.set_input_files(video_path)
            next_btn = page.locator(
                "div[role='button']:has-text('Avançar'), div[role='button']:has-text('Next')"
            )
            for _ in range(2):
                await next_btn.first.wait_for(state="visible", timeout=180000)
                await next_btn.first.click()
                await page.wait_for_timeout(2500)

            caption_box = page.locator("div[contenteditable='true'][role='textbox']").first
            await caption_box.wait_for(state="visible", timeout=60000)
            await caption_box.click()
            await page.keyboard.type(full_caption[:2200])

            await page.locator(
                "div[role='button']:has-text('Publicar'), div[role='button']:has-text('Publish')"
            ).first.click()
            await page.wait_for_selector("text=/publicad|published|compartilhad/i", timeout=300000)
            published_url = page.url
        finally:
            await browser.close()

    return {"platform": "facebook_reels", "status": "published", "published_url": published_url}
