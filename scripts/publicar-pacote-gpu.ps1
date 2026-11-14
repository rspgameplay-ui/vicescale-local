# Empacota o worker GPU e entrega à AWS (rode no PC, depois de criar a base com infra/gpu-worker.yaml).
#
#   powershell -ExecutionPolicy Bypass -File .\scripts\publicar-pacote-gpu.ps1 -TailscaleIp 100.x.y.z
#
# 1. Monta vicescale-gpu.tar.gz (services/media-worker + docker-compose.gpu.yml) e envia ao bucket S3 de deploy.
# 2. Monta o .env.gpu a partir do seu .env e o grava no Parameter Store como SecureString
#    (/vicescale/gpu/env). Os valores NUNCA são exibidos aqui.
#
# O repositório é privado, por isso a EC2 recebe o código por S3 em vez de `git clone`.
param(
    [Parameter(Mandatory)][string]$TailscaleIp,   # IP Tailscale do PC (tailscale ip -4)
    [string]$Profile = "vicescale",
    [string]$Region = "us-east-1"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Aws = (Get-Command aws -ErrorAction SilentlyContinue).Source
if (-not $Aws) { $Aws = "C:\Users\$env:USERNAME\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe" }
$env:PYTHONUTF8 = "1"

function Read-DotEnv($path) {
    $h = @{}
    foreach ($line in Get-Content $path -Encoding UTF8) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $k, $v = $line.Split('=', 2)
        $h[$k.Trim()] = $v.Trim()
    }
    $h
}

$account = & $Aws sts get-caller-identity --profile $Profile --query Account --output text
$bucket = "vicescale-deploy-$account-$Region"
Write-Host "> Bucket de deploy: $bucket" -ForegroundColor Magenta

# 1. Pacote
$tmp = Join-Path $env:TEMP "vicescale-gpu-pkg"
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$tmp\services" | Out-Null
robocopy "$Root\services\media-worker" "$tmp\services\media-worker" /E /XD __pycache__ browser_sessions .venv venv /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy falhou ($LASTEXITCODE)" }
Copy-Item "$Root\docker-compose.gpu.yml" $tmp
$tar = Join-Path $env:TEMP "vicescale-gpu.tar.gz"
tar -czf $tar -C $tmp .
Write-Host ("  pacote: {0:N1} MB" -f ((Get-Item $tar).Length / 1MB))
& $Aws s3 cp $tar "s3://$bucket/deploy/vicescale-gpu.tar.gz" --profile $Profile --region $Region --only-show-errors
if ($LASTEXITCODE -ne 0) { throw "upload para o S3 falhou" }

# 2. .env.gpu -> Parameter Store (SecureString)
$src = Read-DotEnv "$Root\.env"
foreach ($k in "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "WORKER_WEBHOOK_URL", "WORKER_WEBHOOK_SECRET", "REDIS_PASSWORD") {
    if (-not $src[$k]) { throw "Falta $k no .env do PC" }
}
if ($src["SUPABASE_URL"] -match "127\.0\.0\.1|localhost") { throw "SUPABASE_URL do .env aponta para local; a GPU precisa da URL do Supabase na nuvem" }
if ($src["WORKER_WEBHOOK_URL"] -match "127\.0\.0\.1|localhost") { throw "WORKER_WEBHOOK_URL do .env aponta para local; use a URL da Edge Function na nuvem" }

$lines = @(
    "CONTROL_REDIS_URL=redis://:$($src['REDIS_PASSWORD'])@${TailscaleIp}:6379",
    "CONTROL_API_URL=http://${TailscaleIp}:8000",
    "SUPABASE_URL=$($src['SUPABASE_URL'])",
    "SUPABASE_SERVICE_ROLE_KEY=$($src['SUPABASE_SERVICE_ROLE_KEY'])",
    "WORKER_WEBHOOK_URL=$($src['WORKER_WEBHOOK_URL'])",
    "WORKER_WEBHOOK_SECRET=$($src['WORKER_WEBHOOK_SECRET'])",
    "WHISPER_MODEL_SIZE=large-v3", "WHISPER_COMPUTE_TYPE=float16", "WHISPER_BATCH_SIZE=16",
    "OLLAMA_MODEL=llama3.1:8b",
    "COPYRIGHT_MUSIC_THRESHOLD=$(if ($src['COPYRIGHT_MUSIC_THRESHOLD']) { $src['COPYRIGHT_MUSIC_THRESHOLD'] } else { '0.05' })",
    "COPYRIGHT_AUTOFIX=$(if ($src['COPYRIGHT_AUTOFIX']) { $src['COPYRIGHT_AUTOFIX'] } else { '1' })",
    "COPYRIGHT_MUSIC_BED=$(if ($src['COPYRIGHT_MUSIC_BED']) { $src['COPYRIGHT_MUSIC_BED'] } else { '0' })"
)
$valueFile = Join-Path $env:TEMP "vicescale-gpu-env.txt"
[IO.File]::WriteAllText($valueFile, ($lines -join "`n") + "`n", (New-Object Text.UTF8Encoding($false)))
try {
    & $Aws ssm put-parameter --name /vicescale/gpu/env --type SecureString --overwrite `
        --value "file://$valueFile" --profile $Profile --region $Region --query Version --output text | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "put-parameter falhou" }
} finally {
    Remove-Item $valueFile -Force -ErrorAction SilentlyContinue   # o segredo não fica em disco
}
Write-Host "  .env.gpu gravado em /vicescale/gpu/env (cifrado)" -ForegroundColor Green
Write-Host "`nPronto. Próximo: na EC2, 'gpu-bootstrap.sh deploy $bucket' (veja docs/DEPLOY-NUVEM.md)." -ForegroundColor Green
