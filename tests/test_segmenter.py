from voicedistinct.attribution.segmenter import split_units


def test_curly_quotes_with_gaps():
    units = split_units("他说：“你好。”然后离开了。")
    assert [u.kind for u in units] == ["narration", "dialogue", "narration"]
    assert units[0].text == "他说："
    assert units[1].text == "你好。"
    assert units[2].text == "然后离开了。"


def test_corner_and_double_corner_quotes():
    units = split_units("「你好」『世界』")
    assert [u.kind for u in units] == ["dialogue", "dialogue"]
    assert [u.text for u in units] == ["你好", "世界"]


def test_nested_quotes_outer_wins():
    units = split_units("『外层「内层」尾巴』")
    dialogues = [u for u in units if u.kind == "dialogue"]
    assert len(dialogues) == 1
    assert dialogues[0].text == "外层「内层」尾巴"


def test_multiline_dialogue():
    units = split_units("“第一行\n第二行”")
    assert len(units) == 1
    assert units[0].kind == "dialogue"
    assert units[0].text == "第一行\n第二行"


def test_adjacent_dialogues_no_gap():
    units = split_units("“甲。”“乙。”")
    assert [u.kind for u in units] == ["dialogue", "dialogue"]
    assert [u.text for u in units] == ["甲。", "乙。"]


def test_whitespace_only_gap_skipped():
    units = split_units("“甲。”\n\n“乙。”")
    assert [u.kind for u in units] == ["dialogue", "dialogue"]


def test_no_quotes():
    units = split_units("纯叙述文本。")
    assert len(units) == 1
    assert units[0].kind == "narration"
    assert split_units("") == []
    assert split_units("   \n  ") == []


def test_completeness_preserves_all_text():
    text = "开头叙述。“台词一。”中间。\n“台词二。”结尾叙述。"
    units = split_units(text)
    joined = "".join(u.text for u in units)
    # 引号本身被剥离（朗读不应读出引号），其余字符必须按序完整保留
    expected = "".join(c for c in text if c not in "“”「」『』" and not c.isspace())
    assert "".join(joined.split()) == expected