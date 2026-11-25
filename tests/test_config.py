from voicedistinct.config import Settings


def test_empty_numeric_env_falls_back(monkeypatch):
    monkeypatch.setenv("TTS_CONCURRENCY", "")
    monkeypatch.setenv("REVIEW_THRESHOLD", "")
    s = Settings.from_env()
    assert s.tts_concurrency == 3
    assert s.review_threshold == 0.8


def test_numeric_env_respected(monkeypatch):
    monkeypatch.setenv("TTS_CONCURRENCY", "5")
    monkeypatch.setenv("REVIEW_THRESHOLD", "0.9")
    s = Settings.from_env()
    assert s.tts_concurrency == 5
    assert s.review_threshold == 0.9