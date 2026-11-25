import re
from dataclasses import dataclass

SPECIAL_SPEAKERS = {"旁白", "男路人", "女路人"}


@dataclass
class LineState:
    unit_index: int
    text: str
    speaker: str | None = None
    source: str = ""
    confidence: float = 0.0
    anchored: bool = False
    instruct: str = ""
    needs_review: bool = False


def build_runs(units, states: dict, gap_limit: int = 40) -> list[list[LineState]]:
    runs: list[list[LineState]] = []
    current: list[LineState] = []
    for i, u in enumerate(units):
        if u.kind == "dialogue":
            current.append(states[i])
        elif current and len(u.text) > gap_limit:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def apply_vocative(run: list[LineState], name_map: dict[str, str]) -> None:
    participants = {
        l.speaker for l in run if l.speaker and l.speaker not in SPECIAL_SPEAKERS
    }
    if len(participants) != 2:
        return
    names = "|".join(re.escape(n) for n in sorted(name_map, key=len, reverse=True))
    if not names:
        return
    for line in run:
        if line.anchored or not line.speaker:
            continue
        m = re.match(rf"^({names})[，,、：:！!？?…]", line.text)
        if m and name_map[m.group(1)] == line.speaker:
            other = next(s for s in participants if s != line.speaker)
            line.speaker = other
            line.source = "vocative_fix"
            line.confidence = 0.85


def _verify_run(run: list[LineState]) -> None:
    participants = {
        l.speaker for l in run if l.speaker and l.speaker not in SPECIAL_SPEAKERS
    }
    if len(participants) != 2:
        for line in run:
            if not line.anchored and line.speaker:
                line.confidence = min(line.confidence, 0.65)
        return
    a, b = sorted(participants)
    other = {a: b, b: a}
    n = len(run)
    # 旁白/路人不参与交替，不能作为相位锚点（否则 other[base] KeyError）
    anchor_idx = [i for i, l in enumerate(run) if l.anchored and l.speaker in other]
    if not anchor_idx:
        for line in run:
            if line.speaker:
                line.confidence = min(line.confidence, 0.75)
        return

    boundaries = [-1, *anchor_idx, n]
    for left, right in zip(boundaries, boundaries[1:]):
        stretch = list(range(left + 1, right))
        if not stretch:
            continue
        if left >= 0:
            base = run[left].speaker
            expected = [
                base if (i - left) % 2 == 0 else other[base] for i in stretch
            ]
        else:
            base = run[right].speaker
            expected = [
                base if (right - i) % 2 == 0 else other[base] for i in stretch
            ]
        current = [run[i].speaker for i in stretch]
        if current == expected:
            _mark_verified(run, stretch)
            continue
        # 先确认与期望一致的前缀/后缀，只处理中间偏离段，避免一句偏离拖累整段
        p = 0
        while p < len(stretch) and current[p] == expected[p]:
            p += 1
        s = 0
        while s < len(stretch) - p and current[-1 - s] == expected[-1 - s]:
            s += 1
        if p:
            _mark_verified(run, stretch[:p])
        if s:
            _mark_verified(run, stretch[len(stretch) - s :])
        middle = stretch[p : len(stretch) - s]
        if not middle:
            continue
        mid_cur = current[p : len(stretch) - s]
        mid_exp = expected[p : len(stretch) - s]
        flipped = [other[x] if x in other else x for x in mid_exp]
        # 仅对 ≥2 句的整段系统性翻转自动纠正；单句偏离可能是合法的同一人续说
        if len(middle) >= 2 and mid_cur == flipped:
            for k, i in enumerate(middle):
                run[i].speaker = mid_exp[k]
                run[i].confidence = 0.9
                run[i].source = "parity_fix"
            continue
        for i in middle:
            if run[i].speaker:
                run[i].confidence = min(run[i].confidence, 0.6)
                run[i].needs_review = True


def _mark_verified(run: list[LineState], indices: list[int]) -> None:
    for i in indices:
        run[i].confidence = max(run[i].confidence, 0.92)
        run[i].source = "parity"


def verify_runs(runs: list[list[LineState]]) -> None:
    for run in runs:
        _verify_run(run)