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


def test_mimo_default_voices_env(monkeypatch):
    monkeypatch.setenv("MIMO_MALE_VOICE", "M")
    monkeypatch.setenv("MIMO_FEMALE_VOICE", "F")
    monkeypatch.setenv("MIMO_NARRATOR_VOICE", "N")
    s = Settings.from_env()
    assert s.mimo_male_voice == "M"
    assert s.mimo_female_voice == "F"
    assert s.mimo_narrator_voice == "N"