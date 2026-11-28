import base64
import binascii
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
        male_voice: str = "苏打",
        female_voice: str = "冰糖",
        narrator_voice: str = "白桦",
        timeout: float = 180.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
    ):
        self.tts_model = tts_model
        self.clone_model = clone_model
        self.male_voice = male_voice
        self.female_voice = female_voice
        self.narrator_voice = narrator_voice
        self.model_id = f"{tts_model}|{clone_model}"
        self.max_retries = max_retries
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self._usage_lock = threading.Lock()
        # 参考音 data URI 按 (路径, mtime, 大小) 缓存；文件被替换会重新读取
        self._ref_cache: dict[tuple[str, int, int], str] = {}
        self._ref_lock = threading.Lock()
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
            ref = Path(voice.ref_audio)
            stat = ref.stat()
            key = (str(ref), stat.st_mtime_ns, stat.st_size)
            with self._ref_lock:
                cached = self._ref_cache.get(key)
            if cached is None:
                cached = ref_data_uri(ref)
                with self._ref_lock:
                    self._ref_cache[key] = cached
            audio = {"format": "wav", "voice": cached}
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
            try:
                data = resp.json()
            except ValueError as exc:
                raise TTSError(f"MiMo 返回非 JSON 响应：{resp.text[:200]}") from exc
            try:
                audio_b64 = data["choices"][0]["message"]["audio"]["data"]
            except (KeyError, IndexError, TypeError):
                if _REJECTION_RE.search(resp.text):
                    time.sleep(min(2**attempt, 8))
                    continue
                error = data.get("error") if isinstance(data, dict) else None
                detail = ""
                if isinstance(error, dict):
                    detail = str(error.get("message") or error.get("code") or "")
                elif error:
                    detail = str(error)
                raise TTSError(
                    f"MiMo 响应缺少音频字段：{(detail or resp.text)[:200]}"
                )
            usage = data.get("usage") or {}
            with self._usage_lock:
                self.total_prompt_tokens += usage.get("prompt_tokens", 0)
                self.total_completion_tokens += usage.get("completion_tokens", 0)
            if not isinstance(audio_b64, str) or not audio_b64.strip():
                raise TTSError("MiMo 返回空音频")
            audio_b64 = audio_b64.strip()
            if audio_b64.startswith("data:"):
                audio_b64 = audio_b64.split(",", 1)[1] if "," in audio_b64 else ""
            compact = "".join(audio_b64.split())
            compact += "=" * (-len(compact) % 4)
            try:
                raw = base64.b64decode(compact, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise TTSError("MiMo 返回的音频 base64 无法解码") from exc
            if not raw:
                raise TTSError("MiMo 返回空音频")
            return raw
        raise TTSError(f"MiMo 风控拒绝（重试 {self.max_retries} 次仍失败）：{text[:50]}")

    def close(self) -> None:
        self._http.close()