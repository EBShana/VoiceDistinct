from ..config import Settings
from .base import TTSBackend, TTSError, VoiceSpec
from .mimo import MiMoBackend
from .qwen import QwenLocalBackend
from .resolve import resolve_voices
from .synth import SynthOutcome, synth_chapter


def build_backend(name: str, settings: Settings) -> TTSBackend:
    if name == "mimo":
        if not settings.mimo_api_key:
            raise SystemExit("缺少 MIMO_API_KEY：请在 .env 中填入 MiMo 密钥")
        return MiMoBackend(
            settings.mimo_api_key,
            settings.mimo_base_url,
            tts_model=settings.mimo_tts_model,
            clone_model=settings.mimo_clone_model,
            male_voice=settings.mimo_male_voice,
            female_voice=settings.mimo_female_voice,
            narrator_voice=settings.mimo_narrator_voice,
        )
    if name == "qwen_local":
        if not settings.qwen_tts_endpoint:
            raise SystemExit("缺少 QWEN_TTS_ENDPOINT：请在 .env 中填入 vLLM-Omni 服务地址")
        return QwenLocalBackend(
            settings.qwen_tts_endpoint,
            model=settings.qwen_tts_model,
            api_key=settings.qwen_api_key,
        )
    raise SystemExit(f"未知 TTS 后端：{name}（可选 mimo / qwen_local）")


__all__ = [
    "TTSBackend", "TTSError", "VoiceSpec", "MiMoBackend", "QwenLocalBackend",
    "build_backend", "resolve_voices", "synth_chapter", "SynthOutcome",
]