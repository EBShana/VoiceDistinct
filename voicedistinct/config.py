import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass
class Settings:
    llm_provider: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    tts_backend: str
    mimo_api_key: str
    mimo_base_url: str
    mimo_tts_model: str
    mimo_clone_model: str
    qwen_tts_endpoint: str
    qwen_tts_model: str
    qwen_api_key: str
    tts_concurrency: int
    narrator_voice: str
    data_dir: Path
    llm_thinking: str = ""
    review_threshold: float = 0.8
    mimo_male_voice: str = "苏打"
    mimo_female_voice: str = "冰糖"
    mimo_narrator_voice: str = "白桦"

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "Settings":
        load_dotenv(dotenv_path=env_file, override=False)
        return cls(
            llm_provider=os.getenv("LLM_PROVIDER", "deepseek"),
            llm_base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", "deepseek-chat"),
            tts_backend=os.getenv("TTS_BACKEND", "mimo"),
            mimo_api_key=os.getenv("MIMO_API_KEY", ""),
            mimo_base_url=os.getenv("MIMO_BASE_URL", "https://api.xiaomimimo.com/v1"),
            mimo_tts_model=os.getenv("MIMO_TTS_MODEL", "mimo-v2.5-tts"),
            mimo_clone_model=os.getenv("MIMO_CLONE_MODEL", "mimo-v2.5-tts-voiceclone"),
            qwen_tts_endpoint=os.getenv("QWEN_TTS_ENDPOINT", ""),
            qwen_tts_model=os.getenv("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-Base"),
            qwen_api_key=os.getenv("QWEN_API_KEY", ""),
            tts_concurrency=int(os.getenv("TTS_CONCURRENCY") or "3"),
            narrator_voice=os.getenv("NARRATOR_VOICE", ""),
            data_dir=Path(os.getenv("DATA_DIR", "./data")),
            llm_thinking=os.getenv("LLM_THINKING", ""),
            review_threshold=float(os.getenv("REVIEW_THRESHOLD") or "0.8"),
            mimo_male_voice=os.getenv("MIMO_MALE_VOICE", "苏打"),
            mimo_female_voice=os.getenv("MIMO_FEMALE_VOICE", "冰糖"),
            mimo_narrator_voice=os.getenv("MIMO_NARRATOR_VOICE", "白桦"),
        )

    def require_llm_key(self) -> None:
        if not self.llm_api_key:
            raise SystemExit(
                "缺少 LLM_API_KEY：请复制 .env.example 为 .env 并填入密钥"
            )