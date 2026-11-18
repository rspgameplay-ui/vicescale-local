# Modo nuvem: controle no PC + GPU na AWS sob demanda

O Supabase continua sendo o da nuvem (plano grátis). O que muda é **onde roda o processamento pesado**.

```
Seu PC (Windows, ligado p/ publicar)                    AWS g4dn.xlarge spot (sob demanda)
  docker-compose.cloud.yml                                docker-compose.gpu.yml
  ├─ Redis (senha, só no IP Tailscale)  ◄── Tailscale ──► worker Celery (fila `gpu`)
  ├─ API (WORKER_ROLE=control) ◄── ngrok ── Supabase      └─ Ollama + Whisper + XTTS + FFmpeg
  ├─ Celery beat + fila `control` (agendamento)
  ├─ autoscaler (liga/desliga a EC2 pela fila)            fala direto com o Supabase da nuvem
  └─ publicador Chrome, agendador, painel (Next.js)
```

O modo local (`docker-compose.yml`, RTX 3050) continua existindo. Use **um ou outro**.

## Papéis (`WORKER_ROLE`)

| Papel | Onde | Importa | Beat | Filas |
|---|---|---|---|---|
| `all` (padrão) | PC, modo local | tudo | completo | `control,gpu` |
| `control` | PC, modo nuvem | só `publisher_tasks` | agendamento + limpeza | `control` |
| `gpu` | AWS | só `tasks` | nenhum | `gpu` |

Roteamento (`celery_app.py`): `dispatch_due_posts`, `process_scheduled_post` e `cleanup_published_clips`
→ `control`; o resto de `tasks.*` → `gpu`.

## Arquivos grandes andam direto entre PC e GPU

O Storage grátis do Supabase limita arquivos a 50 MB (1 GB no total), então não serve para vídeo em
qualidade cheia. Pela rede privada, em streaming (`services/media-worker/control_link.py`):

- **Upload do usuário (PC → GPU):** o painel envia para `/uploads` da API do PC, que guarda o arquivo.
  O worker GPU o busca em `GET {CONTROL_API_URL}/uploads/<id>` e reaproveita enquanto existir (7 dias).
- **Master em qualidade cheia (GPU → PC):** o worker envia `PUT {CONTROL_API_URL}/masters/<clip_id>`; a API
  grava em `C:\ViceScale\renders`, de onde o `publicador_chrome.py` já lia. **O publicador não mudou.**
- As duas rotas exigem o `x-worker-secret` (o mesmo segredo do webhook). O que sobe da GPU para o
  Storage (clipe comprimido de ≤ 49 MB e thumbnail) continua como sempre.

## Passo a passo

### 1. Tailscale (PC e EC2)
Conta grátis em tailscale.com; instale no PC e, depois, na EC2 (`tailscale up`). Anote `tailscale ip -4`
do PC (é o `TAILSCALE_IP`).

### 2. AWS
1. **Service Quotas → EC2 → "Running On-Demand G and VT instances" → 4 vCPUs** (pode levar dias; faça primeiro).
2. EC2 `g4dn.xlarge` pelo template [infra/gpu-worker.yaml](../infra/gpu-worker.yaml) (CloudFormation): AMI *Deep
   Learning Base GPU (Ubuntu 22.04)*, disco gp3 de **100 GB** (a AMI sozinha ocupa 75 GB), **spot persistente com
   interrupção "stop"**, IMDSv2, sem nenhuma porta de entrada (acesso por SSM e Tailscale) e tag `Project=vicescale`.
   Duas fases, para não gastar antes da hora:
   ```powershell
   # Fase 1 (custo zero): bucket de deploy, role e grupo de segurança
   aws cloudformation deploy --stack-name vicescale-gpu --template-file infra/gpu-worker.yaml `
     --capabilities CAPABILITY_NAMED_IAM --region us-east-1 --profile vicescale `
     --parameter-overrides LaunchInstance=false VpcId=<vpc> SubnetId=<subnet>
   # Fase 2 (com a quota de GPU aprovada): cria a EC2; mesma linha com LaunchInstance=true
   ```
   Pedidos de quota já enviados (4 vCPUs, on-demand e spot, `us-east-1`); acompanhe em
   `aws service-quotas list-requested-service-quota-change-history --service-code ec2`.
3. Usuário IAM `vicescale-autoscaler` com a política de [aws-iam-policy.json](aws-iam-policy.json): só liga e desliga
   instâncias com a tag **`Project=vicescale`** (a EC2 da GPU precisa ter essa tag). A chave de acesso fica **só no
   `.env` do PC**.
4. AWS Budgets com alertas em US$ 20 e US$ 50.

### 3. PC: modo nuvem
1. Acrescente ao `.env` da raiz as variáveis de [.env.cloud.example](../.env.cloud.example) (`TAILSCALE_IP`,
   `REDIS_PASSWORD`, `EC2_INSTANCE_ID`, `AWS_*`). Deixe `AUTOSCALER_DRY_RUN=1` no começo.
2. Pare o modo local (`docker compose down`) e rode:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\rebuild-worker.ps1 -Nuvem -Force
   ```
3. `docker logs vicescale_autoscaler` deve mostrar `[dry-run] start ...` quando houver job na fila `gpu`.
   Quando estiver certo, ponha `AUTOSCALER_DRY_RUN=0` e reinicie o container.

### 4. EC2: código, segredos e worker
O repositório é privado, então a EC2 recebe o código por S3 e o `.env.gpu` por Parameter Store (SecureString);
tudo sem abrir porta. No PC:
```powershell
# empacota o worker, envia ao S3 e grava o .env.gpu cifrado (os valores não são exibidos)
powershell -ExecutionPolicy Bypass -File .\scripts\publicar-pacote-gpu.ps1 -TailscaleIp <ip tailscale do PC>
```
Na EC2, rode [infra/gpu-bootstrap.sh](../infra/gpu-bootstrap.sh) por SSM Run Command (não precisa de SSH):
`check` (driver, Docker e GPU no container) → `tailscale-login` (imprime um link; você aprova no navegador)
→ `deploy <bucket>` (baixa o pacote, grava o `.env.gpu`, sobe os containers e baixa o modelo do Ollama).
A primeira subida baixa ~16 GB de imagem e os modelos (15 a 25 min); depois ficam no disco entre ligar/desligar.
Com o worker de pé, **desligue a instância**: a partir daí o autoscaler cuida dela.

## Autoscaler da GPU (`services/autoscaler`)

A cada 30 s olha a fila `gpu` no Redis:

| Situação | Ação |
|---|---|
| EC2 parada e há job na fila (ou em execução) | `start_instances` |
| Sem jobs há `IDLE_MINUTES` (10) e já aquecida (8 min de uptime) | `stop_instances` |
| Ligada há mais de `MAX_UPTIME_HOURS` (8) | `stop_instances` (trava de custo, vale mesmo com job) |
| Spot sem capacidade ao ligar | tenta de novo após 5 min |

**Jobs órfãos.** O Celery usa `acks_late`: o job em execução fica no hash `unacked` do Redis. Se a EC2 for
reclamada (spot) ou parada à força, o Redis só o devolveria após o `visibility_timeout` de 4 h. Com a
instância PARADA (sem worker vivo), o autoscaler devolve esses jobs à fila na hora, como o kombu faz.

Testes da lógica (sem AWS nem Redis reais): `cd services/autoscaler && python test_autoscaler.py`.

## Abrir sem cliques (Windows)

Hoje abrir exige: Docker Desktop, terminal do script, ngrok, PowerShell do painel... O instalador deixa
tudo subindo sozinho no login:

```powershell
# PowerShell como Administrador, uma vez:
powershell -ExecutionPolicy Bypass -File .\instalar-sem-cliques.ps1 -Modo local    # ou -Modo nuvem
```

| Peça | Como fica |
|---|---|
| Docker Desktop | abre com o Windows, sem o painel (ajuste no `settings-store.json`, com backup) |
| Redis, worker, autoscaler | sobem sozinhos (`restart: unless-stopped`) |
| ngrok | serviço do Windows (usa o authtoken que você já tem; config em `C:\ViceScale\ngrok-service.yml`) |
| Painel (Next.js) | oculto, via `iniciar-frontend-prod.ps1`: tenta o build de produção e, se falhar, cai para o modo dev (ver pendência 2) |
| Agendador e publicador | iniciados ocultos pela tarefa agendada `ViceScale` (cada um tem trava própria) |
| Para usar | atalho **ViceScale** na área de trabalho (abre `localhost:3000`) |

O `Abrir ViceScale.bat` vira o atalho **ViceScale (consertar)**. Log: `C:\ViceScale\silencioso.log`.
Desfazer: `.\instalar-sem-cliques.ps1 -Desinstalar`.

## Pendências e riscos

0. **Validado em 18/11/2026 na AWS real.** T4 com CUDA e NVENC, worker da EC2 conectado ao Redis do PC pelo Tailscale,
   e o ciclo do autoscaler: com a EC2 parada, uma tarefa na fila `gpu` fez ele ligar a instância e o worker a executou
   (`SUCCESS`). O spot respondeu `InsufficientInstanceCapacity` nas 2 primeiras tentativas (ele repete a cada 5 min
   e na 3ª ligou), então a **partida pode demorar alguns minutos**. Faltou observar o desligamento por ociosidade (10 min
   depois de 8 min aquecida) e um corte completo (Auto-Clipper) de ponta a ponta. O atalho "Abrir ViceScale"
   (`ViceScale.ps1`) agora respeita `C:\ViceScale\modo.txt`; antes ele subia o compose local por cima da stack nuvem.
1. **Não rodado de ponta a ponta.** As rotas `/uploads` e `/masters` foram testadas contra a API real
   (arquivos de 6 MB idênticos, 401 sem segredo, path traversal barrado), e a lógica do autoscaler com EC2 e
   Redis simulados. Faltam: a AWS real, o boot do worker na T4, o Windows (instalador, tarefa, serviço ngrok).
2. **`next build` do painel falha hoje** (testado numa cópia): `src/app/layout.tsx` usa `next/font/google`
   (Montserrat e Anton) e o build quebra ao ler a extensão do arquivo da fonte (`TypeError ... reading '1'`
   em `google/loader.js`). No modo dev isso é tolerado. Por isso o `iniciar-frontend-prod.ps1` cai para o dev
   automaticamente. Para ter produção de verdade, hospede as fontes localmente (`next/font/local`, com os
   TTFs que o worker já baixa para a imagem) — não fiz porque muda o visual/código do painel.
3. **Pacote da semana (`/posts/pack`).** Grava na pasta de downloads do PC: na stack de controle responde 501;
   no modo local continua funcionando.
4. **PC desligado = nada processa:** jobs ficam na fila e a GPU não liga (o autoscaler roda no PC).
5. **Fila antiga.** A fila padrão passou de `celery` para `control`. Esvazie jobs pendentes antes de trocar.
6. **Upload do PC para a GPU depende da internet de casa** (a GPU busca o vídeo no PC e devolve o master).
7. **Tailscale ao reiniciar:** o Redis escuta só no IP Tailscale; se o Docker subir antes do Tailscale
   conectar, o container tenta de novo sozinho até o IP existir.
