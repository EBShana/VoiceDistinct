import base64
import json

import httpx
import pytest

from voicedistinct.tts.base import TTSError, VoiceSpec
from voicedistinct.tts.qwen import QwenLocalBackend

WAV = b"RIFF-fake-wav-bytes"


def _ok(request):
    return httpx.Response(200, content=WAV, headers={"content-type": "audio/wav"})


def _backend(handler, **kw):
    return QwenLocalBackend(
        "http://192.168.1.10:8000", transport=httpx.MockTransport(handler), **kw
    )


def test_clone_request_shape(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"reference-audio")
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        seen["url"] = str(request.url)
        return _ok(request)

    b = _backend(handler)
    out = b.synthesize(
        "你好。", VoiceSpec("v", "reference", ref_audio=ref, ref_text="参考原话"),
        instruct="温柔",
    )
    assert out == WAV
    assert seen["url"] == "http://192.168.1.10:8000/v1/audio/speech"
    assert seen["model"] == "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
    assert seen["input"] == "你好。"
    assert seen["task_type"] == "Base"
    assert seen["ref_text"] == "参考原话"
    assert seen["instruct"] == "温柔"
    assert seen["response_format"] == "wav"
    assert base64.b64decode(seen["ref_audio"].split(",", 1)[1]) == b"reference-audio"
    b.close()


def test_endpoint_already_has_v1():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return _ok(request)

    b = QwenLocalBackend(
        "http://host:8000/v1/", transport=httpx.MockTransport(handler)
    )
    b.synthesize("你好。", VoiceSpec("v"))
    assert seen["url"] == "http://host:8000/v1/audio/speech"
    b.close()


def test_preset_voice():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    b.synthesize("你好。", VoiceSpec("v", "preset", "Vivian"))
    assert seen["voice"] == "Vivian"
    assert seen["language"] == "Chinese"
    assert "task_type" not in seen
    b.close()


def test_lora_model_override():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    b.synthesize("你好。", VoiceSpec("v", "lora", "kirito-lora"))
    assert seen["model"] == "kirito-lora"
    b.close()


def test_json_error_response():
    def handler(request):
        return httpx.Response(
            200, json={"error": "model not loaded"},
            headers={"content-type": "application/json"},
        )

    b = _backend(handler)
    with pytest.raises(TTSError, match="JSON"):
        b.synthesize("你好。", VoiceSpec("v"))
    b.close()


def test_retry_on_500(monkeypatch):
    calls = []
    monkeypatch.setattr("voicedistinct.tts.base.time.sleep", lambda s: None)

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, text="unavailable")
        return _ok(request)

    b = _backend(handler)
    assert b.synthesize("你好。", VoiceSpec("v")) == WAV
    assert len(calls) == 3
    b.close()


def test_api_key_header():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return _ok(request)

    b = QwenLocalBackend(
        "http://host:8000", api_key="secret", transport=httpx.MockTransport(handler)
    )
    b.synthesize("你好。", VoiceSpec("v"))
    assert seen["auth"] == "Bearer secret"
    b.close()