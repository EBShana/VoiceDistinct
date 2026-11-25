import base64
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import httpx


class TTSError(RuntimeError):
    pass


@dataclass
class VoiceSpec:
    speaker: str
    kind: str = "preset"
    voice_id: str = ""
    ref_audio: Path | None = None
    ref_text: str = ""
    style: str = ""


class TTSBackend(ABC):
    name: str = ""
    supports_instruct: bool = False
    supports_clone: bool = False
    supports_lora: bool = False
    model_id: str = ""

    @abstractmethod
    def synthesize(self, text: str, voice: VoiceSpec, instruct: str = "") -> bytes:
        """合成一句台词，返回 WAV 字节。"""

    def close(self) -> None:
        pass


def post_with_retry(
    http: httpx.Client, url: str, payload: dict, *, max_retries: int = 3
) -> httpx.Response:
    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            resp = http.post(url, json=payload)
            if resp.status_code in (429, 500, 502, 503, 504):
                last_err = TTSError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                time.sleep(min(2**attempt, 8))
                continue
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as exc:
            # 4xx（除 429）是请求本身的问题，重试无意义，直接失败
            raise TTSError(
                f"TTS HTTP {exc.response.status_code}: {exc.response.text[:200]}"
            ) from exc
        except httpx.HTTPError as exc:
            last_err = exc
            time.sleep(min(2**attempt, 8))
    raise TTSError(f"TTS 请求失败（重试 {max_retries} 次）：{last_err}")


_MIME = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}


def ref_data_uri(path: Path) -> str:
    mime = _MIME.get(path.suffix.lower(), "audio/wav")
    b64 = base64.b64encode(path.read_bytes()).decode()
    return f"data:{mime};base64,{b64}"