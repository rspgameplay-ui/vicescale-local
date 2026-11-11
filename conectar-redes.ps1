# Conecta suas contas do TikTok e do YouTube Shorts ao ViceScale (uma vez só).
# Abre o navegador na tela de login de cada rede; faça login e volte aqui
# para apertar ENTER. A sessão fica salva em C:\ViceScale\browser_sessions.
#
# Uso: powershell -ExecutionPolicy Bypass -File ".\conectar-redes.ps1"
#      Outra conta do YouTube: ... -File ".\conectar-redes.ps1" -Conta canal2

# Várias contas: informe o nome da conta, ex.: -Conta canal2
param([string[]]$Redes = @("youtube_shorts"), [string]$Conta = "")  # TikTok desativado por enquanto

$py = "C:\ViceScale\mcp-venv\Scripts\python.exe"
$script = Join-Path $PSScriptRoot "services\media-worker\scripts\login_social.py"

if (-not (Test-Path $py)) {
    Write-Host "Preparando o ambiente (só na primeira vez)..." -ForegroundColor Magenta
    python -m venv C:\ViceScale\mcp-venv
    & $py -m pip install -q playwright
    & $py -m playwright install chromium
}

foreach ($rede in $Redes) {
    Write-Host "`n=== Conectando $rede ===" -ForegroundColor Magenta
    if ($Conta) { & $py $script $rede $Conta } else { & $py $script $rede }
}
Write-Host "`nContas conectadas! Já pode agendar em Publicações." -ForegroundColor Green
