import difflib
import json
import re

from ..llm import LLMClient
from ..models import PRONOUNS, Character, Segment
from .anchors import build_name_map, detect_anchor
from .parity import LineState, apply_vocative, build_runs, verify_runs
from .segmenter import split_units

_AFTERWORD_RE = re.compile(r"^(?:后记|後記|afterword)(?:[\s：:].*)?$", re.IGNORECASE)


def is_afterword(title: str) -> bool:
    return bool(_AFTERWORD_RE.match(title.strip()))

ANNOTATE_SYSTEM_PROMPT = """你是中文有声书朗读导演。为小说片段中未标注的对话判断说话人，并给出声音导演指令。
已知角色（含别称）会一并提供。片段按行编号：[旁白]是叙述，[对话]是台词；带"已标注"的对话是锚点，不可更改。
只返回合法 JSON，格式：
{"lines":[{"i":行号,"speaker":"角色正式名或男路人/女路人","instruct":"8-15字声音指令"}]}
归属优先级：
1. 双人对话默认一人一句交替；仅在有证据时偏离。
2. 明确的"姓名/别称 + 说/道/问/答"等发声标记。
3. 场景轮次、称呼关系、代词指向和角色说话习惯。
4. 同一角色被动作描写打断后继续说话，应恢复为该角色。
5. 书信、屏幕文字、系统提示、广播、歌词和未出声的心声归旁白，不要标注为对话说话人。
6. 真正说出口但身份无法确定的台词归"男路人"或"女路人"（按上下文判断性别，无法判断用男路人）；speaker 只能是已知角色正式名或"男路人"/"女路人"，不得新造名字。
instruct 描述声音而非身体动作（如"压低声音，急促而坚定"），每句独立完整，不用"继续""仍然"等依赖上下文的词。
字符串值内部禁止使用英文双引号，引用词语一律用中文引号「」，保证 JSON 合法。"""


def _fuzzy_speaker(name: str, name_map: dict[str, str]) -> str:
    if name in ("旁白", "男路人", "女路人"):
        return name
    if name in name_map:
        return name_map[name]
    close = difflib.get_close_matches(name, list(name_map), n=1, cutoff=0.6)
    if close:
        return name_map[close[0]]
    return "男路人"


def _call_llm(
    client, units, states, characters, examples=None, indices: list[int] | None = None
) -> list[dict]:
    roster = [
        {
            "name": c.name,
            "aliases": [a for a in c.aliases if a not in PRONOUNS],
            "gender": c.gender,
            "age": c.age,
            "personality": c.personality,
            "speaking_style": c.speaking_style,
        }
        for c in characters
        if c.role != "special" and c.name not in PRONOUNS
    ]
    lines = []
    for i in (range(len(units)) if indices is None else indices):
        u = units[i]
        if u.kind == "narration":
            lines.append(f"[{i}] 旁白：{u.text}")
        elif states[i].speaker:
            lines.append(f"[{i}] 对话（已标注：{states[i].speaker}）：{u.text}")
        else:
            lines.append(f"[{i}] 对话：{u.text}")
    user = f"已知角色：{json.dumps(roster, ensure_ascii=False)}\n\n"
    if examples:
        ex = "\n".join(
            f"「{e['text'].replace(chr(10), ' ')}」→ {e['speaker']}"
            for e in examples
        )
        user += (
            "本书已确认的对话示例（人工金标，参考说话风格与归属习惯，不要照抄）：\n"
            + ex + "\n\n"
        )
    user += "片段：\n" + "\n".join(lines)
    data = client.chat_json(ANNOTATE_SYSTEM_PROMPT, user)
    items = data.get("lines") if isinstance(data, dict) else data
    return [it for it in (items or []) if isinstance(it, dict)]


def _chunk_ranges(units, max_chars: int):
    """按字符预算把 unit 序列切成连续区间；单个超长 unit 自成一块。"""
    if max_chars <= 0 or not units:
        yield 0, len(units)
        return
    start = 0
    size = 0
    for i, unit in enumerate(units):
        if i > start and size + len(unit.text) > max_chars:
            yield start, i
            start = i
            size = 0
        size += len(unit.text)
    if start < len(units):
        yield start, len(units)


def annotate_chapter(
    client: LLMClient | None,
    text: str,
    characters: list[Character],
    *,
    examples: list[dict] | None = None,
    review_threshold: float = 0.8,
    force_narration: bool = False,
    gold_lines: list[dict] | None = None,
    chunk_chars: int = 6000,
) -> list[Segment]:
    if force_narration:
        # 后记是作者对读者说话，引文也不属于任何角色
        body = re.sub(r"[“”「」『』]", "", text).strip()
        return (
            [Segment(0, "narration", body, "旁白", 1.0, "rule", "平稳叙述")]
            if body else []
        )
    units = split_units(text)
    name_map = build_name_map(characters)
    states: dict[int, LineState] = {}
    last_speaker: str | None = None
    for i, u in enumerate(units):
        if u.kind != "dialogue":
            continue
        prev = units[i - 1].text if i > 0 and units[i - 1].kind == "narration" else ""
        nxt = (
            units[i + 1].text
            if i + 1 < len(units) and units[i + 1].kind == "narration"
            else ""
        )
        state = LineState(unit_index=i, text=u.text)
        anchor = detect_anchor(prev, nxt, name_map, last_speaker, characters)
        if anchor:
            state.speaker, state.source = anchor
            state.confidence = 0.98
            state.anchored = True
            last_speaker = state.speaker
        states[i] = state

    if gold_lines:
        # 人工金标是真值：覆盖规则锚点，并作为 parity 相位基准纠正相邻翻转
        pool: dict[str, list[str]] = {}
        for g in gold_lines:
            pool.setdefault("".join(g["text"].split()), []).append(g["speaker"])
        for i, u in enumerate(units):
            if u.kind != "dialogue":
                continue
            speakers = pool.get("".join(u.text.split()))
            if speakers:
                state = states[i]
                state.speaker = speakers.pop(0)
                state.source = "gold"
                state.confidence = 0.99
                state.anchored = True
                state.instruct = ""

    unknown = [i for i, s in states.items() if s.speaker is None]
    if unknown and client is not None:
        # 长章节按字符预算分块，避免整章一次性塞进提示词超出上下文
        for start, end in _chunk_ranges(units, chunk_chars):
            indices = list(range(start, end))
            pending = {
                i for i in indices
                if i in states and states[i].speaker is None
            }
            if not pending:
                continue
            for item in _call_llm(
                client, units, states, characters, examples, indices=indices
            ):
                try:
                    i = int(item.get("i"))
                except (TypeError, ValueError):
                    continue
                if i not in pending:
                    continue
                speaker = _fuzzy_speaker(str(item.get("speaker", "")), name_map)
                states[i].speaker = speaker
                states[i].source = "llm"
                states[i].confidence = 0.5 if speaker in ("男路人", "女路人") else 0.75
                states[i].instruct = str(item.get("instruct", ""))[:60]

    runs = build_runs(units, states)
    for run in runs:
        apply_vocative(run, name_map)
    verify_runs(runs)

    segments: list[Segment] = []
    for i, u in enumerate(units):
        if u.kind == "narration":
            segments.append(
                Segment(len(segments), "narration", u.text, "旁白", 1.0, "rule", "平稳叙述")
            )
        else:
            s = states[i]
            speaker = s.speaker or "男路人"
            if speaker == "旁白":
                # 书信/心声等被 LLM 判为旁白：按旁白合成，避免字幕出现"旁白："前缀
                segments.append(
                    Segment(
                        len(segments), "narration", u.text, "旁白", 1.0,
                        s.source or "rule", s.instruct or "平稳叙述",
                    )
                )
                continue
            confidence = s.confidence or 0.5
            segments.append(
                Segment(
                    len(segments), "dialogue", u.text, speaker, confidence,
                    s.source or "fallback", s.instruct,
                    s.needs_review or confidence < review_threshold,
                )
            )
    return segments