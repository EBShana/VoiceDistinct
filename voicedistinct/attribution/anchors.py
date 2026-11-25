import re

from ..models import PRONOUNS, Character

_SPEECH_VERBS = sorted(
    [
        "说道", "问道", "喊道", "叫道", "答道", "笑道", "叹道", "怒道", "喝道",
        "骂道", "言道", "开口道", "补充道", "继续道", "低声说", "轻声说",
        "开口", "说", "道", "问", "喊", "叫", "答", "叹", "骂", "嚷", "吼",
        "补充", "回答", "追问", "反问", "低语", "喃喃", "嘟囔", "嘀咕",
    ],
    key=len,
    reverse=True,
)
# 单字动词易嵌在名词/非发声动作里：疑问/问题、知道/难道/顺道/道路、小说、答案、名叫/叫做、叹气/叹了口气
_GUARDED_VERBS = {
    "道": r"(?<![知难顺])道(?!路)",
    "问": r"(?<![疑])问(?!题)",
    "说": r"(?<!小)说",
    "答": r"答(?!案)",
    "叹": r"叹(?!了|息|气)",
    "叫": r"(?<![名])叫(?!做)",
}
_VERB_RE = "|".join(_GUARDED_VERBS.get(v, re.escape(v)) for v in _SPEECH_VERBS)
_NEGATED_RE = re.compile(rf"(?:没|未)(?:有)?(?:{_VERB_RE})")
_SENT_SPLIT = re.compile(r"[。！？!?\n]")
# 间隔排除"的"：「老师的回答」是名词短语而非发声标记，「不耐烦地说道」仍合法
_GAP = r"[^。！？；\n的]{0,15}?"
# 动词后可带轻量补语（"补充了一句："），但必须是句末标点收尾
_TAIL = r"(?:了)?(?:一[句声])?[：:，,\s]{0,3}"


def build_name_map(characters: list[Character]) -> dict[str, str]:
    name_map: dict[str, str] = {}
    for c in characters:
        if c.role == "special":
            continue
        if c.name not in PRONOUNS:
            name_map[c.name] = c.name
        for alias in c.aliases:
            if alias and alias not in PRONOUNS:
                name_map[alias] = c.name
    return name_map


def _names_re(name_map: dict[str, str]) -> str:
    return "|".join(re.escape(n) for n in sorted(name_map, key=len, reverse=True))


# 名字紧跟介词后是听话人/宾语而非说话人（"对由比滨问道"）；被/让/叫 引出施事不在此列
_OBJECT_PREPS = set("对向跟和同与朝冲给把将替为帮")
_OBJECT_MARKERS = ("对着", "朝着", "冲着", "向了")
# 及物动词后的名字是宾语（"问由比滨"/"瞥了材木座一眼"）；感知动词只认 了/着/过 形态，避免误伤"希望X说"
_OBJECT_VERBS = sorted(
    [
        "询问", "追问", "反问", "责问", "质问", "告诉", "通知", "提醒", "回答",
        "答复", "回复", "警告", "请求", "责备", "批评", "表扬", "安慰", "鼓励",
        "命令", "吩咐", "建议", "打断", "拒绝", "邀请",
        "问", "劝", "求", "请", "催", "逼", "骂", "夸",
    ],
    key=len,
    reverse=True,
)
_PERCEPTION_VERBS = ("看", "望", "盯", "瞥", "瞪", "瞧", "瞅")


def _is_object(prefix: str) -> bool:
    if not prefix:
        return False
    if prefix[-1] in _OBJECT_PREPS:
        return True
    if any(k in prefix for k in _OBJECT_MARKERS):
        return True
    for v in _OBJECT_VERBS:
        if prefix.endswith(v) or prefix.endswith((v + "了", v + "着", v + "过")):
            return True
    return any(prefix.endswith(v + s) for v in _PERCEPTION_VERBS for s in ("了", "着", "过"))


def _last_sentence(text: str) -> str:
    parts = [p for p in _SENT_SPLIT.split(text) if p.strip()]
    return parts[-1] if parts else ""


def _first_sentence(text: str) -> str:
    parts = [p for p in _SENT_SPLIT.split(text) if p.strip()]
    return parts[0] if parts else ""


def resolve_pronoun(
    pronoun: str, last_speaker: str | None, characters: list[Character]
) -> str | None:
    gender = "男" if pronoun == "他" else "女"
    candidates = [
        c.name for c in characters if c.gender == gender and c.role != "special"
    ]
    if last_speaker in candidates:
        return last_speaker
    if len(candidates) == 1:
        return candidates[0]
    return None


_TAG_END = re.compile(rf"(?:{_VERB_RE})(?:了)?(?:一[句声])?[：:]$")


def strip_speech_tag(text: str) -> str:
    """去掉叙述末尾的发声提示句（"桐人说："），保留前面的场景描写。

    有声书不应朗读提示语本身；动词必须紧邻冒号收尾，避免误伤"道路："等。
    """
    text = text.strip()
    if not text or text[-1] not in "：:":
        return text
    last_start = max((m.end() for m in _SENT_SPLIT.finditer(text)), default=0)
    if _TAG_END.search(text[last_start:]):
        return text[:last_start].strip()
    return text


def detect_anchor(
    prev_text: str,
    next_text: str,
    name_map: dict[str, str],
    last_speaker: str | None,
    characters: list[Character],
) -> tuple[str, str] | None:
    if not name_map:
        return None
    names = _names_re(name_map)
    tail = _last_sentence(prev_text)
    head = _first_sentence(next_text)

    # 提示语在对话前：取最靠近引号的角色名，避免误匹配远处主语
    for m in reversed(list(re.finditer(names, tail))):
        if _is_object(tail[: m.start()]):
            continue
        rest = tail[m.end():]
        if re.fullmatch(rf"{_GAP}(?:{_VERB_RE}){_TAIL}", rest) and not _NEGATED_RE.search(rest):
            return name_map[m.group(0)], "tag_before"

    for m in re.finditer(names, head):
        if _is_object(head[: m.start()]):
            continue
        rest = head[m.end():]
        if re.match(rf"{_GAP}(?:{_VERB_RE})", rest) and not _NEGATED_RE.search(rest):
            return name_map[m.group(0)], "tag_after"

    for m in reversed(list(re.finditer(r"他|她", tail))):
        if _is_object(tail[: m.start()]):
            continue
        rest = tail[m.end():]
        if re.fullmatch(rf"{_GAP}(?:{_VERB_RE}){_TAIL}", rest) and not _NEGATED_RE.search(rest):
            speaker = resolve_pronoun(m.group(0), last_speaker, characters)
            if speaker:
                return speaker, "beat"
    return None