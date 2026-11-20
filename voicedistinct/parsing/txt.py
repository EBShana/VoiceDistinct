import re
from pathlib import Path

from charset_normalizer import from_bytes

from .cleaner import normalize_text

_CN_NUM = "0-9零一二三四五六七八九十百千两〇"
_HEADING_PATTERNS = [
    # 标题不含逗号，避免误判"第六节课，今天最后的是体育课。"这类正文句
    re.compile(rf"^第[{_CN_NUM}]+[章节回卷集部篇][^\n，、,]{{0,40}}$"),
    re.compile(r"^(?:chapter|section)\s+[0-9]+[^\n]{0,40}$", re.IGNORECASE),
    re.compile(r"^(?:序章|序言|楔子|引子|尾声|终章|后记|番外)(?:[ \t：:][^\n]{0,40})?$"),
    re.compile(r"^#{1,3}\s+[^\n]{1,40}$"),
    re.compile(r"^\d{1,4}$"),
    re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳][^\n]{0,40}$"),
]
_MAX_HEADING_LEN = 45
_TOC_LABEL = re.compile(r"^(?:目录|目錄|contents)$", re.IGNORECASE)


def is_heading(line: str) -> bool:
    return len(line) <= _MAX_HEADING_LEN and any(
        p.match(line) for p in _HEADING_PATTERNS
    )


def split_chapters(text: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    title: str | None = None
    buf: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped and is_heading(stripped):
            # 前导内容只有一个"目录"标签时不算前言章节
            if title is not None or any(
                b.strip() and not _TOC_LABEL.match(b.strip()) for b in buf
            ):
                result.append((title or "前言", "\n".join(buf).strip()))
            title = stripped.lstrip("#").strip()
            buf = []
        else:
            buf.append(line)
    body = "\n".join(buf).strip()
    if title is None:
        if body:
            result.append(("正文", body))
    else:
        result.append((title, body))
    return result


def read_txt(path: Path) -> str:
    raw = path.read_bytes()
    if not raw:
        return ""
    match = from_bytes(raw).best()
    text = str(match) if match is not None else raw.decode("utf-8", errors="replace")
    return normalize_text(text)