# Plano de refatoração do pipeline (13/11/2026)

Medições reais do lote de 12/11 (logs `[timing]` do worker, RTX 3050 4 GB, 10 GB de RAM no WSL, internet ~1,4 MB/s).

## 1. Análise de gargalos

### Short (podcast_split, ~60 s de vídeo final) — antes
| Etapa | Tempo | Causa |
|---|---|---|
| Transcrição (Whisper small, batched na GPU) | 30-67 s | ok (já era 3,8x mais rápida que o sequencial) |
| **IA de seleção (qwen2.5:7b)** | **125-283 s** | o 7B avaliava **todos** os capítulos (4-7 chamadas cada), mesmo para gerar 1 corte; 7B não cabe na VRAM (55% CPU / 45% GPU) |
| Detecção de rosto/cena | 18-47 s | ok |
| Faixa de B-roll + preparo | 80-191 s | uma peça de FFmpeg por vez, em série |
| Render final | 38-128 s | 2 passes (intermediário + final) por causa do cold open/loop |
| Thumbnail + upload | 15-35 s | internet |

### Qualidade
- **Causa principal:** o encoder mirava **46 MB por arquivo** (limite do Supabase grátis). Num vídeo longo de 7 min isso dava **< 1 Mbps em 1080p** → artefatos. O mesmo arquivo era o que ia para o YouTube.
- Fonte baixada em até 1080p (ok), escala com Lanczos (ok), `yuv420p` (ok), AAC 192k (ok).

### Publicação
- Studio no Chromium headless do Docker é bloqueado ("navegador não suportado") → publicador no Windows com Chrome real (perfil próprio, CDP local).
- Em 12/11 o publicador **travou sem erro** (processo vivo, fila parada) e o canal bateu o **limite diário de envios** do YouTube.

## 2. Arquitetura recomendada (100% local / open-source — regra do projeto)
- **LLM:** Ollama local. `qwen2.5:3b` (cabe inteiro na GPU) para tarefas fáceis (rotular blocos/capítulos); `qwen2.5:7b` só para avaliar os melhores candidatos e conferir título/gancho dos cortes finais. APIs pagas (Groq, Together, OpenAI) estão fora pela regra "custo zero de API".
- **Render:** FFmpeg nativo com `filter_complex`, NVENC na RTX, peças independentes em paralelo, master em qualidade constante.
- **Fila:** já existe (FastAPI + Celery/Redis + webhook Supabase). Publicação desacoplada: `scheduled_posts` (Supabase) → `publicador_chrome.py` (Windows) → YouTube Studio.
- **APIs oficiais:** YouTube Data API v3 exige projeto Google Cloud + auditoria (sem ela os vídeos ficam privados; ~6 envios/dia de cota). Instagram Graph API e TikTok Content Posting API exigem app aprovado. Ficam como fase 2; hoje o Studio via Chrome é o caminho que funciona.

## 3. Código / configurações aplicadas

### Encoder do master (`video_composer.codec_args`)
```
-c:v h264_nvenc -preset p5 -tune hq -rc vbr -cq 20 -b:v 0 -maxrate 12000k -bufsize 24000k
-spatial-aq 1 -temporal-aq 1 -aq-strength 8 -bf 3 -profile:v high -pix_fmt yuv420p
-c:a aac -b:a 192k -movflags +faststart
```
Sem GPU: `libx264 -preset medium -crf 18 -maxrate 12M`. O master vai para `C:\ViceScale\renders\<clip>.mp4`; o Supabase recebe só uma prévia (≤ 49 MB). O publicador usa o master e apaga depois de publicar; masters com mais de 7 dias são apagados.

### Seleção de cortes (`viral_brain.select_topic_windows`)
1. `chapterize` com o 3B (blocos de ~18 s → "novo assunto? + rótulo").
2. Triagem **sem LLM** (`_prescore`): duração 30-75 s, números, palavras de gancho, pergunta no começo.
3. O 7B avalia só os `2×N+2` melhores e para quando já tem cortes suficientes. Schema:
   `{"payoff_sentence": int, "ends_on_conclusion": bool, "score": int, "title": "...", "hook_text": "..."}`
4. Título e gancho conferidos (PT-BR, **sem erro de ortografia**, só fatos do texto) **apenas** nos cortes finais.

### Ritmo (referências analisadas)
| Referência | Duração | Troca de imagem | Formato |
|---|---|---|---|
| OE4iP2ZLvRU (Game Shark, 652 mil) | 31 s | a cada 1,4 s | locutor em cima + gameplay embaixo, legenda amarela na divisa, logos (Rockstar, GTA V, Xbox) quando citados |
| wwnXNhCQTLc (6,7 mi) | 21 s | a cada 2,1 s | comparação GTA 5 x GTA 6 empilhada, 1 palavra por vez |
| zWhqo8_WL8E (2 mi) | 19 s | a cada 2,8 s | comparação GTA IV/V/VI com setas |
O `podcast_split` já segue o 1º formato (troca a cada ~1,5-2 s, pausas > 0,22 s cortadas). Agora só entra quando há locutor de verdade (talking head/webcam); vídeo que já é trailer narrado vai para o layout normal.

### Publicação (`scripts/publicador_chrome.py`)
- Teto de 25 min por envio (`asyncio.wait_for`) → nunca mais trava a fila.
- Detecta "limite diário de envios": não gasta tentativa, reagenda de hora em hora.
- Batimento em `C:\ViceScale\publicador.heartbeat` + modo `--watchdog` (reinicia se travar, liga se caiu), rodado pela tarefa do Windows a cada 10 min.
- Corrigido: no Windows `os.kill(pid, 0)` MATA o processo; a checagem de "já está rodando" (publicador e agendador) agora só consulta o status.
- Modo `--programar-todos` (enviar já com "Programar" do Studio): escrito, **ainda não validado** (seletor de data).

## 4. Plano de execução e status
| # | Item | Ganho | Status |
|---|---|---|---|
| 1 | IA: triagem + 7B só nos melhores + 3B nos rótulos | seleção 125-283 s → **75 s** | ✅ no ar, medido |
| 2 | B-roll em paralelo (3 FFmpeg) | preparo 80-191 s → **38-67 s** | ✅ no ar, medido |
| 3 | Master em qualidade constante + prévia para o Supabase | fim dos artefatos (7 min: < 1 Mbps → até 12 Mbps) | ✅ no ar, testado (78 MB master / 41 MB prévia) |
| 4 | Publicador à prova de trava + limite diário | posts de hoje saem sozinhos | ✅ rodando |
| 5 | Watchdog como tarefa agendada do Windows (a cada 10 min) | sobrevive a travas e a reinício do PC | ✅ ativo ("ViceScale - publicador (watchdog)") |
| 6 | Render em 1 passe (sem intermediário do cold open/loop) | -30 a -60 s por short | próximo |
| 7 | Logos/ícones quando a marca é citada (estilo OE4i) | retenção | precisa de um pacote de PNGs de logos |
| 8 | Formato "comparação GTA 5 x GTA 6" (o de 6,7 mi) | novo formato faceless | precisa de footage pareado |
| 9 | Validar "Programar" do Studio | PC não precisa estar ligado na hora | depois que o limite liberar |
