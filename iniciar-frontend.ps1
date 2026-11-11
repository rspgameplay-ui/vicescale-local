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
