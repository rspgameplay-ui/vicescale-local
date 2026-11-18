# Prepara este PC para o Yan usar o painel do ViceScale de forma remota (via Tailscale).
# Rode UMA vez, como Administrador:
#   powershell -ExecutionPolicy Bypass -File .\compartilhar-acesso.ps1
#
# O que faz:
#   1. Confere se o Tailscale esta instalado e conectado (se nao, pede o login).
#   2. Cria a regra do Firewall do Windows liberando SO a porta 3000 (painel),
#      e SO para a rede do Tailscale (100.64.0.0/10). Nada fica aberto na internet.
#   3. Confere se o painel responde e imprime o endereco que o Yan deve abrir.
# Desfazer: .\compartilhar-acesso.ps1 -Remover
param([switch]$Remover)

$ErrorActionPreference = "Stop"
$regra = "ViceScale painel (Tailscale)"
$ts = "C:\Program Files\Tailscale\tailscale.exe"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Host "Abra o PowerShell como Administrador e rode de novo." -ForegroundColor Red; exit 1 }

if ($Remover) {
    Get-NetFirewallRule -DisplayName $regra -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Regra de firewall removida." -ForegroundColor Green
    exit 0
}

if (-not (Test-Path $ts)) {
    Write-Host "Tailscale nao esta instalado. Instale em https://tailscale.com/download/windows e rode de novo." -ForegroundColor Red
    exit 1
}

# 1. Tailscale conectado?
$ip = (& $ts ip -4 2>$null | Select-Object -First 1)
if (-not $ip) {
    Write-Host "Tailscale desconectado. Vou abrir o login: entre com a conta dona da rede (tailnet)." -ForegroundColor Yellow
    & $ts up
    $ip = (& $ts ip -4 2>$null | Select-Object -First 1)
    if (-not $ip) { Write-Host "Ainda sem IP do Tailscale. Termine o login e rode de novo." -ForegroundColor Red; exit 1 }
}

# 2. Firewall: so a porta 3000, so a faixa do Tailscale, so no perfil que o Tailscale usa
Get-NetFirewallRule -DisplayName $regra -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $regra -Direction Inbound -Action Allow -Protocol TCP -LocalPort 3000 `
    -RemoteAddress "100.64.0.0/10" -Profile Any | Out-Null
Write-Host "Firewall: porta 3000 liberada somente para o Tailscale." -ForegroundColor Green

# 3. Painel no ar?
try {
    $r = Invoke-WebRequest "http://127.0.0.1:3000/api/health" -UseBasicParsing -TimeoutSec 8
    Write-Host "Painel respondendo (HTTP $($r.StatusCode))." -ForegroundColor Green
} catch {
    Write-Host "AVISO: o painel nao respondeu em 127.0.0.1:3000. Abra o ViceScale antes de o Yan entrar." -ForegroundColor Yellow
}

$nome = ((& $ts status --json | ConvertFrom-Json).Self.DNSName).TrimEnd(".")
Write-Host ""
Write-Host "Pronto. O Yan abre no navegador:" -ForegroundColor Magenta
Write-Host "   http://$ip`:3000"
if ($nome) { Write-Host "   http://$($nome):3000   (se o MagicDNS estiver ligado)" }
Write-Host ""
Write-Host "Falta so convidar o Yan e travar as permissoes: veja docs/ACESSO-REMOTO.md" -ForegroundColor Cyan
