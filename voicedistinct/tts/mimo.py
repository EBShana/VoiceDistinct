import base64
import re
import threading
import time
from pathlib import Path

import httpx

from .base import TTSBackend, TTSError, VoiceSpec, post_with_retry, ref_data_uri

# MiMo 把风控拒绝当正常 200 内容返回，且判定有随机性，识别后重试
_REJECTION_RE = re.compile(r"request was rejected.*high risk", re.IGNORECASE | re.DOTALL)


class MiMoBackend(TTSBackend):
    """小米 MiMo 在线 TTS：OpenAI 兼容 chat completions，返回 base64 WAV。

    预置音色走 mimo-v2.5-tts；参考音频克隆走 voiceclone 模型，
    参考音频以 data URI 放入 audio.voice 字段。
    """

    name = "mimo"
    supports_instruct = True
    supports_clone = True

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.xiaomimimo.com/v1",
        *,
        tts_model: str = "mimo-v2.5-tts",
        clone_model: str = "mimo-v2.5-tts-voiceclone",
        timeout: float = 180.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
    ):
        self.tts_model = tts_model
        self.clone_model = clone_model
        self.model_id = f"{tts_model}|{clone_model}"
        self.max_retries = max_retries
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self._usage_lock = threading.Lock()
        self._ref_cache: dict[str, str] = {}
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
            # NO_PROXY 中的 IPv6 条目会触发 httpx 解析 bug，API 直连无需环境代理
            trust_env=False,
        )

    def synthesize(self, text: str, voice: VoiceSpec, instruct: str = "") -> bytes:
        if voice.kind == "lora":
            raise TTSError("MiMo 在线 API 不支持 LoRA，请改用参考音频或预置音色")
        style = instruct or voice.style
        messages = []
        if style:
            messages.append({"role": "user", "content": style})
        messages.append({"role": "assistant", "content": text})

        if voice.kind == "reference":
            if not voice.ref_audio:
                raise TTSError(f"参考音色缺少音频文件：{voice.speaker}")
            key = str(voice.ref_audio)
            if key not in self._ref_cache:
                self._ref_cache[key] = ref_data_uri(Path(key))
            audio = {"format": "wav", "voice": self._ref_cache[key]}
            model = self.clone_model
        else:
            if not voice.voice_id:
                raise TTSError(f"预置音色缺少 voice_id：{voice.speaker}")
            audio = {"format": "wav", "voice": voice.voice_id}
            model = self.tts_model

        payload = {"model": model, "messages": messages, "audio": audio}
        for attempt in range(self.max_retries):
            resp = post_with_retry(
                self._http, "/chat/completions", payload,
                max_retries=self.max_retries,
            )
            data = resp.json()
            try:
                audio_b64 = data["choices"][0]["message"]["audio"]["data"]
            except (KeyError, IndexError, TypeError):
                if _REJECTION_RE.search(resp.text):
                    time.sleep(min(2**attempt, 8))
                    continue
                raise TTSError(f"MiMo 响应缺少音频字段：{resp.text[:200]}")
            usage = data.get("usage") or {}
            with self._usage_lock:
                self.total_prompt_tokens += usage.get("prompt_tokens", 0)
                self.total_completion_tokens += usage.get("completion_tokens", 0)
            return base64.b64decode(audio_b64)
        raise TTSError(f"MiMo 风控拒绝（重试 {self.max_retries} 次仍失败）：{text[:50]}")

    def close(self) -> None:
        self._http.close()