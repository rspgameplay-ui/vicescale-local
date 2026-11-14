"""Módulo 2: Transcrição word-level e tradução via faster-whisper.

Detecta GPU CUDA automaticamente (fallback para CPU int8) e retorna a lista
exata de palavras com {word, start, end, probability} em milissegundos, pronta
para alimentar o subtitle_engine.py (Módulo 6) e o viral_brain.py (Módulo 3).
"""
from dataclasses import dataclass, field

from faster_whisper import WhisperModel

from config import settings

_model_cache: dict[str, WhisperModel] = {}


@dataclass
class WordTimestamp:
    word: str
    start_ms: int
    end_ms: int
    probability: float


@dataclass
class TranscriptionResult:
    language: str
    full_text: str
    words: list[WordTimestamp] = field(default_factory=list)


def _detect_device_and_compute_type() -> tuple[str, str]:
    if settings.whisper_device != "auto":
        return settings.whisper_device, settings.whisper_compute_type

    try:
        import torch

        if torch.cuda.is_available():
            # int8_float16: ~1 GB de VRAM no modelo medium (a RTX 3050 tem 4 GB).
            return "cuda", "int8_float16"
    except ImportError:
        pass

    return "cpu", settings.whisper_compute_type or "int8"


def _get_model() -> WhisperModel:
    device, compute_type = _detect_device_and_compute_type()
    cache_key = f"{settings.whisper_model_size}:{device}:{compute_type}"
    if cache_key not in _model_cache:
        try:
            _model_cache[cache_key] = WhisperModel(settings.whisper_model_size, device=device, compute_type=compute_type)
        except Exception as exc:  # noqa: BLE001 - sem GPU/bibliotecas CUDA: segue em CPU
            if device == "cpu":
                raise
            print(f"[transcriber] GPU indisponível ({exc}); usando CPU")
            cache_key = f"{settings.whisper_model_size}:cpu:int8"
            if cache_key not in _model_cache:
                _model_cache[cache_key] = WhisperModel(settings.whisper_model_size, device="cpu", compute_type="int8")
    return _model_cache[cache_key]


def transcribe_audio(audio_path: str, language: str | None = None) -> TranscriptionResult:
    """Transcreve o áudio com timestamps exatos por palavra (word_timestamps=True)."""
    model = _get_model()

    try:
        if model.model.device == "cuda":
            # Batched (faster-whisper >= 1.1): transcreve vários trechos de voz em
            # paralelo na GPU, ~3x mais rápido em vídeos de 5-20 min. Na CPU o
            # ganho some e custa RAM, então só na GPU.
            from faster_whisper import BatchedInferencePipeline

            segments, info = BatchedInferencePipeline(model=model).transcribe(
                audio_path,
                language=language,
                word_timestamps=True,
                batch_size=settings.whisper_batch_size,
            )
        else:
            segments, info = model.transcribe(
                audio_path,
                language=language,
                word_timestamps=True,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
            )
        segments = list(segments)
    except ValueError:
        # O filtro de voz (VAD) descartou o áudio inteiro e a detecção de idioma
        # do faster-whisper quebra ("max() arg is an empty sequence"). Fala baixa
        # sob música/jogo às vezes é descartada por engano: tenta sem o filtro.
        segments, info = model.transcribe(
            audio_path, language=language or "pt", word_timestamps=True, vad_filter=False,
        )
        segments = [s for s in segments if s.no_speech_prob < 0.6]

    words: list[WordTimestamp] = []
    full_text_parts: list[str] = []

    for segment in segments:
        full_text_parts.append(segment.text.strip())
        if not segment.words:
            continue
        for w in segment.words:
            words.append(
                WordTimestamp(
                    word=w.word.strip(),
                    start_ms=int(w.start * 1000),
                    end_ms=int(w.end * 1000),
                    probability=float(w.probability),
                )
            )

    return TranscriptionResult(
        language=info.language,
        full_text=" ".join(full_text_parts),
        words=words,
    )


def words_to_json(result: TranscriptionResult) -> list[dict]:
    """Serializa os timestamps por palavra para persistência em `source_media.transcript_word_json`."""
    return [
        {
            "word": w.word,
            "start_ms": w.start_ms,
            "end_ms": w.end_ms,
            "probability": w.probability,
        }
        for w in result.words
    ]



def release_gpu() -> None:
    """Tira o Whisper da placa de vídeo depois da transcrição: a IA local
    (Ollama) e o Demucs precisam da VRAM (a RTX 3050 tem só 4 GB)."""
    _model_cache.clear()
    try:
        import gc

        import torch

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass
