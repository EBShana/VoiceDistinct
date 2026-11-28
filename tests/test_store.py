import sqlite3

import pytest

from voicedistinct.models import Book, Chapter, Character, Segment
from voicedistinct.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_book_upsert(store):
    bid = store.add_book(Book("/x.epub", "书", None, [Chapter(0, "第一章", "正文")]))
    assert store.get_book_id("/x.epub") == bid
    bid2 = store.add_book(
        Book("/x.epub", "书改", "作者", [Chapter(0, "第一章", "新正文")])
    )
    assert bid2 == bid


def test_book_upsert_id_stable_after_other_books(store):
    b1 = store.add_book(Book("/a.epub", "A", None, []))
    store.add_book(Book("/b.epub", "B", None, []))
    assert store.add_book(Book("/a.epub", "A改", None, [])) == b1


def test_voice_asset_upsert_id_stable_after_other_assets(store):
    a1 = store.add_voice_asset("v1", "preset", provider_voice_id="1")
    store.add_voice_asset("v2", "preset", provider_voice_id="2")
    assert store.add_voice_asset("v1", "preset", provider_voice_id="3") == a1


def test_context_manager_closes(tmp_path):
    with Store(tmp_path / "cm.db") as s:
        s.add_book(Book("/x", "t", None, []))
    with pytest.raises(sqlite3.ProgrammingError):
        s.get_book_id("/x")


def test_pragmas_enabled(store):
    assert store._conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert store._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_characters_save_list_assign(store):
    bid = store.add_book(Book("/x", "t", None, []))
    store.save_characters(bid, [Character(name="桐人", aliases=["和人"], gender="男")])
    chars = store.list_characters(bid)
    assert chars[0]["aliases"] == ["和人"]
    aid = store.add_voice_asset("少年音", "preset", provider_voice_id="v1")
    assert store.assign_voice(bid, "桐人", aid)
    assert store.list_characters(bid)[0]["voice_asset_id"] == aid
    assert not store.assign_voice(bid, "不存在", aid)


def test_character_upsert_keeps_voice(store):
    bid = store.add_book(Book("/x", "t", None, []))
    store.save_characters(bid, [Character(name="A", gender="男")])
    aid = store.add_voice_asset("v", "preset", provider_voice_id="1")
    store.assign_voice(bid, "A", aid)
    store.save_characters(bid, [Character(name="A", gender="女")])
    char = store.list_characters(bid)[0]
    assert char["gender"] == "女"
    assert char["voice_asset_id"] == aid


def test_save_characters_replaces_stale_rows(store):
    bid = store.add_book(Book("/x", "t", None, []))
    store.save_characters(bid, [Character(name="A"), Character(name="B")])
    store.save_characters(bid, [Character(name="A"), Character(name="C")])
    assert {c["name"] for c in store.list_characters(bid)} == {"A", "C"}
    store.save_characters(bid, [])
    assert store.list_characters(bid) == []


def test_segments_save_replace_list(store):
    bid = store.add_book(Book("/x", "t", None, [Chapter(0, "第一章", "正文")]))
    segs = [
        Segment(0, "narration", "叙述", "旁白", 1.0, "rule", "平稳叙述"),
        Segment(1, "dialogue", "台词", "桐人", 0.9, "parity_fix", "冷静", True),
    ]
    store.save_segments(bid, 0, segs)
    rows = store.list_segments(bid, 0)
    assert len(rows) == 2
    assert rows[1]["speaker"] == "桐人"
    assert rows[1]["needs_review"] is True
    store.save_segments(bid, 0, segs[:1])
    assert len(store.list_segments(bid, 0)) == 1
    assert store.list_segments(bid) == store.list_segments(bid, 0)
    assert store.list_segments(bid, 5) == []


def test_book_change_invalidates_only_changed_chapter(store):
    bid = store.add_book(Book("/x", "t", None, [
        Chapter(0, "第一章", "旧正文"), Chapter(1, "第二章", "保持"),
    ]))
    store.save_segments(bid, 0, [
        Segment(0, "dialogue", "旧台词", "桐人", 0.75, "llm"),
    ])
    store.save_segments(bid, 1, [
        Segment(0, "dialogue", "保留台词", "亚丝娜", 0.75, "llm"),
    ])
    store.add_book(Book("/x", "t", None, [
        Chapter(0, "第一章", "新正文"), Chapter(1, "第二章", "保持"),
    ]))
    assert store.list_segments(bid, 0) == []
    assert store.list_segments(bid, 1)[0]["text"] == "保留台词"


def test_book_unchanged_keeps_segments(store):
    book = Book("/x", "t", None, [Chapter(0, "第一章", "正文")])
    bid = store.add_book(book)
    store.save_segments(bid, 0, [
        Segment(0, "dialogue", "台词", "桐人", 0.75, "llm"),
    ])
    store.add_book(book)
    assert store.list_segments(bid, 0)[0]["speaker"] == "桐人"


def test_add_character_merges_and_keeps_voice(store):
    bid = store.add_book(Book("/x", "t", None, []))
    store.save_characters(bid, [Character(name="A", gender="男")])
    aid = store.add_voice_asset("v", "preset", provider_voice_id="1")
    store.assign_voice(bid, "A", aid)
    store.add_character(bid, Character(name="B", gender="女", aliases=["小B"]))
    store.add_character(bid, Character(
        name="A", aliases=["小A"], speaking_style="冷淡",
    ))
    chars = {c["name"]: c for c in store.list_characters(bid)}
    assert chars["B"]["aliases"] == ["小B"]
    assert chars["A"]["aliases"] == ["小A"]
    assert chars["A"]["speaking_style"] == "冷淡"
    assert chars["A"]["voice_asset_id"] == aid


def test_fix_segment_speaker_can_promote_narration(store):
    bid = store.add_book(Book("/x", "t", None, [Chapter(0, "第一章", "正文")]))
    store.save_segments(bid, 0, [
        Segment(0, "narration", "你好。", "旁白", 1.0, "rule"),
    ])
    assert store.fix_segment_speaker(bid, 0, 0, "桐人", kind="dialogue")
    row = store.list_segments(bid, 0)[0]
    assert row["kind"] == "dialogue"
    assert row["speaker"] == "桐人"
    assert row["source"] == "manual"


def test_fix_segment_speaker(store):
    bid = store.add_book(Book("/x", "t", None, [Chapter(0, "第一章", "正文")]))
    store.save_segments(bid, 0, [
        Segment(0, "dialogue", "你拦不住我。", "桐人", 0.75, "llm", "坚定", True),
    ])
    assert store.fix_segment_speaker(bid, 0, 0, "亚丝娜")
    row = store.list_segments(bid, 0)[0]
    assert row["speaker"] == "亚丝娜"
    assert row["source"] == "manual"
    assert row["confidence"] == 1.0
    assert row["needs_review"] is False
    assert row["instruct"] == "坚定"
    assert not store.fix_segment_speaker(bid, 0, 9, "亚丝娜")
    assert not store.fix_segment_speaker(bid, 5, 0, "亚丝娜")


def test_voice_asset_upsert(store):
    store.add_voice_asset("v", "preset", provider_voice_id="1")
    store.add_voice_asset("v", "preset", provider_voice_id="2")
    assert store.get_voice_asset("v")["provider_voice_id"] == "2"
    assert len(store.list_voice_assets()) == 1
    assert store.get_voice_asset("缺失") is None