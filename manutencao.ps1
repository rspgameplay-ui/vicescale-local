# Manutenção de disco do ViceScale.
#
# 1. Remove imagens Docker antigas e cache de build (sobra de rebuilds).
# 2. Apaga arquivos temporários de jobs com mais de 24h (vídeos baixados,
#    renders intermediários). Clipes prontos ficam no Supabase: nada se perde.
# 3. Compacta o disco virtual do Docker, devolvendo ao Windows o espaço
#    liberado (o arquivo .vhdx só cresce sozinho, nunca encolhe).
#
# O Docker fica parado por alguns minutos no passo 3. Não rode com clipes
# sendo gerados. Ao final, os serviços sobem de novo sozinhos.
#
# Uso: clique com o botão direito > "Executar com o PowerShell"
#      (ele pede permissão de administrador, necessária para compactar).

param([switch]$SemCompactar)

$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$Vhdx = "$env:LOCALAPPDATA\Docker\wsl\disk\docker_data.vhdx"

# Reabre como administrador se necessário (diskpart exige).
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $SemCompactar) {
    Start-Process powershell -Verb RunAs -ArgumentList "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`""
    exit
}

function Step($m) { Write-Host "`n> $m" -ForegroundColor Magenta }
function FreeGB { [math]::Round((Get-PSDrive C).Free / 1GB, 1) }

$antes = FreeGB
Write-Host "Espaço livre no C: antes: $antes GB" -ForegroundColor Cyan

Step "Verificando se há clipes sendo gerados"
$ativos = docker exec vicescale_media_worker_celery celery -A celery_app inspect active 2>$null | Out-String
if ($ativos -match "'id':") {
    Write-Host "  Há um job em andamento. Rode de novo quando ele terminar." -ForegroundColor Yellow
    Read-Host "`nAperte ENTER para fechar"; exit 1
}

Step "Limpando imagens antigas e cache de build"
docker image prune -f | Select-Object -Last 1
docker builder prune -f | Select-Object -Last 1

Step "Apagando arquivos temporários de jobs com mais de 24h"
docker exec vicescale_media_worker_celery python -c "from tasks import cleanup_temp_files; print(cleanup_temp_files(24))" 2>$null | Select-Object -Last 1

if ($SemCompactar) {
    Write-Host "`nPronto (sem compactar). Livre agora: $(FreeGB) GB" -ForegroundColor Green
    exit 0
}

if (-not (Test-Path $Vhdx)) {
    Write-Host "Disco do Docker não encontrado em $Vhdx — pulando compactação." -ForegroundColor Yellow
} else {
    Step "Liberando blocos vazios dentro do Docker (fstrim)"
    wsl -d docker-desktop -u root fstrim -av 2>$null | Select-Object -Last 2

    Step "Parando Docker Desktop e WSL"
    Get-Process "Docker Desktop", "com.docker.backend", "com.docker.build" -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Seconds 5
    wsl --shutdown
    Start-Sleep -Seconds 5

    $tam = [math]::Round((Get-Item $Vhdx).Length / 1GB, 1)
    Step "Compactando disco do Docker ($tam GB) — pode levar alguns minutos"
    $script = @"
select vdisk file="$Vhdx"
attach vdisk readonly
compact vdisk
detach vdisk
"@
    $tmp = Join-Path $env:TEMP "vicescale_compact.txt"
    Set-Content -Path $tmp -Value $script -Encoding ascii
    diskpart /s $tmp | Select-Object -Last 3
    Remove-Item $tmp -ErrorAction SilentlyContinue
    Write-Host "  Disco do Docker agora: $([math]::Round((Get-Item $Vhdx).Length / 1GB, 1)) GB" -ForegroundColor Green

    Step "Religando Docker e serviços"
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 5
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { break }
    }
    Push-Location $Root
    docker compose up -d 2>&1 | Out-Null
    Pop-Location
}

$depois = FreeGB
Write-Host "`nPronto! Livre no C: $antes GB -> $depois GB (+$([math]::Round($depois - $antes, 1)) GB)" -ForegroundColor Green
Read-Host "Aperte ENTER para fechar"
