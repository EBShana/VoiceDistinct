from pathlib import Path

from bs4 import BeautifulSoup
from ebooklib import ITEM_DOCUMENT, ITEM_IMAGE, epub

from ..models import Book, Chapter
from .cleaner import html_to_text, normalize_text
from .txt import split_chapters


def extract_cover(path: Path) -> tuple[bytes, str] | None:
    """提取 EPUB 封面图，返回 (图片字节, 扩展名)；找不到返回 None。"""
    book = epub.read_epub(str(path))
    item = None
    # EPUB2 的 <meta name="cover" content="item-id"/> 被 ebooklib 收进 OPF meta 列表
    for _value, attrs in book.metadata.get(
        "http://www.idpf.org/2007/opf", {}
    ).get("meta", []):
        if attrs.get("name") == "cover":
            candidate = book.get_item_with_id(attrs.get("content", ""))
            if candidate is not None and candidate.get_type() == ITEM_IMAGE:
                item = candidate
                break
    images = list(book.get_items_of_type(ITEM_IMAGE))
    if item is None:
        item = next(
            (i for i in images if "cover-image" in getattr(i, "properties", [])),
            None,
        )
    if item is None:
        item = next(
            (i for i in images
             if "cover" in i.id.lower() or "cover" in i.file_name.lower()),
            None,
        )
    if item is None:
        return None
    return item.get_content(), Path(item.file_name).suffix or ".jpg"


def _meta(book: epub.EpubBook, name: str) -> str | None:
    values = book.get_metadata("DC", name)
    return values[0][0] if values else None


def _doc_title(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for tag in ("h1", "h2", "h3"):
        el = soup.find(tag)
        if el is not None:
            text = el.get_text(" ", strip=True)
            if text:
                return text
    return None


_SKIP_TITLES = {"目录", "制作信息", "简介", "内容简介"}
_MIN_CHAPTER_LEN = 50


def read_epub(path: Path) -> Book:
    book = epub.read_epub(str(path))
    title = _meta(book, "title") or path.stem
    author = _meta(book, "creator")
    chapters: list[Chapter] = []
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is None or isinstance(item, epub.EpubNav):
            continue
        if item.get_type() != ITEM_DOCUMENT:
            continue
        if "nav" in getattr(item, "properties", []):
            continue
        html = item.get_content().decode("utf-8", errors="replace")
        if _doc_title(html) in _SKIP_TITLES:
            continue
        text = normalize_text(html_to_text(html))
        if not text:
            continue
        parts = split_chapters(text)
        if not parts:
            continue
        # 章前插页（问卷/人物档案）落在首个标题之前，并入本章保持阅读顺序
        if len(parts) > 1 and parts[0][0] == "前言":
            merged = (parts[0][1] + "\n" + parts[1][1]).strip()
            parts = [(parts[1][0], merged), *parts[2:]]
        if len(parts) == 1 and parts[0][0] == "正文":
            parts = [(_doc_title(html) or f"第{len(chapters) + 1}章", parts[0][1])]
        for part_title, body in parts:
            if len(body) < _MIN_CHAPTER_LEN:
                continue
            chapters.append(Chapter(len(chapters), part_title, body, [item.file_name]))
    return Book(str(path), title, author, chapters)