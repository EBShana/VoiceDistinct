import json
from dataclasses import replace

from ..llm import LLMClient
from ..models import PRONOUNS, Book, Character

CHARACTER_SYSTEM_PROMPT = """你是小说角色分析助手。阅读小说片段，提取其中开口说话或推动剧情的重要角色。
只返回合法 JSON，格式：
{"characters":[{"name":"角色正式名","aliases":["别称/昵称/代称"],"gender":"男/女/未知","age":"年龄段描述","personality":"性格简述","speaking_style":"说话风格（语气词、口癖、自称、敬语/粗鲁程度）","role":"主角/配角/路人"}]}
规则：
1. 只提取片段中实际出现的人物，不得虚构；name 用最常见的正式称呼。
2. 已知角色列表会一并提供：同一角色必须沿用已有 name，新发现的别称并入 aliases，不要重复创建。
3. 旁白/叙述者不是角色，不要提取。
4. speaking_style 尽量具体（如"自称本小姐、句尾带'呢'、傲娇语气"），供后续音色分配使用。
5. 信息不足的字段留空字符串，不要猜测。
6. name 不得是代词（他/她/它）；确实无法确定姓名时用身份描述（如"黑衣剑士"），并在后续章节发现真名时合并。
7. 字符串值内部禁止使用英文双引号，引用词语一律用中文引号「」，保证 JSON 合法。"""

_FIELDS = ("gender", "age", "personality", "speaking_style", "role")


def _find(roster: list[Character], name: str, aliases: list[str]) -> Character | None:
    keys = {name, *aliases}
    for c in roster:
        if c.name in keys or keys & set(c.aliases):
            return c
    return None


def merge_roster(
    existing: list[Character], incoming: list[dict], chapter_index: int
) -> list[Character]:
    roster = [replace(c, aliases=list(c.aliases)) for c in existing]
    for item in incoming:
        name = (item.get("name") or "").strip()
        if not name or name in PRONOUNS:
            continue
        aliases = [
            a.strip()
            for a in (item.get("aliases") or [])
            if isinstance(a, str) and a.strip() and a.strip() != name
            and a.strip() not in PRONOUNS
        ]
        match = _find(roster, name, aliases)
        if match is None:
            roster.append(
                Character(
                    name=name,
                    aliases=aliases,
                    first_chapter=chapter_index,
                    **{f: (item.get(f) or "").strip() for f in _FIELDS},
                )
            )
        else:
            for alias in [*aliases, name]:
                if alias != match.name and alias not in match.aliases:
                    match.aliases.append(alias)
            for f in _FIELDS:
                value = (item.get(f) or "").strip()
                if value:
                    setattr(match, f, value)
    return roster


def detect_chapter(
    client: LLMClient,
    text: str,
    existing: list[Character],
    chapter_index: int,
) -> list[Character]:
    known = [
        {"name": c.name, "aliases": c.aliases} for c in existing
    ]
    user = (
        f"已知角色：{json.dumps(known, ensure_ascii=False)}\n\n"
        f"小说片段（第{chapter_index + 1}章）：\n{text}"
    )
    data = client.chat_json(CHARACTER_SYSTEM_PROMPT, user)
    incoming = data.get("characters") if isinstance(data, dict) else data
    if not isinstance(incoming, list):
        incoming = []
    return merge_roster(existing, incoming, chapter_index)


def build_roster(
    client: LLMClient, book: Book, *, chapter_budget: int = 4000
) -> list[Character]:
    roster: list[Character] = []
    for chapter in book.chapters:
        # 后记是作者对读者说话，提取出的"作者/我"会污染正文第一人称锚点
        if chapter.title.strip().startswith(("后记", "後記")):
            continue
        sample = chapter.text[:chapter_budget]
        if not sample.strip():
            continue
        roster = detect_chapter(client, sample, roster, chapter.index)
    return roster