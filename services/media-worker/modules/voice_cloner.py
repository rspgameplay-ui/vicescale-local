"""Módulo 5: Clonagem de voz, narração IA e dublagem — 100% open-source.

Engine primária: Coqui XTTS-v2 (clonagem zero-shot a partir de 6-10s de áudio).
Fallbacks rápidos: edge-tts (vozes neurais da Microsoft, gratuitas) e
kokoro-onnx (modelo leve local), usados quando XTTS não está disponível/for
lento demais ou quando não há amostra de voz para clonar.
"""
import asyncio
import os

from config import settings

_xtts_model = None


class VoiceCloningError(Exception):
    pass


def _allow_xtts_checkpoint_classes() -> None:
    """torch>=2.6 carrega checkpoints com weights_only=True e recusa as
    classes de config do XTTS. Liberamos SÓ essas classes conhecidas
    (allowlist oficial do PyTorch), sem desligar a proteção geral."""
    import torch

    if not hasattr(torch.serialization, "add_safe_globals"):
        return
    from TTS.config.shared_configs import BaseDatasetConfig
    from TTS.tts.configs.xtts_config import XttsConfig
    from TTS.tts.models.xtts import XttsArgs, XttsAudioConfig

    torch.serialization.add_safe_globals([XttsConfig, XttsAudioConfig, BaseDatasetConfig, XttsArgs])


def _get_xtts_model():
    global _xtts_model
    if _xtts_model is None:
        from TTS.api import TTS

        _allow_xtts_checkpoint_classes()
        _xtts_model = TTS(settings.xtts_model_name)
    return _xtts_model


def release_model() -> None:
    """Solta o XTTS-v2 (~2 GB): entre uma narração e o render ninguém precisa dele."""
    global _xtts_model
    if _xtts_model is None:
        return
    _xtts_model = None
    import gc

    gc.collect()


def prepare_speaker_sample(input_path: str, output_path: str, start_s: float = 0.0, max_seconds: float = 12.0) -> str:
    """Converte qualquer áudio/vídeo em WAV mono 22.05kHz de até ~12s — o
    formato que o XTTS espera. Amostras longas (ex: o áudio inteiro de um
    vídeo) só deixam a clonagem lenta e pesada sem melhorar o timbre."""
    import subprocess

    result = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{start_s:.2f}", "-i", input_path, "-t", f"{max_seconds:.2f}",
         "-vn", "-ac", "1", "-ar", "22050", "-af", "loudnorm", output_path],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise VoiceCloningError(f"Falha ao preparar amostra de voz: {result.stderr[-1000:]}")
    return output_path


def clone_voice_xtts(
    text: str,
    speaker_wav_path: str,
    output_path: str,
    language: str = "pt",
) -> str:
    """Clonagem de voz zero-shot com Coqui XTTS-v2 a partir de uma amostra de 6-10s."""
    if not os.path.exists(speaker_wav_path):
        raise VoiceCloningError(f"Amostra de voz não encontrada: {speaker_wav_path}")

    model = _get_xtts_model()
    model.tts_to_file(
        text=text,
        speaker_wav=speaker_wav_path,
        language=language,
        file_path=output_path,
    )
    return output_path


async def _generate_edge_tts(text: str, output_path: str, voice: str) -> str:
    import edge_tts

    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_path)
    return output_path


def generate_edge_tts(text: str, output_path: str, voice: str | None = None) -> str:
    """Fallback rápido com edge-tts (vozes neurais gratuitas da Microsoft)."""
    voice = voice or settings.edge_tts_voice
    return asyncio.run(_generate_edge_tts(text, output_path, voice))


def generate_kokoro_tts(text: str, output_path: str, voice: str = "pf_dora") -> str:
    """Fallback local leve com kokoro-onnx (modelo ONNX rodando 100% offline)."""
    from kokoro_onnx import Kokoro

    kokoro = Kokoro("kokoro-v0_19.onnx", "voices.bin")
    samples, sample_rate = kokoro.create(text, voice=voice, speed=1.0, lang="pt-br")

    import soundfile as sf

    sf.write(output_path, samples, sample_rate)
    return output_path


def synthesize_narration(
    text: str,
    output_path: str,
    voice_profile: dict | None = None,
) -> str:
    """Ponto de entrada único usado pelo pipeline: decide a engine com base no
    `voice_profile` vindo da tabela `voice_profiles` (campo `engine`).

    voice_profile esperado: {"engine": "xtts_v2"|"edge_tts"|"kokoro", "sample_storage_path": str, "language": str}
    """
    profile = voice_profile or {}
    engine = profile.get("engine", settings.tts_engine)
    language = profile.get("language") or "pt-BR"
    lang_code = language.split("-")[0]
    sample_path = profile.get("sample_storage_path")

    # Sem amostra não há o que clonar: usa a voz neural padrão em vez de falhar.
    if engine == "xtts_v2" and sample_path:
        try:
            clean_sample = prepare_speaker_sample(sample_path, f"{output_path}.speaker.wav")
            return clone_voice_xtts(text, clean_sample, output_path, language=lang_code)
        except Exception as exc:
            print(f"[voice_cloner] XTTS falhou ({exc}), usando fallback edge-tts")
            return generate_edge_tts(text, output_path)

    if engine == "kokoro":
        try:
            return generate_kokoro_tts(text, output_path)
        except Exception as exc:
            print(f"[voice_cloner] Kokoro falhou ({exc}), usando fallback edge-tts")
            return generate_edge_tts(text, output_path)

    return generate_edge_tts(text, output_path)
