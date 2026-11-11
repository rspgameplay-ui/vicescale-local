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
