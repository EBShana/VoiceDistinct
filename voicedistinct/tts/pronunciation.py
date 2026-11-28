import json
import os
import re
from importlib import resources
from pathlib import Path

# 规则用于生僻字→同音常用字、"-"→删除等，只改 TTS 输入文本。
# 源码仓库优先读根目录 pronunciation.json；安装包/Docker 读包内 data 副本，
# 也可用 PRONUNCIATION_FILE 指向自定义文件。文件缺失时用内置兜底。
_DEFAULTS = {"塚": "肿", "-": "", "bitch": "碧池"}
_SOURCE_CONFIG = Path(__file__).resolve().parents[2] / "pronunciation.json"


def _default_config():
    env = os.getenv("PRONUNCIATION_FILE")
    if env:
        return Path(env)
    if _SOURCE_CONFIG.exists():
        return _SOURCE_CONFIG
    return resources.files("voicedistinct").joinpath("data", "pronunciation.json")


def load_pronunciation(path: Path | None = None) -> dict[str, str]:
    config = path if path is not None else _default_config()
    try:
        return json.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return dict(_DEFAULTS)


def apply_pronunciation(text: str, mapping: dict[str, str]) -> str:
    if not mapping:
        return text
    keys = sorted((k for k in mapping if k), key=len, reverse=True)
    if not keys:
        return text
    pattern = re.compile("|".join(re.escape(k) for k in keys))
    return pattern.sub(lambda m: mapping[m.group(0)], text)