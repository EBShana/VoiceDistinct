import json
from importlib import resources
from pathlib import Path

from voicedistinct.tts.pronunciation import apply_pronunciation, load_pronunciation
from voicedistinct.tts.synth import synth_chapter

from test_synth import FakeBackend, _voices


def test_default_replaces_rare_char():
    mapping = load_pronunciation(Path("/nonexistent"))
    assert apply_pronunciation("平塚老师来了。", mapping) == "平肿老师来了。"


def test_default_strips_decorative_dashes():
    mapping = load_pronunciation(Path("/nonexistent"))
    assert apply_pronunciation("-----------2年F班比企谷八幡", mapping) == "2年F班比企谷八幡"


def test_repo_config_file_loads():
    mapping = load_pronunciation()
    assert mapping.get("塚") == "肿"
    assert mapping.get("-") == ""


def test_packaged_config_exists():
    packaged = resources.files("voicedistinct").joinpath("data", "pronunciation.json")
    assert packaged.is_file()
    assert json.loads(packaged.read_text(encoding="utf-8"))["塚"] == "肿"


def test_env_file_override(monkeypatch, tmp_path):
    p = tmp_path / "custom.json"
    p.write_text(json.dumps({"塚": "种"}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("PRONUNCIATION_FILE", str(p))
    assert load_pronunciation()["塚"] == "种"


def test_longest_key_wins():
    mapping = {"平塚": "平冢静", "塚": "肿"}
    assert apply_pronunciation("平塚和户塚", mapping) == "平冢静和户肿"


def test_empty_mapping_noop():
    assert apply_pronunciation("平塚", {}) == "平塚"
    assert apply_pronunciation("平塚", {"": "x"}) == "平塚"


def test_user_file_overrides_and_extends(tmp_path):
    p = tmp_path / "pronunciation.json"
    p.write_text(
        json.dumps({"塚": "种", "八幡": "八翻"}, ensure_ascii=False), encoding="utf-8"
    )
    mapping = load_pronunciation(p)
    assert apply_pronunciation("平塚", mapping) == "平种"
    assert apply_pronunciation("八幡", mapping) == "八翻"


def test_pronunciation_change_resynths_only_affected(tmp_path):
    segs = [
        {"index": 0, "kind": "dialogue", "text": "你好。", "speaker": "桐人", "instruct": ""},
        {"index": 1, "kind": "dialogue", "text": "平塚老师好。", "speaker": "桐人", "instruct": ""},
    ]
    cache = tmp_path / "cache"
    b1 = FakeBackend()
    synth_chapter(b1, segs, _voices(), cache, pronunciation={})
    assert len(b1.calls) == 2

    b2 = FakeBackend()
    out = synth_chapter(b2, segs, _voices(), cache, pronunciation={"塚": "肿"})
    assert out.synthesized == 1
    assert out.cached == 1
    assert b2.calls[0][0] == "平肿老师好。"