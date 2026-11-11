"""Login manual (uma vez por rede) para o Auto-Publisher.

Rode NO SEU PC (não no Docker), na raiz do projeto:

    pip install playwright
    python -m playwright install chromium
    python services/media-worker/scripts/login_social.py tiktok

Uma janela do navegador abre na tela de login. Entre na sua conta
normalmente (2FA incluso), volte ao terminal e aperte ENTER. A sessão é
salva em C:\\ViceScale\\browser_sessions\\<rede>.json — pasta LOCAL (o projeto
mora no Google Drive, que o Docker não enxerga) montada no container do
worker, que a usa para publicar em modo headless.
Refaça quando a publicação acusar "Sessão expirou".
"""
import os
import re
import sys

from playwright.sync_api import sync_playwright

LOGIN_URLS = {
    "tiktok": "https://www.tiktok.com/login",
    "youtube_shorts": "https://studio.youtube.com",
    "instagram_reels": "https://www.instagram.com/accounts/login/",
    "facebook_reels": "https://www.facebook.com/login",
}

SESSIONS_DIR = os.environ.get("VICESCALE_SESSIONS_DIR", r"C:\ViceScale\browser_sessions")


def main() -> None:
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in LOGIN_URLS:
        print(f"Uso: python login_social.py <{'|'.join(LOGIN_URLS)}> [nome-da-conta]")
        sys.exit(1)

    platform = sys.argv[1]
    # Várias contas por rede: "canal2" vira youtube_shorts__canal2.json.
    account = re.sub(r"[^A-Za-z0-9_-]+", "-", sys.argv[2]).strip("-").lower() if len(sys.argv) == 3 else ""
    os.makedirs(SESSIONS_DIR, exist_ok=True)
    name = f"{platform}__{account}" if account and account != "principal" else platform
    state_path = os.path.join(SESSIONS_DIR, f"{name}.json")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(viewport={"width": 1366, "height": 900}, locale="pt-BR")
        page = context.new_page()
        page.goto(LOGIN_URLS[platform])
        input(f"\nFaça login no {platform} na janela aberta e depois aperte ENTER aqui... ")
        context.storage_state(path=state_path)
        browser.close()

    print(f"Sessão salva em {state_path}")


if __name__ == "__main__":
    main()
