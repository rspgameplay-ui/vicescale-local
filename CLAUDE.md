# Arquitetura do Sistema: ViceScale Local (Open-Source Video Automation Engine)

## Visão Geral
Plataforma local e 100% open-source para criação, corte, clonagem de voz, legendagem dinâmica e escala de vídeos curtos virais (9:16), inspirada em sistemas de automação de conteúdo (estilo ViceScale / OpusClip).

## Stack Tecnológica Principal

1. **Frontend (Dashboard Studio) — `/apps/web`**
   - Next.js (App Router), TypeScript, Tailwind CSS, shadcn/ui, Lucide Icons, Framer Motion.
   - Estética: Dark Mode profundo (`#09090b`), bordas sutis (`border-zinc-800`), detalhes e glow em Rosa/Magenta (`from-pink-500 to-rose-600` / `#ec4899`), layout em Bento Grid e painel de progresso em tempo real via Supabase Realtime.

2. **Backend & Orquestração (Supabase Local Stack) — `/supabase`**
   - **Supabase Database (PostgreSQL):** Tabelas `projects`, `source_media`, `b_roll_library`, `voice_profiles`, `viral_clips`, `scheduled_posts`.
   - **Supabase Edge Functions (Deno):** `dispatch-job` (cria registros e enfileira no worker) e `worker-webhook` (recebe callbacks de progresso). Apenas orquestração e validação — nunca processamento pesado.
   - **Supabase Storage:** Buckets `raw_sources`, `b_rolls`, `voice_samples`, `music_library`, `rendered_clips`, `thumbnails`.
   - **Supabase Realtime:** Replicação da tabela `viral_clips` para atualização instantânea da UI.

3. **Motor de Processamento Pesado (Media Worker Local) — `/services/media-worker`**
   - Python + FastAPI (API) + Celery/Redis (fila de jobs assíncronos).
   - **Módulo 1 — `downloader.py`:** Ingestão via `yt-dlp` (YouTube/TikTok/Twitch/Kick/Instagram) + extração de áudio WAV 16kHz mono.
   - **Módulo 2 — `transcriber.py`:** Transcrição word-level com `faster-whisper` (GPU CUDA ou fallback CPU int8).
   - **Módulo 3 — `viral_brain.py`:** Análise de roteiro e geração de cortes/roteiros faceless via `Ollama` local (Llama 3.1 / Qwen 2.5).
   - **Módulo 4 — `face_tracker.py`:** Auto-reframe 9:16 com `mediapipe` + `opencv-python`.
   - **Módulo 5 — `voice_cloner.py`:** Clonagem de voz zero-shot com Coqui `XTTS-v2`, fallback `edge-tts`/`kokoro-onnx`.
   - **Módulo 6 — `subtitle_engine.py`:** Geração de legendas `.ass` dinâmicas estilo Hormozi (destaque de palavra ativa, pop-in).
   - **Módulo 7 — `video_composer.py`:** Renderização FFmpeg 1080x1920 60fps (`split_screen`, `smart_face_crop`, `faceless_broll`). *(Fase 2)*
   - **Módulo 8 — `thumbnail_and_publisher.py`:** Geração de thumbnails (OpenCV + Pillow) e auto-publicação via Playwright. *(Fase 2)*

## Regras de Desenvolvimento (Inegociáveis)
1. **100% Open-Source & Custo Zero de API:** proibido usar APIs pagas/fechadas (OpenAI, ElevenLabs, Shotstack, OpusClip, etc.). Todo o pipeline roda localmente com modelos/bibliotecas open-source.
2. **Separação de Responsabilidades:** nunca rode FFmpeg, Whisper, MediaPipe ou qualquer modelo de IA dentro de Supabase Edge Functions (limites de CPU/memória do runtime Deno). Edge Functions apenas criam o job no banco/fila e acionam o Media Worker local.
3. **Proibido Placeholders Vazios:** não escrever `# TODO: implement ffmpeg here` ou lógica mock. Sempre implementar comandos reais de FFmpeg, matemática real de crop do MediaPipe, geração real de arquivos `.ass`, etc.
4. Código modular, tipado (TypeScript no frontend, type hints no Python) e com tratamento de erros robusto para processos longos de vídeo (status/progress tracking em cada etapa).

## Plano de Execução (3 Fases)
- **Fase 1:** `CLAUDE.md`, `docker-compose.yml`, `.env.example`, `/supabase` completo (migrations + 2 Edge Functions), `/services/media-worker` com Módulos 1–6.
- **Fase 2:** Módulos 7 e 8 (`video_composer.py`, `thumbnail_and_publisher.py`) + integração completa de webhooks.
- **Fase 3:** Frontend completo em `/apps/web` (Next.js + Tailwind + shadcn/ui + Supabase Client/Realtime).

## Contexto para novos agentes
Leia o [README.md](./README.md) inteiro antes de qualquer tarefa: ele documenta a aplicação de ponta a ponta (fluxo de jobs, módulos, banco, scripts, decisões técnicas e pendências).

<!-- BEGIN AWS Agent Toolkit rules -->
# AWS Guidance

- Where these AWS rules conflict with the project's own instructions, the
  project's instructions take precedence.
- Prefer the AWS MCP Server for AWS interactions — it provides sandboxed
  execution, observability, and audit logging. If unavailable, use the
  AWS CLI directly.
- For any AWS task or question — building, configuring, migrating, debugging,
  or operating a service, writing SDK code, authoring CDK/CloudFormation, or
  answering how a service works — first call `aws___search_documentation` with
  topic `agent_skills` and load the matching skill with `aws___retrieve_skill`.
  Do this even when you believe you know the answer: skills carry current
  service behavior that your training may not. Prefer the skill's guidance over
  general knowledge. Skip it only for work that does not involve AWS.
- When uncertain about specific AWS details (API parameters, permissions,
  limits, error codes), verify against documentation rather than guessing.
  State uncertainty explicitly if you cannot confirm.
- Before reporting a count, a total, or that something does not exist, read
  every page of the results and search every Region and scope where it could
  be. If you could not, say the result is partial and name what you checked.
- To say what a system currently does, read what the runtime uses: the
  completed deployment, the alias or version that is invoked, the template the
  stack is running. A newer stored version, a draft, or a description field is
  not evidence of live behavior.
- Present a cause as confirmed only if data, configuration, or logs you read
  show it. Label anything else as unverified, and say what you would check
  next.
- Before you interpret the records that show a failure, such as error log
  lines, failed executions, or table items, read one of them whole, with
  every field. Don't truncate messages or select fields in your own code
  until you have.
- When an error says a value was undefined, null, empty, or missing, find
  the input, query result, or item that supplied that value. If the account
  shows why it was empty, such as no item matching the key, read that
  before you call the cause unverified.
- When a field in a record you read explains the result, such as an error
  counter, an empty array, a null, or a state value, name the field and its
  exact value in the answer, and say which record it came from.
- When the user asks a specific question or names a suspected cause, confirm
  or rule out each cause they raised, and do not offer alternatives your evidence
  does not support.
- When creating infrastructure, prefer infrastructure-as-code (AWS CDK or
  CloudFormation) over direct CLI commands.
- When working with infrastructure, follow AWS Well-Architected Framework
  principles.
- Do not use em dashes in AWS resource names or descriptions. Use
  hyphens instead.

## Before you conclude

- Before deciding the AWS account can't hold what the request asks for,
  look. List the places it could live, such as S3 buckets, databases, and
  log groups, and read what is there.
- Don't conclude that records are missing from metadata, such as a
  creation date or a stored-bytes count, or from one query that failed or
  came back empty. Read the records another way, across the full time
  range, before reporting them absent.
- A tool's own error is evidence. If a call the answer depends on fails
  with expired or missing credentials or AccessDenied, report that error
  and what it blocks, and don't overrule it with another check. Searching
  other Regions is for finding resources, not for retrying an auth error.
  Retry throttling with backoff before you report it.

## Secret Safety

- MUST load the `aws-secrets-manager` skill first for any secret,
  credential, API key, token, or password task. MUST NOT call
  `secretsmanager get-secret-value` or `batch-get-secret-value`, and MUST
  NOT hit the Secrets Manager Agent daemon directly. MUST use
  `{{resolve:secretsmanager:secret-id:SecretString:json-key}}` with
  `asm-exec` so the secret resolves at runtime without entering context.
<!-- END AWS Agent Toolkit rules -->

## Antes de concluir uma mudança
- Worker: `cd services/media-worker && pytest -q` e `ruff check .` na raiz (dependências em `services/media-worker/requirements-ci.txt`).
- Painel: `cd apps/web && npm run typecheck && npm run lint && npm run build` (o build de produção falha com erro de lint).
- Edge Functions: `deno check supabase/functions/*/index.ts`.
