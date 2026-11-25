import json
import time

import httpx
import pytest

from voicedistinct.llm import LLMClient, LLMError, extract_json


def _ok(content, usage=None):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": usage or {},
        },
    )


def _client(handler, **kwargs):
    return LLMClient(
        "https://api.test/v1", "sk-x", "model-x",
        transport=httpx.MockTransport(handler), **kwargs,
    )


def test_chat_payload_auth_and_usage():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["Authorization"]
        return _ok("你好", {"prompt_tokens": 10, "completion_tokens": 5})

    client = _client(handler)
    result = client.chat("sys", "usr")
    assert seen["url"] == "https://api.test/v1/chat/completions"
    assert seen["body"]["model"] == "model-x"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["auth"] == "Bearer sk-x"
    assert result.content == "你好"
    assert client.total_prompt_tokens == 10
    assert client.total_completion_tokens == 5


def test_retry_then_success(monkeypatch):
    monkeypatch.setattr("voicedistinct.llm.client.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="busy")
        return _ok("ok")

    client = _client(handler, max_retries=3)
    assert client.chat("s", "u").content == "ok"
    assert calls["n"] == 2


def test_retry_exhausted(monkeypatch):
    monkeypatch.setattr("voicedistinct.llm.client.time.sleep", lambda s: None)

    def handler(request):
        return httpx.Response(503, text="busy")

    client = _client(handler, max_retries=2)
    with pytest.raises(LLMError):
        client.chat("s", "u")


def test_4xx_fails_fast(monkeypatch):
    monkeypatch.setattr("voicedistinct.llm.client.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401, text="bad key")

    client = _client(handler, max_retries=3)
    with pytest.raises(LLMError, match="401"):
        client.chat("s", "u")
    assert calls["n"] == 1


def test_risk_rejection_retried(monkeypatch):
    monkeypatch.setattr("voicedistinct.llm.client.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ok("The request was rejected because it was considered high risk")
        return _ok('{"characters": []}')

    client = _client(handler, max_retries=3)
    assert client.chat_json("s", "u") == {"characters": []}
    assert calls["n"] == 2


def test_thinking_param_sent_when_configured():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _ok("ok")

    client = LLMClient(
        "https://api.test/v1", "sk-x", "model-x",
        thinking="disabled", transport=httpx.MockTransport(handler),
    )
    client.chat("s", "u")
    assert seen["body"]["thinking"] == {"type": "disabled"}


def test_thinking_param_omitted_by_default():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _ok("ok")

    _client(handler).chat("s", "u")
    assert "thinking" not in seen["body"]


def test_chat_json_retries_malformed_output():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return _ok('{"characters":[{"name":"A","style":"句尾常用"吧""呢"}]}')
        return _ok('{"characters": []}')

    client = _client(handler)
    assert client.chat_json("s", "u") == {"characters": []}
    assert calls["n"] == 2


def test_chat_json_fenced():
    def handler(request):
        return _ok('```json\n{"characters": []}\n```')

    assert _client(handler).chat_json("s", "u") == {"characters": []}


def test_extract_json_salvage():
    assert extract_json('好的！{"a": 1} 希望有帮助') == {"a": 1}
    assert extract_json('[{"speaker": "旁白"}]') == [{"speaker": "旁白"}]


def test_extract_json_failure():
    with pytest.raises(LLMError):
        extract_json("这里没有 JSON")


def test_client_survives_ipv6_no_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,[::1],::1")
    client = LLMClient("https://api.test/v1", "sk-x", "model-x")
    client.close()


def test_total_deadline_aborts_trickle():
    class TrickleStream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(500):
                time.sleep(0.02)
                yield b" "

    class TrickleTransport(httpx.BaseTransport):
        def handle_request(self, request):
            return httpx.Response(200, stream=TrickleStream())

    client = LLMClient(
        "https://api.test/v1", "sk-x", "model-x",
        transport=TrickleTransport(), request_deadline=0.2, max_retries=2,
    )
    start = time.monotonic()
    with pytest.raises(LLMError, match="总超时"):
        client.chat("s", "u")
    assert time.monotonic() - start < 5