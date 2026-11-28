import json

from test_cli_pipeline import pipeline  # noqa: F401  (pytest fixture)

from voicedistinct.cli import main
from voicedistinct.store import Store


def _segments(settings, book):
    store = Store(settings.data_dir / "voicedistinct.db")
    book_id = store.get_book_id(str(book.resolve()))
    segs = store.list_segments(book_id, 0)
    store.close()
    return segs


def test_confirm_and_export(pipeline, tmp_path):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["confirm", str(book), "1", "2"]) == 0
    seg = _segments(settings, book)[2]
    assert seg["source"] == "confirmed"
    assert seg["confidence"] == 1.0
    assert seg["needs_review"] is False

    out = tmp_path / "gold.json"
    assert main(["gold", "export", str(book), "--out", str(out)]) == 0
    gold = json.loads(out.read_text(encoding="utf-8"))
    assert gold["chapters"][0]["chapter"] == 1
    assert {"text": "你也好。", "speaker": seg["speaker"]} in gold["chapters"][0]["lines"]

    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    assert main(["gold", "export", str(book), "--out", str(out)]) == 0
    gold = json.loads(out.read_text(encoding="utf-8"))
    assert {"text": "你也好。", "speaker": "亚丝娜"} in gold["chapters"][0]["lines"]


def test_reannotate_preserves_manual(pipeline):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    assert main(["annotate", str(book), "--chapter", "1"]) == 0
    seg = _segments(settings, book)[2]
    assert seg["speaker"] == "亚丝娜"
    assert seg["source"] == "manual"
    assert seg["needs_review"] is False


def test_gold_apply(pipeline, tmp_path, capsys):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    gold_file = tmp_path / "gold.json"
    gold_file.write_text(json.dumps({"chapters": [{"chapter": 1, "lines": [
        {"text": "你好。", "speaker": "亚丝娜"},
        {"text": "不存在的台词", "speaker": "桐人"},
    ]}]}, ensure_ascii=False), encoding="utf-8")
    assert main(["gold", "apply", str(book), "--gold", str(gold_file)]) == 0
    out = capsys.readouterr().out
    assert "1 句写入" in out
    assert "未匹配" in out
    seg = _segments(settings, book)[1]
    assert seg["speaker"] == "亚丝娜"
    assert seg["source"] == "manual"


def test_gold_apply_rejects_unknown_speaker(pipeline, tmp_path, capsys):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    gold_file = tmp_path / "gold.json"
    gold_file.write_text(json.dumps({"chapters": [{"chapter": 1, "lines": [
        {"text": "你好。", "speaker": "不存在的人"},
        {"text": "你也好。", "speaker": "亚丝娜"},
    ]}]}, ensure_ascii=False), encoding="utf-8")
    assert main(["gold", "apply", str(book), "--gold", str(gold_file)]) == 0
    out = capsys.readouterr().out
    assert "1 句写入" in out
    assert "未知角色" in out
    segs = _segments(settings, book)
    assert segs[1]["source"] != "manual"
    assert segs[2]["speaker"] == "亚丝娜"


def test_interactive_review_confirm(pipeline, monkeypatch):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    monkeypatch.setattr("builtins.input", lambda *a: "")
    assert main(["review", str(book), "-i"]) == 0
    seg = _segments(settings, book)[2]
    assert seg["source"] == "confirmed"
    assert seg["needs_review"] is False
    assert main(["review", str(book)]) == 0


def test_interactive_review_fix_and_skip(pipeline, monkeypatch, capsys):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    answers = iter(["不存在的人", "亚丝娜"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    assert main(["review", str(book), "-i"]) == 0
    out = capsys.readouterr().out
    assert "角色不存在" in out
    seg = _segments(settings, book)[2]
    assert seg["speaker"] == "亚丝娜"
    assert seg["source"] == "manual"


def test_confirm_missing_segment(pipeline):
    book, _, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["confirm", str(book), "1", "99"]) == 1


def test_interactive_review_shows_full_context(pipeline, monkeypatch, capsys, tmp_path):
    book, settings, _, _ = pipeline
    long_book = tmp_path / "long.txt"
    narr = "这是一段超过四十个字符的长旁白，用来验证上下文不会被截断。" * 3
    long_book.write_text(
        f"第一章 测试\n桐人说：“你好。”\n{narr}\n“你也好。”\n", encoding="utf-8"
    )
    assert main(["run", str(long_book)]) == 0
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda *a: "q")
    assert main(["review", str(long_book), "-i"]) == 0
    out = capsys.readouterr().out
    assert f"上文：{narr}" in out


def test_add_character_and_fix_new_speaker(pipeline, capsys):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main([
        "add-character", str(book), "新角色",
        "--gender", "女", "--alias", "小新",
    ]) == 0
    out = capsys.readouterr().out
    assert "新角色" in out
    assert main(["fix", str(book), "1", "2", "新角色"]) == 0
    assert _segments(settings, book)[2]["speaker"] == "新角色"
    # 别称也应能用于 fix
    assert main(["fix", str(book), "1", "2", "小新"]) == 0
    assert _segments(settings, book)[2]["speaker"] == "新角色"


def test_review_narration_lists_and_fix_dialogue(pipeline, tmp_path, capsys):
    _, settings, _, _ = pipeline
    book = tmp_path / "narr.txt"
    book.write_text("第一章 测试\n——你好。\n", encoding="utf-8")
    assert main(["run", str(book)]) == 0
    capsys.readouterr()
    assert main(["review", str(book), "--narration"]) == 0
    out = capsys.readouterr().out
    assert "旁白" in out
    assert "——你好。" in out
    assert main(["fix", str(book), "1", "0", "桐人", "--dialogue"]) == 0
    seg = _segments(settings, book)[0]
    assert seg["kind"] == "dialogue"
    assert seg["speaker"] == "桐人"
    assert seg["source"] == "manual"
    # 重新标注仍应保留旁白→对话的人工修改
    assert main(["annotate", str(book), "--chapter", "1"]) == 0
    seg = _segments(settings, book)[0]
    assert seg["kind"] == "dialogue"
    assert seg["speaker"] == "桐人"


def test_interactive_review_promotes_narration(pipeline, tmp_path, monkeypatch):
    _, settings, _, _ = pipeline
    book = tmp_path / "narr2.txt"
    book.write_text("第一章 测试\n——你好。\n", encoding="utf-8")
    assert main(["run", str(book)]) == 0
    monkeypatch.setattr("builtins.input", lambda *a: "桐人")
    assert main(["review", str(book), "--narration", "-i"]) == 0
    seg = _segments(settings, book)[0]
    assert seg["kind"] == "dialogue"
    assert seg["speaker"] == "桐人"


def test_gold_list(pipeline, capsys):
    book, _, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["confirm", str(book), "1", "2"]) == 0
    capsys.readouterr()
    assert main(["gold", "list", str(book)]) == 0
    out = capsys.readouterr().out
    assert "[第1章 段2]" in out
    assert "（确认）" in out
    assert "你也好。" in out
    assert "共 1 句" in out


def test_passerby_migration(tmp_path):
    from voicedistinct.models import Book, Chapter, Character, Segment

    db = tmp_path / "m.db"
    s = Store(db)
    bid = s.add_book(Book("/x", "t", None, [Chapter(0, "第一章", "正文")]))
    s.save_characters(bid, [Character(name="路人", role="special")])
    s.save_segments(bid, 0, [Segment(0, "dialogue", "有人吗？", "路人", 0.5, "fallback")])
    s.close()

    s = Store(db)
    names = {c["name"] for c in s.list_characters(bid)}
    assert "路人" not in names
    assert {"男路人", "女路人"} <= names
    assert s.list_segments(bid, 0)[0]["speaker"] == "男路人"
    s.close()

    s = Store(db)
    assert sum(c["name"] == "女路人" for c in s.list_characters(bid)) == 1
    s.close()


def test_few_shot_examples_injected(pipeline):
    book, _, llm, _ = pipeline
    book.write_text(
        "第一章 相遇\n桐人说：“你好。”\n“你也好。”\n“第三句。”\n",
        encoding="utf-8",
    )
    assert main(["run", str(book)]) == 0
    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    calls = len(llm.users)
    assert main(["annotate", str(book), "--chapter", "1"]) == 0
    # 金标句被锚定不再问 LLM，未知句仍触发调用且带 few-shot 示例
    assert len(llm.users) == calls + 1
    prompt = llm.users[-1]
    assert "金标" in prompt
    assert "「你也好。」→ 亚丝娜" in prompt
    assert "已标注：亚丝娜" in prompt


def test_review_threshold_configurable(pipeline):
    from voicedistinct.attribution import annotate_chapter
    from voicedistinct.models import Character

    class EmptyLLM:
        def chat_json(self, system, user, **kw):
            return {"lines": []}

    chars = [Character(name="桐人", gender="男")]
    text = "桐人说：“你好。”\n“你也好。”\n"
    segs = annotate_chapter(EmptyLLM(), text, chars, review_threshold=0.5)
    assert segs[2].needs_review is False
    segs = annotate_chapter(EmptyLLM(), text, chars, review_threshold=0.8)
    assert segs[2].needs_review is True


def test_evaluate_measures_original_prediction(pipeline, tmp_path):
    book, settings, _, _ = pipeline
    assert main(["run", str(book)]) == 0
    assert main(["fix", str(book), "1", "2", "亚丝娜"]) == 0
    gold = tmp_path / "gold.json"
    gold.write_text(json.dumps({"chapters": [{"chapter": 1, "lines": [
        {"text": "你也好。", "speaker": "亚丝娜"},
    ]}]}, ensure_ascii=False), encoding="utf-8")
    report_file = tmp_path / "report.json"
    assert main(["evaluate", str(book), "--gold", str(gold), "--json", str(report_file)]) == 0
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["accuracy"] == 0.0
    err = report["errors"][0]
    assert err["actual"] == "男路人"
    assert err["current"] == "亚丝娜"
    assert report["threshold_suggestion"]["threshold"] == 0.51
    assert report["threshold_suggestion"]["recall"] == 1.0
    assert "0.00–0.60" in report["per_band"]