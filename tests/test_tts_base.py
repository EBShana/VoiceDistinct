import httpx
import pytest

from voicedistinct.tts.base import TTSError, post_with_retry


def test_4xx_fails_fast():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(TTSError, match="400"):
            post_with_retry(http, "https://api.test/tts", {})
    assert calls["n"] == 1


def test_5xx_retried(monkeypatch):
    monkeypatch.setattr("voicedistinct.tts.base.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        resp = post_with_retry(http, "https://api.test/tts", {})
    assert resp.status_code == 200
    assert calls["n"] == 2