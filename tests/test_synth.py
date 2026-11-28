import io
import math
import struct
import wave

from voicedistinct.tts.base import TTSBackend, VoiceSpec
from voicedistinct.tts.synth import cache_key, synth_chapter


def wav_bytes(seconds=0.1, freq=440):
    sr = 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / sr)))
            for i in range(int(sr * seconds))
        ))
    return buf.getvalue()


class FakeBackend(TTSBackend):
    name = "fake"
    model_id = "fake-model"

    def __init__(self, fail_texts=()):
        self.calls = []
        self.fail_texts = set(fail_texts)

    def synthesize(self, text, voice, instruct=""):
        self.calls.append((text, voice.speaker, instruct))
        if text in self.fail_texts:
            raise RuntimeError("模拟合成失败")
        return wav_bytes(freq=300 + len(self.calls) * 50)


def _segments(n):
    return [
        {"index": i, "kind": "dialogue", "text": f"台词{i}。", "speaker": "桐人", "instruct": ""}
        for i in range(n)
    ]


def _voices():
    return {"桐人": VoiceSpec("桐人", "preset", "苏打")}


def test_synthesize_all_in_order(tmp_path):
    b = FakeBackend()
    out = synth_chapter(b, _segments(4), _voices(), tmp_path / "cache", concurrency=2)
    assert out.synthesized == 4
    assert out.cached == 0
    assert out.failed == []
    assert len(out.wav_paths) == 4
    assert all(p.exists() and p.stat().st_size > 0 for p in out.wav_paths)
    assert len(b.calls) == 4


def test_cache_hit_second_run(tmp_path):
    cache = tmp_path / "cache"
    b1 = FakeBackend()
    synth_chapter(b1, _segments(3), _voices(), cache)
    b2 = FakeBackend()
    out = synth_chapter(b2, _segments(3), _voices(), cache)
    assert out.cached == 3
    assert out.synthesized == 0
    assert b2.calls == []


def test_duplicate_segments_synthesized_once(tmp_path):
    segs = [
        {"index": i, "kind": "dialogue", "text": "嗯。", "speaker": "桐人", "instruct": ""}
        for i in range(3)
    ]
    b = FakeBackend()
    out = synth_chapter(b, segs, _voices(), tmp_path / "cache", concurrency=3)
    assert len(b.calls) == 1
    assert out.synthesized == 1
    assert out.cached == 2
    assert len(out.wav_paths) == 3
    assert out.wav_paths[0] == out.wav_paths[1] == out.wav_paths[2]
    assert [s["index"] for s in out.segments] == [0, 1, 2]


def test_duplicate_failure_reported_per_segment(tmp_path):
    segs = [
        {"index": i, "kind": "dialogue", "text": "嗯。", "speaker": "桐人", "instruct": ""}
        for i in range(2)
    ]
    b = FakeBackend(fail_texts={"嗯。"})
    out = synth_chapter(b, segs, _voices(), tmp_path / "cache", concurrency=2)
    assert [i for i, _ in out.failed] == [0, 1]
    assert len(b.calls) == 1


def test_instruct_change_invalidates_cache(tmp_path):
    cache = tmp_path / "cache"
    segs = _segments(1)
    b1 = FakeBackend()
    synth_chapter(b1, segs, _voices(), cache)
    segs[0]["instruct"] = "压低声音"
    b2 = FakeBackend()
    out = synth_chapter(b2, segs, _voices(), cache)
    assert out.synthesized == 1
    assert b2.calls[0][2] == "压低声音"


def test_voice_change_invalidates_cache(tmp_path):
    cache = tmp_path / "cache"
    b1 = FakeBackend()
    synth_chapter(b1, _segments(1), _voices(), cache)
    b2 = FakeBackend()
    out = synth_chapter(b2, _segments(1), {"桐人": VoiceSpec("桐人", "preset", "白桦")}, cache)
    assert out.synthesized == 1


def test_failure_then_resume(tmp_path):
    cache = tmp_path / "cache"
    segs = _segments(3)
    b1 = FakeBackend(fail_texts={"台词1。"})
    out1 = synth_chapter(b1, segs, _voices(), cache)
    assert [i for i, _ in out1.failed] == [1]
    assert len(out1.wav_paths) == 2
    b2 = FakeBackend()
    out2 = synth_chapter(b2, segs, _voices(), cache)
    assert out2.failed == []
    assert out2.synthesized == 1
    assert out2.cached == 2
    assert [t for t, _, _ in b2.calls] == ["台词1。"]


def test_empty_text_skipped(tmp_path):
    segs = [{"index": 0, "kind": "narration", "text": "  ", "speaker": "旁白", "instruct": ""}]
    b = FakeBackend()
    out = synth_chapter(b, segs, {}, tmp_path / "cache")
    assert out.wav_paths == []
    assert b.calls == []


def test_speech_tag_narration_skipped(tmp_path):
    segs = [
        {"index": 0, "kind": "narration", "text": "桐人说：", "speaker": "旁白", "instruct": ""},
        {"index": 1, "kind": "dialogue", "text": "你好。", "speaker": "桐人", "instruct": ""},
        {"index": 2, "kind": "narration", "text": "他离开了。", "speaker": "旁白", "instruct": ""},
    ]
    b = FakeBackend()
    out = synth_chapter(b, segs, _voices(), tmp_path / "cache")
    assert [t for t, _, _ in b.calls] == ["你好。", "他离开了。"]
    assert len(out.wav_paths) == 2


def test_text_normalization_appends_period(tmp_path):
    segs = [{"index": 0, "kind": "dialogue", "text": "你好", "speaker": "桐人", "instruct": ""}]
    b = FakeBackend()
    synth_chapter(b, segs, _voices(), tmp_path / "cache")
    assert b.calls[0][0] == "你好。"


def test_outcome_segments_include_spoken_text(tmp_path):
    segs = [
        {"index": 0, "kind": "dialogue", "text": "你好", "speaker": "桐人", "instruct": ""},
        {"index": 1, "kind": "narration", "text": "桐人说：", "speaker": "旁白", "instruct": ""},
    ]
    b = FakeBackend()
    out = synth_chapter(
        b, segs, _voices(), tmp_path / "cache", pronunciation={"好": "豪"},
    )
    assert [t for t, _, _ in b.calls] == ["你豪。"]
    assert out.segments[0]["spoken_text"] == "你豪。"
    assert out.segments[0]["text"] == "你好"


def test_cache_key_stable():
    seg = {"text": "你好。", "speaker": "桐人", "instruct": ""}
    v = VoiceSpec("桐人", "preset", "苏打")
    b = FakeBackend()
    assert cache_key(b, seg, v) == cache_key(b, dict(seg), VoiceSpec("桐人", "preset", "苏打"))


def test_outcome_segments_parallel_to_wavs(tmp_path):
    segs = _segments(3)
    b = FakeBackend(fail_texts={"台词1。"})
    out = synth_chapter(b, segs, _voices(), tmp_path / "cache")
    assert [s["index"] for s in out.segments] == [0, 2]
    assert len(out.segments) == len(out.wav_paths)


def test_multiparagraph_narration_split(tmp_path):
    segs = [
        {"index": 0, "kind": "narration", "text": "第一段。\n\n第二段。\n第三段。",
         "speaker": "旁白", "instruct": ""},
        {"index": 1, "kind": "dialogue", "text": "台词。\n续行。", "speaker": "桐人", "instruct": ""},
    ]
    b = FakeBackend()
    out = synth_chapter(b, segs, _voices(), tmp_path / "cache")
    assert [t for t, _, _ in b.calls] == ["第一段。", "第二段。", "第三段。", "台词。\n续行。"]
    assert [s["index"] for s in out.segments] == [0, 1, 2, 3]
    assert all(s["speaker"] == "旁白" for s in out.segments[:3])


def test_split_narration_cached_per_paragraph(tmp_path):
    segs = [{"index": 0, "kind": "narration", "text": "甲。\n乙。", "speaker": "旁白", "instruct": ""}]
    cache = tmp_path / "cache"
    b1 = FakeBackend()
    synth_chapter(b1, segs, _voices(), cache)
    assert len(b1.calls) == 2
    b2 = FakeBackend()
    out = synth_chapter(b2, segs, _voices(), cache)
    assert out.cached == 2
    assert b2.calls == []