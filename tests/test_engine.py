from voicedistinct.attribution import annotate_chapter
from voicedistinct.models import Character

CHARS = [
    Character(name="桐人", gender="男", speaking_style="冷静简短"),
    Character(name="亚丝娜", gender="女", speaking_style="温柔坚定"),
    Character(name="旁白", role="special"),
    Character(name="男路人", role="special"),
    Character(name="女路人", role="special"),
]


class FakeLLM:
    def __init__(self, labels):
        self.labels = labels
        self.calls = []

    def chat_json(self, system, user, **kwargs):
        self.calls.append(user)
        return {"lines": self.labels}


GOLD_TEXT = (
    "亚丝娜问：“你真的要去？”\n"
    "“非去不可。”\n"
    "“那我陪你。”\n"
    "“不行，太危险了。”\n"
    "“你拦不住我。”\n"
    "“……至少带上这个。”"
)
GOLD = ["亚丝娜", "桐人", "亚丝娜", "桐人", "亚丝娜", "桐人"]


def test_gold_set_llm_flip_auto_corrected():
    # 模拟真实 MiMo 观察到的整段相位翻转：未知句全部标反
    flipped = [
        {"i": i, "speaker": sp, "instruct": "测试指令"}
        for i, sp in zip(range(2, 7), ["亚丝娜", "桐人", "亚丝娜", "桐人", "亚丝娜"])
    ]
    llm = FakeLLM(flipped)
    segments = annotate_chapter(llm, GOLD_TEXT, CHARS)
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert [s.speaker for s in dialogue] == GOLD
    assert all(s.source == "parity_fix" for s in dialogue[1:])
    assert all(s.confidence == 0.9 for s in dialogue[1:])
    assert not any(s.needs_review for s in dialogue)
    assert dialogue[0].source == "tag_before"
    assert len(llm.calls) == 1
    assert "已标注：亚丝娜" in llm.calls[0]


def test_roster_includes_age_and_personality():
    chars = [
        Character(
            name="桐人", gender="男", age="少年", personality="冷静",
            speaking_style="简短",
        ),
        Character(name="旁白", role="special"),
    ]
    llm = FakeLLM([])
    annotate_chapter(llm, "“你好。”", chars)
    prompt = llm.calls[0]
    assert "少年" in prompt
    assert "冷静" in prompt
    assert "简短" in prompt


def test_llm_narrator_judgment_becomes_narration():
    llm = FakeLLM([{"i": 1, "speaker": "旁白", "instruct": "平稳朗读"}])
    segments = annotate_chapter(llm, "他读着信。\n「亲爱的朋友。」\n", CHARS)
    assert not any(s.kind == "dialogue" for s in segments)
    assert any(s.kind == "narration" and "亲爱的朋友" in s.text for s in segments)


def test_gold_set_llm_correct_gets_parity_boost():
    correct = [
        {"i": i, "speaker": sp, "instruct": "测试"}
        for i, sp in zip(range(2, 7), GOLD[1:])
    ]
    segments = annotate_chapter(FakeLLM(correct), GOLD_TEXT, CHARS)
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert [s.speaker for s in dialogue] == GOLD
    assert all(s.source == "parity" and s.confidence == 0.92 for s in dialogue[1:])


def test_completeness_and_narration():
    text = "开头叙述。\n" + GOLD_TEXT + "\n结尾叙述。"
    segments = annotate_chapter(FakeLLM([]), text, CHARS)
    assert segments[0].kind == "narration"
    assert segments[0].speaker == "旁白"
    assert segments[0].confidence == 1.0
    assert segments[-1].text == "结尾叙述。"
    joined = "".join(s.text for s in segments)
    expected = "".join(c for c in text if c not in "“”「」『』" and not c.isspace())
    assert "".join(joined.split()) == expected
    assert [s.index for s in segments] == list(range(len(segments)))


def test_beat_anchor_same_speaker_continuation():
    text = (
        "桐人说：“今天不行。”\n"
        "他顿了顿，又补充道：“明天吧。”\n"
        "“好吧。”"
    )
    llm = FakeLLM([{"i": 4, "speaker": "亚丝娜", "instruct": "轻声妥协"}])
    segments = annotate_chapter(llm, text, CHARS)
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert [s.speaker for s in dialogue] == ["桐人", "桐人", "亚丝娜"]
    assert dialogue[1].source == "beat"
    assert dialogue[2].source == "parity"
    assert not any(s.needs_review for s in dialogue)


def test_unknown_speaker_falls_back_to_passerby():
    text = "“有人吗？”"
    llm = FakeLLM([{"i": 0, "speaker": "神秘人", "instruct": "试探"}])
    segments = annotate_chapter(llm, text, CHARS)
    assert segments[0].speaker == "男路人"
    assert segments[0].confidence == 0.5
    assert segments[0].needs_review


def test_fuzzy_alias_resolution():
    text = "“有人吗？”"
    llm = FakeLLM([{"i": 0, "speaker": "桐谷和人", "instruct": "试探"}])
    segments = annotate_chapter(llm, text, CHARS)
    assert segments[0].speaker == "桐人"


def test_no_client_fallback():
    segments = annotate_chapter(None, GOLD_TEXT, CHARS)
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert dialogue[0].speaker == "亚丝娜"
    assert all(s.speaker == "男路人" and s.needs_review for s in dialogue[1:])


def test_unverified_llm_judgment_needs_review():
    # 无锚点可校验的 LLM 判定（置信度 0.75）必须进入复核队列
    text = "“你拦不住我。”\n“……至少带上这个。”"
    llm = FakeLLM([
        {"i": 0, "speaker": "桐人", "instruct": "坚定"},
        {"i": 1, "speaker": "亚丝娜", "instruct": "轻声"},
    ])
    segments = annotate_chapter(llm, text, CHARS)
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert all(s.source == "llm" and s.confidence == 0.75 for s in dialogue)
    assert all(s.needs_review for s in dialogue)


def test_long_chapter_chunks_llm_calls():
    import re

    class EchoLLM:
        def __init__(self):
            self.users = []

        def chat_json(self, system, user, **kwargs):
            self.users.append(user)
            ids = [
                int(m) for m in re.findall(r"^\[(\d+)\] 对话：", user, re.M)
            ]
            return {"lines": [
                {
                    "i": i,
                    "speaker": "桐人" if i % 2 == 0 else "亚丝娜",
                    "instruct": "测试",
                }
                for i in ids
            ]}

    text = "\n".join(f"“第{i}句。”" for i in range(30))
    llm = EchoLLM()
    segments = annotate_chapter(llm, text, CHARS, chunk_chars=40)
    assert len(llm.users) > 1
    dialogue = [s for s in segments if s.kind == "dialogue"]
    assert len(dialogue) == 30
    assert all(s.speaker in ("桐人", "亚丝娜") for s in dialogue)


def test_is_afterword():
    from voicedistinct.attribution import is_afterword

    assert is_afterword("后记")
    assert is_afterword("后记：渡航")
    assert is_afterword("Afterword")
    assert not is_afterword("尾声")
    assert not is_afterword("第一章 起点")


def test_force_narration_skips_llm():
    from voicedistinct.attribution import annotate_chapter

    class Boom:
        def chat_json(self, *a, **kw):
            raise AssertionError("后记不应调用 LLM")

    segments = annotate_chapter(
        Boom(), '作者说：“柠檬汁”。\n第二段。', [], force_narration=True
    )
    assert len(segments) == 1
    assert segments[0].kind == "narration"
    assert segments[0].speaker == "旁白"
    assert "柠檬汁" in segments[0].text
    assert "“" not in segments[0].text


def test_gold_anchor_fixes_flipped_run_without_rule_anchor():
    # 无规则锚点的双人对话整段相位翻转：金标锚点确立相位后 parity 自动纠正
    text = "“甲一。”\n“乙一。”\n“甲二。”\n“乙二。”\n“甲三。”"
    llm = FakeLLM([
        {"i": i, "speaker": sp}
        for i, sp in enumerate(["亚丝娜", "桐人", "亚丝娜", "桐人", "亚丝娜"])
    ])
    segments = annotate_chapter(
        llm, text, CHARS, gold_lines=[{"text": "甲三。", "speaker": "桐人"}]
    )
    assert [s.speaker for s in segments] == ["桐人", "亚丝娜", "桐人", "亚丝娜", "桐人"]
    assert [s.source for s in segments[:4]] == ["parity_fix"] * 4
    assert segments[4].source == "gold"
    assert segments[4].confidence == 0.99
    assert not any(s.needs_review for s in segments)


def test_gold_anchor_skips_llm_for_known_lines():
    text = "“已知句。”\n“未知句。”"
    llm = FakeLLM([{"i": 1, "speaker": "桐人", "instruct": "平静"}])
    segments = annotate_chapter(
        llm, text, CHARS, gold_lines=[{"text": "已知句。", "speaker": "亚丝娜"}]
    )
    assert segments[0].speaker == "亚丝娜"
    assert segments[0].source == "gold"
    assert "已标注：亚丝娜" in llm.calls[0]
    assert "[1] 对话：" in llm.calls[0]
    assert segments[1].speaker == "桐人"


def test_gold_anchor_repeated_text_matches_sequentially():
    text = "“是。”\n“是。”"
    segments = annotate_chapter(
        None, text, CHARS,
        gold_lines=[
            {"text": "是。", "speaker": "桐人"},
            {"text": "是。", "speaker": "亚丝娜"},
        ],
    )
    assert [s.speaker for s in segments] == ["桐人", "亚丝娜"]
    assert all(s.source == "gold" for s in segments)


def test_gold_anchor_overrides_rule_anchor():
    text = "桐人说：“你好。”"
    segments = annotate_chapter(
        None, text, CHARS, gold_lines=[{"text": "你好。", "speaker": "亚丝娜"}]
    )
    assert segments[1].speaker == "亚丝娜"
    assert segments[1].source == "gold"