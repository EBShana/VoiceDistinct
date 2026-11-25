import json
import re
import time
from dataclasses import dataclass

import httpx


class LLMError(RuntimeError):
    pass


# MiMo 等服务商把风控拒绝当正常 200 内容返回，需识别后走重试
_REJECTION_RE = re.compile(r"request was rejected.*high risk", re.IGNORECASE | re.DOTALL)


@dataclass
class LLMResult:
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


def extract_json(content: str):
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start, end = text.find(open_ch), text.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError(f"无法从 LLM 输出解析 JSON：{content[:200]}")


class LLMClient:
    """OpenAI 兼容 chat 客户端，DeepSeek / MiMo 通过 base_url + model 切换。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 120.0,
        request_deadline: float = 180.0,
        max_retries: int = 3,
        thinking: str = "",
        transport: httpx.BaseTransport | None = None,
    ):
        self.model = model
        self.max_retries = max_retries
        self.request_deadline = request_deadline
        self.thinking = thinking
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
            # NO_PROXY 中的 IPv6 条目（如 [::1]）会触发 httpx 解析 bug，API 直连无需环境代理
            trust_env=False,
        )

    def chat(self, system: str, user: str, *, temperature: float = 0.2) -> LLMResult:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
        }
        # MiMo v2.6 默认开启思考，复杂归属任务会陷入长思考循环导致挂起
        if self.thinking:
            payload["thinking"] = {"type": self.thinking}
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                # 服务端可能持续滴送 keep-alive 字节使读超时不断重置，必须限制单请求总时长
                deadline = time.monotonic() + self.request_deadline
                with self._http.stream("POST", "/chat/completions", json=payload) as resp:
                    if resp.status_code >= 400:
                        resp.read()
                        if resp.status_code in (429, 500, 502, 503, 504):
                            last_err = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                            time.sleep(min(2**attempt, 8))
                            continue
                        resp.raise_for_status()
                    chunks = []
                    for chunk in resp.iter_bytes():
                        if time.monotonic() > deadline:
                            raise LLMError(
                                f"LLM 响应总超时（超过 {self.request_deadline:.0f} 秒，服务端可能挂起）"
                            )
                        chunks.append(chunk)
                    data = json.loads(b"".join(chunks))
                content = data["choices"][0]["message"]["content"]
                if _REJECTION_RE.search(content):
                    raise LLMError(f"LLM 风控拒绝：{content[:100]}")
                usage = data.get("usage") or {}
                result = LLMResult(
                    content,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
                self.total_prompt_tokens += result.prompt_tokens
                self.total_completion_tokens += result.completion_tokens
                return result
            except httpx.HTTPStatusError as exc:
                # 4xx（除 429）是请求本身的问题，重试无意义，直接失败
                raise LLMError(
                    f"HTTP {exc.response.status_code}: {exc.response.text[:200]}"
                ) from exc
            except httpx.HTTPError as exc:
                last_err = exc
                time.sleep(min(2**attempt, 8))
            except LLMError as exc:
                last_err = exc
                time.sleep(min(2**attempt, 8))
        raise LLMError(f"LLM 请求失败（重试 {self.max_retries} 次）：{last_err}")

    def chat_json(self, system: str, user: str, *, temperature: float = 0.0):
        # 模型偶发输出非法 JSON（如值内未转义引号），重试一次通常即可恢复
        last_err: LLMError | None = None
        for _ in range(2):
            try:
                return extract_json(self.chat(system, user, temperature=temperature).content)
            except LLMError as exc:
                last_err = exc
        raise last_err

    def close(self) -> None:
        self._http.close()