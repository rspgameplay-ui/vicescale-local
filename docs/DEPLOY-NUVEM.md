# Deploy híbrido: Oracle (controle) + AWS (GPU)

```
Oracle A1 (grátis, 24/7)                         AWS g4dn.xlarge spot (sob demanda)
  docker-compose.oracle.yml                        docker-compose.gpu.yml
  ├─ Redis (senha, só no IP Tailscale)  ◄────────  worker Celery (fila `gpu`)
  ├─ control-api  (FastAPI, WORKER_ROLE=control)   └─ Ollama + Whisper + XTTS + FFmpeg
  ├─ control-celery (beat + fila `control`)
  └─ Supabase self-hosted + Next.js (à parte)
```

## Papéis (`WORKER_ROLE`)

| Papel | Onde | Importa | Beat | Filas |
|---|---|---|---|---|
| `all` (padrão) | PC local (`docker-compose.yml`) | tudo | completo | `control,gpu` |
| `control` | Oracle | só `publisher_tasks` | agendamento + limpeza do Storage | `control` |
| `gpu` | AWS | só `tasks` | nenhum | `gpu` |

Roteamento (`celery_app.py`): `dispatch_due_posts`, `process_scheduled_post` e
`cleanup_published_clips` → `control`; todo o resto de `tasks.*` → `gpu`.
O PC local continua funcionando como antes (um worker, as duas filas).

## Subir a stack de controle (Oracle)

1. VM Ampere A1 (Ubuntu arm64), Docker e Tailscale instalados (`tailscale up`).
2. `cp .env.oracle.example .env.oracle` e preencher `TAILSCALE_IP` (`tailscale ip -4`),
   `REDIS_PASSWORD`, chaves do Supabase e segredo do webhook.
3. `docker compose -f docker-compose.oracle.yml --env-file .env.oracle up -d --build`
4. Na Security List da Oracle abra só 22 e 443. **Não abra a 6379.**

## Subir o worker GPU (AWS)

1. EC2 `g4dn.xlarge` (AMI Deep Learning Base GPU, disco gp3 100 GB), Tailscale conectado.
2. `cp .env.gpu.example .env.gpu` e preencher `CONTROL_REDIS_URL` (mesma senha do Redis).
3. `docker compose -f docker-compose.gpu.yml --env-file .env.gpu up -d --build`
   (a primeira subida baixa ~10 GB de imagem e os modelos; depois ficam no EBS).

## Arquivos grandes passam pelo Storage

- **Master em qualidade cheia.** Com `MASTERS_TO_STORAGE=1` (já definido no compose GPU) o
  worker sobe o master para `masters/<clip_id>.mp4`. O `publicador_chrome.py` (no PC) tenta,
  nesta ordem: master local (`C:\ViceScale\renders`) → bucket `masters` → prévia comprimida.
  Depois de publicar, apaga o master do bucket. Masters nunca publicados caem na limpeza de 7 dias.
- **Upload de vídeo do PC (`/uploads`).** Na stack de controle a API grava o arquivo em
  `raw_sources/uploads/<id>__<nome>` e libera o disco; o worker GPU busca de lá quando o job
  usa `upload://...` e reaproveita o arquivo enquanto ele existir (7 dias). O front não mudou.
- Transferências são em streaming (sem carregar o arquivo na RAM).
- **No PC**, aponte `SUPABASE_URL` do `.env` do publicador para o Supabase da Oracle (Tailscale)
  e aplique a migration `20260108000000_cloud_masters_uploads.sql`.
- **Limite de arquivo:** defina `FILE_SIZE_LIMIT` >= 8 GiB no container `storage` do Supabase
  self-hosted; o limite global vence o do bucket.

## Autoscaler da GPU (`services/autoscaler`)

Serviço `autoscaler` na compose da Oracle. A cada 30 s olha a fila `gpu` no Redis:

| Situação | Ação |
|---|---|
| EC2 parada e há job na fila (ou em execução) | `start_instances` |
| Sem jobs há `IDLE_MINUTES` (10) e já aquecida (8 min de uptime) | `stop_instances` |
| Ligada há mais de `MAX_UPTIME_HOURS` (8) | `stop_instances` (trava de custo, vale mesmo com job) |
| Spot sem capacidade ao ligar | tenta de novo após 5 min |

**Jobs órfãos.** O Celery usa `acks_late`: um job em execução fica no hash `unacked` do
Redis. Se a EC2 for reclamada (spot) ou parada à força, o Redis só o devolveria após o
`visibility_timeout` de 4 h. O autoscaler, com a instância PARADA (sem worker vivo),
devolve esses jobs à fila imediatamente, do mesmo jeito que o kombu faz.

**Preparar a EC2:** instância do tipo `g4dn.xlarge` com compra **spot persistente e
comportamento de interrupção "stop"** (ou on-demand), para poder ser desligada e religada
mantendo o disco. Crie um usuário IAM com a política de [aws-iam-policy.json](aws-iam-policy.json)
(troque região, conta e id da instância) e coloque as chaves no `.env.oracle`. Teste primeiro
com `AUTOSCALER_DRY_RUN=1` e leia `docker logs vicescale_autoscaler`.

Testes da lógica (sem AWS nem Redis reais): `cd services/autoscaler && python test_autoscaler.py`.

## Pendências

1. **Pacote da semana (`/posts/pack`).** Grava na pasta de downloads do PC: na stack de
   controle responde 501; continua só no PC local (`WORKER_ROLE=all`).
2. **Autoscaler contra a AWS real.** A lógica foi testada com EC2 e Redis simulados; ainda
   falta rodar de verdade (inclusive religar um spot parado e o boot do worker sozinho).
3. **Mensagens antigas na fila padrão.** A fila padrão passou de `celery` para `control`.
   Esvazie jobs pendentes antes de trocar o worker local, ou eles não serão consumidos.
4. **Não testado em arm64/GPU reais.** A Dockerfile.control e as composes foram só validadas
   na sintaxe; o build arm64 e o boot na T4 ainda precisam rodar de fato. O upload/download
   em streaming foi testado só contra um servidor HTTP simulado, não contra o Storage real.
