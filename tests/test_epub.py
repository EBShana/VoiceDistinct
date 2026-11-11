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
        "<p>“你好。”</p><p>他说。</p></body></html>"
    )
    c2 = epub.EpubHtml(title="第二章", file_name="c2.xhtml", lang="zh")
    c2.content = "<html><body><h1>第二章 离别</h1><p>再见。</p></body></html>"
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
        "<p>第一章 甲</p><p>正文一。</p>"
        "<p>第二章 乙</p><p>正文二。</p>"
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


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_book(tmp_path / "nope.epub")