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