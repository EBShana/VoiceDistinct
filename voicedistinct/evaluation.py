def _norm(text: str) -> str:
    return "".join(text.split())


def _engine_view(seg: dict) -> dict:
    # 人工修改过的段用首次修改前的快照度量引擎原始判定
    if seg.get("orig_speaker") is None:
        return seg
    return {
        **seg,
        "speaker": seg["orig_speaker"],
        "source": seg["orig_source"],
        "confidence": seg["orig_confidence"],
        "needs_review": bool(seg["orig_needs_review"]),
    }


_BANDS = [(0.0, 0.6), (0.6, 0.75), (0.75, 0.8), (0.8, 0.92), (0.92, 1.01)]


def _suggest_threshold(results: list[dict], wrong: list[dict]) -> dict | None:
    if not wrong:
        return None
    for c in sorted({r["confidence"] for r in results}):
        t = round(c + 0.01, 2)
        flagged = [r for r in results if r["confidence"] < t]
        hit = sum(1 for r in flagged if not r["correct"])
        recall = hit / len(wrong)
        if recall >= 0.9:
            return {
                "threshold": t,
                "recall": recall,
                "precision": hit / len(flagged) if flagged else 0.0,
                "flagged": len(flagged),
            }
    return None


def evaluate_segments(segments: list[dict], gold: dict) -> dict:
    """金标集评测：按章节+文本匹配对话段，统计准确率/来源 breakdown/复核召回。

    gold 格式：{"chapters":[{"chapter":1,"lines":[{"text":"台词","speaker":"角色"}]}]}
    segments 为 store.list_segments 的输出（chapter_idx 从 0 起）。
    度量的是引擎原始判定（人工修改前的快照），修正后仍可评测与校准阈值。
    """
    by_chapter: dict[int, dict[str, list[dict]]] = {}
    for s in segments:
        if s["kind"] != "dialogue":
            continue
        by_chapter.setdefault(s["chapter_idx"], {}).setdefault(
            _norm(s["text"]), []
        ).append(s)

    results = []
    unmatched = []
    for gch in gold.get("chapters", []):
        ch_idx = gch["chapter"] - 1
        pool = by_chapter.get(ch_idx, {})
        for line in gch.get("lines", []):
            candidates = pool.get(_norm(line["text"]))
            if not candidates:
                unmatched.append({
                    "chapter": gch["chapter"],
                    "text": line["text"],
                    "expected": line["speaker"],
                })
                continue
            seg = candidates.pop(0)
            view = _engine_view(seg)
            results.append({
                "chapter": gch["chapter"],
                "text": seg["text"],
                "expected": line["speaker"],
                "actual": view["speaker"],
                "current": seg["speaker"],
                "correct": view["speaker"] == line["speaker"],
                "source": view["source"],
                "confidence": view["confidence"],
                "needs_review": view["needs_review"],
            })

    total = len(results)
    correct = sum(r["correct"] for r in results)

    def _group(key):
        groups: dict = {}
        for r in results:
            g = groups.setdefault(r[key], {"total": 0, "correct": 0})
            g["total"] += 1
            g["correct"] += r["correct"]
        for g in groups.values():
            g["accuracy"] = g["correct"] / g["total"] if g["total"] else 0.0
        return groups

    wrong = [r for r in results if not r["correct"]]
    flagged = [r for r in results if r["needs_review"]]
    flagged_wrong = [r for r in flagged if not r["correct"]]
    per_band = {}
    for lo, hi in _BANDS:
        rs = [r for r in results if lo <= r["confidence"] < hi]
        if rs:
            correct_band = sum(r["correct"] for r in rs)
            per_band[f"{lo:.2f}–{hi:.2f}"] = {
                "total": len(rs),
                "correct": correct_band,
                "accuracy": correct_band / len(rs),
            }
    return {
        "total": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "unmatched": unmatched,
        "per_source": _group("source"),
        "per_chapter": _group("chapter"),
        "per_band": per_band,
        "threshold_suggestion": _suggest_threshold(results, wrong),
        "errors": wrong,
        "review": {
            "flagged": len(flagged),
            "wrong": len(wrong),
            "flagged_wrong": len(flagged_wrong),
            "precision": len(flagged_wrong) / len(flagged) if flagged else 0.0,
            "recall": len(flagged_wrong) / len(wrong) if wrong else 0.0,
        },
    }