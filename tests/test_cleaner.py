from voicedistinct.parsing.cleaner import html_to_text, normalize_text


def test_nested_blocks_no_duplicate():
    html = "<div><p>第一段。</p><p>第二段。</p></div>"
    assert html_to_text(html) == "第一段。\n第二段。"


def test_inline_spacing():
    assert html_to_text("<p>你好<span>世界</span></p>") == "你好 世界"


def test_br_split_and_script_removal():
    html = "<p>上<br>下</p><script>var x=1;</script><style>p{color:red}</style>"
    assert html_to_text(html) == "上\n下"


def test_headings_kept():
    html = "<html><body><h1>第一章 起点</h1><p>正文。</p></body></html>"
    assert html_to_text(html) == "第一章 起点\n正文。"


def test_comment_ignored():
    assert html_to_text("<p>文本<!-- 注释 --></p>") == "文本"


def test_normalize_crlf_and_blanks():
    assert normalize_text("a\r\n\r\n\r\nb\n  c  ") == "a\n\nb\nc"


def test_normalize_invisible_chars():
    zwsp = chr(0x200B)
    bom = chr(0xFEFF)
    assert normalize_text("你" + zwsp + "好" + bom + "世界") == "你好世界"