import shutil
from pathlib import Path

from ..store import Store

_AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}
_KINDS = {"reference", "lora", "preset"}


def import_asset(
    store: Store,
    *,
    name: str,
    kind: str,
    data_dir: Path,
    path: str | None = None,
    voice_id: str | None = None,
    ref_text: str = "",
    description: str = "",
) -> int:
    if kind not in _KINDS:
        raise ValueError(f"未知音色类型：{kind}（可选 reference / lora / preset）")
    if not name.strip():
        raise ValueError("音色名称不能为空")

    if kind == "preset":
        if not voice_id:
            raise ValueError("preset 音色必须提供 --voice-id（供应商音色 ID）")
        return store.add_voice_asset(
            name, kind, provider_voice_id=voice_id, description=description
        )

    if not path:
        raise ValueError(f"{kind} 音色必须提供文件路径")
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(src)

    if kind == "reference":
        if src.suffix.lower() not in _AUDIO_EXTS:
            raise ValueError(f"不支持的音频格式：{src.suffix}")
        dest_dir = Path(data_dir) / "voices"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{name}{src.suffix.lower()}"
        shutil.copy2(src, dest)
        return store.add_voice_asset(
            name, kind, path=str(dest), ref_text=ref_text, description=description
        )

    return store.add_voice_asset(
        name, kind, path=str(src.resolve()), description=description
    )