# Atualiza o Media Worker depois de mudar o código Python.
#
# 1. Copia services/media-worker do Google Drive (H:) para C:\ViceScale\build
#    (o Docker lê o Drive muito devagar e às vezes com arquivos desatualizados).
# 2. Reconstrói a imagem e recria os containers do worker.
# 3. Remove as imagens antigas para o disco não encher.
#
# Uso: powershell -ExecutionPolicy Bypass -File ".\rebuild-worker.ps1"

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Src = Join-Path $Root "services\media-worker"
$Dst = "C:\ViceScale\build\media-worker"

Write-Host "> Sincronizando código para $Dst" -ForegroundColor Magenta
New-Item -ItemType Directory -Force $Dst | Out-Null
robocopy $Src $Dst /MIR /XD __pycache__ browser_sessions .venv venv /XF *.pyc /NFL /NDL /NJH /NJS /NP /R:2 /W:2 | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Falha ao copiar o código (robocopy $LASTEXITCODE)" }

Write-Host "> Reconstruindo o worker" -ForegroundColor Magenta
Push-Location $Root
docker compose up -d --build media-worker-api media-worker-celery
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { throw "Build falhou (código $code)" }

Write-Host "> Limpando imagens antigas" -ForegroundColor Magenta
docker image prune -f | Select-Object -Last 1
docker builder prune -f --keep-storage 8GB | Select-Object -Last 1

Write-Host "Worker atualizado." -ForegroundColor Green
