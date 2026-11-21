import json
import re
from pathlib import Path

# 规则集中在仓库根目录 pronunciation.json（生僻字→同音常用字、"-"→删除等），
# 只改 TTS 输入文本，不影响标注与展示；文件缺失时用内置兜底
_DEFAULTS = {"塚": "肿", "-": "", "bitch": "碧池"}
_CONFIG = Path(__file__).resolve().parents[2] / "pronunciation.json"


def load_pronunciation(path: Path = _CONFIG) -> dict[str, str]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return dict(_DEFAULTS)


def apply_pronunciation(text: str, mapping: dict[str, str]) -> str:
    if not mapping:
        return text
    keys = sorted((k for k in mapping if k), key=len, reverse=True)
    if not keys:
        return text
    pattern = re.compile("|".join(re.escape(k) for k in keys))
    return pattern.sub(lambda m: mapping[m.group(0)], text)