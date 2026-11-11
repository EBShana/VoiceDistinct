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


def test_voice_asset_upsert(store):
    store.add_voice_asset("v", "preset", provider_voice_id="1")
    store.add_voice_asset("v", "preset", provider_voice_id="2")
    assert store.get_voice_asset("v")["provider_voice_id"] == "2"
    assert len(store.list_voice_assets()) == 1
    assert store.get_voice_asset("缺失") is None