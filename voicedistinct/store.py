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
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        try:
            self._conn.execute("ALTER TABLE voice_assets ADD COLUMN ref_text TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass
        # 首次人工修改时快照引擎原始判定，供金标评测度量引擎准确率/校准阈值
        for col, typ in (
            ("orig_speaker", "TEXT"), ("orig_source", "TEXT"),
            ("orig_confidence", "REAL"), ("orig_needs_review", "INTEGER"),
        ):
            try:
                self._conn.execute(f"ALTER TABLE segments ADD COLUMN {col} {typ}")
            except sqlite3.OperationalError:
                pass
        # 路人已拆分为男/女路人：旧库自动迁移，原"路人"段默认男路人，复核时可改女路人
        if self._conn.execute(
            "SELECT 1 FROM characters WHERE name='路人' LIMIT 1"
        ).fetchone():
            self._conn.execute(
                "UPDATE characters SET name='男路人', gender='男' WHERE name='路人'"
            )
            self._conn.execute(
                "UPDATE segments SET speaker='男路人' WHERE speaker='路人'"
            )
        for (bid,) in self._conn.execute(
            "SELECT DISTINCT book_id FROM characters WHERE name='男路人'"
        ).fetchall():
            if not self._conn.execute(
                "SELECT 1 FROM characters WHERE book_id=? AND name='女路人'", (bid,)
            ).fetchone():
                self._conn.execute(
                    "INSERT INTO characters(book_id, name, gender, role) VALUES(?,?,?,?)",
                    (bid, "女路人", "女", "special"),
                )
        self._conn.commit()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def add_book(self, book: Book) -> int:
        self._conn.execute(
            """INSERT INTO books(source_path, title, author) VALUES(?,?,?)
               ON CONFLICT(source_path) DO UPDATE SET title=excluded.title, author=excluded.author""",
            (book.source_path, book.title, book.author),
        )
        # upsert 命中冲突时 lastrowid 是上一条插入的残留值，必须显式查询
        book_id = self._conn.execute(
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
        # 人工修正/确认过的段按文本匹配保留，重新标注不覆盖金标
        preserved = self._conn.execute(
            """SELECT kind, text, speaker, confidence, source, instruct, needs_review,
                      orig_speaker, orig_source, orig_confidence, orig_needs_review
               FROM segments
               WHERE book_id=? AND chapter_idx=? AND source IN ('manual','confirmed')""",
            (book_id, chapter_idx),
        ).fetchall()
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
        if preserved:
            pool: dict[tuple[str, str], list] = {}
            for row in preserved:
                pool.setdefault((row["kind"], row["text"]), []).append(row)
            for s in segments:
                matches = pool.get((s.kind, s.text))
                if not matches:
                    continue
                row = matches.pop(0)
                self._conn.execute(
                    """UPDATE segments
                       SET speaker=?, confidence=?, source=?, instruct=?, needs_review=?,
                           orig_speaker=?, orig_source=?, orig_confidence=?, orig_needs_review=?
                       WHERE book_id=? AND chapter_idx=? AND idx=?""",
                    (
                        row["speaker"], row["confidence"], row["source"],
                        row["instruct"], row["needs_review"],
                        row["orig_speaker"], row["orig_source"],
                        row["orig_confidence"], row["orig_needs_review"],
                        book_id, chapter_idx, s.index,
                    ),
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
               SET speaker=?, confidence=1.0, source='manual', needs_review=0,
                   orig_speaker=COALESCE(orig_speaker, speaker),
                   orig_source=COALESCE(orig_source, source),
                   orig_confidence=COALESCE(orig_confidence, confidence),
                   orig_needs_review=COALESCE(orig_needs_review, needs_review)
               WHERE book_id=? AND chapter_idx=? AND idx=?""",
            (speaker, book_id, chapter_idx, idx),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def confirm_segment(self, book_id: int, chapter_idx: int, idx: int) -> bool:
        cur = self._conn.execute(
            """UPDATE segments
               SET confidence=1.0, source='confirmed', needs_review=0,
                   orig_speaker=COALESCE(orig_speaker, speaker),
                   orig_source=COALESCE(orig_source, source),
                   orig_confidence=COALESCE(orig_confidence, confidence),
                   orig_needs_review=COALESCE(orig_needs_review, needs_review)
               WHERE book_id=? AND chapter_idx=? AND idx=?""",
            (book_id, chapter_idx, idx),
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
        self._conn.execute(
            """INSERT INTO voice_assets(name, kind, path, provider_voice_id, ref_text, description)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, path=excluded.path,
                   provider_voice_id=excluded.provider_voice_id, ref_text=excluded.ref_text,
                   description=excluded.description""",
            (name, kind, path, provider_voice_id, ref_text, description),
        )
        self._conn.commit()
        return self._conn.execute(
            "SELECT id FROM voice_assets WHERE name=?", (name,)
        ).fetchone()["id"]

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