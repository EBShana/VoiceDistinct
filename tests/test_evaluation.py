from voicedistinct.evaluation import evaluate_segments


def _seg(ch, text, speaker, source="llm", conf=0.75, review=False):
    return {
        "chapter_idx": ch, "kind": "dialogue", "text": text, "speaker": speaker,
        "source": source, "confidence": conf, "needs_review": review,
    }


def _gold(ch, lines):
    return {"chapters": [{"chapter": ch, "lines": [
        {"text": t, "speaker": s} for t, s in lines
    ]}]}


def test_accuracy_and_per_source():
    segs = [
        _seg(0, "甲。", "A", "tag_before", 0.98),
        _seg(0, "乙。", "B", "parity", 0.92),
        _seg(0, "丙。", "A", "llm", 0.75),
    ]
    report = evaluate_segments(segs, _gold(1, [("甲。", "A"), ("乙。", "B"), ("丙。", "B")]))
    assert report["total"] == 3
    assert report["correct"] == 2
    assert report["accuracy"] == 2 / 3
    assert report["per_source"]["parity"]["accuracy"] == 1.0
    assert report["per_source"]["llm"]["accuracy"] == 0.0
    assert len(report["errors"]) == 1
    assert report["errors"][0]["expected"] == "B"


def test_review_metrics():
    segs = [
        _seg(0, "甲。", "A", review=True),   # 标记且错 → 命中
        _seg(0, "乙。", "B", review=True),   # 标记但对 → 误报
        _seg(0, "丙。", "A"),                # 未标记且错 → 漏报
        _seg(0, "丁。", "B"),                # 未标记且对
    ]
    gold = _gold(1, [("甲。", "B"), ("乙。", "B"), ("丙。", "B"), ("丁。", "B")])
    rv = evaluate_segments(segs, gold)["review"]
    assert rv["flagged"] == 2
    assert rv["wrong"] == 2
    assert rv["flagged_wrong"] == 1
    assert rv["precision"] == 0.5
    assert rv["recall"] == 0.5


def test_unmatched_gold():
    report = evaluate_segments([_seg(0, "甲。", "A")], _gold(1, [("不存在。", "A")]))
    assert report["total"] == 0
    assert len(report["unmatched"]) == 1


def test_duplicate_text_matched_in_order():
    segs = [_seg(0, "嗯。", "A"), _seg(0, "嗯。", "B")]
    report = evaluate_segments(segs, _gold(1, [("嗯。", "A"), ("嗯。", "B")]))
    assert report["correct"] == 2


def test_whitespace_insensitive_matching():
    segs = [_seg(0, "你 好。", "A")]
    report = evaluate_segments(segs, _gold(1, [("你好。", "A")]))
    assert report["correct"] == 1


def test_narration_ignored():
    segs = [
        {"chapter_idx": 0, "kind": "narration", "text": "叙述", "speaker": "旁白",
         "source": "rule", "confidence": 1.0, "needs_review": False},
        _seg(0, "甲。", "A"),
    ]
    report = evaluate_segments(segs, _gold(1, [("甲。", "A")]))
    assert report["total"] == 1


def test_empty_gold():
    report = evaluate_segments([_seg(0, "甲。", "A")], {"chapters": []})
    assert report["total"] == 0
    assert report["accuracy"] == 0.0