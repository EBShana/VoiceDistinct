from voicedistinct.attribution.parity import (
    LineState,
    apply_vocative,
    build_runs,
    verify_runs,
)
from voicedistinct.attribution.segmenter import RawUnit


def _units(kinds_texts):
    return [
        RawUnit(kind, text, text, 0, 0) for kind, text in kinds_texts
    ]


def _run(speakers, anchored=(), conf=0.75):
    states = []
    for i, sp in enumerate(speakers):
        states.append(
            LineState(
                unit_index=i, text=f"台词{i}", speaker=sp,
                source="anchor" if i in anchored else "llm",
                confidence=0.98 if i in anchored else conf,
                anchored=i in anchored,
            )
        )
    return states


def test_consistent_parity_verified():
    run = _run(["A", "B", "A", "B"], anchored=(0,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "B", "A", "B"]
    assert all(l.confidence == 0.92 and l.source == "parity" for l in run[1:])
    assert not any(l.needs_review for l in run)


def test_special_speaker_anchor_ignored():
    # 女路人锚点不参与交替相位，旧代码会 other["女路人"] KeyError
    run = _run(["A", "B", "女路人", "A"], anchored=(0, 2))
    verify_runs([run])
    assert run[2].speaker == "女路人"


def test_systematic_flip_auto_corrected():
    run = _run(["A", "A", "B", "A"], anchored=(0,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "B", "A", "B"]
    assert all(
        l.confidence == 0.9 and l.source == "parity_fix" for l in run[1:]
    )
    assert not any(l.needs_review for l in run)


def test_single_deviation_review_not_flipped():
    run = _run(["A", "B", "B"], anchored=(0,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "B", "B"]
    assert not run[1].needs_review
    assert run[1].source == "parity"
    assert run[2].needs_review
    assert run[2].confidence <= 0.6


def test_prefix_verified_middle_flip_fixed():
    run = _run(["A", "B", "A", "B", "B", "A", "B"], anchored=(0,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "B", "A", "B", "A", "B", "A"]
    assert all(l.source == "parity" for l in run[1:4])
    assert all(l.source == "parity_fix" and l.confidence == 0.9 for l in run[4:])
    assert not any(l.needs_review for l in run)


def test_anchor_protects_same_speaker_continuation():
    # 第一章模式：K 被动作打断后续说（K K），右侧锚点保护合法续说
    run = _run(["A", "K", "A", "K", "A", "K", "K", "A", "K"], anchored=(0, 6))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "K", "A", "K", "A", "K", "K", "A", "K"]
    assert all(l.source == "parity" for i, l in enumerate(run) if i not in (0, 6))
    assert not any(l.needs_review for l in run)


def test_backward_verification_from_right_anchor():
    run = _run(["A", "B", "B"], anchored=(2,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["B", "A", "B"]
    assert run[0].source == "parity_fix" and run[1].source == "parity_fix"


def test_three_participants_capped_not_flipped():
    run = _run(["A", "B", "C", "A"], anchored=(0,))
    verify_runs([run])
    assert [l.speaker for l in run] == ["A", "B", "C", "A"]
    assert all(l.confidence <= 0.65 for l in run[1:])
    assert not any(l.needs_review for l in run)


def test_anchorless_run_capped():
    run = _run(["A", "B", "A"])
    verify_runs([run])
    assert all(l.confidence <= 0.75 for l in run)
    assert [l.speaker for l in run] == ["A", "B", "A"]


def test_vocative_flips_addressed_speaker():
    run = _run(["A", "B"])
    run[1].text = "亚丝娜，等等。"
    nm = {"亚丝娜": "亚丝娜", "桐人": "桐人"}
    run[0].speaker = "桐人"
    run[1].speaker = "亚丝娜"
    apply_vocative(run, nm)
    assert run[1].speaker == "桐人"
    assert run[1].source == "vocative_fix"
    assert run[1].confidence == 0.85


def test_vocative_skips_anchored_lines():
    run = _run(["桐人", "亚丝娜"], anchored=(1,))
    run[1].text = "亚丝娜，等等。"
    apply_vocative(run, {"亚丝娜": "亚丝娜", "桐人": "桐人"})
    assert run[1].speaker == "亚丝娜"


def test_vocative_exclamation_and_ellipsis():
    nm = {"亚丝娜": "亚丝娜", "桐人": "桐人"}
    for text in ("亚丝娜！等等。", "亚丝娜？等等。", "亚丝娜……等等。", "亚丝娜!等等。"):
        run = _run(["桐人", "亚丝娜"])
        run[1].text = text
        apply_vocative(run, nm)
        assert run[1].speaker == "桐人", text
        assert run[1].source == "vocative_fix"


def test_build_runs_gap_limit():
    units = _units([
        ("dialogue", "甲"), ("narration", "短"), ("dialogue", "乙"),
        ("narration", "长" * 41), ("dialogue", "丙"),
    ])
    states = {
        i: LineState(unit_index=i, text=u.text, speaker="A")
        for i, u in enumerate(units) if u.kind == "dialogue"
    }
    runs = build_runs(units, states)
    assert [len(r) for r in runs] == [2, 1]