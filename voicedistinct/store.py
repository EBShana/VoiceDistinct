import json
import sqlite3
from pathlib import Path

from .models import Book, Character, Segment

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    author TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id),
    idx INTEGER NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    UNIQUE(book_id, idx)
);
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id),
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    gender TEXT DEFAULT '',
    age TEXT DEFAULT '',
    personality TEXT DEFAULT '',
    speaking_style TEXT DEFAULT '',
    role TEXT DEFAULT '',
    first_chapter INTEGER DEFAULT 0,
    voice_asset_id INTEGER REFERENCES voice_assets(id),
    UNIQUE(book_id, name)
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id),
    chapter_idx INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    speaker TEXT NOT NULL,
    confidence REAL NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    instruct TEXT NOT NULL DEFAULT '',
    needs_review INTEGER NOT NULL DEFAULT 0,
    UNIQUE(book_id, chapter_idx, idx)
);
CREATE TABLE IF NOT EXISTS voice_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    path TEXT,
    provider_voice_id TEXT,
    ref_text TEXT DEFAULT '',
    description TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        try:
            self._conn.execute("ALTER TABLE voice_assets ADD COLUMN ref_text TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass

    def close(self) -> None:
        self._conn.close()

    def add_book(self, book: Book) -> int:
        cur = self._conn.execute(
            """INSERT INTO books(source_path, title, author) VALUES(?,?,?)
               ON CONFLICT(source_path) DO UPDATE SET title=excluded.title, author=excluded.author""",
            (book.source_path, book.title, book.author),
        )
        book_id = cur.lastrowid or self._conn.execute(
            "SELECT id FROM books WHERE source_path=?", (book.source_path,)
        ).fetchone()["id"]
        self._conn.execute("DELETE FROM chapters WHERE book_id=?", (book_id,))
        self._conn.executemany(
            "INSERT INTO chapters(book_id, idx, title, text) VALUES(?,?,?,?)",
            [(book_id, c.index, c.title, c.text) for c in book.chapters],
        )
        self._conn.commit()
        return book_id

    def get_book_id(self, source_path: str) -> int | None:
        row = self._conn.execute(
            "SELECT id FROM books WHERE source_path=?", (source_path,)
        ).fetchone()
        return row["id"] if row else None

    def save_characters(self, book_id: int, characters: list[Character]) -> None:
        # 重新提取即整体替换：清除新角色表之外的旧角色，避免残留污染归属
        names = [c.name for c in characters]
        if names:
            placeholders = ",".join("?" * len(names))
            self._conn.execute(
                f"DELETE FROM characters WHERE book_id=? AND name NOT IN ({placeholders})",
                [book_id, *names],
            )
        else:
            self._conn.execute("DELETE FROM characters WHERE book_id=?", (book_id,))
        for c in characters:
            self._conn.execute(
                """INSERT INTO characters(book_id, name, aliases, gender, age,
                       personality, speaking_style, role, first_chapter)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(book_id, name) DO UPDATE SET
                       aliases=excluded.aliases, gender=excluded.gender,
                       age=excluded.age, personality=excluded.personality,
                       speaking_style=excluded.speaking_style, role=excluded.role""",
                (
                    book_id, c.name, json.dumps(c.aliases, ensure_ascii=False),
                    c.gender, c.age, c.personality, c.speaking_style, c.role,
                    c.first_chapter,
                ),
            )
        self._conn.commit()

    def list_characters(self, book_id: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM characters WHERE book_id=? ORDER BY first_chapter, id",
            (book_id,),
        ).fetchall()
        result = []
        for row in rows:
            d = dict(row)
            d["aliases"] = json.loads(d["aliases"])
            result.append(d)
        return result

    def save_segments(
        self, book_id: int, chapter_idx: int, segments: list[Segment]
    ) -> None:
        self._conn.execute(
            "DELETE FROM segments WHERE book_id=? AND chapter_idx=?",
            (book_id, chapter_idx),
        )
        self._conn.executemany(
            """INSERT INTO segments(book_id, chapter_idx, idx, kind, text,
                   speaker, confidence, source, instruct, needs_review)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    book_id, chapter_idx, s.index, s.kind, s.text, s.speaker,
                    s.confidence, s.source, s.instruct, int(s.needs_review),
                )
                for s in segments
            ],
        )
        self._conn.commit()

    def list_segments(self, book_id: int, chapter_idx: int | None = None) -> list[dict]:
        if chapter_idx is None:
            rows = self._conn.execute(
                "SELECT * FROM segments WHERE book_id=? ORDER BY chapter_idx, idx",
                (book_id,),
            )
        else:
            rows = self._conn.execute(
                "SELECT * FROM segments WHERE book_id=? AND chapter_idx=? ORDER BY idx",
                (book_id, chapter_idx),
            )
        result = []
        for row in rows:
            d = dict(row)
            d["index"] = d.pop("idx")
            d["needs_review"] = bool(d["needs_review"])
            result.append(d)
        return result

    def fix_segment_speaker(
        self, book_id: int, chapter_idx: int, idx: int, speaker: str
    ) -> bool:
        cur = self._conn.execute(
            """UPDATE segments
               SET speaker=?, confidence=1.0, source='manual', needs_review=0
               WHERE book_id=? AND chapter_idx=? AND idx=?""",
            (speaker, book_id, chapter_idx, idx),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def add_voice_asset(
        self,
        name: str,
        kind: str,
        *,
        path: str | None = None,
        provider_voice_id: str | None = None,
        ref_text: str = "",
        description: str = "",
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO voice_assets(name, kind, path, provider_voice_id, ref_text, description)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, path=excluded.path,
                   provider_voice_id=excluded.provider_voice_id, ref_text=excluded.ref_text,
                   description=excluded.description""",
            (name, kind, path, provider_voice_id, ref_text, description),
        )
        self._conn.commit()
        return cur.lastrowid

    def get_voice_asset(self, name: str) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM voice_assets WHERE name=?", (name,)
        ).fetchone()
        return dict(row) if row else None

    def list_voice_assets(self) -> list[dict]:
        return [
            dict(r)
            for r in self._conn.execute("SELECT * FROM voice_assets ORDER BY id")
        ]

    def assign_voice(self, book_id: int, character_name: str, asset_id: int) -> bool:
        cur = self._conn.execute(
            "UPDATE characters SET voice_asset_id=? WHERE book_id=? AND name=?",
            (asset_id, book_id, character_name),
        )
        self._conn.commit()
        return cur.rowcount > 0