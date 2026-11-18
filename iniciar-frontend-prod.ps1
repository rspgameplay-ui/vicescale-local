# Frontend (Next.js) em modo PRODUÇÃO, sem janela e sem sincronização contínua.
# Usado pelo modo sem cliques (vicescale-silencioso.ps1). Para desenvolver o painel,
# continue usando iniciar-frontend.ps1 (modo dev com sincronização a cada 3 s).
#
# O código mora no Google Drive (H:), que corrompe node_modules; roda do espelho
# C:\ViceScale\web. Se o H: ainda não montou (logo após ligar o PC), usa o espelho
# que já existe. Só recompila quando o código mudou desde o último build.
param([string]$Repo = "")

$ErrorActionPreference = "Stop"
$dst = "C:\ViceScale\web"
$log = "C:\ViceScale\frontend.log"
function Log($m) { "$(Get-Date -Format s) $m" | Add-Content $log }

if (-not $Repo) { $Repo = Get-Content "C:\ViceScale\repo.txt" -ErrorAction SilentlyContinue }
$src = if ($Repo) { Join-Path $Repo "apps\web" } else { "" }

New-Item -ItemType Directory -Force $dst | Out-Null
if ($src -and (Test-Path $src)) {
    robocopy $src $dst /MIR /XD node_modules .next /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
    Log "código sincronizado de $src"
} else {
    Log "repositório indisponível (H: ainda não montou?): usando o espelho existente"
}
if (-not (Test-Path "$dst\package.json")) { Log "ERRO: sem espelho em $dst e sem repositório"; exit 1 }

Push-Location $dst
try {
    if (-not (Test-Path "node_modules\next\package.json")) {
        Log "npm install (primeira vez)"
        npm install --no-audit --no-fund *>> $log
        if ($LASTEXITCODE -ne 0) { Log "ERRO: npm install falhou"; exit 1 }
    }

    # Recompila se não há build ou se algo mudou depois dele (inclui .env.local: o Next embute as NEXT_PUBLIC_*).
    $buildId = Get-Item ".next\BUILD_ID" -ErrorAction SilentlyContinue
    $stale = $true
    if ($buildId) {
        $newer = Get-ChildItem -Recurse -File -Path "src", "public" -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -gt $buildId.LastWriteTime } | Select-Object -First 1
        $cfg = Get-ChildItem -File -Path ".env.local", "package.json", "next.config.mjs", "tailwind.config.ts", "postcss.config.mjs" -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -gt $buildId.LastWriteTime } | Select-Object -First 1
        $stale = [bool]($newer -or $cfg)
    }
    $built = -not $stale
    if ($stale) {
        Log "npm run build"
        # Com $ErrorActionPreference=Stop, o stderr do npm vira exceção e o script morria
        # sem chegar ao plano B (modo dev): relaxa só durante o build.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        npm run build *>> $log
        $built = ($LASTEXITCODE -eq 0)
        $ErrorActionPreference = $prevEap
        if (-not $built) { Log "AVISO: build de produção falhou (veja acima); caindo para o modo dev" }
    }

    if ($built) {
        Log "iniciando (produção) em http://localhost:3000"
        $ErrorActionPreference = "Continue"
        npm run start -- -p 3000 *>> $log
    } else {
        # Plano B: o modo dev (o mesmo de iniciar-frontend.ps1) tolera o que o build recusa,
        # por exemplo o download das fontes do Google em `next/font`. Mantém o espelho sincronizado.
        $sync = $null
        if ($src -and (Test-Path $src)) {
            $sync = Start-Job -ScriptBlock {
                param($s, $d)
                while ($true) {
                    robocopy $s $d /MIR /XD node_modules .next /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
                    Start-Sleep -Seconds 3
                }
            } -ArgumentList $src, $dst
        }
        Log "iniciando (dev) em http://localhost:3000"
        $ErrorActionPreference = "Continue"
        try { npm run dev *>> $log }
        finally { if ($sync) { Stop-Job $sync -ErrorAction SilentlyContinue; Remove-Job $sync -Force -ErrorAction SilentlyContinue } }
    }
} finally {
    Pop-Location
}
