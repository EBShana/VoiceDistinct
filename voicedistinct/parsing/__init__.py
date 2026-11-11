from pathlib import Path

from ..models import Book, Chapter
from .epub import read_epub
from .txt import read_txt, split_chapters

_SUPPORTED = {".epub", ".txt", ".md"}


def load_book(path: str | Path) -> Book:
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(p)
    suffix = p.suffix.lower()
    if suffix == ".epub":
        return read_epub(p)
    if suffix in {".txt", ".md"}:
        text = read_txt(p)
        chapters = [
            Chapter(i, title, body)
            for i, (title, body) in enumerate(split_chapters(text))
        ]
        return Book(str(p), p.stem, None, chapters)
    raise ValueError(f"不支持的格式：{suffix}（当前支持 EPUB / TXT / MD）")