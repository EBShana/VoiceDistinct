def _norm(text: str) -> str:
    return "".join(text.split())


def evaluate_segments(segments: list[dict], gold: dict) -> dict:
    """金标集评测：按章节+文本匹配对话段，统计准确率/来源 breakdown/复核召回。

    gold 格式：{"chapters":[{"chapter":1,"lines":[{"text":"台词","speaker":"角色"}]}]}
    segments 为 store.list_segments 的输出（chapter_idx 从 0 起）。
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
            results.append({
                "chapter": gch["chapter"],
                "text": seg["text"],
                "expected": line["speaker"],
                "actual": seg["speaker"],
                "correct": seg["speaker"] == line["speaker"],
                "source": seg["source"],
                "confidence": seg["confidence"],
                "needs_review": seg["needs_review"],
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
    return {
        "total": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "unmatched": unmatched,
        "per_source": _group("source"),
        "per_chapter": _group("chapter"),
        "errors": wrong,
        "review": {
            "flagged": len(flagged),
            "wrong": len(wrong),
            "flagged_wrong": len(flagged_wrong),
            "precision": len(flagged_wrong) / len(flagged) if flagged else 0.0,
            "recall": len(flagged_wrong) / len(wrong) if wrong else 0.0,
        },
    }