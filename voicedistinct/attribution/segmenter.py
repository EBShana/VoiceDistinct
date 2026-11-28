import re
from dataclasses import dataclass

from .anchors import _VERB_RE

# 同式引号可嵌套（「…「自我」…」），按深度配对，回到 0 层才闭合。
# ASCII 双引号左右相同，按奇偶交替配对；也支持中文排版混用的英文引号。
_QUOTE_PAIRS = (("“", "”"), ("「", "」"), ("『", "』"), ('"', '"'))
_QUOTE_CHARS = "“”「」『』\""
_SENTENCE_END = "。！？!?…"
# 发声动词后只允许轻量补语（"喊了声"/"补充了一句"），排除"说起来比起"这类话语标记
_TAG_BEFORE = re.compile(rf"(?:{_VERB_RE})(?:了)?(?:一?[句声])?[^。！？\n]{{0,2}}$")


def _quote_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for opener, closer in _QUOTE_PAIRS:
        if opener == closer:
            # ASCII 双引号没有左右之分，成对交替
            start = -1
            for i, ch in enumerate(text):
                if ch == opener:
                    if start < 0:
                        start = i
                    else:
                        spans.append((start, i + 1))
                        start = -1
            continue
        depth = 0
        start = -1
        for i, ch in enumerate(text):
            if ch == opener:
                if depth == 0:
                    start = i
                depth += 1
            elif ch == closer and depth:
                depth -= 1
                if depth == 0:
                    spans.append((start, i + 1))
    return spans


def _strip_quote_spans(line: str) -> str:
    out = []
    pos = 0
    for s, e in sorted(_quote_spans(line)):
        if s >= pos:
            out.append(line[pos:s])
            pos = e
    out.append(line[pos:])
    return re.sub(f"[{_QUOTE_CHARS}]", "", "".join(out))


@dataclass
class RawUnit:
    kind: str
    text: str
    raw: str
    start: int
    end: int


def _is_dialogue(text: str, start: int, end: int, inner: str) -> bool:
    # 叙述中嵌入的引用词（「女老师」这类）不是台词，只有独立成段、
    # 带发声标记或含句末标点的引文才按对话处理
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    before = text[line_start:start].strip()
    after = text[end:line_end].strip()
    line_clean = _strip_quote_spans(text[line_start:line_end])
    if not line_clean.strip(" \t，。、"):
        return True
    if before.endswith(("：", ":")):
        return True
    if any(c in _SENTENCE_END for c in inner):
        return True
    if _TAG_BEFORE.search(before):
        return True
    if re.search(rf"(?:{_VERB_RE})", after.lstrip("，,、")[:12]):
        return True
    return False


def split_units(text: str) -> list[RawUnit]:
    spans = _quote_spans(text)
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    accepted: list[tuple[int, int]] = []
    for start, end in spans:
        if any(not (end <= a or start >= b) for a, b in accepted):
            continue
        if not _is_dialogue(text, start, end, text[start + 1 : end - 1]):
            continue
        accepted.append((start, end))
    accepted.sort()

    units: list[RawUnit] = []
    pos = 0
    for start, end in accepted:
        if start > pos:
            gap = text[pos:start].strip()
            gap = re.sub(f"[{_QUOTE_CHARS}]", "", gap).strip()
            if gap:
                units.append(RawUnit("narration", gap, gap, pos, start))
        inner = text[start + 1 : end - 1].strip()
        units.append(RawUnit("dialogue", inner, text[start:end], start, end))
        pos = end
    if pos < len(text):
        tail = re.sub(f"[{_QUOTE_CHARS}]", "", text[pos:]).strip()
        if tail:
            units.append(RawUnit("narration", tail, tail, pos, len(text)))
    return units