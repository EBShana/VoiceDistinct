from pathlib import Path

import httpx

from .base import TTSBackend, TTSError, VoiceSpec, post_with_retry, ref_data_uri


class QwenLocalBackend(TTSBackend):
    """局域网 Qwen3-TTS（vLLM-Omni --omni 部署），OpenAI 兼容 /v1/audio/speech。

    参考克隆：task_type=Base + ref_audio（data URI）+ ref_text；
    预置音色：voice + language（需 CustomVoice 模型）；
    LoRA：请求级 model 覆盖为适配器名（需 vLLM --enable-lora，部署后验证）。
    """

    name = "qwen_local"
    supports_instruct = True
    supports_clone = True
    supports_lora = True

    def __init__(
        self,
        endpoint: str,
        *,
        model: str = "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        api_key: str = "",
        timeout: float = 300.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
    ):
        base_url = endpoint.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url += "/v1"
        self.model = model
        self.model_id = model
        self.max_retries = max_retries
        self._ref_cache: dict[str, str] = {}
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(
            base_url=base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
            trust_env=False,
        )

    def synthesize(self, text: str, voice: VoiceSpec, instruct: str = "") -> bytes:
        payload: dict = {
            "model": self.model,
            "input": text,
            "response_format": "wav",
        }
        if voice.kind == "reference":
            if not voice.ref_audio:
                raise TTSError(f"参考音色缺少音频文件：{voice.speaker}")
            key = str(voice.ref_audio)
            if key not in self._ref_cache:
                self._ref_cache[key] = ref_data_uri(Path(key))
            payload["task_type"] = "Base"
            payload["ref_audio"] = self._ref_cache[key]
            if voice.ref_text:
                payload["ref_text"] = voice.ref_text
        elif voice.kind == "lora":
            if not voice.voice_id:
                raise TTSError(f"LoRA 音色缺少适配器名：{voice.speaker}")
            payload["model"] = voice.voice_id
        elif voice.voice_id:
            payload["voice"] = voice.voice_id
            payload["language"] = "Chinese"
        if instruct:
            payload["instruct"] = instruct

        resp = post_with_retry(
            self._http, "/audio/speech", payload, max_retries=self.max_retries
        )
        if "application/json" in resp.headers.get("content-type", ""):
            raise TTSError(f"Qwen TTS 返回 JSON 而非音频：{resp.text[:200]}")
        return resp.content

    def close(self) -> None:
        self._http.close()