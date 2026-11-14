# ViceScale sem cliques: roda sozinho no login do Windows, sem janelas.
# Instalado por instalar-sem-cliques.ps1 (cópia em C:\ViceScale\vicescale-silencioso.ps1).
#
# Garante, só o que estiver parado: Docker -> containers -> túnel ngrok -> painel ->
# agendador -> publicador. Idempotente; log em C:\ViceScale\silencioso.log.
# Não abre navegador: use o atalho "ViceScale" da área de trabalho.
param([string]$NgrokUrl = "pointy-rehab-expansion.ngrok-free.dev")

$ErrorActionPreference = "Continue"
$Base = "C:\ViceScale"
$Log = "$Base\silencioso.log"
function Log($m) { "$(Get-Date -Format s) $m" | Add-Content $Log }

function Wait-Until([scriptblock]$Test, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Test) { return $true }
        Start-Sleep -Seconds 4
    }
    return $false
}
function Test-Http($url) {
    try { (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 5 -Headers @{ "ngrok-skip-browser-warning" = "true" }).StatusCode -eq 200 } catch { $false }
}

# O log não cresce para sempre.
if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 1MB) { Move-Item $Log "$Log.old" -Force }
Log "==== login: iniciando ===="

$modo = (Get-Content "$Base\modo.txt" -ErrorAction SilentlyContinue | Select-Object -First 1)
if ($modo -ne "nuvem") { $modo = "local" }
$repo = Get-Content "$Base\repo.txt" -ErrorAction SilentlyContinue | Select-Object -First 1
$compose = if ($modo -eq "nuvem") { "docker-compose.cloud.yml" } else { "docker-compose.yml" }
Log "modo=$modo repo=$repo"

# 1. Docker Desktop
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe" -WindowStyle Hidden
    if (-not (Wait-Until { docker info *> $null; $LASTEXITCODE -eq 0 } 300)) { Log "ERRO: Docker não iniciou em 5 min"; exit 1 }
}
Log "docker ok"

# 2. Containers. Têm restart: unless-stopped, então normalmente já voltaram sozinhos;
#    o compose só roda se o worker não existir/estiver parado e o repositório (H:) estiver acessível.
$running = docker ps --filter "name=vicescale_media_worker_api" --filter "status=running" -q
if (-not $running) {
    if ($repo -and (Test-Path (Join-Path $repo $compose))) {
        Push-Location $repo
        docker compose -f $compose up -d *>> $Log
        Pop-Location
        Log "compose $compose executado"
    } else {
        Log "AVISO: worker parado e repositório inacessível; tente 'Abrir ViceScale.bat' quando o H: montar"
    }
}
if (Wait-Until { Test-Http "http://127.0.0.1:8000/health" } 180) { Log "worker online" } else { Log "AVISO: worker não respondeu em /health" }

# 3. Túnel ngrok: normalmente é o serviço do Windows; se não estiver no ar, sobe escondido.
if (-not (Test-Http "https://$NgrokUrl/health")) {
    Start-Sleep -Seconds 20   # o serviço pode estar acabando de conectar
}
if (-not (Test-Http "https://$NgrokUrl/health")) {
    if (Get-Command ngrok -ErrorAction SilentlyContinue) {
        Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Process ngrok -ArgumentList "http", "8000", "--url=$NgrokUrl" -WindowStyle Hidden
        if (Wait-Until { Test-Http "https://$NgrokUrl/health" } 60) { Log "ngrok (processo) online" } else { Log "AVISO: ngrok não conectou" }
    } else { Log "AVISO: ngrok não encontrado" }
} else { Log "ngrok online" }

# 4. Painel (Next.js em produção)
if (-not (Test-Http "http://127.0.0.1:3000/api/health")) {
    Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Base\iniciar-frontend-prod.ps1`""
    if (Wait-Until { Test-Http "http://127.0.0.1:3000/api/health" } 300) { Log "painel online" } else { Log "AVISO: painel não subiu (veja frontend.log)" }
} else { Log "painel já estava online" }

# 5. Agendador e publicador: cada um tem trava própria (uma instância só), então é seguro tentar.
$py = "$Base\mcp-venv\Scripts\python.exe"
if (Test-Path $py) {
    foreach ($s in @(@("agendar_automatico.py", "agendador.log"), @("publicador_chrome.py", "publicador.log"))) {
        $script = "$Base\$($s[0])"
        if (Test-Path $script) {
            Start-Process -WindowStyle Hidden -FilePath $py -ArgumentList "`"$script`"" -RedirectStandardOutput "$Base\$($s[1])"
            Log "$($s[0]) iniciado"
        }
    }
} else { Log "AVISO: $py não existe; agendador/publicador não iniciados" }

Log "==== pronto ===="
