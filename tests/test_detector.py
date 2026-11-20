from voicedistinct.characters.detector import build_roster, merge_roster
from voicedistinct.models import Book, Chapter, Character


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat_json(self, system, user, **kwargs):
        self.calls.append(user)
        return self.responses.pop(0)


def test_merge_new_character():
    roster = merge_roster(
        [], [{"name": "桐人", "aliases": ["桐谷和人"], "gender": "男"}], 0
    )
    assert len(roster) == 1
    assert roster[0].name == "桐人"
    assert roster[0].aliases == ["桐谷和人"]
    assert roster[0].first_chapter == 0


def test_merge_alias_match_keeps_canonical():
    existing = [Character(name="亚丝娜", aliases=["结城明日奈"])]
    incoming = [
        {"name": "结城明日奈", "aliases": ["亚丝娜"], "speaking_style": "礼貌坚定"}
    ]
    roster = merge_roster(existing, incoming, 1)
    assert len(roster) == 1
    assert roster[0].name == "亚丝娜"
    assert roster[0].speaking_style == "礼貌坚定"
    assert "结城明日奈" in roster[0].aliases


def test_merge_does_not_mutate_existing():
    existing = [Character(name="A", aliases=["x"])]
    merge_roster(existing, [{"name": "A", "aliases": ["y"]}], 0)
    assert existing[0].aliases == ["x"]


def test_merge_empty_fields_do_not_overwrite():
    existing = [Character(name="A", gender="女")]
    roster = merge_roster(existing, [{"name": "A", "gender": ""}], 0)
    assert roster[0].gender == "女"


def test_merge_skips_nameless_items():
    assert merge_roster([], [{"name": "  "}, {}], 0) == []


def test_merge_rejects_pronoun_names_and_aliases():
    assert merge_roster([], [{"name": "我"}], 0) == []
    roster = merge_roster([], [{"name": "渡航", "aliases": ["作者", "我", "他"]}], 9)
    assert roster[0].aliases == ["作者"]


def test_build_roster_skips_afterword():
    book = Book(
        "p", "t", None,
        [Chapter(0, "第一章", "文本一"), Chapter(1, "后记", "作者的话")],
    )
    fake = FakeClient([{"characters": [{"name": "桐人"}]}])
    roster = build_roster(fake, book)
    assert [c.name for c in roster] == ["桐人"]
    assert len(fake.calls) == 1


def test_build_roster_incremental_context():
    book = Book(
        "p", "t", None,
        [Chapter(0, "第一章", "文本一"), Chapter(1, "第二章", "文本二")],
    )
    fake = FakeClient(
        [
            {"characters": [{"name": "桐人"}]},
            {"characters": [{"name": "亚丝娜"}]},
        ]
    )
    roster = build_roster(fake, book)
    assert [c.name for c in roster] == ["桐人", "亚丝娜"]
    assert "桐人" in fake.calls[1]
    assert roster[1].first_chapter == 1


def test_build_roster_budget_truncation():
    book = Book("p", "t", None, [Chapter(0, "第一章", "x" * 10000)])
    fake = FakeClient([{"characters": []}])
    build_roster(fake, book, chapter_budget=100)
    assert "x" * 100 in fake.calls[0]
    assert "x" * 101 not in fake.calls[0]