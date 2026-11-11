"""ViceScrap: busca de vídeos em alta e importação em volume, via yt-dlp.

Fontes:
- YouTube: busca por texto ("gta 6 trailer") ou link de canal/playlist.
- TikTok: perfil (@usuario) ou link de perfil/vídeo.
- Instagram: perfil (@usuario) ou link. O Instagram exige login: usamos os
  cookies da sessão salva pelo login_social.py (instagram_reels.json).
- Qualquer outro link que o yt-dlp suporte.

Os resultados vêm ordenados por visualizações para achar o que está em alta.
Uso pretendido: pesquisa de tendências, conteúdo próprio ou licenciado.
"""
import json
import os
import tempfile
from dataclasses import asdict, dataclass

import yt_dlp

from modules.thumbnail_and_publisher import BROWSER_SESSIONS_DIR

MAX_RESULTS = 60


@dataclass
class ScrapItem:
    url: str
    title: str
    platform: str
    uploader: str | None
    views: int | None
    likes: int | None
    duration: float | None
    thumbnail: str | None
    upload_date: str | None


def _cookies_file(platform: str) -> str | None:
    """Converte a sessão do Playwright (storage_state JSON) em cookies.txt
    (formato Netscape) para o yt-dlp acessar conteúdo que exige login."""
    state = os.path.join(BROWSER_SESSIONS_DIR, f"{platform}.json")
    if not os.path.exists(state):
        return None
    with open(state, encoding="utf-8") as f:
        cookies = json.load(f).get("cookies", [])
    fd, path = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write("# Netscape HTTP Cookie File\n")
        for c in cookies:
            domain = c.get("domain", "")
            out.write("\t".join([
                domain,
                "TRUE" if domain.startswith(".") else "FALSE",
                c.get("path", "/"),
                "TRUE" if c.get("secure") else "FALSE",
                str(int(c.get("expires", 0)) if c.get("expires", -1) > 0 else 0),
                c.get("name", ""),
                c.get("value", ""),
            ]) + "\n")
    return path


def _resolve(query: str, platform: str, limit: int) -> tuple[str, str | None]:
    """Transforma a busca do usuário em URL do yt-dlp + sessão de cookies."""
    q = query.strip()
    if q.startswith("http"):
        if "instagram.com" in q:
            return q, "instagram_reels"
        if "tiktok.com" in q:
            return q, "tiktok"
        return q, None
    handle = q.lstrip("@")
    if platform == "tiktok":
        if q.startswith("#"):
            return f"https://www.tiktok.com/tag/{q.lstrip('#')}", "tiktok"
        return f"https://www.tiktok.com/@{handle}", "tiktok"
    if platform == "instagram":
        return f"https://www.instagram.com/{handle}/reels/", "instagram_reels"
    if q.startswith("@"):
        return f"https://www.youtube.com/@{handle}/shorts", None
    return f"ytsearch{limit}:{q}", None


def search(query: str, platform: str = "youtube", limit: int = 30) -> list[dict]:
    limit = max(1, min(int(limit), MAX_RESULTS))
    url, session = _resolve(query, platform, limit)
    cookies = _cookies_file(session) if session else None
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "playlistend": limit,
        "skip_download": True,
        **({"cookiefile": cookies} if cookies else {}),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc)
        if "login" in msg.lower() or "cookies" in msg.lower():
            msg = f"{platform} pediu login. Conecte a conta em Publicações (login_social.py) e tente de novo."
        raise RuntimeError(msg) from exc
    finally:
        if cookies and os.path.exists(cookies):
            os.remove(cookies)

    entries = info.get("entries") if info.get("entries") is not None else [info]
    items: list[ScrapItem] = []
    for e in entries:
        if not e:
            continue
        link = e.get("webpage_url") or e.get("url") or ""
        if link and not link.startswith("http") and e.get("ie_key") == "Youtube":
            link = f"https://www.youtube.com/watch?v={e.get('id')}"
        if not link:
            continue
        thumbs = e.get("thumbnails") or []
        items.append(ScrapItem(
            url=link,
            title=(e.get("title") or e.get("description") or "")[:200],
            platform=(e.get("ie_key") or e.get("extractor_key") or platform).lower(),
            uploader=e.get("uploader") or e.get("channel"),
            views=e.get("view_count"),
            likes=e.get("like_count"),
            duration=e.get("duration"),
            thumbnail=e.get("thumbnail") or (thumbs[-1].get("url") if thumbs else None),
            upload_date=e.get("upload_date"),
        ))
    items.sort(key=lambda it: it.views or 0, reverse=True)
    return [asdict(i) for i in items[:limit]]
