# Publica no Supabase (projeto wblbozrbadttjosxgbzk) as mudanças do backend:
# Edge Functions dispatch-job e worker-webhook.
# A coluna nova (description, segments_json) é criada pelo SQL abaixo,
# que deve ser colado no SQL Editor do painel do Supabase.
#
# Uso: powershell -ExecutionPolicy Bypass -File ".\publicar-supabase.ps1"

$ErrorActionPreference = "Stop"
$Ref = "wblbozrbadttjosxgbzk"
Set-Location $PSScriptRoot

Write-Host "1) Faça login com a conta DONA do projeto ViceScale (abre o navegador)." -ForegroundColor Magenta
supabase login

Write-Host "`n2) Publicando Edge Functions..." -ForegroundColor Magenta
# A CLI não enxerga o Google Drive (H:): publica de uma cópia local.
$Local = "C:\ViceScale\deploy"
robocopy (Join-Path $PSScriptRoot "supabase") (Join-Path $Local "supabase") /MIR /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
Push-Location $Local
supabase functions deploy dispatch-job --project-ref $Ref --use-api
supabase functions deploy worker-webhook --project-ref $Ref --no-verify-jwt --use-api
Pop-Location

Write-Host "`nPronto! Se ainda não rodou, cole no SQL Editor do Supabase:" -ForegroundColor Green
Get-Content ".\supabase\migrations\20260104000000_clip_metadata.sql"
Read-Host "`nAperte ENTER para fechar"
