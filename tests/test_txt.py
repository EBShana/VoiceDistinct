from voicedistinct.parsing.txt import is_heading, read_txt, split_chapters


def test_chinese_headings_with_preamble():
    text = "开场白。\n第一章 起点\n正文一。\n第二章 离别\n正文二。"
    parts = split_chapters(text)
    assert [t for t, _ in parts] == ["前言", "第一章 起点", "第二章 离别"]
    assert parts[1][1] == "正文一。"
    assert parts[2][1] == "正文二。"


def test_heading_variants():
    text = (
        "楔子\n引子内容\n第3章 测试\n内容\n"
        "Chapter 5: Test\nEnglish body\n番外 日常\n番外内容"
    )
    titles = [t for t, _ in split_chapters(text)]
    assert titles == ["楔子", "第3章 测试", "Chapter 5: Test", "番外 日常"]


def test_markdown_headings():
    parts = split_chapters("# 第一章 起点\n正文。\n## 第二章 离别\n正文二。")
    assert [t for t, _ in parts] == ["第一章 起点", "第二章 离别"]


def test_no_headings_single_chapter():
    assert split_chapters("就一段正文。") == [("正文", "就一段正文。")]


def test_empty_text():
    assert split_chapters("") == []


def test_long_line_not_heading():
    line = "第三章" + "很长" * 30
    assert not is_heading(line)
    assert split_chapters(line) == [("正文", line)]


def test_narrative_line_not_heading():
    assert not is_heading("第二天清晨，他离开了城市。")
    assert not is_heading("第六节课，今天最后的是体育课。")


def test_circled_number_headings():
    text = (
        "①总而言之比企谷八幡是个废柴\n正文一。\n"
        "②不管何时雪之下雪乃都会贯彻始终\n正文二。\n"
        "⑧于是比企谷八幡在思考。\n正文三。"
    )
    titles = [t for t, _ in split_chapters(text)]
    assert titles == [
        "①总而言之比企谷八幡是个废柴",
        "②不管何时雪之下雪乃都会贯彻始终",
        "⑧于是比企谷八幡在思考。",
    ]


def test_consecutive_headings():
    parts = split_chapters("第一章 甲\n第二章 乙\n正文。")
    assert [t for t, _ in parts] == ["第一章 甲", "第二章 乙"]
    assert parts[0][1] == ""


def test_gb18030_detection(tmp_path):
    p = tmp_path / "book.txt"
    p.write_bytes("第一章 测试\n你好世界。".encode("gb18030"))
    text = read_txt(p)
    assert "你好世界" in text
    assert "第一章 测试" in text


def test_utf8_bom(tmp_path):
    p = tmp_path / "book.txt"
    p.write_bytes("﻿第一章 测试\n正文。".encode("utf-8"))
    assert "第一章 测试" in read_txt(p)


def test_load_book_toc_titles_not_duplicated(tmp_path):
    from voicedistinct.parsing import load_book

    text = (
        "目录\n第一章 起点\n第二章 离别\n\n"
        "第一章 起点\n正文一。\n第二章 离别\n正文二。"
    )
    p = tmp_path / "book.txt"
    p.write_text(text, encoding="utf-8")
    book = load_book(p)
    assert [c.title for c in book.chapters] == ["第一章 起点", "第二章 离别"]
    assert [c.index for c in book.chapters] == [0, 1]
    assert book.chapters[0].text == "正文一。"
    assert book.chapters[1].text == "正文二。"