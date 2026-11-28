from pathlib import Path

from ..store import Store
from .base import TTSBackend, VoiceSpec

_MIMO_GENDER_VOICES = {"男": "苏打", "女": "冰糖"}
_MIMO_NARRATOR = "白桦"


def _default_voice_id(backend: TTSBackend, speaker: str, gender: str) -> str:
    if backend.name != "mimo":
        return ""
    male = getattr(backend, "male_voice", "") or _MIMO_GENDER_VOICES["男"]
    female = getattr(backend, "female_voice", "") or _MIMO_GENDER_VOICES["女"]
    narrator = getattr(backend, "narrator_voice", "") or _MIMO_NARRATOR
    if speaker == "旁白":
        return narrator
    if speaker == "男路人":
        return male
    if speaker == "女路人":
        return female
    return male if gender == "男" else female if gender == "女" else narrator


def resolve_voices(
    store: Store,
    book_id: int,
    backend: TTSBackend,
    *,
    narrator_voice: str = "",
) -> tuple[dict[str, VoiceSpec], list[str]]:
    """角色 → VoiceSpec。未映射/不支持的音色回退默认预置音色并给出警告。"""
    assets = {a["id"]: a for a in store.list_voice_assets()}
    specs: dict[str, VoiceSpec] = {}
    warnings: list[str] = []
    for row in store.list_characters(book_id):
        name = row["name"]
        gender = row["gender"]
        # age/personality 也参与 MiMo 风格提示，避免只抽取不使用
        if backend.name == "mimo":
            style = "，".join(
                part for part in (row["age"], row["personality"], row["speaking_style"])
                if part
            )
        else:
            style = row["speaking_style"]
        default_id = narrator_voice if name == "旁白" and narrator_voice else ""
        default_id = default_id or _default_voice_id(backend, name, gender)
        fallback = VoiceSpec(name, "preset", default_id, style=style)

        asset = assets.get(row["voice_asset_id"]) if row["voice_asset_id"] else None
        if asset is None:
            specs[name] = fallback
            continue

        kind = asset["kind"]
        if kind == "preset":
            specs[name] = VoiceSpec(
                name, "preset", asset["provider_voice_id"] or default_id, style=style
            )
        elif kind == "reference":
            path = Path(asset["path"]) if asset["path"] else None
            if not backend.supports_clone:
                warnings.append(f"{name}：后端 {backend.name} 不支持参考克隆，回退默认音色")
                specs[name] = fallback
            elif path is None or not path.exists():
                warnings.append(f"{name}：参考音频缺失（{asset['path']}），回退默认音色")
                specs[name] = fallback
            else:
                specs[name] = VoiceSpec(
                    name, "reference", ref_audio=path,
                    ref_text=asset.get("ref_text") or "", style=style,
                )
        elif kind == "lora":
            if not backend.supports_lora:
                warnings.append(f"{name}：后端 {backend.name} 不支持 LoRA，回退默认音色")
                specs[name] = fallback
            else:
                specs[name] = VoiceSpec(name, "lora", asset["name"], style=style)
        else:
            warnings.append(f"{name}：未知音色类型 {kind}，回退默认音色")
            specs[name] = fallback
    return specs, warnings