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
        self.users = []
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0

    def chat_json(self, system, user, **kw):
        self.calls.append(system)
        self.users.append(user)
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
    assert len(backend.calls) == 3
    assert backend.calls[0] == "第一章 相遇。"
    assert any("导演" not in c for c in llm.calls)

    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    assert book_id is not None
    names = {c["name"] for c in store.list_characters(book_id)}
    assert {"桐人", "亚丝娜", "旁白", "男路人", "女路人"} <= names
    segs = store.list_segments(book_id)
    assert len(segs) == 3
    assert segs[1]["speaker"] == "桐人"
    store.close()


def test_run_reannotates_changed_book(pipeline):
    book, settings, llm, _ = pipeline
    assert main(["run", str(book)]) == 0
    calls = len(llm.users)
    book.write_text(
        "第一章 相遇\n桐人说：“你好。”\n“新台词。”\n", encoding="utf-8"
    )
    assert main(["run", str(book)]) == 0
    assert len(llm.users) > calls
    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    texts = [s["text"] for s in store.list_segments(book_id, 0)]
    store.close()
    assert "新台词。" in texts
    assert "你也好。" not in texts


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


def test_review_fix_resynth_loop(pipeline, capsys):
    book, settings, _, backend = pipeline
    assert main(["run", str(book)]) == 0
    assert len(backend.calls) == 3
    capsys.readouterr()

    assert main(["review", str(book)]) == 0
    out = capsys.readouterr().out
    assert "第1章 段2" in out
    assert "你也好。" in out

    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    row = store.list_segments(book_id, 0)[2]
    assert row["speaker"] == "亚丝娜"
    assert row["source"] == "manual"
    assert row["confidence"] == 1.0
    assert row["needs_review"] is False
    store.close()

    assert main(["review", str(book)]) == 0
    assert "没有待复核的对话段" in capsys.readouterr().out

    calls_before = len(backend.calls)
    assert main(["synth", str(book)]) == 0
    assert len(backend.calls) == calls_before + 1


def test_fix_rejects_unknown_speaker_and_segment(pipeline):
    book, _, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    with pytest.raises(SystemExit, match="角色不存在"):
        main(["fix", str(book), "1", "2", "不存在"])
    with pytest.raises(SystemExit, match="段不存在"):
        main(["fix", str(book), "1", "99", "亚丝娜"])


def test_run_skips_annotated_chapters(pipeline):
    book, settings, llm, backend = pipeline
    book.write_text(
        "第一章 相遇\n桐人说：“你好。”\n“你也好。”\n"
        "第二章 离别\n“再见。”\n",
        encoding="utf-8",
    )
    assert main(["characters", str(book)]) == 0
    assert main(["annotate", str(book), "--chapter", "1"]) == 0
    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    calls = len(llm.calls)
    assert main(["run", str(book)]) == 0
    # 只有第二章过 LLM；第一章不重标
    assert len(llm.calls) == calls + 1

    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    segs1 = store.list_segments(book_id, 0)
    assert segs1[2]["speaker"] == "亚丝娜"
    assert segs1[2]["source"] == "manual"
    assert store.list_segments(book_id, 1)
    store.close()


def test_run_afterword_is_narration(pipeline):
    book, settings, _, _ = pipeline
    book.write_text(
        "第一章 相遇\n桐人说：“你好。”\n"
        "后记\n作者说：“柠檬汁”。\n",
        encoding="utf-8",
    )
    assert main(["run", str(book)]) == 0
    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    segs = store.list_segments(book_id, 1)
    assert segs and all(s["kind"] == "narration" for s in segs)
    assert all(s["speaker"] == "旁白" for s in segs)
    store.close()


def test_review_sample_high_confidence(pipeline, capsys, monkeypatch):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    capsys.readouterr()
    # 你好。是锚点 0.98 不进复核队列；--sample 把它抽出来
    assert main(["review", str(book), "--sample", "1"]) == 0
    out = capsys.readouterr().out
    assert "抽样" in out
    assert "你好。" in out

    inputs = iter(["s", ""])  # 跳过待复核句，确认抽中的锚点句
    monkeypatch.setattr("builtins.input", lambda *a: next(inputs))
    assert main(["review", str(book), "--sample", "1", "-i"]) == 0
    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    segs = store.list_segments(book_id, 0)
    assert segs[1]["source"] == "confirmed"
    store.close()


def test_annotate_injects_gold_anchors(pipeline, capsys):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["confirm", str(book), "1", "1"]) == 0
    capsys.readouterr()
    assert main(["annotate", str(book), "--chapter", "1"]) == 0
    out = capsys.readouterr().out
    assert "金标锚点 1 句" in out
    from voicedistinct.store import Store
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    segs = store.list_segments(book_id, 0)
    assert segs[1]["speaker"] == "桐人"
    assert segs[1]["source"] == "confirmed"
    store.close()