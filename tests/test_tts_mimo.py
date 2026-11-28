import base64
import json

import httpx
import pytest

from voicedistinct.tts.base import TTSError, VoiceSpec
from voicedistinct.tts.mimo import MiMoBackend

WAV = b"RIFF-fake-wav-bytes"


def _ok(request):
    return httpx.Response(200, json={
        "choices": [{"message": {"audio": {"data": base64.b64encode(WAV).decode()}}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    })


def _backend(handler, **kw):
    return MiMoBackend("k", "https://api.test/v1", transport=httpx.MockTransport(handler), **kw)


def test_preset_request_shape():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return _ok(request)

    b = _backend(handler)
    out = b.synthesize("你好。", VoiceSpec("亚丝娜", "preset", "冰糖", style="温柔"))
    assert out == WAV
    assert seen["url"] == "https://api.test/v1/chat/completions"
    assert seen["auth"] == "Bearer k"
    assert seen["model"] == "mimo-v2.5-tts"
    assert seen["audio"] == {"format": "wav", "voice": "冰糖"}
    assert seen["messages"] == [
        {"role": "user", "content": "温柔"},
        {"role": "assistant", "content": "你好。"},
    ]
    assert b.total_prompt_tokens == 10
    assert b.total_completion_tokens == 20
    b.close()


def test_instruct_overrides_style():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    b.synthesize("走。", VoiceSpec("桐人", "preset", "苏打", style="冷静"), instruct="急促而坚定")
    assert seen["messages"][0]["content"] == "急促而坚定"
    b.close()


def test_no_style_single_message():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    b.synthesize("走。", VoiceSpec("桐人", "preset", "苏打"))
    assert seen["messages"] == [{"role": "assistant", "content": "走。"}]
    b.close()


def test_clone_request_data_uri(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"reference-audio")
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    out = b.synthesize("你好。", VoiceSpec("自定义", "reference", ref_audio=ref))
    assert out == WAV
    assert seen["model"] == "mimo-v2.5-tts-voiceclone"
    uri = seen["audio"]["voice"]
    assert uri.startswith("data:audio/wav;base64,")
    assert base64.b64decode(uri.split(",", 1)[1]) == b"reference-audio"
    b.close()


def test_clone_mp3_mime(tmp_path):
    ref = tmp_path / "ref.mp3"
    ref.write_bytes(b"x")
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return _ok(request)

    b = _backend(handler)
    b.synthesize("你好。", VoiceSpec("v", "reference", ref_audio=ref))
    assert seen["audio"]["voice"].startswith("data:audio/mpeg;base64,")
    b.close()


def test_lora_unsupported():
    b = _backend(_ok)
    with pytest.raises(TTSError, match="LoRA"):
        b.synthesize("你好。", VoiceSpec("v", "lora", "adapter"))
    b.close()


def test_missing_voice_id():
    b = _backend(_ok)
    with pytest.raises(TTSError, match="voice_id"):
        b.synthesize("你好。", VoiceSpec("v", "preset", ""))
    b.close()


def test_retry_on_429(monkeypatch):
    calls = []
    sleeps = []
    monkeypatch.setattr("voicedistinct.tts.base.time.sleep", sleeps.append)

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, text="slow down")
        return _ok(request)

    b = _backend(handler)
    assert b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖")) == WAV
    assert len(calls) == 2
    assert sleeps == [1]
    b.close()


def test_missing_audio_field():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "无音频"}}]})

    b = _backend(handler)
    with pytest.raises(TTSError, match="音频字段"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    b.close()


def test_data_uri_audio_payload():
    uri = "data:audio/wav;base64," + base64.b64encode(WAV).decode()

    def handler(request):
        return httpx.Response(200, json={
            "choices": [{"message": {"audio": {"data": uri}}}],
        })

    b = _backend(handler)
    assert b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖")) == WAV
    b.close()


def test_non_json_response():
    b = _backend(lambda request: httpx.Response(200, text="<html>bad gateway</html>"))
    with pytest.raises(TTSError, match="非 JSON"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    b.close()


def test_invalid_base64_response():
    def handler(request):
        return httpx.Response(200, json={
            "choices": [{"message": {"audio": {"data": "!!!not-base64!!!"}}}],
        })

    b = _backend(handler)
    with pytest.raises(TTSError, match="base64"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    b.close()


def test_empty_audio_response():
    def handler(request):
        return httpx.Response(200, json={
            "choices": [{"message": {"audio": {"data": ""}}}],
        })

    b = _backend(handler)
    with pytest.raises(TTSError, match="空音频"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    b.close()


def test_error_payload_message_surfaced():
    def handler(request):
        return httpx.Response(200, json={"error": {"message": "quota exceeded"}})

    b = _backend(handler)
    with pytest.raises(TTSError, match="quota exceeded"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    b.close()


def test_reference_cache_invalidated_when_file_changes(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"one")
    voices = []

    def handler(request):
        voices.append(json.loads(request.content)["audio"]["voice"])
        return _ok(request)

    b = _backend(handler)
    v = VoiceSpec("自定义", "reference", ref_audio=ref)
    b.synthesize("你好。", v)
    ref.write_bytes(b"two-longer")
    b.synthesize("你好。", v)
    assert len(voices) == 2
    assert voices[0] != voices[1]
    assert base64.b64decode(voices[0].split(",", 1)[1]) == b"one"
    assert base64.b64decode(voices[1].split(",", 1)[1]) == b"two-longer"
    b.close()


def _rejected(request):
    return httpx.Response(200, json={"choices": [{
        "finish_reason": "content_filter",
        "message": {"content": "The request was rejected because it was considered high risk"},
    }]})


def test_retry_on_content_filter(monkeypatch):
    calls = []
    sleeps = []
    monkeypatch.setattr("voicedistinct.tts.mimo.time.sleep", sleeps.append)

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return _rejected(request)
        return _ok(request)

    b = _backend(handler)
    assert b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖")) == WAV
    assert len(calls) == 2
    assert sleeps == [1]
    b.close()


def test_content_filter_exhausted(monkeypatch):
    calls = []
    monkeypatch.setattr("voicedistinct.tts.mimo.time.sleep", lambda *_: None)

    def handler(request):
        calls.append(1)
        return _rejected(request)

    b = _backend(handler)
    with pytest.raises(TTSError, match="风控"):
        b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖"))
    assert len(calls) == 3
    b.close()


def test_no_proxy_ipv6_regression(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    b = _backend(_ok)
    assert b.synthesize("你好。", VoiceSpec("v", "preset", "冰糖")) == WAV
    b.close()