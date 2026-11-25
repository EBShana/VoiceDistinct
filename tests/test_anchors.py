from voicedistinct.attribution.anchors import (
    build_name_map,
    detect_anchor,
    resolve_pronoun,
    strip_speech_tag,
)
from voicedistinct.models import Character

CHARS = [
    Character(name="桐人", aliases=["桐谷和人"], gender="男"),
    Character(name="亚丝娜", aliases=["明日奈"], gender="女"),
    Character(name="旁白", role="special"),
]
NAME_MAP = build_name_map(CHARS)


def test_name_map_skips_special_and_maps_aliases():
    assert NAME_MAP["桐谷和人"] == "桐人"
    assert NAME_MAP["明日奈"] == "亚丝娜"
    assert "旁白" not in NAME_MAP


def test_tag_before_rightmost_name():
    got = detect_anchor("桐人看着亚丝娜，亚丝娜笑着说：", "", NAME_MAP, None, CHARS)
    assert got == ("亚丝娜", "tag_before")


def test_tag_before_uses_last_sentence():
    got = detect_anchor("桐人叹了口气。亚丝娜问：", "", NAME_MAP, None, CHARS)
    assert got == ("亚丝娜", "tag_before")


def test_tag_before_alias():
    got = detect_anchor("明日奈说道：", "", NAME_MAP, None, CHARS)
    assert got == ("亚丝娜", "tag_before")


def test_tag_after():
    got = detect_anchor("", "桐人问道，声音很轻。", NAME_MAP, None, CHARS)
    assert got == ("桐人", "tag_after")


def test_pronoun_beat_last_speaker():
    got = detect_anchor("他顿了顿，又补充道：", "", NAME_MAP, "桐人", CHARS)
    assert got == ("桐人", "beat")


def test_beat_verb_with_complement():
    got = detect_anchor("他顿了顿，又补充了一句：", "", NAME_MAP, "桐人", CHARS)
    assert got == ("桐人", "beat")


def test_pronoun_beat_unique_gender():
    got = detect_anchor("她笑了笑，轻声说：", "", NAME_MAP, None, CHARS)
    assert got == ("亚丝娜", "beat")


def test_pronoun_ambiguous_returns_none():
    two_males = [
        Character(name="甲", gender="男"),
        Character(name="乙", gender="男"),
    ]
    nm = build_name_map(two_males)
    assert detect_anchor("他低声说：", "", nm, None, two_males) is None
    assert resolve_pronoun("他", None, two_males) is None


def test_no_false_positive_on_plain_narration():
    assert detect_anchor("桐人走进了房间。", "", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "亚丝娜做的菜很好吃。", NAME_MAP, None, CHARS) is None


def test_empty_name_map():
    assert detect_anchor("桐人说：", "", {}, None, CHARS) is None


def test_strip_pure_speech_tag():
    assert strip_speech_tag("桐人说：") == ""
    assert strip_speech_tag("他顿了顿，又补充了一句：") == ""


def test_strip_keeps_scene_description():
    text = "午后的教室安静得只剩下翻书声。桐人坐在窗边，亚丝娜放下茶杯，问道："
    assert strip_speech_tag(text) == "午后的教室安静得只剩下翻书声。"


def test_strip_no_false_positive_on_non_speech_colon():
    assert strip_speech_tag("前方的道路：") == "前方的道路："
    assert strip_speech_tag("以下是通知：") == "以下是通知："
    assert strip_speech_tag("普通叙述。") == "普通叙述。"


def test_name_map_excludes_pronouns():
    chars = [Character(name="比企谷八幡", aliases=["八幡", "我"])]
    nm = build_name_map(chars)
    assert nm == {"比企谷八幡": "比企谷八幡", "八幡": "比企谷八幡"}


def test_tag_after_ignores_name_as_object():
    chars = [Character(name="平塚静", aliases=["平塚老师"], gender="女")]
    nm = build_name_map(chars)
    anchor = detect_anchor(
        "", "面对平塚老师的回答，她抱以十分不满的视线。", nm, None, chars
    )
    assert anchor is None
    anchor = detect_anchor("", "平塚静不耐烦地说道。", nm, None, chars)
    assert anchor == ("平塚静", "tag_after")


def test_prepositional_object_not_speaker():
    # "对/向/跟/和/帮 + 名字" 是听话人，不是说话人
    assert detect_anchor("", "对着亚丝娜问道。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "向亚丝娜说明。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "在跟桐人说话。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "帮亚丝娜回答。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("桐人和亚丝娜说道：", "", NAME_MAP, None, CHARS) == ("桐人", "tag_before")


def test_transitive_verb_object_not_speaker():
    assert detect_anchor("", "老师问亚丝娜。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("雪之下瞥了材木座一眼，厌恶地问道：", "", build_name_map([
        Character(name="雪之下", gender="女"), Character(name="材木座", gender="男"),
    ]), None, [
        Character(name="雪之下", gender="女"), Character(name="材木座", gender="男"),
    ]) == ("雪之下", "tag_before")


def test_perception_object_skips_listener():
    got = detect_anchor("桐人看着亚丝娜说道：", "", NAME_MAP, None, CHARS)
    assert got == ("桐人", "tag_before")


def test_sigh_is_not_speech():
    assert detect_anchor("", "亚丝娜轻轻叹了口气。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "亚丝娜叹了口气点了点头。", NAME_MAP, None, CHARS) is None


def test_noun_embedded_verb_not_speech():
    assert detect_anchor("", "亚丝娜发出惊讶疑问。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "桐人知道答案。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("", "亚丝娜在写小说。", NAME_MAP, None, CHARS) is None


def test_negated_speech_not_anchor():
    assert detect_anchor("", "亚丝娜一句话没说。", NAME_MAP, None, CHARS) is None
    assert detect_anchor("桐人没有回答：", "", NAME_MAP, None, CHARS) is None


def test_relative_clause_subject_still_anchors():
    # "生气的亚丝娜说道" 名字是说话人，的字短语不误伤
    assert detect_anchor("", "生气的亚丝娜说道。", NAME_MAP, None, CHARS) == ("亚丝娜", "tag_after")


def test_pronoun_object_not_beat():
    assert detect_anchor("对她说：", "", NAME_MAP, "桐人", CHARS) is None