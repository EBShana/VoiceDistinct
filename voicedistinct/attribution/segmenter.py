import re
from dataclasses import dataclass

_QUOTE_PATTERNS = [
    re.compile(r"“[^”]*”", re.DOTALL),
    re.compile(r"「[^」]*」", re.DOTALL),
    re.compile(r"『[^』]*』", re.DOTALL),
]


@dataclass
class RawUnit:
    kind: str
    text: str
    raw: str
    start: int
    end: int


def split_units(text: str) -> list[RawUnit]:
    spans = []
    for pat in _QUOTE_PATTERNS:
        for m in pat.finditer(text):
            spans.append((m.start(), m.end()))
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    accepted: list[tuple[int, int]] = []
    for start, end in spans:
        if any(not (end <= a or start >= b) for a, b in accepted):
            continue
        accepted.append((start, end))
    accepted.sort()

    units: list[RawUnit] = []
    pos = 0
    for start, end in accepted:
        if start > pos:
            gap = text[pos:start].strip()
            if gap:
                units.append(RawUnit("narration", gap, gap, pos, start))
        inner = text[start + 1 : end - 1].strip()
        units.append(RawUnit("dialogue", inner, text[start:end], start, end))
        pos = end
    if pos < len(text):
        tail = text[pos:].strip()
        if tail:
            units.append(RawUnit("narration", tail, tail, pos, len(text)))
    return units