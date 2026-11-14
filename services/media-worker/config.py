"""Configuração central do Media Worker, carregada via variáveis de ambiente."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"

    whisper_model_size: str = "medium"
    whisper_device: str = "auto"
    whisper_compute_type: str = "int8"
    # Trechos transcritos em paralelo na GPU (batched). 8 cabe nos 4 GB da RTX 3050 com o "small".
    whisper_batch_size: int = 8

    tts_engine: str = "xtts_v2"
    xtts_model_name: str = "tts_models/multilingual/multi-dataset/xtts_v2"
    edge_tts_voice: str = "pt-BR-AntonioNeural"

    media_worker_tmp_dir: str = "/tmp/vicescale"
    worker_webhook_url: str = "http://127.0.0.1:54321/functions/v1/worker-webhook"
    worker_webhook_secret: str = "change-me-local-secret"

    supabase_url: str = "http://127.0.0.1:54321"
    supabase_service_role_key: str = ""

    # Modo nuvem (worker GPU na AWS): URL da API do PC pela rede privada (Tailscale),
    # ex.: http://100.x.y.z:8000. Por ela a GPU busca os vídeos enviados do PC e
    # devolve o master em qualidade cheia (sem passar pelo Storage, que no plano
    # grátis do Supabase limita arquivos a 50 MB). Vazio = tudo local.
    control_api_url: str = ""


settings = Settings()
