# ViceScale Local

**ViceScale Local** is an open-source, self-hosted, privacy-first platform for turning long-form videos into viral 9:16 vertical clips for **YouTube Shorts**, **TikTok**, and **Instagram Reels**—running entirely on your own hardware.

---

## Why ViceScale Local?

Most AI clipping tools lock your workflow behind expensive monthly subscriptions, watermarked exports, and closed SaaS platforms where you have to upload raw footage to third-party servers.

ViceScale Local gives you full ownership of your media and pipeline:

- **100% Local AI & Rendering:** Transcription (`faster-whisper`), viral moment detection (`Ollama`), face tracking (`MediaPipe` + `OpenCV`), audio stem separation (`Demucs`), and 9:16 rendering (`FFmpeg`) all run on your own machine.
- **Zero Per-Minute SaaS Fees:** Process as many hours of video as your hardware allows without credit limits.
- **Privacy-First:** Raw videos, transcripts, and browser sessions never leave your infrastructure.

---

## Features & Processing Pipeline

1. **Video Ingestion (`modules/downloader.py`)**
   - Downloads videos from URLs via `yt-dlp` or accepts direct local file uploads through the FastAPI worker.
2. **Local Transcription (`modules/transcriber.py`)**
   - Word-level timestamps generated locally using `faster-whisper` (CTranslate2 with CUDA 12 GPU acceleration or CPU `int8` fallback).
3. **Viral Moment Detection (`modules/viral_brain.py`)**
   - Analyzes transcripts using a local LLM via `Ollama` (default: `qwen2.5:3b`) to identify high-retention hooks, narrative arcs, and clip boundaries.
4. **9:16 Reframing & Dynamic Editing (`modules/face_tracker.py`, `modules/dynamic_editor.py`, `modules/video_composer.py`)**
   - Smart face tracking with `MediaPipe` and `OpenCV` for single-speaker `smart_face_crop`.
   - Split-screen layouts (e.g., 40% facecam / 60% gameplay) with borders, punch-in zoom, and cold-open hooks.
5. **Audio Mastering & Copyright Protection (`modules/audio_master.py`)**
   - Separates voice and background music stems with `Demucs` for automated ducking and Content ID music-risk checks.
6. **Burned-In Subtitles (`modules/subtitle_engine.py`, `modules/hardsubs.py`)**
   - Generates styled `.ass` karaoke-style subtitles and burns them into the final 9:16 MP4 export via `FFmpeg`.
7. **Faceless Generation & Publishing (`modules/voice_cloner.py`, `modules/thumbnail_and_publisher.py`)**
   - Optional local TTS/voice cloning (`Coqui XTTS-v2` with `edge-tts` fallback) and `Playwright`-based social scheduling.

---

## Project Structure

```text
vicescale-local/
├── apps/
│   └── web/                    # Next.js 14 + Tailwind CSS + Radix UI studio dashboard
├── services/
│   ├── media-worker/           # FastAPI + Celery + Redis Python media pipeline
│   │   ├── modules/            # Core modules (downloader, transcriber, viral_brain, face_tracker, etc.)
│   │   ├── tests/              # Pytest unit and FFmpeg integration tests
│   │   ├── main.py             # FastAPI worker HTTP API
│   │   ├── tasks.py            # Celery async video processing tasks
│   │   └── requirements.txt    # Python dependencies
│   └── mcp/                    # MCP server integration (vicescale_mcp.py)
├── supabase/
│   ├── functions/              # Edge Functions (dispatch-job, worker-webhook)
│   └── migrations/             # Postgres schema and RLS policies
├── docker-compose.yml          # Local stack: Redis, Ollama, Media Worker API & Celery
├── .env.example                # Environment variable template
└── LICENSE                     # MIT License
```

---

## Prerequisites & Quickstart

### Prerequisites
- **Docker & Docker Compose** (with NVIDIA Container Toolkit for GPU acceleration)
- **Python 3.10+** & **FFmpeg** (if running the media worker natively outside Docker)
- **Node.js 20+** & **npm** (for the `apps/web` Next.js dashboard)
- **Supabase** project (cloud or local via `supabase start`)

### 1. Configure Environment Variables

```bash
cp .env.example .env
```

Edit `.env` and set your `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, and a strong `WORKER_WEBHOOK_SECRET`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 2. Start the Backend Services (Docker)

```bash
docker compose up -d --build
```

This starts `redis`, `ollama`, `media-worker-api` (port `8000`), and `media-worker-celery`.

### 3. Run the Media Worker Natively (Optional)

If you prefer running the Python worker in a local virtual environment:

```bash
cd services/media-worker
python -m venv .venv
# Windows: .venv\Scripts\activate | Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

In a second terminal, start the Celery worker:

```bash
celery -A celery_app worker --loglevel=info
```

### 4. Start the Web Dashboard

```bash
cd apps/web
npm install
npm run dev
```

Open `http://localhost:3000` in your browser.

---

## Roadmap & Contributing

Contributions are welcome! Whether you want to improve face-tracking heuristics, add new subtitle templates, or optimize FFmpeg filtergraphs, feel free to open an issue or submit a pull request.

Planned improvements:
- Full English localization of the web studio UI and documentation
- Automated GitHub Actions CI for `pytest` and Next.js `lint` / `typecheck`
- Additional 9:16 layout templates and multi-speaker active-speaker switching
- One-command local setup script for Linux/macOS

---

## License

This project is licensed under the [MIT License](LICENSE).
