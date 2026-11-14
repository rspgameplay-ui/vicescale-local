# Instala o ViceScale "sem cliques": depois disto, ligar o notebook já deixa tudo de pé.
#
#   Rode UMA vez, como Administrador (botão direito no PowerShell > Executar como administrador):
#     powershell -ExecutionPolicy Bypass -File ".\instalar-sem-cliques.ps1" [-Modo local|nuvem]
#
# O que faz (nada é apagado; dá para desfazer com -Desinstalar):
#   1. Copia os scripts silenciosos para C:\ViceScale e guarda o caminho do repositório.
#   2. Cria a tarefa agendada "ViceScale" (no login, oculta) que sobe tudo.
#   3. Instala o ngrok como serviço do Windows (sem janela), usando o authtoken que você já tem.
#   4. Ajusta o Docker Desktop para abrir com o Windows, sem abrir o painel (com backup).
#   5. Cria na área de trabalho o atalho "ViceScale" (abre o painel) e "ViceScale (consertar)".
param(
    [ValidateSet("local", "nuvem")][string]$Modo = "local",
    [string]$NgrokUrl = "pointy-rehab-expansion.ngrok-free.dev",
    # De onde copiar os scripts (padrão: a pasta deste script). Use quando o processo elevado
    # não enxerga o Google Drive (H:): copie os arquivos para uma pasta local e aponte para ela.
    [string]$Repo = $PSScriptRoot,
    # Caminho REAL do repositório gravado em repo.txt (padrão: igual a -Repo).
    [string]$RepoPath = "",
    [switch]$Desinstalar
)

$ErrorActionPreference = "Stop"
$RepoReal = if ($RepoPath) { $RepoPath } else { $Repo }
$Base = "C:\ViceScale"
$Task = "ViceScale"
$Desktop = [Environment]::GetFolderPath("Desktop")

function Step($m) { Write-Host "`n> $m" -ForegroundColor Magenta }
function Ok($m) { Write-Host "  OK  $m" -ForegroundColor Green }
function Warn($m) { Write-Host "  AVISO  $m" -ForegroundColor Yellow }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Host "Rode este script como Administrador." -ForegroundColor Red; exit 1 }

if ($Desinstalar) {
    Step "Desinstalando"
    Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
    if (Get-Command ngrok -ErrorAction SilentlyContinue) {
        ngrok service stop *> $null
        ngrok service uninstall *> $null
    }
    Remove-Item "$Desktop\ViceScale.url", "$Desktop\ViceScale (consertar).lnk" -ErrorAction SilentlyContinue
    Ok "tarefa, serviço ngrok e atalhos removidos (os arquivos em $Base ficam)"
    exit 0
}

# 1. Scripts + caminho do repositório + modo
Step "Copiando scripts para $Base"
New-Item -ItemType Directory -Force $Base | Out-Null
foreach ($f in @("vicescale-silencioso.ps1", "iniciar-frontend-prod.ps1")) {
    Copy-Item (Join-Path $Repo $f) "$Base\$f" -Force
}
foreach ($f in @("agendar_automatico.py", "publicador_chrome.py")) {
    $p = Join-Path $Repo "scripts\$f"
    if (Test-Path $p) { Copy-Item $p "$Base\$f" -Force }
}
Set-Content "$Base\repo.txt" $RepoReal -Encoding ascii
Set-Content "$Base\modo.txt" $Modo -Encoding ascii
Ok "modo=$Modo, repositório=$RepoReal"

# 2. Tarefa agendada no login (oculta, sem limite de tempo)
Step "Tarefa agendada '$Task' (no login)"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Base\vicescale-silencioso.ps1`" -NgrokUrl $NgrokUrl"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Ok "roda no próximo login (ou agora: Start-ScheduledTask $Task)"

# 3. ngrok como serviço do Windows
Step "ngrok como serviço"
$ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
$userCfg = @("$env:LOCALAPPDATA\ngrok\ngrok.yml", "$env:USERPROFILE\.ngrok2\ngrok.yml") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $ngrok) {
    Warn "ngrok não encontrado no PATH: pulei. O script silencioso ainda sobe o ngrok escondido como plano B."
} elseif ($ngrok.Source -match "WindowsApps") {
    # A versão da Microsoft Store (MSIX) guarda a config num caminho isolado e roda por alias:
    # o serviço do Windows (conta SYSTEM) não consegue usá-la. O plano B cobre: o script
    # silencioso do login sobe o ngrok escondido e confere o túnel.
    Warn "ngrok é a versão da Microsoft Store: não instalo como serviço. O script do login inicia o ngrok oculto (plano B)."
} elseif (-not $userCfg) {
    Warn "não achei seu ngrok.yml (authtoken): rode 'ngrok config add-authtoken ...' e este instalador de novo."
} else {
    $m = [regex]::Match((Get-Content $userCfg -Raw), "(?m)^\s*authtoken:\s*(\S+)")
    if (-not $m.Success) {
        Warn "authtoken não encontrado em ${userCfg}: pulei o serviço."
    } else {
        $svcCfg = "$Base\ngrok-service.yml"
        @"
version: 3
agent:
  authtoken: $($m.Groups[1].Value)
endpoints:
  - name: vicescale
    url: https://$NgrokUrl
    upstream:
      url: 8000
"@ | Set-Content $svcCfg -Encoding ascii
        # Só o seu usuário e os administradores leem o arquivo (contém o authtoken).
        icacls $svcCfg /inheritance:r /grant:r "${env:USERNAME}:(R,W)" "Administrators:(F)" "SYSTEM:(F)" | Out-Null
        Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
        ngrok service stop *> $null
        ngrok service uninstall *> $null
        ngrok service install --config $svcCfg
        if ($LASTEXITCODE -eq 0) {
            ngrok service start
            Ok "serviço ngrok instalado (https://$NgrokUrl -> localhost:8000)"
        } else {
            Warn "ngrok service install falhou; o script silencioso usa o plano B (ngrok escondido)."
        }
    }
}

# 4. Docker Desktop: abre com o Windows, sem o painel
Step "Docker Desktop (abrir com o Windows, sem o painel)"
$dockerCfg = @("$env:APPDATA\Docker\settings-store.json", "$env:APPDATA\Docker\settings.json") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $dockerCfg) {
    Warn "settings do Docker não encontrados: no Docker Desktop, em Settings > General, marque 'Start Docker Desktop when you sign in' e desmarque 'Open Docker Dashboard when Docker Desktop starts'."
} else {
    if (Get-Process "Docker Desktop" -ErrorAction SilentlyContinue) {
        Warn "o Docker Desktop está aberto e pode sobrescrever a alteração ao fechar. Feche-o e rode de novo, ou ajuste em Settings > General."
    }
    Copy-Item $dockerCfg "$dockerCfg.vicescale.bak" -Force
    $json = Get-Content $dockerCfg -Raw | ConvertFrom-Json
    function Set-Prop($obj, [string[]]$names, $value) {
        $found = $false
        foreach ($p in $obj.PSObject.Properties) {
            if ($names -contains $p.Name) { $p.Value = $value; $found = $true }
        }
        if (-not $found) { $obj | Add-Member -NotePropertyName $names[0] -NotePropertyValue $value -Force }
    }
    Set-Prop $json @("AutoStart", "autoStart") $true
    Set-Prop $json @("OpenUIOnStartupDisabled", "openUIOnStartupDisabled") $true
    $json | ConvertTo-Json -Depth 20 | Set-Content $dockerCfg -Encoding utf8
    Ok "ajustado (backup: $dockerCfg.vicescale.bak). Vale na próxima vez que o Docker Desktop abrir."
}

# 5. Atalhos
Step "Atalhos na área de trabalho"
Set-Content "$Desktop\ViceScale.url" "[InternetShortcut]`r`nURL=http://localhost:3000`r`n" -Encoding ascii
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$Desktop\ViceScale (consertar).lnk")
$lnk.TargetPath = Join-Path $RepoReal "Abrir ViceScale.bat"
$lnk.WorkingDirectory = $RepoReal
$lnk.Description = "Sobe/repara toda a plataforma (use se algo travar)"
$lnk.Save()
Ok "'ViceScale' abre o painel; 'ViceScale (consertar)' reexecuta o script completo"

Write-Host "`nPronto. Reinicie o notebook para testar: depois do login, aguarde 1 a 3 minutos e abra o atalho 'ViceScale'." -ForegroundColor Green
Write-Host "Acompanhe em $Base\silencioso.log" -ForegroundColor Gray
