import pytest

from voicedistinct.models import Book, Chapter, Character
from voicedistinct.store import Store
from voicedistinct.tts.mimo import MiMoBackend
from voicedistinct.tts.qwen import QwenLocalBackend
from voicedistinct.tts.resolve import resolve_voices


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    bid = s.add_book(Book("/x", "t", None, [Chapter(0, "第一章", "正文")]))
    s.save_characters(bid, [
        Character(name="桐人", gender="男"),
        Character(name="亚丝娜", gender="女"),
        Character(name="旁白", role="special"),
        Character(name="男路人", role="special"),
        Character(name="女路人", role="special"),
    ])
    s.book_id = bid
    yield s
    s.close()


def _mimo():
    return MiMoBackend("k", "https://api.test/v1")


def test_mimo_gender_defaults(store):
    voices, warnings = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].voice_id == "苏打"
    assert voices["亚丝娜"].voice_id == "冰糖"
    assert voices["旁白"].voice_id == "白桦"
    assert voices["男路人"].voice_id == "苏打"
    assert voices["女路人"].voice_id == "冰糖"
    assert warnings == []


def test_mimo_custom_default_voices(store):
    backend = MiMoBackend(
        "k", "https://api.test/v1",
        male_voice="M", female_voice="F", narrator_voice="N",
    )
    voices, _ = resolve_voices(store, store.book_id, backend)
    assert voices["桐人"].voice_id == "M"
    assert voices["亚丝娜"].voice_id == "F"
    assert voices["旁白"].voice_id == "N"
    assert voices["男路人"].voice_id == "M"
    assert voices["女路人"].voice_id == "F"
    backend.close()


def test_narrator_override(store):
    voices, _ = resolve_voices(store, store.book_id, _mimo(), narrator_voice="茉莉")
    assert voices["旁白"].voice_id == "茉莉"


def test_preset_asset(store):
    aid = store.add_voice_asset("少年音", "preset", provider_voice_id="Milo")
    store.assign_voice(store.book_id, "桐人", aid)
    voices, _ = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].kind == "preset"
    assert voices["桐人"].voice_id == "Milo"


def test_reference_asset(store, tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"audio")
    aid = store.add_voice_asset("我的声音", "reference", path=str(ref), ref_text="原话")
    store.assign_voice(store.book_id, "亚丝娜", aid)
    voices, warnings = resolve_voices(store, store.book_id, _mimo())
    v = voices["亚丝娜"]
    assert v.kind == "reference"
    assert v.ref_audio == ref
    assert v.ref_text == "原话"
    assert warnings == []


def test_lora_on_mimo_falls_back(store):
    aid = store.add_voice_asset("桐人LoRA", "lora", path="/x.safetensors")
    store.assign_voice(store.book_id, "桐人", aid)
    voices, warnings = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].kind == "preset"
    assert voices["桐人"].voice_id == "苏打"
    assert any("LoRA" in w for w in warnings)


def test_lora_on_qwen(store):
    aid = store.add_voice_asset("桐人LoRA", "lora", path="/x.safetensors")
    store.assign_voice(store.book_id, "桐人", aid)
    backend = QwenLocalBackend("http://host:8000")
    voices, warnings = resolve_voices(store, store.book_id, backend)
    assert voices["桐人"].kind == "lora"
    assert voices["桐人"].voice_id == "桐人LoRA"
    assert warnings == []
    backend.close()


def test_missing_reference_file_falls_back(store):
    aid = store.add_voice_asset("坏参考", "reference", path="/nonexistent.wav")
    store.assign_voice(store.book_id, "桐人", aid)
    voices, warnings = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].kind == "preset"
    assert any("缺失" in w for w in warnings)


def test_qwen_no_preset_guessing(store):
    backend = QwenLocalBackend("http://host:8000")
    voices, _ = resolve_voices(store, store.book_id, backend)
    assert voices["桐人"].voice_id == ""
    backend.close()


def test_style_carried(store):
    store.save_characters(store.book_id, [Character(name="桐人", gender="男", speaking_style="冷静简短")])
    voices, _ = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].style == "冷静简短"


def test_style_uses_age_and_personality(store):
    store.save_characters(store.book_id, [
        Character(
            name="桐人", gender="男", age="少年", personality="冷静",
            speaking_style="简短",
        )
    ])
    voices, _ = resolve_voices(store, store.book_id, _mimo())
    assert voices["桐人"].style == "少年，冷静，简短"