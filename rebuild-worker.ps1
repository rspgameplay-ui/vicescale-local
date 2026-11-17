# Atualiza o Media Worker depois de mudar o código Python.
#
# 1. Copia services/media-worker do Google Drive (H:) para C:\ViceScale\build
#    (o Docker lê o Drive muito devagar e às vezes com arquivos desatualizados).
# 2. O código é montado nos containers por volume (docker-compose*.yml), então
#    mudança só de Python = reiniciar os containers (segundos).
# 3. A imagem só é reconstruída quando as dependências ou a Dockerfile mudam, ou com
#    -Force. O cache do pip é preservado entre builds.
#
# Modo local (padrão, RTX no PC):  .\rebuild-worker.ps1 [-Force]
# Modo nuvem (controle no PC + GPU na AWS):  .\rebuild-worker.ps1 -Nuvem [-Force]
#   (imagem leve vicescale-control + autoscaler; sincroniza também services\autoscaler)
#
# Uso: powershell -ExecutionPolicy Bypass -File ".\rebuild-worker.ps1" [-Nuvem] [-Force]
param([switch]$Force, [switch]$Nuvem)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Src = Join-Path $Root "services\media-worker"
$Dst = "C:\ViceScale\build\media-worker"

if ($Nuvem) {
    $ComposeFile = "docker-compose.cloud.yml"
    $Dockerfile = "Dockerfile.control"
    $Requirements = "requirements.control.txt"
    $Image = "vicescale-control:latest"
    $HashFile = "C:\ViceScale\build\deps-control.sha256"
    $BuildServices = @("media-worker-api", "media-worker-celery", "autoscaler")
    $CodeServices = @("media-worker-api", "media-worker-celery")
    $Containers = @("vicescale_media_worker_api", "vicescale_media_worker_celery")
} else {
    $ComposeFile = "docker-compose.yml"
    $Dockerfile = "Dockerfile"
    $Requirements = "requirements.txt"
    $Image = "vicescale-media-worker:latest"
    $HashFile = "C:\ViceScale\build\deps.sha256"
    $BuildServices = @("media-worker-api", "media-worker-celery")
    $CodeServices = $BuildServices
    $Containers = @("vicescale_media_worker_api", "vicescale_media_worker_celery")
}

# O espelho em C:\ViceScale\build só existe por causa do Google Drive. Com o repositório
# num disco local (ex.: C:\dev\vicescale) o Docker lê a pasta direto: sem robocopy, sem
# cópia duplicada. VICESCALE_NO_MIRROR=1 força esse modo; VICESCALE_NO_MIRROR=0 força o espelho.
$OnDrive = $Root -match '(?i)\\(Meu Drive|My Drive|Google Drive|Drives compartilhados|Shared drives)(\\|$)'
$UseMirror = if ($env:VICESCALE_NO_MIRROR -eq "1") { $false } elseif ($env:VICESCALE_NO_MIRROR -eq "0") { $true } else { $OnDrive }
New-Item -ItemType Directory -Force (Split-Path $HashFile) | Out-Null

if ($UseMirror) {
    Write-Host "> Sincronizando código para $Dst" -ForegroundColor Magenta
    New-Item -ItemType Directory -Force $Dst | Out-Null
    robocopy $Src $Dst /MIR /XD __pycache__ browser_sessions .venv venv tests .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS /NP /R:2 /W:2 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Falha ao copiar o código (robocopy $LASTEXITCODE)" }
} else {
    $Dst = $Src
    # Os docker-compose*.yml leem esta variável (padrão: C:/ViceScale/build/media-worker).
    $env:VICESCALE_WORKER_DIR = ($Src -replace '\\', '/')
    Write-Host "> Repositório em disco local: usando $Src direto (sem espelho)" -ForegroundColor Magenta
    Write-Host "  Para os outros atalhos (ViceScale.ps1) usarem a mesma pasta, ponha no .env da raiz:" -ForegroundColor DarkGray
    Write-Host "  VICESCALE_WORKER_DIR=$($env:VICESCALE_WORKER_DIR)" -ForegroundColor DarkGray
}

if ($Nuvem -and $UseMirror) {
    $AsDst = "C:\ViceScale\build\autoscaler"
    New-Item -ItemType Directory -Force $AsDst | Out-Null
    robocopy (Join-Path $Root "services\autoscaler") $AsDst /MIR /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP /R:2 /W:2 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Falha ao copiar o autoscaler (robocopy $LASTEXITCODE)" }
} elseif ($Nuvem) {
    $env:VICESCALE_AUTOSCALER_DIR = ((Join-Path $Root "services\autoscaler") -replace '\\', '/')
}

$depsHash = (Get-FileHash -Algorithm SHA256 -InputStream ([IO.MemoryStream]::new(
    [Text.Encoding]::UTF8.GetBytes(
        (Get-Content "$Dst\$Requirements" -Raw) + (Get-Content "$Dst\$Dockerfile" -Raw))))).Hash
$oldHash = if (Test-Path $HashFile) { (Get-Content $HashFile -Raw).Trim() } else { "" }
$imageExists = [bool](docker images -q $Image)

Push-Location $Root
try {
    if ($Force -or -not $imageExists -or $depsHash -ne $oldHash) {
        Write-Host "> Dependências mudaram: reconstruindo a imagem" -ForegroundColor Magenta
        docker compose -f $ComposeFile up -d --build @BuildServices
        if ($LASTEXITCODE -ne 0) { throw "Build falhou (código $LASTEXITCODE)" }
        Set-Content $HashFile $depsHash -Encoding ascii

        Write-Host "> Limpando imagens antigas (mantém o cache do pip)" -ForegroundColor Magenta
        docker image prune -f | Select-Object -Last 1
        # Sem tocar nos cache mounts (pip): é o que evita rebaixar ~10 GB no próximo build.
        docker builder prune -f --filter "type!=exec.cachemount" --keep-storage 6GB | Select-Object -Last 1
    } else {
        Write-Host "> Só código mudou: reiniciando os containers" -ForegroundColor Magenta
        docker compose -f $ComposeFile up -d @CodeServices | Out-Null
        docker restart @Containers | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Falha ao reiniciar os containers" }
    }
} finally { Pop-Location }

Write-Host "Worker atualizado." -ForegroundColor Green
