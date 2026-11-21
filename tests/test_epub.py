import pytest
from ebooklib import epub

from voicedistinct.parsing import load_book


@pytest.fixture
def sample_epub(tmp_path):
    book = epub.EpubBook()
    book.set_identifier("test-001")
    book.set_title("测试轻小说")
    book.set_language("zh")
    book.add_author("测试作者")
    c1 = epub.EpubHtml(title="第一章", file_name="c1.xhtml", lang="zh")
    c1.content = (
        "<html><body><h1>第一章 起点</h1>"
        "<p>“你好。”</p><p>他说。</p>"
        "<p>这是一段足够长的正文，用来满足最小章节字数过滤的要求，避免被当作前置页或者目录碎片丢弃掉。</p>"
        "</body></html>"
    )
    c2 = epub.EpubHtml(title="第二章", file_name="c2.xhtml", lang="zh")
    c2.content = (
        "<html><body><h1>第二章 离别</h1><p>再见。</p>"
        "<p>这也是一段足够长的正文，用来满足最小章节字数过滤的要求，避免被当作前置页或者目录碎片丢弃掉。</p>"
        "</body></html>"
    )
    book.add_item(c1)
    book.add_item(c2)
    book.toc = (
        epub.Link("c1.xhtml", "第一章 起点", "c1"),
        epub.Link("c2.xhtml", "第二章 离别", "c2"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    path = tmp_path / "sample.epub"
    epub.write_epub(str(path), book)
    return path


def test_load_epub_metadata_and_chapters(sample_epub):
    book = load_book(sample_epub)
    assert book.title == "测试轻小说"
    assert book.author == "测试作者"
    assert [c.title for c in book.chapters] == ["第一章 起点", "第二章 离别"]
    assert "“你好。”" in book.chapters[0].text
    assert "他说。" in book.chapters[0].text


def test_epub_multi_chapter_document(tmp_path):
    book = epub.EpubBook()
    book.set_identifier("test-002")
    book.set_title("合订本")
    book.set_language("zh")
    doc = epub.EpubHtml(title="合集", file_name="all.xhtml", lang="zh")
    doc.content = (
        "<html><body>"
        "<p>第一章 甲</p><p>正文一。这是一段足够长的正文，专门用来满足最小章节字数过滤的要求，避免被当作前置页或者目录碎片丢弃掉。</p>"
        "<p>第二章 乙</p><p>正文二。这也是一段足够长的正文，专门用来满足最小章节字数过滤的要求，避免被当作前置页或者目录碎片丢弃掉。</p>"
        "</body></html>"
    )
    book.add_item(doc)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", doc]
    path = tmp_path / "combined.epub"
    epub.write_epub(str(path), book)
    parsed = load_book(path)
    assert [c.title for c in parsed.chapters] == ["第一章 甲", "第二章 乙"]


def test_unsupported_format(tmp_path):
    p = tmp_path / "book.pdf"
    p.write_bytes(b"%PDF-1.4")
    with pytest.raises(ValueError):
        load_book(p)


def test_epub_front_matter_and_insert_pages(tmp_path):
    book = epub.EpubBook()
    book.set_identifier("test-003")
    book.set_title("插页测试")
    book.set_language("zh")
    toc = epub.EpubHtml(title="目录", file_name="toc.xhtml", lang="zh")
    toc.content = (
        "<html><body><h1>目录</h1>"
        "<p>①第一章标题</p><p>②第二章标题</p></body></html>"
    )
    info = epub.EpubHtml(title="制作信息", file_name="info.xhtml", lang="zh")
    info.content = "<html><body><h1>制作信息</h1><p>录入：某某</p></body></html>"
    tiny = epub.EpubHtml(title="扉页", file_name="tiny.xhtml", lang="zh")
    tiny.content = "<html><body><p>书名</p></body></html>"
    doc = epub.EpubHtml(title="正文", file_name="ch.xhtml", lang="zh")
    doc.content = (
        "<html><body>"
        "<p>出路指导调查</p><p>姓名 比企谷八幡。请写出你的信念。信念也好原则也好，都要保密。</p>"
        "<h1>②不管何时雪之下雪乃都会贯彻始终</h1>"
        "<p>这是本章的正文，长度足够，不会被最小字数过滤丢弃，用来验证拆章结果。</p>"
        "</body></html>"
    )
    for item in (toc, info, tiny, doc):
        book.add_item(item)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", toc, info, tiny, doc]
    path = tmp_path / "inserts.epub"
    epub.write_epub(str(path), book)
    parsed = load_book(path)
    assert [c.title for c in parsed.chapters] == ["②不管何时雪之下雪乃都会贯彻始终"]
    text = parsed.chapters[0].text
    assert text.index("出路指导调查") < text.index("这是本章的正文")


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_book(tmp_path / "nope.epub")


def _epub_with_image(tmp_path, name, *, uid, file_name, meta):
    book = epub.EpubBook()
    book.set_identifier("cov")
    book.set_title("封面测试")
    book.set_language("zh")
    img = epub.EpubItem(
        uid=uid, file_name=file_name, media_type="image/jpeg", content=b"jpegbytes"
    )
    book.add_item(img)
    if meta:
        book.add_metadata(
            "OPF", "cover", uid, {"name": "cover", "content": uid}
        )
    c = epub.EpubHtml(title="c", file_name="c.xhtml", lang="zh")
    c.content = "<html><body><p>正文。</p></body></html>"
    book.add_item(c)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c]
    path = tmp_path / name
    epub.write_epub(str(path), book)
    return path


def test_extract_cover_via_epub2_meta(tmp_path):
    from voicedistinct.parsing.epub import extract_cover

    path = _epub_with_image(
        tmp_path, "meta.epub", uid="my-cover", file_name="images/front.jpg", meta=True
    )
    assert extract_cover(path) == (b"jpegbytes", ".jpg")


def test_extract_cover_filename_fallback(tmp_path):
    from voicedistinct.parsing.epub import extract_cover

    path = _epub_with_image(
        tmp_path, "fb.epub", uid="img01", file_name="cover.jpg", meta=False
    )
    assert extract_cover(path) == (b"jpegbytes", ".jpg")


def test_extract_cover_missing(tmp_path):
    from voicedistinct.parsing.epub import extract_cover

    book = epub.EpubBook()
    book.set_identifier("nocov")
    book.set_title("无封面")
    book.set_language("zh")
    c = epub.EpubHtml(title="c", file_name="c.xhtml", lang="zh")
    c.content = "<html><body><p>正文。</p></body></html>"
    book.add_item(c)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c]
    path = tmp_path / "nocov.epub"
    epub.write_epub(str(path), book)
    assert extract_cover(path) is None