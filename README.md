# ViceScale Local

Uma plataforma **local e 100% open-source** para criar, cortar, dublar, legendar, agendar e publicar vídeos curtos virais no formato 9:16 (YouTube Shorts, TikTok e Instagram Reels). A ideia é parecida com OpusClip e ViceScale, mas sem nenhuma API paga: toda a IA roda na sua máquina (Whisper, Ollama, XTTS, MediaPipe, Demucs, FFmpeg).

O nicho atual é **GTA 6** (cortes de trailers, reacts, notícias, gameplay), mas o motor funciona com qualquer vídeo.

> **Para um novo Claude/dev:** leia este README inteiro e depois o [`CLAUDE.md`](./CLAUDE.md). Ele traz as regras de arquitetura, que são **inegociáveis**: nada de API paga, nada de processamento pesado em Edge Function e nada de placeholder ou mock.

---

## Sumário

1. [O que a aplicação faz](#1-o-que-a-aplicação-faz)
2. [Arquitetura](#2-arquitetura)
3. [Estrutura de pastas](#3-estrutura-de-pastas)
4. [Fluxo de um job, de ponta a ponta](#4-fluxo-de-um-job-de-ponta-a-ponta)
5. [Media Worker: módulos](#5-media-worker-módulos)
6. [Banco de dados (Supabase)](#6-banco-de-dados-supabase)
7. [Edge Functions](#7-edge-functions)
8. [API do Media Worker](#8-api-do-media-worker)
9. [Tarefas agendadas e automações](#9-tarefas-agendadas-e-automações)
10. [Frontend (painel)](#10-frontend-painel)
11. [MCP: controlar o ViceScale pelo Claude](#11-mcp-controlar-o-vicescale-pelo-claude)
12. [Instalação do zero](#12-instalação-do-zero)
13. [Uso no dia a dia](#13-uso-no-dia-a-dia)
14. [Scripts PowerShell](#14-scripts-powershell)
15. [Variáveis de ambiente](#15-variáveis-de-ambiente)
16. [Decisões técnicas e porquês](#16-decisões-técnicas-e-porquês)
17. [Problemas comuns](#17-problemas-comuns)
18. [Estado atual e próximos passos](#18-estado-atual-e-próximos-passos)
19. [Testes e CI](#19-testes-e-ci)

---

## 1. O que a aplicação faz

| Recurso | Descrição |
|---|---|
| **Auto-Clipper (cortes virais)** | Recebe um link (YouTube, TikTok, Twitch, Kick, Instagram), baixa, transcreve palavra por palavra, deixa a IA local escolher os melhores trechos (de 1 a 8 cortes de 30 a 90s, cada um com *viral score*, título, descrição e gancho) e renderiza cada corte em 1080x1920 com legenda dinâmica. Também tem o modo **long** (vídeo de 8 a 10 min montado a partir de blocos). |
| **Layouts** | `smart_face_crop` (reenquadra seguindo o rosto), `split_screen` (vídeo em cima e B-Roll hipnótico embaixo, com a legenda na divisória) e `faceless_broll` (gameplay + narração). |
| **Dublagem PT-BR** | Transcreve, traduz com o LLM local e dubla clonando a voz original (XTTS-v2). |
| **Faceless & Voz** | A IA escreve o roteiro a partir de um tema, narra (com voz clonada ou neural) e monta tudo sobre gameplay com zoom lento, música e ducking. |
| **Multiplicador** | Cria de 2 a 20 variações de um corte (headline e template diferentes) para testes A/B. |
| **Editor** | Ajusta início/fim, gancho, template, layout e palavras da legenda, re-renderiza e baixa o MP4. O progresso aparece em tempo real. |
| **Templates de legenda** | `hormozi_pink`, `gta_vice_city`, `mrbeast_yellow`, `gta_green_money` e `minimal_clean`, com banner de gancho e barra de progresso. |
| **Engenharia de retenção** | Gancho limpo, corte de silêncios e hesitações, quebras de padrão e áudio de estúdio (separação de voz e jogo com Demucs, ducking, -14 LUFS). |
| **ViceScrap** | Busca vídeos em alta (YouTube por texto ou canal, TikTok e Instagram por perfil), ordena por views e importa para a Biblioteca de B-Roll ou baixa para o PC. |
| **ViceRepost** | Reposta vídeos em alta já em 9:16, com legenda traduzida pela IA e **crédito automático ao autor**. Tem regras automáticas verificadas a cada 2h. O uso pretendido é com permissão do autor. |
| **Biblioteca B-Roll** | Upload por categoria (GTA 6, Subway Surfers, Minecraft, Satisfying, Other). Cada corte sorteia um vídeo e um trecho. |
| **Publicações** | Agenda em lote (N por dia numa janela de horário), mostra um calendário e publica via Playwright (navegador logado) ou monta um **Pacote da semana** para programar à mão no YouTube Studio (modo atual: `AUTO_PUBLISH=0`). Aceita várias contas por rede. |
| **Thumbnails** | Escolhe o frame de maior expressão facial (MediaPipe Face Mesh), realça e desenha o hook com Pillow. |
| **Agendador automático** | Todo corte pronto entra sozinho na agenda do YouTube Shorts: 12 por dia entre 8h e 22h. |
| **MCP** | Dá para operar tudo pelo chat do Claude: "gera 5 cortes desse link", "agenda 3 por dia". |

---

## 2. Arquitetura

```
┌──────────────────────┐       ┌──────────────────────────────────┐
│  Frontend Next.js    │──────▶│  Supabase (NUVEM)                │
│  localhost:3000      │◀──────│  projeto ref: wblbozrbadttjosxgbzk│
│  (apps/web)          │Realtime│  • Postgres (tabelas + RLS)      │
└─────────┬────────────┘       │  • Storage (6 buckets)           │
          │ /api/worker/*      │  • Edge Functions (Deno):        │
          │ (proxy)            │      dispatch-job, worker-webhook│
          ▼                    └──────┬─────────────────▲─────────┘
┌──────────────────────────────┐      │ HTTP (via ngrok)│ webhook de progresso
│ Media Worker (Docker local)  │◀─────┘                 │
│  FastAPI :8000  ──▶ Redis ──▶ Celery worker (+beat) ──┘
│                               • yt-dlp, faster-whisper (GPU)
│                               • Ollama (qwen2.5:3b)  :11434
│                               • MediaPipe/OpenCV, XTTS-v2, Demucs
│                               • FFmpeg (NVENC na RTX)
│                               • Playwright (publicação)
└──────────────────────────────┘
```

- **O Supabase fica na nuvem** (projeto "gerador gta6", ref `wblbozrbadttjosxgbzk`). Ele não roda localmente, apesar de o `.env.example` trazer valores de `supabase start`.
- **O worker roda no PC** (Windows 11, RTX 3050 com 4 GB de VRAM, Docker Desktop + WSL2). A Edge Function alcança o worker por um **túnel ngrok com domínio fixo**: `pointy-rehab-expansion.ngrok-free.dev` (definido em `ViceScale.ps1` e no secret `MEDIA_WORKER_URL`).
- **Regra de ouro:** as Edge Functions só validam, gravam no banco e enfileiram. Todo o processamento pesado acontece no worker.

---

## 3. Estrutura de pastas

```
.
├── CLAUDE.md                     # Regras de arquitetura (leia!)
├── README.md                     # Este arquivo
├── docker-compose.yml            # redis, ollama, media-worker-api, media-worker-celery
├── .env.example                  # Modelo das variáveis (o .env real NÃO vai pro git)
├── .mcp.json                     # Registra o servidor MCP "vicescale" no Claude Code
├── Abrir ViceScale.bat           # Atalho de 1 clique -> ViceScale.ps1
├── ViceScale.ps1                 # Sobe tudo: Docker, containers, ngrok, frontend, agendador
├── iniciar-frontend.ps1          # Roda o Next a partir de um espelho em C:\ViceScale\web
├── rebuild-worker.ps1            # Copia o worker para C: e reconstrói a imagem
├── publicar-supabase.ps1         # Deploy das Edge Functions
├── conectar-redes.ps1            # Login nas redes (salva sessão do navegador)
├── manutencao.ps1                # Limpa imagens/temp e compacta o disco do Docker
├── scripts/
│   └── agendar_automatico.py     # Agendador 12/dia (rodado a partir de C:\ViceScale)
├── apps/web/                     # Frontend Next.js 14 (App Router)
│   └── src/
│       ├── app/                  # Páginas (ver seção 10) + api/health + api/worker proxy
│       ├── components/           # dashboard/*, studio/*, ui/* (shadcn)
│       ├── hooks/                # use-realtime-clips, use-accounts
│       ├── lib/                  # supabase client/server, dispatch, templates, presets, upload
│       └── types/database.ts     # Tipos das tabelas
├── supabase/
│   ├── config.toml
│   ├── migrations/               # 6 migrations (schema, RLS, publishing, metadata, reels, account)
│   └── functions/
│       ├── dispatch-job/         # Cria registros e chama o worker
│       └── worker-webhook/       # Recebe progresso e grava em viral_clips
└── services/
    ├── media-worker/             # Python 3 + FastAPI + Celery
    │   ├── main.py               # Rotas HTTP
    │   ├── celery_app.py         # Celery + beat schedule
    │   ├── tasks.py              # Pipelines (auto_clipper, faceless, dubbing, rerender...)
    │   ├── publisher_tasks.py    # Publicação agendada
    │   ├── config.py             # Settings (pydantic-settings)
    │   ├── supabase_client.py    # Storage/DB via service role
    │   ├── webhook_client.py     # report_progress() -> worker-webhook
    │   ├── modules/              # Módulos 1–8 + extras (seção 5)
    │   ├── scripts/login_social.py
    │   ├── Dockerfile
    │   └── requirements.txt
    └── mcp/
        ├── vicescale_mcp.py      # Servidor MCP (stdio)
        └── README.md
```

**Fora do repositório**, na máquina original, fica a pasta `C:\ViceScale\`:

| Pasta | O que guarda |
|---|---|
| `web\` | Espelho do frontend com o `node_modules`, porque o Google Drive corrompe essa pasta |
| `build\media-worker\` | Contexto de build do Docker |
| `deploy\` | Cópia do `supabase/` usada pela CLI |
| `browser_sessions\` | Sessões logadas das redes. **Trate como senha.** |
| `broll_pack\` e `downloads\` | Vídeos baixados |
| `config\repost_rules.json` | Regras do repost automático |
| `mcp-venv\` | Python do MCP e do agendador |
| `agendar_automatico.py` | Cópia de `scripts/agendar_automatico.py` |

---

## 4. Fluxo de um job, de ponta a ponta

Exemplo: o usuário cola um link no Auto-Clipper.

1. **Frontend** (`lib/dispatch.ts`) chama a Edge Function `dispatch-job` com `{ job_type: "auto_clipper", source_url, layout_mode, max_clips, clip_mode, subtitle_style, ... }`.
2. **`dispatch-job`** valida o payload, cria `projects` e um `viral_clips` "semente" com status `queued`, e faz um `POST {MEDIA_WORKER_URL}/jobs/auto_clipper` com o header `x-worker-secret`.
3. **FastAPI** (`main.py`) confere o segredo e enfileira `tasks.process_auto_clipper` no Celery/Redis.
4. **Celery** executa o pipeline. A cada etapa, `webhook_client.report_progress()` avisa o `worker-webhook`, que grava status e `progress_pct` em `viral_clips`:
   - `downloading` (5%): `downloader.py` com yt-dlp, gera MP4 e WAV 16kHz mono
   - `transcribing` (20–35%): `transcriber.py` com faster-whisper, gera `transcript_word_json`
   - `analyzing_ai` (45%): `viral_brain.py` pede ao Ollama, em JSON, os candidatos (início/fim, score, título, descrição, hook)
   - para cada candidato, um `viral_clips` novo: `tracking_faces` → `rendering_ffmpeg` → `generating_thumb`
     - `retention.py` corta silêncios e remapeia a legenda
     - `face_tracker.py` calcula o crop 9:16 (ou o split-screen pega um B-Roll)
     - `audio_master.py` faz Demucs, EQ, ducking e -14 LUFS
     - `hardsubs.py` evita legendar por cima de legenda já queimada no vídeo
     - `subtitle_engine.py` gera o `.ass` do template
     - `video_composer.py` faz o FFmpeg `filter_complex` em 1080x1920 60fps (NVENC se disponível)
     - `thumbnail_and_publisher.py` gera a capa
   - upload para os buckets `rendered_clips` e `thumbnails`, depois `completed` (ou `failed` com `error_log`)
5. **Supabase Realtime** transmite as mudanças de `viral_clips`, e o hook `use-realtime-clips` atualiza o Editor e o Dashboard na hora.
6. **Agendador** (`scripts/agendar_automatico.py`) vê o corte `completed` sem post e cria um `scheduled_posts` no próximo horário livre.
7. **Celery beat** (`dispatch_due_posts`, a cada 60s) publica os posts vencidos via Playwright quando `AUTO_PUBLISH=1`. Com `AUTO_PUBLISH=0`, o usuário gera o **Pacote da semana** (`/posts/pack`) e programa os vídeos no YouTube Studio.

---

## 5. Media Worker: módulos

| Arquivo | Função |
|---|---|
| `modules/downloader.py` | **Módulo 1.** Baixa com yt-dlp na melhor qualidade MP4 e extrai WAV 16kHz mono. |
| `modules/transcriber.py` | **Módulo 2.** faster-whisper word-level (`{word, start_ms, end_ms, probability}`). Usa CUDA quando houver, senão CPU int8. Também traduz. |
| `modules/viral_brain.py` | **Módulo 3.** Ollama com `format: "json"`. Encontra cortes virais, planeja blocos do modo long, escreve roteiro faceless e traduz para a dublagem. Ajusta o `num_ctx` dinamicamente (o Ollama corta tudo acima de 4096 tokens sem avisar), limita o `num_predict` (modelos pequenos entram em loop em modo JSON) e tenta de novo uma vez. |
| `modules/face_tracker.py` | **Módulo 4.** Detecção de rosto com MediaPipe, centro de massa ao longo do tempo e média móvel para tirar o tremor. Gera o `crop=w:h:x:y` dinâmico. |
| `modules/voice_cloner.py` | **Módulo 5.** XTTS-v2 zero-shot (amostra de 6 a 10s), com fallback para edge-tts e kokoro-onnx. Tem uma allowlist de classes para o `torch>=2.6` (`weights_only`). |
| `modules/subtitle_engine.py` | **Módulo 6.** Gera `.ass` com pop-in e destaque da palavra ativa no milissegundo exato, além dos 5 templates e do banner de gancho. |
| `modules/video_composer.py` | **Módulo 7.** FFmpeg `filter_complex` para os 3 layouts, com barra de progresso e música com `sidechaincompress`. Testa o NVENC de verdade, codificando um frame. |
| `modules/thumbnail_and_publisher.py` | **Módulo 8.** Thumbnail por expressão facial e publicação com Playwright (TikTok Studio, YouTube Studio, Instagram), com contexto persistente por conta. |
| `modules/retention.py` | Gancho, corte de silêncios e hesitações via `select`/`aselect`, direção tela x rosto e mapa de retenção. |
| `modules/audio_master.py` | Demucs (htdemucs) separa os 4 stems (voz, bateria, baixo, other) **uma vez por trecho**, com cache em `<job>/stems/*.npz` compartilhado por todas as intensidades e re-renders. A voz passa por cadeia de estúdio, o jogo recebe ducking por sidechain, e o loudness final fica em -14 LUFS com limiter em -1,5 dBTP. Os mesmos stems medem o **risco de copyright** (`music_risk`): energia de bateria+baixo + a parte sustentada/tonal do "other" × cobertura da batida no trecho, comparada com `COPYRIGHT_MUSIC_THRESHOLD`. Se for arriscado (limite padrão **0,05**, rígido de propósito; `COPYRIGHT_AUTOFIX=1`), o corte inteiro sai **só com a voz** (bateria, baixo e "other" removidos), e depois do render o MP4 final é conferido de novo (`audio_master.recheck_file`): se ainda houver música, o corte fica bloqueado; com `COPYRIGHT_MUSIC_BED=1` entra a primeira faixa de `assets/music/` com ducking. |
| `modules/dynamic_editor.py` | **Edição dinâmica** (intensidade `clean` / `dynamic` / `insane`). Na linha do tempo final monta: jump cuts (pausas cortadas com `max_pause`/`pad` menores + micro-cortes de enquadramento a cada 2-4s, punch-in/out alternado, encaixados em início de palavra ou na batida detectada pelo librosa), ênfase nas palavras-chave do Ollama (zoom-punch, shake, flash via `eq`, palavra gigante colorida no `.ass`, emoji PNG via Pillow + Noto Color Emoji, SFX), Ken Burns contínuo, speed ramp nos trechos de ação sem fala (`setpts` + `atempo`), color grade (curvas/`colorbalance`/`eq` ou LUT `.cube`), `unsharp`, vinheta, música de fundo com ducking e, num pós-processo, cold open (pico de energia nos 1-3s iniciais com texto grande + boom/whoosh) e loop no fim (`xfade` para o primeiro quadro). |
| `modules/sfx.py` | Biblioteca local de SFX: usa arquivos CC0 em `assets/sfx/<tipo>/` quando existem; senão sintetiza whoosh, boom, ding, pop e riser com numpy (sem download, sem direitos autorais). Monta a trilha de SFX do corte. |
| `modules/gpu_lifecycle.py` | **Ciclo de vida da GPU.** `gpu_stage(nome, release=[...])` delimita cada etapa que usa a placa: mede tempo e VRAM e, ao sair (com ou sem erro), descarrega o modelo da etapa (Whisper, Ollama com `keep_alive: 0`, Demucs, XTTS) e limpa o cache do PyTorch. Ao fim de todo job pesado o Celery chama `release_all()`. |
| `modules/hardsubs.py` | Heurística sem OCR para detectar legenda já queimada no vídeo. |
| `modules/scraper.py` | ViceScrap: busca e importação com yt-dlp. O Instagram usa os cookies da sessão salva. |
| `modules/repost.py` | ViceRepost: 9:16 com fundo desfocado, legenda traduzida e crédito. As regras ficam em `/config/repost_rules.json`. |

**Intensidades da edição dinâmica** (escolhidas no Auto-Clipper e no Editor; vão em `subtitle_style.intensity`; cada template tem um padrão e os presets virais também):

| | `clean` | `dynamic` | `insane` |
|---|---|---|---|
| Pausa máxima mantida | 0,30s | 0,22s | 0,15s |
| Micro-cortes de enquadramento | não | 2,4-3,8s (zoom 1,0-1,14) | 1,8-3,0s (zoom 1,0-1,24) + flash/whoosh no corte |
| Ênfase nas palavras-chave | 3 palavras gigantes, punch 6% | 6 palavras, punch 12%, flash nas fortes, 4 emojis, SFX | 10 palavras, punch 20% + shake, flash em todas, 8 emojis, SFX |
| Speed ramp | não | 1 trecho a 1,6x | até 3 trechos a 2x |
| Corte no beat (librosa) | não | sim | sim |
| Cold open + loop | não | sim | sim |
| Grade / sharpen | suave / 0,35 | vivid / 0,5 | punchy + vinheta / 0,65 |

**Intensidade `retencao` + template `gta_retencao` (Engenharia de Retenção, 5 camadas).** Preset "Engenharia de Retenção" no Auto-Clipper, pensado para streamer com webcam jogando GTA 6:

| Camada | O que o worker faz |
|---|---|
| 1. Hook | **Cold open** com o maior pico (grito, susto, risada, batida) da **parte final** do corte, 1,5-2,5s, nos primeiros 2s, com impacto + whoosh na virada para o início da narrativa (`dynamic_editor.plan_teaser_end`). Headline de 2 linhas com quebra de expectativa (o `viral_brain` pede 6-10 palavras; `generate_hook_ass(two_lines=True)`). |
| 2. Ritmo | Pausas entre falas de no máximo **0,15s** (`keep_intervals(merge_gap=0.15, pre_pad=0.05, post_pad=0.08)`: sobram 0,13s e 0,08s protegem o fim das vogais) e um estímulo visual **a cada 2-3s** (punch alternando facecam/gameplay). Reação audível (risada/grito) continua protegida até 1,2s. |
| 3. Enquadramento | `video_composer.render_retention_stack`: **facecam 40% em cima, gameplay 60% embaixo**, borda branca de 4px (sem tarja central). **Punch-in de 112-122% por região**: facecam em pico de voz/ênfase forte; gameplay em impacto (palavra de batida/tiro/explosão ou salto brusco de movimento, `retention.impact_times`). Vale para webcam sobreposta ao jogo (`screen_with_webcam`) e para o layout `split_screen` (B-Roll embaixo); nos demais layouts o punch vira zoom do quadro inteiro (`adapt_for_layout`) e a legenda vai para a safe zone inferior. |
| 4. Legenda | Anton CAIXA ALTA, 3 palavras por bloco, na linha divisória (y = 40% da altura), palavra ativa em **#FFD60A**, contorno preto de 6px. Sem palavra gigante solta. |
| 5. Som | Riser que estoura na palavra da polícia, sub-bass (boom) na batida/impacto, pop sutil (-21 dB) nas palavras-chave, **loop** do último quadro para o gancho (crossfade de 0,3s). Sem flash, shake, ramp nem música (copyright). |

Limites conhecidos: a transcrição não separa a fala do streamer de diálogos do jogo (Whisper ouve tudo; o Demucs não distingue voz humana de voz de personagem). O punch da facecam usa pico de voz como proxy de "expressão forte" (não há leitura de expressão facial nesse layout). Testes: `services/media-worker/tests/test_retention_engine.py` (inclui render real do split 40/60 quando há FFmpeg).

**Copyright (Content ID).** O resultado fica em `retention_map.copyright` (`risk_pct`, `reason`, `risky`, `music_removed`) e, depois da migration `20260107000000_copyright_risk.sql` + deploy do `worker-webhook`, também nas colunas `copyright_risk_pct`, `copyright_reason`, `copyright_risky`, `music_removed` e `copyright_blocked` (gerada). Um corte arriscado e não corrigido **não é agendado** (`scripts/agendar_automatico.py`), **fica fora do Pacote da semana** (`build_post_pack`) e **não é publicado** (`dispatch_due_posts` devolve o post para `pending` com o motivo). O Editor e Publicações mostram o selo e o botão "Re-renderizar sem música" (`subtitle_style.strip_music = true`; `false` força manter a trilha). Para varrer os clips já prontos: `docker exec vicescale_media_worker_celery python scripts/scan_copyright.py [--write]` (mede o MP4 renderizado; `--write` grava o bloqueio). A impressão digital Chromaprint (`fpcalc`) contra as músicas dos trailers ainda **não** foi feita.

**Limpeza e duração.** Antes da edição saem do corte a tela preta (`blackdetect`), a tela congelada/vinheta parada (`freezedetect`) e as frases de abertura, encerramento, branding ou patrocínio ("fala galera", "se inscreve", "ativa o sininho", "link na descrição", "patrocinado"...; `retention.junk_intervals`). Shorts têm **teto duro de 59s** (corpo cortado no fim de frase em 56s + cold open) e mínimo de 30s; vídeos longos ficam entre **5 e 8 min** (`viral_brain.CLIP_MODES`). Enquadramento: com rosto no quadro, o zoom total é limitado para manter cabeça + ombros (`zoom_cap`), ancorado na altura do rosto, sem shake em rosto grande, e o close-up caiu para 12%.

**Download parcial (Auto-Clipper, modo curto).** Baixa só o `bestaudio` (`source_audio.m4a`) e gera o WAV 16 kHz; depois que o `viral_brain` escolhe as janelas, baixa só o vídeo de cada uma (`downloader.download_section`: yt-dlp `download_ranges` com 2s de margem e `force_keyframes_at_cuts`, salvo em `section_<a>_<b>.mp4`). O corte renderiza nos tempos relativos ao trecho, e o banco continua com os tempos absolutos. Modo longo, vídeo sem fala, re-render, Multiplicador e dublagem baixam o vídeo inteiro. O cache por URL (`source_url.txt`) vale para o áudio e para os trechos: o vídeo inteiro de outro job tem prioridade, depois o áudio e os trechos.

Ajustes finos por job: `subtitle_style.dynamic = {"ramps": 0, "lut": "meu_lut", ...}` (qualquer chave de `INTENSITIES`). Assets opcionais em `services/media-worker/assets/` (`sfx/`, `music/`, `luts/`, ver o README da pasta). O vídeo longo usa a mesma intensidade, mas sem ramp, cold open nem loop. Para comparar as três intensidades no mesmo trecho: `docker exec vicescale_media_worker_celery python scripts/test_dynamic_render.py /tmp/vicescale/<job>/source.mp4 <início> <fim>` (saída em `/tmp/vicescale/_dynamic_test/`).

**Tasks Celery** (`tasks.py`, `publisher_tasks.py`): `process_auto_clipper`, `process_rerender_clip`, `process_faceless_generator`, `process_dubbing_translator`, `process_multiply_clip`, `import_to_broll`, `download_to_pc`, `build_broll_pack`, `repost_videos`, `run_repost_rules`, `build_post_pack`, `cleanup_temp_files`, `dispatch_due_posts` e `process_scheduled_post`.

---

## 6. Banco de dados (Supabase)

Migrations em `supabase/migrations/` (aplicadas no projeto da nuvem):

| Tabela | Conteúdo |
|---|---|
| `projects` | Um job do usuário (tipo `auto_clipper` / `faceless_generator` / `dubbing_translator`, status) |
| `source_media` | Vídeo de origem baixado (URL, caminho no storage, duração) |
| `b_roll_library` | Vídeos de fundo por categoria |
| `voice_profiles` | Amostras de voz para clonagem (engine `xtts_v2` / `f5_tts` / `kokoro` / `edge_tts`) |
| `viral_clips` | **Tabela central.** Cada corte, com status, `progress_pct`, início/fim, `viral_score`, `viral_reasoning`, título, descrição, `hook_text`, `transcript_word_json`, `segments_json`, layout, template, `output_storage_path`, thumbnail e `error_log`. **Publicada no Realtime.** |
| `scheduled_posts` | Agenda de publicação (`clip_id`, `platform`, `account`, `caption`, `hashtags`, `scheduled_for`, `status`, `error_log`) |

- **Status do clip:** `queued → downloading → transcribing → analyzing_ai → cloning_voice → tracking_faces → rendering_ffmpeg → generating_thumb → completed | failed`
- **Plataformas:** `tiktok`, `youtube_shorts`, `instagram_reels` (a migration `facebook_reels` adiciona o Facebook)
- **Buckets:** `raw_sources`, `b_rolls`, `voice_samples`, `music_library`, `rendered_clips`, `thumbnails`
- **RLS:** policies em `20260102000000_rls_policies.sql`. O worker e o agendador usam a `service_role`.

---

## 7. Edge Functions

| Function | Responsabilidade | Deploy |
|---|---|---|
| `dispatch-job` | Valida o payload (`auto_clipper`, `faceless_generator`, `dubbing_translator`, `rerender_clip`, `multiply_clip`), cria os registros e faz `POST` no worker | `--use-api` |
| `worker-webhook` | Recebe `{clip_id, status, progress_pct, output_storage_path, error_log, ...}` com `x-worker-secret` e grava em `viral_clips` | `--no-verify-jwt --use-api` |

Secrets necessários: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `WORKER_WEBHOOK_SECRET` e `MEDIA_WORKER_URL` (a URL do ngrok).

- `dispatch-job` valida o payload inteiro antes de gravar (UUIDs, limites, `source_url` só `http(s)://` ou `upload://`) e chama o worker com timeout de 20s. Se o worker estiver inacessível, o clip já sai como `failed` com o motivo, em vez de ficar `queued` para sempre.
- `worker-webhook` recusa tudo (500) se o `WORKER_WEBHOOK_SECRET` não estiver configurado nos secrets e compara o segredo em tempo constante.
- O worker reenvia o callback com espera crescente (5 tentativas para `completed`/`failed`, 2 para progresso), para o estado final de um corte não se perder numa oscilação de rede.

---

## 8. API do Media Worker

Base: `http://127.0.0.1:8000`. Pelo frontend, o caminho é `/api/worker/*` (um proxy em `app/api/worker/[...path]/route.ts`). Todas as rotas, menos `/health`, exigem o header `x-worker-secret` (comparado em tempo constante). **Sem `WORKER_WEBHOOK_SECRET` configurado o worker responde 503 a tudo**: como a API fica exposta pelo túnel, não existe modo "sem senha".

| Método | Rota | Uso |
|---|---|---|
| GET | `/health` | Healthcheck público: `status` (`ok`/`degraded`), `role`, `redis`, `queues` (jobs esperando nas filas `control` e `gpu`) e `telemetry`: VRAM em uso (publicada pelo worker Celery no Redis, já que a API não enxerga a GPU), disco livre da pasta de jobs, tempo médio dos últimos 50 cortes e tempo médio de cada etapa da GPU (`telemetry.py`) |
| POST | `/jobs/auto_clipper` | Cortes virais |
| POST | `/jobs/faceless_generator` | Vídeo faceless |
| POST | `/jobs/dubbing_translator` | Dublagem |
| POST | `/jobs/rerender_clip` | Re-renderizar após edição |
| POST | `/jobs/multiply_clip` | Variações de um corte |
| POST | `/jobs/scheduled_post` | Publicar um post |
| POST | `/uploads` | Upload de arquivos |
| POST | `/scrap/search` · `/scrap/import` · `/scrap/download` | ViceScrap |
| POST | `/library/pack` | Montar um pack de B-Roll a partir de buscas |
| POST | `/repost/run` · GET/POST `/repost/auto` | ViceRepost manual e regras automáticas |
| GET | `/accounts` | Contas logadas por rede |
| POST | `/posts/pack` | Pacote da semana (gravado em `C:\ViceScale\downloads`) |

---

## 9. Tarefas agendadas e automações

| O quê | Onde | Frequência |
|---|---|---|
| `dispatch_due_posts` | Celery beat (`celery_app.py`) | 60s |
| `cleanup_temp_files` (temporários com mais de 24h) | Celery beat | 1h |
| `reap_stale_jobs` (corte parado há mais de 4h num estado intermediário, ou post preso em `publishing` há mais de 2h, vira `failed`) | Celery beat | 15 min |
| `cleanup_published_clips` (MP4 publicado há mais de 7 dias sai do Storage) | Celery beat | 6h |
| `run_repost_rules` | Celery beat | 2h |
| Agendador 12/dia (YouTube Shorts, 8h–22h, ±7 min de variação, no mínimo 45 min entre posts) | `scripts/agendar_automatico.py`, aberto pelo `ViceScale.ps1` | 2 min |

O agendador (e os outros scripts de `scripts/`) acha o `.env` nesta ordem: a variável de ambiente `VICESCALE_ROOT`, a pasta do repositório em que o script está e, por último, o caminho da instalação original (`H:\Meu Drive\script video gta 6`). Em outra máquina, basta rodar o script de dentro do repositório ou definir `VICESCALE_ROOT`.

---

## 10. Frontend (painel)

Next.js 14 (App Router) + TypeScript + Tailwind + shadcn/ui + Lucide + Framer Motion. Visual dark (`#09090b`), bordas `zinc-800` e destaques rosa/magenta (`#ec4899`).

| Rota | Tela |
|---|---|
| `/` | Dashboard: status dos serviços (Supabase, Ollama, Worker, FFmpeg) e cortes recentes |
| `/templates` | Galeria dos templates de legenda |
| `/studio/auto-clipper` | Cortes virais e dublagem PT-BR |
| `/studio/faceless` | Faceless & Voz |
| `/editor` | Editor de Cortes (player vertical, metadados, multiplicar, agendar) |
| `/scrap` | ViceScrap |
| `/repost` | ViceRepost |
| `/library` | Biblioteca B-Roll |
| `/publicacoes` | Calendário, agendamento em lote e Pacote da semana |
| `/academy` | Guia de uso |

Variáveis em `apps/web/.env.local` (modelo: `.env.local.example`): `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` e as do proxy do worker.

---

## 11. MCP: controlar o ViceScale pelo Claude

O servidor `services/mcp/vicescale_mcp.py` (FastMCP via stdio) fica registrado em `.mcp.json`. Ferramentas:

`status_servicos`, `listar_projetos`, `listar_cortes`, `gerar_cortes`, `multiplicar_corte`, `gerar_video_faceless`, `agendar_cortes`, `publicar_agora`, `listar_publicacoes`, `buscar_videos_em_alta`, `importar_para_broll`, `repostar`, `montar_pack_broll`, `baixar_para_pc`.

As chaves vêm de `apps/web/.env.local` e `.env`. A instalação está em [`services/mcp/README.md`](./services/mcp/README.md). O `.mcp.json` usa caminhos absolutos da máquina original (`C:\ViceScale\mcp-venv` e `H:\Meu Drive\...`), então ajuste se clonar em outro lugar.

---

## 12. Instalação do zero

**Pré-requisitos:** Windows 10/11, Docker Desktop (WSL2 + suporte a GPU NVIDIA), driver NVIDIA recente, Node.js 18+, Python 3.11+, Supabase CLI e ngrok (com conta e domínio estático grátis).

```powershell
# 1. Clonar (de preferência FORA do Google Drive)
git clone https://github.com/rspgameplay-ui/vicescale-local.git C:\dev\vicescale
cd C:\dev\vicescale

# 2. Variáveis
copy .env.example .env                                 # preencha SUPABASE_URL, SERVICE_ROLE_KEY, WORKER_WEBHOOK_SECRET...
copy apps\web\.env.local.example apps\web\.env.local

# 3. Supabase (nuvem): aplicar migrations e publicar functions
supabase login
supabase link --project-ref wblbozrbadttjosxgbzk
supabase db push
supabase secrets set SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... WORKER_WEBHOOK_SECRET=... MEDIA_WORKER_URL=https://SEU-DOMINIO.ngrok-free.dev
supabase functions deploy dispatch-job --use-api
supabase functions deploy worker-webhook --no-verify-jwt --use-api

# 4. Worker (o build usa C:\ViceScale\build\media-worker — o rebuild-worker.ps1 copia)
powershell -ExecutionPolicy Bypass -File .\rebuild-worker.ps1
docker compose up -d
docker exec vicescale_ollama ollama pull qwen2.5:3b
curl.exe http://127.0.0.1:8000/health

# 5. Túnel
ngrok http 8000 --url=SEU-DOMINIO.ngrok-free.dev

# 6. Frontend
powershell -ExecutionPolicy Bypass -File .\iniciar-frontend.ps1   # http://localhost:3000

# 7. (Opcional) MCP + agendador + login nas redes
python -m venv C:\ViceScale\mcp-venv
C:\ViceScale\mcp-venv\Scripts\python.exe -m pip install "mcp>=1.2,<2" httpx playwright
copy scripts\agendar_automatico.py C:\ViceScale\
powershell -ExecutionPolicy Bypass -File .\conectar-redes.ps1
```

Antes de subir, crie as pastas que o compose monta: `C:\ViceScale\{downloads,config,browser_sessions,broll_pack}`.

Fora do Google Drive, os espelhos em `C:\ViceScale\web` e `build` deixam de ser necessários, mas os scripts continuam funcionando.

Na primeira execução o worker baixa os modelos do Whisper (`medium`) e do XTTS-v2 (~3,5 GB no total), que ficam guardados nos volumes `model_cache` e `tts_models`. A imagem do worker tem cerca de 14 GB.

---

## 13. Uso no dia a dia

1. Dois cliques em **`Abrir ViceScale.bat`**. Ele sobe o Docker, os containers, o ngrok (domínio fixo), o frontend e o agendador, e abre o `localhost:3000`. Com o **modo sem cliques** instalado (`instalar-sem-cliques.ps1`) nada disso é preciso: ao ligar o notebook tudo sobe sozinho e basta abrir o atalho **ViceScale**. Para processar na GPU da AWS em vez da RTX local, veja [docs/DEPLOY-NUVEM.md](docs/DEPLOY-NUVEM.md).
2. **Auto-Clipper:** cole o link, escolha o modo e o template e clique em *Gerar Cortes Virais*.
3. Acompanhe no **Editor**, ajuste o que precisar e re-renderize.
4. Os cortes prontos entram sozinhos na agenda (12 por dia). Em **Publicações**, gere o *Pacote da semana* e programe no YouTube Studio, ou ligue `AUTO_PUBLISH=1` para postar pelo navegador.
5. Depois de mexer no Python, rode `rebuild-worker.ps1`. Uma vez por semana, ou se o C: encher, rode `manutencao.ps1`.

---

**Acesso de mais de uma pessoa (Renan + Yan).** O Yan usa o painel pelo navegador, via Tailscale, sem instalar o projeto. Passo a passo, permissões e limitações em [docs/ACESSO-REMOTO.md](docs/ACESSO-REMOTO.md); o PC do Renan se prepara com `compartilhar-acesso.ps1`.

---

## 14. Scripts PowerShell

| Script | O que faz |
|---|---|
| `ViceScale.ps1` / `Abrir ViceScale.bat` | Sobe tudo de forma idempotente (só inicia o que estiver parado) |
| `iniciar-frontend.ps1` | Espelha `apps/web` em `C:\ViceScale\web` a cada 3s e roda o `npm run dev` |
| `rebuild-worker.ps1` | `robocopy` do worker para `C:\ViceScale\build`, depois `docker compose up -d --build` e `prune`. Com `-Nuvem`, usa `docker-compose.cloud.yml` (imagem leve + autoscaler) |
| `instalar-sem-cliques.ps1` | (Admin, uma vez) tarefa agendada no login, ngrok como serviço, Docker Desktop sem painel e atalho na área de trabalho. Detalhes e `-Desinstalar` em [docs/DEPLOY-NUVEM.md](docs/DEPLOY-NUVEM.md) |
| `vicescale-silencioso.ps1` / `iniciar-frontend-prod.ps1` | Rodados pela tarefa agendada: sobem tudo sem janelas; o painel roda em produção |
| `publicar-supabase.ps1` | Login e deploy das 2 Edge Functions a partir de `C:\ViceScale\deploy` |
| `conectar-redes.ps1` | Login no navegador (Playwright) por rede e conta (`-Conta canal2`) |
| `manutencao.ps1` | `prune` de imagens e cache, temporários com mais de 24h, `fstrim` e compactação do `.vhdx` do Docker (precisa de admin) |

---

## 15. Variáveis de ambiente

Veja [`.env.example`](./.env.example). As principais:

| Variável | Padrão | Nota |
|---|---|---|
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | — | Projeto da nuvem. **Nunca commitar.** |
| `WORKER_WEBHOOK_SECRET` | — | **Obrigatória.** O mesmo valor no `.env`, em `apps/web/.env.local` e nos secrets das Edge Functions |
| `OLLAMA_MODEL` | `qwen2.5:3b` | O `llama3.1` (8B) foi morto por OOM nesta máquina |
| `WHISPER_MODEL_SIZE` | `small` | 2–3x mais rápido que `medium`; precisão suficiente para legendas PT-BR |
| `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE` | `auto` / `int8` | |
| `TTS_ENGINE` | `xtts_v2` | Fallback para `EDGE_TTS_VOICE=pt-BR-AntonioNeural` |
| `AUTO_PUBLISH` | `0` (no compose) | `1` publica pelo navegador |
| `COQUI_TOS_AGREED` | `1` (no compose) | Sem isso, o XTTS trava num `input()` |
| `COPYRIGHT_MUSIC_THRESHOLD` | `0.05` | Fração de "música" (0-1) a partir da qual o corte é arriscado |
| `COPYRIGHT_AUTOFIX` | `1` | Corte arriscado já sai sem a trilha original |
| `COPYRIGHT_MUSIC_BED` | `0` | `1` põe a primeira faixa de `assets/music/` no lugar da trilha removida |

---

## 16. Decisões técnicas e porquês

- **O projeto mora no Google Drive (`H:`)**, e o Drive (a) corrompe o `node_modules`, (b) não é visível para o Docker e (c) é lento ou fica desatualizado para o build. Por isso existem os espelhos em `C:\ViceScale\` e o código vai **dentro da imagem** (COPY), não por volume.
- **Uma imagem só** (`vicescale-media-worker:latest`) para a API e para o Celery, o que economiza cerca de 14 GB.
- **Celery com `--concurrency=1` e `--max-memory-per-child=3000000`:** cada processo carrega Whisper e XTTS, e o Ollama disputa a RAM. O processo é reciclado quando passa de 3 GB.
- **Divisão da GPU (RTX 3050, 4 GB):** Whisper, Demucs e NVENC usam a GPU. O Ollama divide entre GPU e CPU sozinho, e o XTTS fica na CPU.
- **`OLLAMA_KEEP_ALIVE=2m`** libera ~2 GB entre vídeos.
- **ngrok com domínio fixo,** para não precisar trocar o `MEDIA_WORKER_URL` a cada reinício.
- **Publicação manual por padrão** (`AUTO_PUBLISH=0`): o upload automatizado pelo navegador é frágil (mudanças de UI, captchas). O Pacote da semana + YouTube Studio é mais confiável.
- **Edição dinâmica num passe só + pós-processo curto:** zoom/punch/shake/Ken Burns são um único `zoompan` com expressão por quadro (sem `split`/`concat` de dezenas de pedaços, que obrigaria o FFmpeg a guardar o vídeo inteiro na RAM). O speed ramp é um `setpts` por partes no vídeo e `atempo` no WAV. Cold open e loop precisam reordenar o vídeo, então o primeiro passe sai como intermediário quase sem perda (NVENC `constqp 17` / x264 `crf 15`) e o segundo passe aplica teaser + `xfade` com o bitrate final.
- **SFX sintetizados por padrão:** evita baixar packs de terceiros (licença incerta) e funciona offline; quem quiser sons próprios coloca arquivos CC0 em `assets/sfx/`.
- **Palavras-chave pelo Ollama com fallback heurístico:** se a IA falhar ou demorar, números, valores, palavras de choque e exclamações viram ênfase do mesmo jeito. O corte nunca falha por causa disso.
- **Copyright pelos stems, sem fingerprint:** a mesma separação Demucs que já roda para o ducking diz quanto do áudio é música. Não depende de banco de músicas e pega qualquer trilha, não só as conhecidas. Remover bateria/baixo e baixar o "other" tira a melodia reconhecível pelo Content ID sem perder a voz. O bloqueio fica em `retention_map` (funciona sem migration) e é espelhado em colunas quando a migration estiver aplicada.
- **Download parcial no Auto-Clipper:** para escolher os cortes só é preciso o áudio. Baixar o vídeo de 1 h inteiro para usar 5 trechos de 60 s era o passo mais lento do job.
- **`zoompan` fica.** Medido no FFmpeg 6.1 (1080x1920, 30 fps, 20 s, mesma expressão de zoom + shake): `zoompan` com `d=1` custou ~1,1 s de filtro; o equivalente `scale=eval=frame` + `crop` custou ~3,4 s (redimensiona o quadro inteiro antes de cortar). Trocar deixaria o render mais lento.
- **Demucs continua com 4 stems.** O `htdemucs` calcula as quatro fontes de qualquer jeito (`--two-stems` só soma as outras três depois), e o `music_risk` usa bateria, baixo e "other" separados. O que mudou: os pesos saem da VRAM logo após a separação.
- **Sem espelho fora do Google Drive.** `rebuild-worker.ps1` e `iniciar-frontend.ps1` detectam se o repositório está no Drive; num disco local rodam direto da pasta (sem `robocopy`). Os `docker-compose*.yml` aceitam `VICESCALE_WORKER_DIR` e `VICESCALE_DATA` (padrão: `C:/ViceScale/...`).
- **No Windows, use `127.0.0.1` em vez de `localhost`** (problema de IPv6 do Docker Desktop).

---

## 17. Problemas comuns

| Sintoma | Causa / solução |
|---|---|
| "Media Worker" vermelho no dashboard | Os containers não subiram ou a porta 8000 está ocupada. `docker logs vicescale_media_worker_api` |
| Job parado em `queued` | A Edge Function não alcança o worker. Confira o ngrok e o `MEDIA_WORKER_URL` |
| "Nenhum b_roll encontrado" | Biblioteca B-Roll vazia para a categoria escolhida |
| Ollama "signal: killed" / 500 | Falta de RAM. Use `qwen2.5:3b` ou aumente a memória em Docker Desktop → Resources |
| "Sem sessão salva" / "Sessão expirou" | Rode `conectar-redes.ps1` para aquela rede |
| XTTS demora muito na primeira vez | Está baixando o modelo (~2 GB). `docker logs vicescale_media_worker_celery` |
| Vídeo não aparece no player | Bucket `rendered_clips` não está público ou o upload falhou. Veja o `error_log` no Editor |
| C: cheio | `manutencao.ps1` |
| Mudança no Python não teve efeito | Faltou rodar `rebuild-worker.ps1` (o código fica dentro da imagem) |

---

## 18. Estado atual e próximos passos

**Pronto:**
- Fases 1, 2 e 3 do `CLAUDE.md`: os 8 módulos, as Edge Functions e o frontend completo
- Os extras: retenção, áudio master, hardsubs, ViceScrap, ViceRepost, multiplicador, contas múltiplas, MCP e agendador

**Em uso:** nicho GTA 6, publicando no YouTube Shorts com 12 por dia. O TikTok está desativado por enquanto em `conectar-redes.ps1`. Há uma regra de repost ativa para `#GTAVI` (YouTube, mínimo de 50k views, 5 por dia).

**Pendências conhecidas:**
- **Banco aberto para a chave pública.** As policies de RLS são "allow all" para `anon` (`20260102000000_rls_policies.sql`) e a `dispatch-job` não exige login. Quem tiver a chave publicável (ela está no `.env.local.example` e em qualquer navegador que abra o painel) lê, altera e apaga tudo, e enfileira jobs no PC. A correção é ligar o Supabase Auth (login no painel) e restringir as policies a `authenticated`.
- Rotacionar a `service_role key` e o Personal Access Token do Supabase. Os dois foram expostos em chat durante o setup.
- A imagem do worker continua com ~14 GB: quase tudo é PyTorch + bibliotecas CUDA (exigidos por XTTS-v2 e Demucs) mais um segundo conjunto CUDA 12 para o faster-whisper. Fixar o torch numa versão cu12 eliminaria a duplicata, mas precisa ser validado num build real na máquina com GPU.
- Depois de atualizar o código, publicar de novo as Edge Functions (`publicar-supabase.ps1`) e reiniciar o worker (`rebuild-worker.ps1`).

---

## 19. Testes e CI

O pipeline pesado (Whisper, XTTS, Demucs, FFmpeg) só roda de verdade na máquina com GPU, mas a lógica em volta dele tem testes unitários que rodam em segundos, sem GPU, sem modelos e sem rede:

```bash
pip install -r services/media-worker/requirements-ci.txt
```

```bash
cd services/media-worker && pytest -q
```

| Arquivo | O que cobre |
|---|---|
| `tests/test_api.py` | Autenticação de todas as rotas (segredo ausente, errado, não configurado), limites dos jobs, upload em streaming, path traversal, recebimento de masters |
| `tests/test_webhook_client.py` | Novas tentativas do callback de progresso (rede, 5xx, 4xx) |
| `tests/test_publisher.py` | Backoff de publicação, erros permanentes, reivindicação de posts sem duplicar, bloqueio por copyright, reaper de jobs travados |
| `tests/test_gpu_and_telemetry.py` | Liberação de modelos por etapa (inclusive quando a etapa falha), telemetria no Redis e no `/health` |
| `tests/test_pipeline_helpers.py` | Janelas de corte (clamp, snap em fim de frase), remapeamento da legenda após cortar silêncios, os 5 templates `.ass`, roteamento das filas `control`/`gpu` e o beat |
| `services/autoscaler/test_autoscaler.py` | Decisões de ligar/desligar a GPU (`python test_autoscaler.py`) |

`tests/conftest.py` troca `faster-whisper` e `mediapipe` por stubs e oferece a fixture `fake_supabase` (um query builder em memória que registra cada chamada).

O GitHub Actions (`.github/workflows/ci.yml`) roda em todo push na `main` e em todo pull request: `ruff check .` (configurado em `ruff.toml`), os testes acima, `tsc`/ESLint/`next build` do painel e `deno check` das duas Edge Functions.
