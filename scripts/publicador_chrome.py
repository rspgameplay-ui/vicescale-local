"""Publicador automático do ViceScale (roda no Windows, junto com o atalho ViceScale).

Por que fora do Docker: o YouTube Studio recusa o Chromium headless do container
("navegador não suportado"). Aqui o upload usa o Google Chrome instalado no PC,
num perfil próprio (C:\\ViceScale\\chrome_publicador) onde você faz login UMA vez:

    C:\\ViceScale\\mcp-venv\\Scripts\\python.exe publicador_chrome.py --login

O Chrome abre normal (minimizado) e o script o controla pela porta de depuração
local (só 127.0.0.1). A cada minuto pega os `scheduled_posts` pendentes do YouTube
cujo horário chegou, baixa o MP4 do Supabase Storage e publica como PÚBLICO.
Falhas: nova tentativa em 10 e depois 20 min; na 3ª, marca `failed`.
Corte com risco de copyright não removido: não publica (fica pendente).
Uma instância só por vez. Log: C:\\ViceScale\\publicador.log
"""
import asyncio
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

def _project_root() -> Path:
    """Pasta do projeto (onde fica o .env): a variável VICESCALE_ROOT, depois o repositório
    em que este script está e, por fim, o caminho da instalação original."""
    candidates = [os.environ.get("VICESCALE_ROOT"), Path(__file__).resolve().parents[1],
                  r"H:\Meu Drive\script video gta 6"]
    for candidate in candidates:
        if candidate and (Path(candidate) / ".env").is_file():
            return Path(candidate)
    raise SystemExit("Não achei o .env do ViceScale. Defina VICESCALE_ROOT com a pasta do projeto.")


ROOT = _project_root()
LOCK = Path(r"C:\ViceScale\publicador.lock")
PROFILE = Path(r"C:\ViceScale\chrome_publicador")
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
CDP_PORT = 9333
STUDIO_URL = "https://studio.youtube.com"
CHECK_EVERY_S = 60
MAX_ATTEMPTS = 3
RETRY_BASE_MIN = 10
_ATTEMPT_RE = re.compile(r"^\[tentativa (\d+)/\d+\]")
_PERMANENT = ("Sessão do YouTube expirou", "ainda não foi renderizado")
# Limite diário de envios do YouTube: não é erro do vídeo, então não gasta tentativa;
# reagenda de hora em hora até liberar (o limite volta ~24h depois dos envios).
LIMIT_MARK = "LIMITE_DIARIO_YOUTUBE"
LIMIT_RETRY_MIN = 60
LIMIT_FILE = Path(r"C:\ViceScale\youtube_limite_ate.txt")
# Posts atrasados (ex.: depois do limite liberar) saem um por vez, com folga entre eles.
MIN_GAP_MIN = 20
LAST_POST_FILE = Path(r"C:\ViceScale\publicador_ultimo_post.txt")
# Um envio nunca pode travar o publicador (já aconteceu: processo vivo, fila parada).
PUBLISH_TIMEOUT_S = 25 * 60
HEARTBEAT = Path(r"C:\ViceScale\publicador.heartbeat")
# Master em qualidade cheia gravado pelo worker (sem o teto de 46 MB do Supabase).
MASTERS = Path(r"C:\ViceScale\renders")

env: dict[str, str] = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
URL, KEY = env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"]
HEADERS = {"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
http = httpx.Client(timeout=120, headers=HEADERS)


class PublishError(Exception):
    pass


def log(msg: str) -> None:
    line = f"{datetime.now():%d/%m %H:%M} {msg}"
    print(line, flush=True)
    try:  # roda sem console (processo do Windows): log também em arquivo
        with open(r"C:\ViceScale\publicador.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    """No Windows, os.kill(pid, 0) NÃO testa: ele MATA o processo (TerminateProcess
    com código 0). Aqui só consulta o status, sem efeito colateral."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def already_running() -> bool:
    if LOCK.exists():
        try:
            pid = int(LOCK.read_text())
            if pid != os.getpid() and pid_alive(pid):
                return True
        except ValueError:
            pass
    LOCK.write_text(str(os.getpid()))
    return False


def _cdp_up() -> bool:
    try:
        httpx.get(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=2)
        return True
    except httpx.HTTPError:
        return False


def ensure_chrome(minimized: bool = True) -> None:
    """Abre o Chrome do publicador (perfil próprio + porta de depuração local)."""
    if _cdp_up():
        return
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [str(CHROME), f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
            # minimizado o Chrome congela as abas e a conexão de controle trava: desliga isso
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows"]
    if minimized:
        args.append("--start-minimized")
    subprocess.Popen(args + [STUDIO_URL])
    for _ in range(30):
        time.sleep(1)
        if _cdp_up():
            return
    raise PublishError("Chrome do publicador não abriu")


def update_post(post_id: str, **fields) -> None:
    http.patch(f"{URL}/rest/v1/scheduled_posts", params={"id": f"eq.{post_id}"}, json=fields).raise_for_status()


def handle_failure(post_id: str, error: str) -> None:
    if LIMIT_MARK in error:
        # Pausa TODOS os envios (cada tentativa abre o diálogo e pode criar rascunho);
        # o post continua pendente na mesma posição da fila.
        retry = datetime.now().astimezone() + timedelta(minutes=LIMIT_RETRY_MIN)
        LIMIT_FILE.write_text(retry.isoformat())
        update_post(post_id, status="pending",
                    error_log=f"Limite diário de envios do YouTube; próximos envios a partir de {retry:%H:%M}")
        log(f"limite diário do YouTube: envios pausados até {retry:%H:%M}")
        return
    rows = http.get(f"{URL}/rest/v1/scheduled_posts", params={"select": "error_log", "id": f"eq.{post_id}"}).json() or [{}]
    m = _ATTEMPT_RE.match(rows[0].get("error_log") or "")
    attempt = (int(m.group(1)) if m else 0) + 1
    msg = f"[tentativa {attempt}/{MAX_ATTEMPTS}] {error}"[:2000]
    if attempt >= MAX_ATTEMPTS or any(k in error for k in _PERMANENT):
        update_post(post_id, status="failed", error_log=msg)
        log(f"falhou de vez: {error}")
        return
    retry = datetime.now(timezone.utc) + timedelta(minutes=RETRY_BASE_MIN * 2 ** (attempt - 1))
    update_post(post_id, status="pending", scheduled_for=retry.isoformat(), error_log=msg)
    log(f"falhou (tentativa {attempt}), nova tentativa às {retry.astimezone():%H:%M}: {error}")


def due_posts() -> list[dict]:
    now = datetime.now(timezone.utc).isoformat()
    r = http.get(f"{URL}/rest/v1/scheduled_posts", params={
        "select": "*,viral_clips(output_storage_path,title,retention_map)",
        "status": "eq.pending", "platform": "eq.youtube_shorts",
        "scheduled_for": f"lte.{now}", "order": "scheduled_for.asc",
    })
    r.raise_for_status()
    return r.json()


def claim(post_id: str) -> bool:
    """pending -> publishing só se ninguém pegou antes (evita postar duas vezes)."""
    r = http.patch(f"{URL}/rest/v1/scheduled_posts",
                   params={"id": f"eq.{post_id}", "status": "eq.pending"},
                   json={"status": "publishing"}, headers={"Prefer": "return=representation"})
    r.raise_for_status()
    return bool(r.json())


def download_clip(storage_path: str, dest: Path) -> None:
    with http.stream("GET", f"{URL}/storage/v1/object/rendered_clips/{storage_path}", timeout=600) as r:
        if r.status_code != 200:
            raise PublishError(f"Falha ao baixar o vídeo do Storage ({r.status_code})")
        with open(dest, "wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)


async def open_upload_dialog(page) -> None:
    """Abre a janela de envio. O Studio novo tem o botão "Enviar vídeos" (#upload-icon)
    no topo; o antigo usava Criar (#create-icon) -> menu "Enviar vídeos"."""
    upload = page.locator("ytcp-icon-button#upload-icon, #upload-icon").first
    create = page.locator("ytcp-button#create-icon, #create-icon").first
    await page.locator("#upload-icon, #create-icon").first.wait_for(state="visible", timeout=60000)
    if await upload.count() and await upload.is_visible():
        await upload.click()
    else:
        await create.click()
        await page.locator("tp-yt-paper-item#text-item-0, #text-item-0").first.click()
    await page.locator("input[type='file']").first.wait_for(state="attached", timeout=30000)


_MESES = ["jan.", "fev.", "mar.", "abr.", "mai.", "jun.", "jul.", "ago.", "set.", "out.", "nov.", "dez."]


def _data_studio(d: datetime) -> str:
    """Formato do seletor de data do Studio em pt-BR: '13 de nov. de 2026'."""
    return f"{d.day} de {_MESES[d.month - 1]} de {d.year}"


async def _programar(page, quando: datetime) -> None:
    """Visibilidade -> Programar: data e hora no fuso local do canal (GMT-3).
    Confere o que ficou nos campos; se não bater, aborta (o vídeo fica como rascunho)."""
    await page.locator("#second-container-expand-button").first.click()
    await page.wait_for_timeout(1500)
    alvo_data = _data_studio(quando)
    trigger = page.locator("#datepicker-trigger").first
    await trigger.click()
    await page.wait_for_timeout(1000)
    # O seletor abre com o campo de data já focado; clicar em outro input bate no backdrop.
    campo = page.locator("ytcp-date-picker tp-yt-paper-input input").last
    if await campo.count() and await campo.is_visible():
        await campo.focus()
    await page.keyboard.press("Control+A")
    await page.keyboard.type(alvo_data)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(1000)
    got_data = (await trigger.inner_text()).strip()
    if got_data != alvo_data:
        await page.screenshot(path=r"C:\ViceScale\programar_erro.png")
        raise PublishError(f"Data de programação não aplicou ({got_data!r} != {alvo_data!r})")
    hora = page.locator("#time-of-day-container input").first
    await hora.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.type(f"{quando:%H:%M}")
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(1000)
    got_hora = (await hora.input_value()).strip()
    if got_hora != f"{quando:%H:%M}":
        raise PublishError(f"Hora de programação não aplicou ({got_hora!r})")


async def _limit_banner(page) -> bool:
    try:
        txt = (await page.locator("ytcp-uploads-dialog").first.inner_text(timeout=3000)).lower()
    except Exception:  # noqa: BLE001
        return False
    return "limite diário de envios" in txt or "daily upload limit" in txt


async def _set_video_file(page, video: Path) -> None:
    """Escolhe o arquivo no diálogo de envio.

    O Playwright, conectado por CDP, trata o Chrome como remoto e recusa arquivos acima de
    50 MB ("Cannot transfer files larger than 50Mb to a browser not co-located"). Aqui o Chrome
    roda nesta mesma máquina: entregamos só o CAMINHO pelo CDP (DOM.setFileInputFiles), sem
    transferir bytes, o que dispara os mesmos eventos de uma escolha real."""
    field = page.locator("input[type='file']").first
    if video.stat().st_size <= 45 * 1024 * 1024:
        await field.set_input_files(str(video), timeout=600000)
        return
    await field.wait_for(state="attached", timeout=60000)
    client = await page.context.new_cdp_session(page)
    try:
        res = await client.send("Runtime.evaluate", {"expression": "document.querySelector(\"input[type='file']\")"})
        object_id = (res.get("result") or {}).get("objectId")
        if not object_id:
            raise PublishError("Não achei o campo de arquivo no diálogo de envio do YouTube Studio")
        await client.send("DOM.setFileInputFiles", {"files": [str(video.resolve())], "objectId": object_id})
    finally:
        await client.detach()


async def publish_youtube(video: Path, title: str, description: str, hashtags: list[str], visibility: str = "PUBLIC",
                          schedule_at: datetime | None = None) -> str:
    from playwright.async_api import async_playwright

    ensure_chrome()
    tags = " ".join(f"#{h.lstrip('#')}" for h in hashtags if h.strip())
    full_description = f"{description}\n\n{tags}".strip()

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}", timeout=60000)
        context = browser.contexts[0]
        page = await context.new_page()
        try:
            await page.goto(STUDIO_URL, wait_until="domcontentloaded", timeout=90000)
            if "accounts.google.com" in page.url:
                raise PublishError("Sessão do YouTube expirou. Rode: publicador_chrome.py --login")

            await open_upload_dialog(page)
            await _set_video_file(page, video)

            # Limite diário: o aviso só aparece DEPOIS de escolher o arquivo, no rodapé
            # do diálogo, e trava todos os cliques. Confere por ~15 s antes de seguir.
            for _ in range(15):
                if await _limit_banner(page):
                    raise PublishError(f"{LIMIT_MARK}: o YouTube bloqueou novos envios por hoje")
                if await page.locator("#title-textarea #textbox").first.is_visible():
                    await page.wait_for_timeout(1500)
                    if await _limit_banner(page):
                        raise PublishError(f"{LIMIT_MARK}: o YouTube bloqueou novos envios por hoje")
                    break
                await page.wait_for_timeout(1000)

            title_box = page.locator("#title-textarea #textbox").first
            await title_box.wait_for(state="visible", timeout=180000)
            await title_box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.type(title[:100])

            desc_box = page.locator("#description-textarea #textbox").first
            await desc_box.click()
            await page.keyboard.type(full_description[:5000])

            await page.locator("tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']").first.click()

            # Detalhes -> Elementos -> Verificações -> Visibilidade
            for _ in range(3):
                await page.locator("#next-button").first.click()
                await page.wait_for_timeout(2000)

            if schedule_at:
                await _programar(page, schedule_at.astimezone())
            else:
                await page.locator(f"tp-yt-paper-radio-button[name='{visibility}']").first.click()
            link = page.locator("ytcp-video-info a").first
            url = (await link.get_attribute("href")) if await link.count() else ""

            # Espera o envio terminar antes de "Publicar"/fechar a aba (fechar cedo cancela o upload).
            for _ in range(180):  # até 15 min
                texts = " ".join(await page.locator("ytcp-video-upload-progress").all_inner_texts())
                if not any(k in texts for k in ("Enviando", "Uploading", "%")):
                    break
                await page.wait_for_timeout(5000)
            await page.locator("#done-button").first.click()
            await page.wait_for_timeout(10000)
            return url or STUDIO_URL
        except Exception as exc:
            try:
                await page.screenshot(path=r"C:\ViceScale\publicar_erro.png")
                if LIMIT_MARK not in str(exc) and await _limit_banner(page):
                    raise PublishError(f"{LIMIT_MARK}: o YouTube bloqueou novos envios por hoje") from exc
            except PublishError:
                raise
            except Exception:  # noqa: BLE001
                pass
            raise
        finally:
            await page.close()  # fecha só a aba; o Chrome do publicador continua aberto


def fetch_video(clip_id: str, clip: dict, tmp: Path) -> Path:
    """Master local em qualidade cheia (C:\\ViceScale\\renders\\<clip>.mp4) se existir;
    senão a cópia do Supabase Storage. No modo nuvem o worker GPU envia o master para
    essa mesma pasta (PUT /masters/<clip> na API do PC), então nada muda aqui."""
    master = MASTERS / f"{clip_id}.mp4"
    if master.exists() and master.stat().st_size > 0:
        return master
    if not clip.get("output_storage_path"):
        raise PublishError("Clip ainda não foi renderizado")
    video = tmp / "video.mp4"
    download_clip(clip["output_storage_path"], video)
    return video


def run_publish(video: Path, title: str, description: str, hashtags: list[str], **kw) -> str:
    """publish_youtube com teto de tempo: nunca deixa o publicador travado."""
    async def _run():
        return await asyncio.wait_for(publish_youtube(video, title, description, hashtags, **kw), PUBLISH_TIMEOUT_S)
    try:
        return asyncio.run(_run())
    except asyncio.TimeoutError as exc:
        raise PublishError(f"Envio passou de {PUBLISH_TIMEOUT_S // 60} min e foi abortado") from exc


def _paused_until(path: Path) -> datetime | None:
    try:
        t = datetime.fromisoformat(path.read_text().strip())
        return t if t > datetime.now().astimezone() else None
    except (OSError, ValueError):
        return None


def tick() -> None:
    HEARTBEAT.write_text(datetime.now().isoformat())
    if _paused_until(LIMIT_FILE):
        return  # limite diário do YouTube: espera liberar
    try:
        last = datetime.fromisoformat(LAST_POST_FILE.read_text().strip())
        if datetime.now().astimezone() - last < timedelta(minutes=MIN_GAP_MIN):
            return
    except (OSError, ValueError):
        pass
    for post in due_posts():
        clip = post.get("viral_clips") or {}
        cr = (clip.get("retention_map") or {}).get("copyright") or {}
        if cr.get("risky") and not cr.get("music_removed"):
            continue  # re-render sem música no Editor libera
        if not claim(post["id"]):
            continue
        title = clip.get("title") or post.get("caption") or "GTA 6"
        log(f"publicando: {title!r}")
        try:
            with tempfile.TemporaryDirectory(prefix="vicescale_pub_") as tmp:
                video = fetch_video(post["clip_id"], clip, Path(tmp))
                url = run_publish(video, title, post.get("caption") or title, post.get("hashtags") or [])
            update_post(post["id"], status="published", published_url=url, error_log=None)
            LAST_POST_FILE.write_text(datetime.now().astimezone().isoformat())
            if video.parent == MASTERS:
                video.unlink(missing_ok=True)  # já está no YouTube: libera o disco
            log(f"publicado: {title!r} {url}")
        except Exception as exc:  # noqa: BLE001
            handle_failure(post["id"], str(exc) or exc.__class__.__name__)
        break  # um envio por ciclo: atrasados (ex.: depois do limite) saem espaçados


def programar_todos() -> None:
    """Envia AGORA todos os pendentes, já programados no próprio YouTube para o horário
    de cada um (o YouTube publica sozinho; não depende do PC na hora). Horário que já
    passou ou falta < 20 min: publica direto."""
    r = http.get(f"{URL}/rest/v1/scheduled_posts", params={
        "select": "*,viral_clips(output_storage_path,title,retention_map)",
        "status": "eq.pending", "platform": "eq.youtube_shorts", "order": "scheduled_for.asc"})
    r.raise_for_status()
    for post in r.json():
        clip = post.get("viral_clips") or {}
        cr = (clip.get("retention_map") or {}).get("copyright") or {}
        if (cr.get("risky") and not cr.get("music_removed")) or not claim(post["id"]):
            continue
        quando = datetime.fromisoformat(post["scheduled_for"]).astimezone()
        agendar = quando if quando > datetime.now().astimezone() + timedelta(minutes=20) else None
        title = clip.get("title") or post.get("caption") or "GTA 6"
        log(f"enviando {'programado p/ ' + f'{quando:%d/%m %H:%M}' if agendar else 'público agora'}: {title!r}")
        try:
            with tempfile.TemporaryDirectory(prefix="vicescale_pub_") as tmp:
                video = fetch_video(post["clip_id"], clip, Path(tmp))
                url = run_publish(video, title, post.get("caption") or title,
                                  post.get("hashtags") or [], schedule_at=agendar)
            nota = f"Programado no YouTube para {quando:%d/%m %H:%M}" if agendar else None
            update_post(post["id"], status="published", published_url=url, error_log=nota)
            log(f"ok: {title!r} {url}")
        except Exception as exc:  # noqa: BLE001
            update_post(post["id"], status="pending", error_log=str(exc)[:2000])
            log(f"falhou: {title!r}: {exc}")


def watchdog() -> None:
    """Rodado pela tarefa agendada do Windows a cada 10 min: se o publicador travou
    (sem batimento há mais que o teto de um envio), mata; se não está rodando, liga.
    Assim ele sobrevive a fechar o Claude, reiniciar o PC e travas."""
    pid = None
    if LOCK.exists():
        try:
            pid = int(LOCK.read_text())
        except ValueError:
            pid = None
        if pid and not pid_alive(pid):
            pid = None
    if pid:
        try:
            age = time.time() - HEARTBEAT.stat().st_mtime
        except OSError:
            age = 0
        if age <= PUBLISH_TIMEOUT_S + 10 * 60:
            return  # vivo e respondendo
        log(f"watchdog: publicador {pid} sem batimento há {int(age // 60)} min, reiniciando")
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    LOCK.unlink(missing_ok=True)
    flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_PROCESS_GROUP | NO_WINDOW
    subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve())], creationflags=flags,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    log("watchdog: publicador ligado")


if __name__ == "__main__":
    if "--login" in sys.argv:
        ensure_chrome(minimized=False)
        print("Faça login no YouTube na janela do Chrome que abriu (uma vez só).")
        sys.exit(0)
    if "--watchdog" in sys.argv:
        watchdog()
        sys.exit(0)
    if already_running():
        sys.exit(0)
    if "--teste" in sys.argv:  # --teste caminho.mp4 : envia como PRIVADO para validar o fluxo
        video = Path(sys.argv[sys.argv.index("--teste") + 1])
        print(asyncio.run(publish_youtube(video, "Teste ViceScale (pode apagar)", "Teste do publicador automático.", [], "PRIVATE")))
        sys.exit(0)
    if "--programar-todos" in sys.argv:
        programar_todos()
        sys.exit(0)
    if "--once" in sys.argv:
        tick()
        sys.exit(0)
    log("publicador iniciado")
    while True:
        try:
            tick()
        except Exception as exc:  # noqa: BLE001 - sem internet/serviço: tenta no próximo ciclo
            log(f"erro: {exc}")
        time.sleep(CHECK_EVERY_S)
