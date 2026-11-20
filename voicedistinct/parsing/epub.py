from pathlib import Path

from bs4 import BeautifulSoup
from ebooklib import ITEM_DOCUMENT, epub

from ..models import Book, Chapter
from .cleaner import html_to_text, normalize_text
from .txt import split_chapters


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