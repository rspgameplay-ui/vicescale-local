# ViceScale — abre a plataforma inteira com um clique.
# Sobe (só o que estiver parado): Docker Desktop -> containers -> ngrok ->
# frontend -> abre o navegador. Pode rodar quantas vezes quiser.

$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$NgrokUrl = "pointy-rehab-expansion.ngrok-free.dev"
$Host.UI.RawUI.WindowTitle = "ViceScale"

function Step($msg) { Write-Host "`n> $msg" -ForegroundColor Magenta }
function Ok($msg) { Write-Host "  OK  $msg" -ForegroundColor Green }
function Fail($msg) { Write-Host "  ERRO $msg" -ForegroundColor Red; Read-Host "`nAperte ENTER para fechar"; exit 1 }

function Wait-Until([scriptblock]$Test, [int]$Seconds, [string]$What) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Test) { return $true }
        Start-Sleep -Seconds 3
        Write-Host "." -NoNewline -ForegroundColor DarkGray
    }
    Write-Host ""
    return $false
}

function Test-Http($url) {
    try { (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 5 -Headers @{ "ngrok-skip-browser-warning" = "true" }).StatusCode -eq 200 } catch { $false }
}

Write-Host "  V I C E S C A L E   L O C A L" -ForegroundColor Magenta

# 1. Docker
Step "Docker"
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    $up = Wait-Until { docker info *> $null; $LASTEXITCODE -eq 0 } 240 "Docker"
    if (-not $up) { Fail "Docker não iniciou. Abra o Docker Desktop manualmente e rode de novo." }
}
Ok "Docker rodando"

# 2. Containers (Redis, Ollama, Worker)
Step "Serviços locais (Redis, IA, Worker)"
Push-Location $Root
# Respeita o modo escolhido em C:\ViceScale\modo.txt ("nuvem" usa o compose da GPU na AWS; o resto = local).
$modo = (Get-Content "C:\ViceScale\modo.txt" -ErrorAction SilentlyContinue | Select-Object -First 1)
$compose = if ($modo -eq "nuvem") { "docker-compose.cloud.yml" } else { "docker-compose.yml" }
docker compose -f $compose up -d 2>&1 | Out-Null
Pop-Location
if (-not (Wait-Until { Test-Http "http://127.0.0.1:8000/health" } 120 "worker")) {
    Fail "Worker não respondeu. Veja: docker logs vicescale_media_worker_api"
}
Ok "Worker online"

# 3. Túnel ngrok (Supabase na nuvem -> worker local)
Step "Túnel ngrok"
if (-not (Test-Http "https://$NgrokUrl/health")) {
    Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Process ngrok -ArgumentList "http", "8000", "--url=$NgrokUrl" -WindowStyle Minimized
    if (-not (Wait-Until { Test-Http "https://$NgrokUrl/health" } 45 "ngrok")) {
        Fail "ngrok não conectou. Rode 'ngrok http 8000 --url=$NgrokUrl' e veja o erro."
    }
}
Ok "https://$NgrokUrl"

# 4. Frontend
Step "Painel (frontend)"
if (-not (Test-Http "http://127.0.0.1:3000/api/health")) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$Root\iniciar-frontend.ps1`"" -WindowStyle Minimized
    if (-not (Wait-Until { Test-Http "http://127.0.0.1:3000/api/health" } 180 "frontend")) {
        Fail "Frontend não subiu. Abra a janela minimizada 'iniciar-frontend' para ver o erro."
    }
}
Ok "http://localhost:3000"

# 5. Agendador automático (5 por dia): todo corte pronto ganha horário sozinho.
Step "Agendador automático"
$agPy = "C:\ViceScale\mcp-venv\Scripts\python.exe"
$agScript = "C:\ViceScale\agendar_automatico.py"
if ((Test-Path $agPy) -and (Test-Path $agScript)) {
    Start-Process -WindowStyle Hidden -FilePath $agPy -ArgumentList "`"$agScript`"" -RedirectStandardOutput "C:\ViceScale\agendador.log"
    Ok "10 posts por dia (10h-22h)"
} else {
    Write-Host "  (agendador não instalado - pulando)" -ForegroundColor DarkGray
}

Step "Publicador automático (Chrome)"
$pubScript = "C:\ViceScale\publicador_chrome.py"
Copy-Item (Join-Path $PSScriptRoot "scripts\publicador_chrome.py") $pubScript -Force
if (Test-Path $agPy) {
    Start-Process -WindowStyle Hidden -FilePath $agPy -ArgumentList "`"$pubScript`"" -RedirectStandardOutput "C:\ViceScale\publicador.log"
    Ok "posta no YouTube na hora agendada (Chrome do publicador)"
}

Start-Process "http://localhost:3000"
Write-Host "`nTudo pronto! Pode fechar esta janela (os serviços continuam rodando)." -ForegroundColor Green
Start-Sleep -Seconds 6
