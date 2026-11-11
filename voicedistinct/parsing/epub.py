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
        text = normalize_text(html_to_text(html))
        if not text:
            continue
        parts = split_chapters(text)
        if len(parts) > 1:
            for part_title, body in parts:
                chapters.append(Chapter(len(chapters), part_title, body))
        else:
            part_title = parts[0][0] if parts else "正文"
            if part_title == "正文":
                part_title = _doc_title(html) or f"第{len(chapters) + 1}章"
            chapters.append(Chapter(len(chapters), part_title, text))
    return Book(str(path), title, author, chapters)