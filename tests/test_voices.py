import pytest

from voicedistinct.store import Store
from voicedistinct.voices import import_asset


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_reference_audio_copied(store, tmp_path):
    src = tmp_path / "ref.wav"
    src.write_bytes(b"RIFFfake")
    import_asset(
        store, name="少女音", kind="reference",
        data_dir=tmp_path / "data", path=str(src),
    )
    asset = store.get_voice_asset("少女音")
    copied = tmp_path / "data" / "voices" / "少女音.wav"
    assert asset["kind"] == "reference"
    assert copied.exists()
    assert asset["path"] == str(copied)


def test_lora_references_original_path(store, tmp_path):
    src = tmp_path / "voice.safetensors"
    src.write_bytes(b"x")
    import_asset(
        store, name="角色LoRA", kind="lora",
        data_dir=tmp_path / "data", path=str(src),
    )
    asset = store.get_voice_asset("角色LoRA")
    assert asset["path"] == str(src.resolve())
    assert not (tmp_path / "data" / "voices").exists()


def test_preset(store, tmp_path):
    import_asset(
        store, name="预设女声", kind="preset",
        data_dir=tmp_path, voice_id="zh_female_01",
    )
    assert store.get_voice_asset("预设女声")["provider_voice_id"] == "zh_female_01"


def test_preset_requires_voice_id(store, tmp_path):
    with pytest.raises(ValueError):
        import_asset(store, name="x", kind="preset", data_dir=tmp_path)


def test_missing_file(store, tmp_path):
    with pytest.raises(FileNotFoundError):
        import_asset(
            store, name="x", kind="reference",
            data_dir=tmp_path, path=str(tmp_path / "nope.wav"),
        )


def test_bad_audio_ext(store, tmp_path):
    src = tmp_path / "ref.txt"
    src.write_bytes(b"x")
    with pytest.raises(ValueError):
        import_asset(
            store, name="x", kind="reference", data_dir=tmp_path, path=str(src)
        )