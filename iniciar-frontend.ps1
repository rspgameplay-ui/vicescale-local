# Inicia o frontend (Next.js) a partir do código no Google Drive.
#
# Por quê: o Google Drive (H:) corrompe o node_modules (dezenas de milhares
# de arquivos) e não aceita atalhos de pasta. O código continua morando no
# H:, mas roda de um espelho local em C:\ViceScale\web, sincronizado a cada
# 3 segundos enquanto este script estiver aberto.
#
# Uso:  powershell -ExecutionPolicy Bypass -File ".\iniciar-frontend.ps1"

$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "apps\web"
$dst = "C:\ViceScale\web"
$robocopyArgs = @("/MIR", "/XD", "node_modules", ".next", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/R:1", "/W:1")

# Fora do Google Drive não há o que espelhar: roda direto da pasta do repositório
# (sem cópia em C:\ViceScale\web e sem o robocopy a cada 3s). VICESCALE_NO_MIRROR=1/0 força.
$onDrive = $PSScriptRoot -match '(?i)\\(Meu Drive|My Drive|Google Drive|Drives compartilhados|Shared drives)(\\|$)'
$useMirror = if ($env:VICESCALE_NO_MIRROR -eq "1") { $false } elseif ($env:VICESCALE_NO_MIRROR -eq "0") { $true } else { $onDrive }
if (-not $useMirror) {
    Push-Location $src
    try {
        if (-not (Test-Path "node_modules\next\package.json")) {
            Write-Host "Instalando dependências (só na primeira vez, ~1 min)..." -ForegroundColor Magenta
            npm install --no-audit --no-fund
        }
        Write-Host "Frontend em http://localhost:3000 (rodando direto de $src). Ctrl+C para parar." -ForegroundColor Green
        npm run dev
    }
    finally { Pop-Location }
    exit $LASTEXITCODE
}

New-Item -ItemType Directory -Force $dst | Out-Null
Write-Host "Sincronizando código de $src para $dst..." -ForegroundColor Magenta
robocopy $src $dst @robocopyArgs | Out-Null

if (-not (Test-Path "$dst\node_modules\next\package.json")) {
    Write-Host "Instalando dependências localmente (só na primeira vez, ~1 min)..." -ForegroundColor Magenta
    Push-Location $dst
    npm install --no-audit --no-fund
    Pop-Location
}

$sync = Start-Job -ScriptBlock {
    param($s, $d, $a)
    while ($true) {
        robocopy $s $d @a | Out-Null
        Start-Sleep -Seconds 3
    }
} -ArgumentList $src, $dst, $robocopyArgs

Write-Host "Frontend em http://localhost:3000 (alterações no H: sincronizam em ~3s). Ctrl+C para parar." -ForegroundColor Green
try {
    Push-Location $dst
    npm run dev
}
finally {
    Stop-Job $sync -ErrorAction SilentlyContinue
    Remove-Job $sync -Force -ErrorAction SilentlyContinue
    Pop-Location
}
