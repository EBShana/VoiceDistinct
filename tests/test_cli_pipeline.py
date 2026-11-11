import io
import json
import math
import struct
import wave

import pytest

from voicedistinct.cli import main
from voicedistinct.config import Settings
from voicedistinct.tts.base import TTSBackend


def _wav_bytes():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 24000)))
            for i in range(2400)
        ))
    return buf.getvalue()


class FakeLLM:
    def __init__(self):
        self.calls = []
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0

    def chat_json(self, system, user, **kw):
        self.calls.append(system)
        if "导演" in system:
            return {"lines": []}
        return {"characters": [
            {"name": "桐人", "gender": "男"},
            {"name": "亚丝娜", "gender": "女"},
        ]}

    def close(self):
        pass


class FakeBackend(TTSBackend):
    name = "fake"
    model_id = "fake"

    def __init__(self):
        self.calls = []

    def synthesize(self, text, voice, instruct=""):
        self.calls.append(text)
        return _wav_bytes()


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    book = tmp_path / "book.txt"
    book.write_text(
        "第一章 相遇\n桐人说：“你好。”\n“你也好。”\n", encoding="utf-8"
    )
    settings = Settings(
        llm_provider="test", llm_base_url="http://x", llm_api_key="k", llm_model="m",
        tts_backend="mimo", mimo_api_key="k", mimo_base_url="http://x",
        mimo_tts_model="t", mimo_clone_model="c", qwen_tts_endpoint="",
        qwen_tts_model="", qwen_api_key="", tts_concurrency=2, narrator_voice="",
        data_dir=tmp_path / "data",
    )

    class FakeSettings:
        @staticmethod
        def from_env(env_file=None):
            return settings

    llm = FakeLLM()
    backend = FakeBackend()
    monkeypatch.setattr("voicedistinct.cli.Settings", FakeSettings)
    monkeypatch.setattr("voicedistinct.llm.LLMClient", lambda *a, **kw: llm)
    monkeypatch.setattr("voicedistinct.tts.build_backend", lambda name, s: backend)
    return book, settings, llm, backend


def test_run_end_to_end(pipeline):
    book, settings, llm, backend = pipeline
    assert main(["run", str(book)]) == 0
    mp3s = list((settings.data_dir / "audiobooks").rglob("*.mp3"))
    assert len(mp3s) == 1
    assert mp3s[0].stat().st_size > 0
    assert len(backend.calls) == 2
    assert any("导演" not in c for c in llm.calls)

    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    assert book_id is not None
    names = {c["name"] for c in store.list_characters(book_id)}
    assert {"桐人", "亚丝娜", "旁白", "路人"} <= names
    segs = store.list_segments(book_id)
    assert len(segs) == 3
    assert segs[1]["speaker"] == "桐人"
    store.close()


def test_run_resumes_without_llm_or_tts(pipeline):
    book, settings, llm, backend = pipeline
    assert main(["run", str(book)]) == 0
    llm_calls, tts_calls = len(llm.calls), len(backend.calls)
    assert main(["run", str(book)]) == 0
    assert len(llm.calls) == llm_calls
    assert len(backend.calls) == tts_calls


def test_evaluate_after_run(pipeline, tmp_path):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    gold = tmp_path / "gold.json"
    gold.write_text(json.dumps({"chapters": [{"chapter": 1, "lines": [
        {"text": "你好。", "speaker": "桐人"},
    ]}]}, ensure_ascii=False), encoding="utf-8")
    report_file = tmp_path / "report.json"
    assert main(["evaluate", str(book), "--gold", str(gold), "--json", str(report_file)]) == 0
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["total"] == 1
    assert report["accuracy"] == 1.0
    assert report["per_source"]["tag_before"]["correct"] == 1