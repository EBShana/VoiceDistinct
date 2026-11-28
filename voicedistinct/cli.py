import argparse
import json
from pathlib import Path

from .config import Settings
from .models import Character
from .parsing import load_book
from .store import Store
from .voices import import_asset


def _open_store(settings: Settings) -> Store:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return Store(settings.data_dir / "voicedistinct.db")


def _cmd_parse(args) -> int:
    book = load_book(args.path)
    total = sum(len(c.text) for c in book.chapters)
    author = f"  作者：{book.author}" if book.author else ""
    print(f"《{book.title}》{author}")
    print(f"共 {len(book.chapters)} 章 · {total} 字")
    for c in book.chapters:
        print(f"  [{c.index + 1:02d}] {c.title}（{len(c.text)} 字）")
    if args.json:
        data = {
            "title": book.title,
            "author": book.author,
            "source_path": book.source_path,
            "chapters": [
                {"index": c.index, "title": c.title, "text": c.text}
                for c in book.chapters
            ],
        }
        out = Path(args.json)
        out.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已写入：{out}")
    return 0


def _cmd_characters(args) -> int:
    from .characters import build_roster
    from .llm import LLMClient

    settings = Settings.from_env()
    settings.require_llm_key()
    book = load_book(args.path)
    store = _open_store(settings)
    book_id = store.add_book(book)
    client = LLMClient(
        settings.llm_base_url, settings.llm_api_key, settings.llm_model,
        thinking=settings.llm_thinking,
    )
    try:
        roster = build_roster(client, book, chapter_budget=args.budget)
    finally:
        client.close()
    store.save_characters(
        book_id,
        [
            *roster,
            Character(name="旁白", role="special"),
            Character(name="男路人", gender="男", role="special"),
            Character(name="女路人", gender="女", role="special"),
        ],
    )
    print(f"《{book.title}》角色表（{len(roster)} 个角色 + 旁白/男路人/女路人）")
    for c in roster:
        aliases = f"（{'/'.join(c.aliases)}）" if c.aliases else ""
        print(f"  {c.name}{aliases}  {c.gender}  {c.role}  首见于第{c.first_chapter + 1}章")
        if c.speaking_style:
            print(f"      语癖：{c.speaking_style}")
    print(
        f"LLM 用量：输入 {client.total_prompt_tokens} tokens / "
        f"输出 {client.total_completion_tokens} tokens"
    )
    store.close()
    return 0


def _cmd_add_character(args) -> int:
    settings = Settings.from_env()
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        store.close()
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    store.add_character(
        book_id,
        Character(
            name=args.name,
            aliases=args.alias or [],
            gender=args.gender,
            age=args.age,
            personality=args.personality,
            speaking_style=args.speaking_style,
            role=args.role,
        ),
    )
    store.close()
    aliases = f"（{'/'.join(args.alias)}）" if args.alias else ""
    print(f"已添加/更新角色：{args.name}{aliases}；重跑 annotate 后可作为说话人")
    return 0


def _gold_examples(segments: list[dict], limit: int = 20) -> list[dict]:
    by_speaker: dict[str, list[dict]] = {}
    for s in segments:
        if s["kind"] == "dialogue" and s["source"] in ("manual", "confirmed"):
            by_speaker.setdefault(s["speaker"], []).append(s)
    examples: list[dict] = []
    pools = [list(v) for v in by_speaker.values()]
    while len(examples) < limit and any(pools):
        for pool in pools:
            if pool and len(examples) < limit:
                s = pool.pop(0)
                examples.append({"text": s["text"], "speaker": s["speaker"]})
    return examples


def _cmd_annotate(args) -> int:
    from .attribution import annotate_chapter, is_afterword
    from .llm import LLMClient

    settings = Settings.from_env()
    settings.require_llm_key()
    book = load_book(args.path)
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    # 书源内容变更时同步章节，让改动章节的旧标注先失效
    book_id = store.add_book(book)
    rows = store.list_characters(book_id)
    characters = [
        Character(
            name=r["name"], aliases=r["aliases"], gender=r["gender"], age=r["age"],
            personality=r["personality"], speaking_style=r["speaking_style"],
            role=r["role"], first_chapter=r["first_chapter"],
        )
        for r in rows
    ]
    chapters = book.chapters
    if args.chapter is not None:
        chapters = [c for c in chapters if c.index == args.chapter - 1]
        if not chapters:
            raise SystemExit(f"章节不存在：第{args.chapter}章（共{len(book.chapters)}章）")

    client = LLMClient(
        settings.llm_base_url, settings.llm_api_key, settings.llm_model,
        thinking=settings.llm_thinking,
    )
    all_segs = store.list_segments(book_id)
    examples = _gold_examples(all_segs)
    if examples:
        print(f"金标 few-shot：{len(examples)} 句已确认对话注入提示词")
    all_segments = []
    try:
        for ch in chapters:
            afterword = is_afterword(ch.title)
            gold_lines = [
                {"text": s["text"], "speaker": s["speaker"]}
                for s in all_segs
                if s["chapter_idx"] == ch.index and s["kind"] == "dialogue"
                and s["source"] in ("manual", "confirmed")
            ]
            segments = annotate_chapter(
                client, ch.text, characters,
                examples=examples, review_threshold=settings.review_threshold,
                force_narration=afterword, gold_lines=gold_lines,
                chunk_chars=getattr(args, "chunk_chars", 6000),
            )
            store.save_segments(book_id, ch.index, segments)
            all_segments.extend(
                {**_segment_dict(s), "chapter": ch.index, "chapter_title": ch.title}
                for s in segments
            )
            dialogue = [s for s in segments if s.kind == "dialogue"]
            review = [s for s in dialogue if s.needs_review]
            note = "（后记，整章旁白）" if afterword else (
                f"（金标锚点 {len(gold_lines)} 句）" if gold_lines else ""
            )
            print(f"[{ch.index + 1:02d}] {ch.title}：{len(segments)} 段，"
                  f"对话 {len(dialogue)} 句，待复核 {len(review)} 句{note}")
            for s in dialogue:
                mark = " ⚠" if s.needs_review else ""
                print(f"    {s.speaker}（{s.source} {s.confidence:.2f}）{mark}：{s.text}")
    finally:
        client.close()
    print(
        f"LLM 用量：输入 {client.total_prompt_tokens} tokens / "
        f"输出 {client.total_completion_tokens} tokens"
    )
    if args.json:
        out = Path(args.json)
        out.write_text(
            json.dumps(all_segments, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已写入：{out}")
    store.close()
    return 0


def _segment_dict(s) -> dict:
    return {
        "index": s.index, "kind": s.kind, "text": s.text, "speaker": s.speaker,
        "confidence": s.confidence, "source": s.source, "instruct": s.instruct,
        "needs_review": s.needs_review,
    }


def _cmd_synth(args) -> int:
    import re
    import time

    from .audio import assemble_chapter
    from .tts import build_backend, resolve_voices, synth_chapter
    from .tts.pronunciation import load_pronunciation

    settings = Settings.from_env()
    book = load_book(args.path)
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    # 书源变化时先失效对应章节标注；若尚未重标，下面会明确报错而不是合成旧台词
    book_id = store.add_book(book)

    backend = build_backend(args.backend or settings.tts_backend, settings)
    voices, warnings = resolve_voices(
        store, book_id, backend, narrator_voice=settings.narrator_voice
    )
    for w in warnings:
        print(f"⚠ {w}")
    unmapped = [
        n for n, v in voices.items()
        if v.kind == "preset" and n not in ("旁白", "男路人", "女路人")
    ]
    if unmapped:
        print(f"提示：{'、'.join(unmapped)} 使用默认音色（voices assign 可定制）")

    chapters = book.chapters
    if args.chapter is not None:
        chapters = [c for c in chapters if c.index == args.chapter - 1]
        if not chapters:
            raise SystemExit(f"章节不存在：第{args.chapter}章")

    out_dir = Path(args.out) if args.out else settings.data_dir / "audiobooks" / re.sub(
        r'[\\/:*?"<>|]', "_", book.title
    )
    cache_dir = settings.data_dir / "cache" / backend.name
    pronunciation = load_pronunciation()
    concurrency = args.concurrency or settings.tts_concurrency
    total_duration = 0.0
    total_synth = total_cached = 0
    started = time.time()
    try:
        for ch in chapters:
            segments = store.list_segments(book_id, ch.index)
            if not segments:
                raise SystemExit(f"第{ch.index + 1}章未标注（先运行 annotate 命令）")
            # 章首播报标题，让听众知道进入了新章节
            segments = [
                {"index": -1, "kind": "narration", "text": ch.title,
                 "speaker": "旁白", "instruct": ""},
                *segments,
            ]

            def progress(done, total, idx, cached, error, _ch=ch):
                if error:
                    print(f"  [{_ch.index + 1:02d}] 段{idx} 失败：{error}")
                elif done % 10 == 0 or done == total:
                    print(f"  [{_ch.index + 1:02d}] {done}/{total}（{'缓存命中' if cached else '新合成'}）")

            outcome = synth_chapter(
                backend, segments, voices, cache_dir,
                concurrency=concurrency, on_progress=progress,
                pronunciation=pronunciation,
            )
            total_synth += outcome.synthesized
            total_cached += outcome.cached
            if outcome.failed:
                print(f"第{ch.index + 1}章有 {len(outcome.failed)} 段失败，已缓存成功段，重跑即续传")
                return 1
            safe_title = re.sub(r'[\\/:*?"<>|]', "_", ch.title)
            mp3 = out_dir / f"{ch.index + 1:02d}_{safe_title}.mp3"
            subtitles = [
                f"{s['speaker']}：{s.get('spoken_text', s['text'])}"
                if s["kind"] == "dialogue"
                else s.get("spoken_text", s["text"])
                for s in outcome.segments
            ]
            duration = assemble_chapter(
                outcome.wav_paths, mp3, pause=args.pause, subtitles=subtitles
            )
            total_duration += duration
            print(f"[{ch.index + 1:02d}] {ch.title} → {mp3}（{duration:.1f}s）")
    finally:
        backend.close()
        store.close()
    elapsed = time.time() - started
    print(
        f"完成：{len(chapters)} 章 · 音频 {total_duration / 60:.1f} 分钟 · "
        f"新合成 {total_synth} 段 / 缓存 {total_cached} 段 · 耗时 {elapsed:.0f}s"
    )
    if hasattr(backend, "total_prompt_tokens"):
        print(
            f"TTS 用量：输入 {backend.total_prompt_tokens} tokens / "
            f"输出 {backend.total_completion_tokens} tokens"
        )
    print(f"输出目录：{out_dir}")
    return 0


def _cmd_run(args) -> int:
    from argparse import Namespace

    settings = Settings.from_env()
    settings.require_llm_key()
    book = load_book(args.path)
    store = _open_store(settings)
    # 每次 run 都同步章节，书源改动会让对应章节的旧标注失效，避免被误跳过
    book_id = store.add_book(book)
    has_characters = bool(store.list_characters(book_id))
    annotated = {s["chapter_idx"] for s in store.list_segments(book_id)}
    store.close()

    print("── 阶段 1/3：角色识别 ──")
    if has_characters:
        print("角色表已存在，跳过（如需重新提取请单独运行 characters 命令）")
    else:
        rc = _cmd_characters(Namespace(path=args.path, budget=args.budget))
        if rc:
            return rc

    print("── 阶段 2/3：说话人归属 ──")
    missing = [c for c in book.chapters if c.index not in annotated]
    if not missing:
        print("全部章节已标注，跳过（如需重新标注请单独运行 annotate 命令）")
    else:
        if annotated:
            print(f"续跑：跳过已标注的 {len(annotated)} 章，只标注剩余 {len(missing)} 章")
        for c in missing:
            rc = _cmd_annotate(Namespace(
                path=args.path, chapter=c.index + 1, json=None,
                chunk_chars=args.chunk_chars,
            ))
            if rc:
                return rc

    print("── 阶段 3/3：语音合成 ──")
    return _cmd_synth(Namespace(
        path=args.path, chapter=None, backend=args.backend,
        out=args.out, concurrency=args.concurrency, pause=args.pause,
    ))


def _cmd_evaluate(args) -> int:
    from .evaluation import evaluate_segments

    settings = Settings.from_env()
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    segments = store.list_segments(book_id)
    store.close()
    if not segments:
        raise SystemExit("尚无标注结果（先运行 annotate 命令）")
    gold = json.loads(Path(args.gold).read_text(encoding="utf-8"))
    report = evaluate_segments(segments, gold)

    print(f"金标评测：匹配 {report['total']} 句 / 未匹配 {len(report['unmatched'])} 句")
    print(f"总准确率：{report['correct']}/{report['total']} = {report['accuracy']:.1%}")
    print("按来源：")
    for src, g in sorted(report["per_source"].items()):
        print(f"  {src:<12} {g['correct']}/{g['total']} = {g['accuracy']:.1%}")
    print("按章节：")
    for ch, g in sorted(report["per_chapter"].items()):
        print(f"  第{ch}章    {g['correct']}/{g['total']} = {g['accuracy']:.1%}")
    if report["per_band"]:
        print("按置信度区间（引擎原始判定）：")
        for band, g in report["per_band"].items():
            print(f"  {band}  {g['correct']}/{g['total']} = {g['accuracy']:.1%}")
    ts = report["threshold_suggestion"]
    if ts:
        print(
            f"阈值建议：REVIEW_THRESHOLD={ts['threshold']}"
            f"（错误召回 {ts['recall']:.0%} · 需复核 {ts['flagged']} 句 · "
            f"精确率 {ts['precision']:.0%}）"
        )
    else:
        print("阈值建议：金标内未发现引擎错误，维持当前阈值")
    rv = report["review"]
    print(
        f"复核队列：标记 {rv['flagged']} 句，实际错误 {rv['wrong']} 句，"
        f"命中 {rv['flagged_wrong']} 句（精确率 {rv['precision']:.0%} / 召回率 {rv['recall']:.0%}）"
    )
    if report["errors"]:
        print("错误明细：")
        for e in report["errors"]:
            fixed = (
                f"，已修正为 {e['current']}" if e["current"] != e["actual"] else ""
            )
            print(
                f"  [第{e['chapter']}章] {e['text']}  期望={e['expected']} "
                f"实际={e['actual']}（{e['source']} {e['confidence']:.2f}{fixed}）"
            )
    for u in report["unmatched"]:
        print(f"  ⚠ 未匹配：[第{u['chapter']}章] {u['text']}")
    if args.json:
        out = Path(args.json)
        out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已写入：{out}")
    return 0


def _cmd_review(args) -> int:
    settings = Settings.from_env()
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    segments = store.list_segments(book_id)
    pending = [
        s for s in segments
        if s["kind"] == "dialogue" and s["needs_review"]
        and (args.chapter is None or s["chapter_idx"] == args.chapter - 1)
    ]
    if args.sample:
        import random

        pool = [
            s for s in segments
            if s["kind"] == "dialogue" and not s["needs_review"]
            and s["source"] not in ("manual", "confirmed")
            and s["confidence"] >= settings.review_threshold
            and (args.chapter is None or s["chapter_idx"] == args.chapter - 1)
        ]
        for s in random.sample(pool, min(args.sample, len(pool))):
            s["_sample"] = True
            pending.append(s)
    if args.narration:
        # 旁白段没有复核标记；列出来供人工发现被漏判成旁白的对话
        for s in segments:
            if s["kind"] == "narration" and (
                args.chapter is None or s["chapter_idx"] == args.chapter - 1
            ):
                s["_narration"] = True
                pending.append(s)
    if not pending:
        store.close()
        print("没有待复核的旁白段" if args.narration else "没有待复核的对话段")
        return 0
    if not args.interactive:
        store.close()
        print(f"待复核 {len(pending)} 段：")
        for s in pending:
            mark = "（抽样）" if s.get("_sample") else ""
            if s.get("_narration"):
                print(
                    f"  [第{s['chapter_idx'] + 1}章 段{s['index']}] "
                    f"旁白{mark}：{s['text']}"
                )
            else:
                print(
                    f"  [第{s['chapter_idx'] + 1}章 段{s['index']}] "
                    f"{s['speaker']}（{s['source']} {s['confidence']:.2f}）{mark}：{s['text']}"
                )
        print(f"修正：voicedistinct fix {args.path} <章> <段> <角色>")
        if args.narration:
            print(f"旁白改对话：voicedistinct fix {args.path} <章> <段> <角色> --dialogue")
        print(f"交互复核：voicedistinct review {args.path} -i")
        return 0

    characters = store.list_characters(book_id)
    names = "、".join(c["name"] for c in characters)
    positions = {(s["chapter_idx"], s["index"]): i for i, s in enumerate(segments)}

    def context(s: dict, offset: int) -> str:
        i = positions[(s["chapter_idx"], s["index"])] + offset
        if 0 <= i < len(segments) and segments[i]["chapter_idx"] == s["chapter_idx"]:
            return segments[i]["text"].replace("\n", " ")
        return ""

    confirmed = fixed = promoted = skipped = 0
    print(
        f"交互复核 {len(pending)} 段：回车=确认正确，输入角色名=修正，"
        "s=跳过，q=退出"
    )
    if args.narration:
        print("旁白段：回车=保留旁白，输入角色名=转为对话")
    print(f"可用角色：{names}")
    try:
        for s in pending:
            mark = " [抽样]" if s.get("_sample") else ""
            is_narration = bool(s.get("_narration"))
            print(
                f"\n[第{s['chapter_idx'] + 1}章 段{s['index']}] "
                + (f"当前=旁白{mark}" if is_narration else
                   f"当前={s['speaker']}（{s['source']} {s['confidence']:.2f}）{mark}")
            )
            prev, nxt = context(s, -1), context(s, 1)
            if prev:
                print(f"  上文：{prev}")
            print(f"  {'旁白' if is_narration else '台词'}：{s['text']}")
            if nxt:
                print(f"  下文：{nxt}")
            prompt = (
                "保留旁白/角色名转对话/s/q> " if is_narration
                else "确认/角色名/s/q> "
            )
            try:
                ans = input(prompt).strip()
            except EOFError:
                ans = "q"
            target = None
            while ans not in ("", "s", "q"):
                target = next(
                    (c for c in characters
                     if c["name"] == ans or ans in c["aliases"]),
                    None,
                )
                if target is not None:
                    break
                print(f"  角色不存在：{ans}（可用：{names}），请重新输入")
                try:
                    ans = input(prompt).strip()
                except EOFError:
                    ans = "q"
            if ans == "q":
                break
            if ans == "s":
                skipped += 1
                continue
            if ans == "":
                if is_narration:
                    continue
                store.confirm_segment(book_id, s["chapter_idx"], s["index"])
                confirmed += 1
                continue
            store.fix_segment_speaker(
                book_id, s["chapter_idx"], s["index"], target["name"],
                kind="dialogue" if is_narration else None,
            )
            if is_narration:
                promoted += 1
            else:
                fixed += 1
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
    print(
        f"\n本次复核：确认 {confirmed} · 修正 {fixed} · "
        f"旁白转对话 {promoted} · 跳过 {skipped}"
    )
    print("导出金标：voicedistinct gold export <书路径>")
    return 0


def _cmd_confirm(args) -> int:
    settings = Settings.from_env()
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    ok = 0
    for idx in args.index:
        if store.confirm_segment(book_id, args.chapter - 1, idx):
            ok += 1
        else:
            print(f"⚠ 段不存在：第{args.chapter}章 段{idx}")
    store.close()
    print(f"已确认 {ok} 段为正确（gold export 可导出为金标）")
    return 0 if ok else 1


def _cmd_gold(args) -> int:
    import re

    from .attribution.parity import SPECIAL_SPEAKERS
    from .evaluation import _norm

    settings = Settings.from_env()
    book = load_book(args.path)
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    try:
        if args.gold_command == "export":
            segments = store.list_segments(book_id)
            by_chapter: dict[int, list[dict]] = {}
            for s in segments:
                if (
                    s["kind"] == "dialogue"
                    and s["source"] in ("manual", "confirmed")
                    and (args.chapter is None or s["chapter_idx"] == args.chapter - 1)
                ):
                    by_chapter.setdefault(s["chapter_idx"], []).append(
                        {"text": s["text"], "speaker": s["speaker"]}
                    )
            gold = {
                "chapters": [
                    {"chapter": idx + 1, "lines": lines}
                    for idx, lines in sorted(by_chapter.items())
                ]
            }
            safe_title = re.sub(r'[\\/:*?"<>|]', "_", book.title)
            out = Path(args.out) if args.out else (
                settings.data_dir / "gold" / f"{safe_title}.json"
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(gold, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            total = sum(len(lines) for lines in by_chapter.values())
            print(f"已导出金标：{out}（{len(by_chapter)} 章 · {total} 句）")
        elif args.gold_command == "list":
            segments = store.list_segments(book_id)
            done = [
                s for s in segments
                if s["kind"] == "dialogue" and s["source"] in ("manual", "confirmed")
                and (args.chapter is None or s["chapter_idx"] == args.chapter - 1)
            ]
            if not done:
                print("（暂无已标记的金标）")
            for s in done:
                mark = "修正" if s["source"] == "manual" else "确认"
                text = s["text"].replace("\n", " ")
                print(
                    f"  [第{s['chapter_idx'] + 1}章 段{s['index']}] "
                    f"{s['speaker']}（{mark}）：{text}"
                )
            print(f"共 {len(done)} 句；改错：voicedistinct fix <书> <章> <段> <角色>")
        else:
            gold = json.loads(Path(args.gold).read_text(encoding="utf-8"))
            segments = store.list_segments(book_id)
            characters = store.list_characters(book_id)

            def canonical(name: str) -> str | None:
                for c in characters:
                    if c["name"] == name or name in c["aliases"]:
                        return c["name"]
                return name if name in SPECIAL_SPEAKERS else None

            pool: dict[tuple[int, str], list[dict]] = {}
            for s in segments:
                if s["kind"] == "dialogue":
                    pool.setdefault(
                        (s["chapter_idx"], _norm(s["text"])), []
                    ).append(s)
            applied = 0
            unmatched = []
            invalid = []
            for gch in gold.get("chapters", []):
                ch_idx = gch["chapter"] - 1
                for line in gch.get("lines", []):
                    speaker = canonical(line["speaker"])
                    if speaker is None:
                        invalid.append(
                            f"[第{gch['chapter']}章] 未知角色「{line['speaker']}」：{line['text']}"
                        )
                        continue
                    candidates = pool.get((ch_idx, _norm(line["text"])))
                    if not candidates:
                        unmatched.append(f"[第{gch['chapter']}章] {line['text']}")
                        continue
                    seg = candidates.pop(0)
                    store.fix_segment_speaker(
                        book_id, ch_idx, seg["index"], speaker
                    )
                    applied += 1
            print(f"已应用金标：{applied} 句写入为人工修正")
            for u in unmatched:
                print(f"  ⚠ 未匹配：{u}")
            for u in invalid:
                print(f"  ⚠ 已跳过：{u}")
    finally:
        store.close()
    return 0


def _cmd_fix(args) -> int:
    settings = Settings.from_env()
    store = _open_store(settings)
    book_id = store.get_book_id(str(Path(args.path).resolve()))
    if book_id is None:
        raise SystemExit(f"书籍未导入：{args.path}（先运行 characters 命令）")
    characters = store.list_characters(book_id)
    target = next(
        (c for c in characters
         if c["name"] == args.speaker or args.speaker in c["aliases"]),
        None,
    )
    if target is None:
        names = "、".join(c["name"] for c in characters)
        raise SystemExit(
            f"角色不存在：{args.speaker}（可用：{names}）\n"
            f"可先新增：voicedistinct add-character {args.path} {args.speaker} --gender 男/女"
        )
    segment = store.get_segment(book_id, args.chapter - 1, args.index)
    if segment is None:
        store.close()
        raise SystemExit(f"段不存在：第{args.chapter}章 段{args.index}（用 review 命令查看段号）")
    if segment["kind"] != "dialogue" and not args.dialogue:
        store.close()
        raise SystemExit(
            f"第{args.chapter}章 段{args.index} 当前是旁白；"
            "如需改回对话请加 --dialogue"
        )
    ok = store.fix_segment_speaker(
        book_id, args.chapter - 1, args.index, target["name"],
        kind="dialogue" if args.dialogue else None,
    )
    store.close()
    if not ok:
        raise SystemExit(f"段不存在：第{args.chapter}章 段{args.index}（用 review 命令查看段号）")
    changed = "旁白改为对话" if segment["kind"] != "dialogue" else "修正说话人"
    print(
        f"已修正（{changed}）：第{args.chapter}章 段{args.index} → {target['name']}"
        "（重跑 synth 仅重新合成受影响段）"
    )
    return 0


def _cmd_voices(args) -> int:
    settings = Settings.from_env()
    store = _open_store(settings)
    if args.voices_command == "add":
        asset_id = import_asset(
            store,
            name=args.name,
            kind=args.kind,
            data_dir=settings.data_dir,
            path=args.path,
            voice_id=args.voice_id,
            ref_text=args.ref_text,
            description=args.desc,
        )
        print(f"已注册音色 [{asset_id}] {args.name}（{args.kind}）")
    elif args.voices_command == "list":
        assets = store.list_voice_assets()
        if not assets:
            print("（暂无音色资产）")
        for a in assets:
            location = a["provider_voice_id"] or a["path"] or ""
            print(f"  [{a['id']}] {a['name']}  {a['kind']}  {location}")
    elif args.voices_command == "assign":
        book_id = store.get_book_id(str(Path(args.book).resolve()))
        if book_id is None:
            raise SystemExit(f"书籍未导入：{args.book}（先运行 characters 命令）")
        asset = store.get_voice_asset(args.voice)
        if asset is None:
            raise SystemExit(f"音色不存在：{args.voice}")
        characters = store.list_characters(book_id)
        target = next(
            (c for c in characters if c["name"] == args.character
             or args.character in c["aliases"]),
            None,
        )
        if target is None:
            raise SystemExit(f"角色不存在：{args.character}")
        store.assign_voice(book_id, target["name"], asset["id"])
        print(f"已映射：{target['name']} → {asset['name']}")
    store.close()
    return 0


def _cmd_m4b(args) -> int:
    import re
    import tempfile

    from .audio.m4b import build_m4b

    settings = Settings.from_env()
    book = load_book(args.path)

    def safe(s: str) -> str:
        return re.sub(r'[\\/:*?"<>|]', "_", s)

    audio_dir = Path(args.audio_dir) if args.audio_dir else (
        settings.data_dir / "audiobooks" / safe(book.title)
    )
    chapters = []
    missing = []
    for ch in book.chapters:
        mp3 = audio_dir / f"{ch.index + 1:02d}_{safe(ch.title)}.mp3"
        if mp3.exists():
            chapters.append((mp3, ch.title))
        else:
            missing.append(str(ch.index + 1))
    if not chapters:
        raise SystemExit(f"{audio_dir} 下没有章节 MP3（先运行 synth 命令）")
    if missing:
        print(f"⚠ 第 {'、'.join(missing)} 章尚未合成，M4B 只包含已有章节")
    out = Path(args.out) if args.out else audio_dir / f"{safe(book.title)}.m4b"
    with tempfile.TemporaryDirectory(prefix="vd_cover_") as td:
        cover = Path(args.cover) if args.cover else None
        if cover is None and Path(book.source_path).suffix.lower() == ".epub":
            from .parsing.epub import extract_cover

            found = extract_cover(Path(book.source_path))
            if found:
                data, suffix = found
                cover = Path(td) / f"cover{suffix}"
                cover.write_bytes(data)
        duration = build_m4b(
            chapters, out, title=book.title, artist=book.author or "", bitrate=args.bitrate,
            subtitles=[mp3.with_suffix(".srt") for mp3, _ in chapters],
            cover=cover,
        )
        cover_note = " · 含封面" if cover is not None and cover.exists() else ""
    print(f"已生成：{out}（{len(chapters)} 章 · {duration / 60:.1f} 分钟{cover_note}）")
    return 0


def _cmd_epub(args) -> int:
    import re

    from .publish.epub3 import ChapterSource, build_epub3
    from .publish.overlay import AugChapter, augment_epub3
    from .tts.pronunciation import load_pronunciation

    settings = Settings.from_env()
    book = load_book(args.path)

    def safe(s: str) -> str:
        return re.sub(r'[\\/:*?"<>|]', "_", s)

    audio_dir = Path(args.audio_dir) if args.audio_dir else (
        settings.data_dir / "audiobooks" / safe(book.title)
    )
    is_epub = Path(book.source_path).suffix.lower() == ".epub"
    store = _open_store(settings) if is_epub else None
    book_id = store.get_book_id(str(Path(args.path).resolve())) if store else None
    if store is not None and book_id is not None:
        book_id = store.add_book(book)
    chapters = []
    missing = []
    try:
        for ch in book.chapters:
            mp3 = audio_dir / f"{ch.index + 1:02d}_{safe(ch.title)}.mp3"
            srt = mp3.with_suffix(".srt")
            if not (mp3.exists() and srt.exists()):
                missing.append(str(ch.index + 1))
                continue
            if is_epub and ch.docs and book_id is not None:
                segs = store.list_segments(book_id, ch.index)
                if not segs:
                    missing.append(str(ch.index + 1))
                    continue
                segs = [
                    {"index": -1, "kind": "narration", "text": ch.title,
                     "speaker": "旁白", "instruct": ""},
                    *segs,
                ]
                chapters.append(AugChapter(ch.title, mp3, srt, ch.docs, segs))
            else:
                chapters.append(ChapterSource(ch.title, mp3, srt))
    finally:
        if store:
            store.close()
    if not chapters:
        raise SystemExit(f"{audio_dir} 下没有章节 MP3+SRT（先运行 synth 命令）")
    if missing:
        print(f"⚠ 第 {'、'.join(missing)} 章尚未合成，EPUB 只包含已有章节")
    out = Path(args.out) if args.out else audio_dir / f"{safe(book.title)}.epub"
    if chapters and isinstance(chapters[0], AugChapter):
        stats = augment_epub3(
            Path(book.source_path), chapters, out, pronunciation=load_pronunciation()
        )
        print(
            f"已生成：{out}（{stats['chapters']} 章 · 保留原封面插图 · "
            f"对齐 {stats['matched']} 段"
            + (f"，未对齐 {stats['unmatched']} 段" if stats["unmatched"] else "")
            + "）"
        )
    else:
        build_epub3(chapters, out, title=book.title, author=book.author or "")
        print(f"已生成：{out}（{len(chapters)} 章 · EPUB3 Media Overlays）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="voicedistinct", description="轻小说多角色有声书生成器"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_parse = sub.add_parser("parse", help="解析电子书，输出章节树")
    p_parse.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_parse.add_argument("--json", metavar="OUT", help="将解析结果写入 JSON 文件")

    p_chars = sub.add_parser("characters", help="LLM 提取角色表并入库")
    p_chars.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_chars.add_argument("--budget", type=int, default=4000, help="每章采样字数上限")

    p_addchar = sub.add_parser(
        "add-character", help="人工新增角色（补充 LLM 漏掉的角色）"
    )
    p_addchar.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_addchar.add_argument("name", help="角色正式名")
    p_addchar.add_argument("--alias", action="append", default=[], help="别称，可多次指定")
    p_addchar.add_argument("--gender", default="", help="男 / 女 / 未知")
    p_addchar.add_argument("--age", default="", help="年龄段描述")
    p_addchar.add_argument("--personality", default="", help="性格简述")
    p_addchar.add_argument("--speaking-style", default="", help="说话风格")
    p_addchar.add_argument("--role", default="", help="主角/配角/路人等（默认配角）")

    p_anno = sub.add_parser("annotate", help="三层归属引擎标注说话人并入库")
    p_anno.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_anno.add_argument("--chapter", type=int, metavar="N", help="只标注第 N 章（1 起）")
    p_anno.add_argument("--json", metavar="OUT", help="将标注结果写入 JSON 文件")
    p_anno.add_argument(
        "--chunk-chars", type=int, default=6000,
        help="长章节按字符预算分块调用 LLM（默认 6000，0 表示不分块）",
    )

    p_synth = sub.add_parser("synth", help="TTS 合成并拼接为章节 MP3")
    p_synth.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_synth.add_argument("--chapter", type=int, metavar="N", help="只合成第 N 章（1 起）")
    p_synth.add_argument("--backend", choices=["mimo", "qwen_local"], help="覆盖 TTS_BACKEND")
    p_synth.add_argument("--out", metavar="DIR", help="输出目录（默认 data/audiobooks/<书名>）")
    p_synth.add_argument("--concurrency", type=int, help="并发请求数（默认 TTS_CONCURRENCY）")
    p_synth.add_argument("--pause", type=float, default=0.35, help="段间停顿秒数")

    p_m4b = sub.add_parser("m4b", help="合并已合成章节为带章节轨的 M4B 有声书")
    p_m4b.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_m4b.add_argument("--out", metavar="FILE", help="输出 M4B 路径（默认音频目录下 <书名>.m4b）")
    p_m4b.add_argument("--audio-dir", metavar="DIR", help="章节 MP3 所在目录（默认同 synth 输出）")
    p_m4b.add_argument("--bitrate", default="64k", help="AAC 码率（默认 64k）")
    p_m4b.add_argument("--cover", metavar="IMG", help="封面图路径（默认从原 EPUB 提取）")

    p_epub = sub.add_parser("epub", help="打包 EPUB3 Media Overlays（文字高亮跟读）")
    p_epub.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_epub.add_argument("--out", metavar="FILE", help="输出 EPUB 路径（默认音频目录下 <书名>.epub）")
    p_epub.add_argument("--audio-dir", metavar="DIR", help="章节 MP3+SRT 所在目录（默认同 synth 输出）")

    p_run = sub.add_parser("run", help="端到端：角色识别 → 归属标注 → 合成拼接")
    p_run.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_run.add_argument("--budget", type=int, default=4000, help="角色识别每章采样字数上限")
    p_run.add_argument("--backend", choices=["mimo", "qwen_local"], help="覆盖 TTS_BACKEND")
    p_run.add_argument("--out", metavar="DIR", help="输出目录")
    p_run.add_argument("--concurrency", type=int, help="并发请求数")
    p_run.add_argument("--pause", type=float, default=0.35, help="段间停顿秒数")
    p_run.add_argument(
        "--chunk-chars", type=int, default=6000,
        help="长章节标注分块字符预算（默认 6000，0 表示不分块）",
    )

    p_eval = sub.add_parser("evaluate", help="金标集评测归属准确率")
    p_eval.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_eval.add_argument("--gold", required=True, metavar="FILE", help="金标 JSON 文件")
    p_eval.add_argument("--json", metavar="OUT", help="将评测报告写入 JSON 文件")

    p_review = sub.add_parser("review", help="列出待复核的对话段")
    p_review.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_review.add_argument("--chapter", type=int, metavar="N", help="只看第 N 章（1 起）")
    p_review.add_argument("-i", "--interactive", action="store_true",
                          help="逐句交互复核：回车确认 / 输入角色名修正 / s 跳过 / q 退出")
    p_review.add_argument("--sample", type=int, metavar="N",
                          help="额外随机抽查 N 句高置信度对话（锚点/parity 盲区）")
    p_review.add_argument("--narration", action="store_true",
                          help="同时列出旁白段，可人工把漏判的台词转为对话")

    p_confirm = sub.add_parser("confirm", help="确认若干段说话人正确（沉淀为金标）")
    p_confirm.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_confirm.add_argument("chapter", type=int, help="章号（1 起）")
    p_confirm.add_argument("index", type=int, nargs="+", help="段号（可多个，review 命令中显示）")

    p_gold = sub.add_parser("gold", help="金标集导出 / 应用")
    gsub = p_gold.add_subparsers(dest="gold_command", required=True)
    g_export = gsub.add_parser("export", help="导出人工确认/修正的对话段为金标 JSON")
    g_export.add_argument("path", help="EPUB / TXT / MD 文件路径")
    g_export.add_argument("--out", metavar="FILE", help="输出路径（默认 data/gold/<书名>.json）")
    g_export.add_argument("--chapter", type=int, metavar="N", help="只导出第 N 章（1 起）")
    g_list = gsub.add_parser("list", help="查看已标记的金标（确认+修正）")
    g_list.add_argument("path", help="EPUB / TXT / MD 文件路径")
    g_list.add_argument("--chapter", type=int, metavar="N", help="只看第 N 章（1 起）")
    g_apply = gsub.add_parser("apply", help="将金标 JSON 写回为人工修正")
    g_apply.add_argument("path", help="EPUB / TXT / MD 文件路径")
    g_apply.add_argument("--gold", required=True, metavar="FILE", help="金标 JSON 文件")

    p_fix = sub.add_parser("fix", help="人工修正某段说话人")
    p_fix.add_argument("path", help="EPUB / TXT / MD 文件路径")
    p_fix.add_argument("chapter", type=int, help="章号（1 起）")
    p_fix.add_argument("index", type=int, help="段号（review 命令中显示）")
    p_fix.add_argument("speaker", help="正确的角色名或别称")
    p_fix.add_argument("--dialogue", action="store_true",
                       help="把当前为旁白的段改回对话")

    p_voices = sub.add_parser("voices", help="音色资产管理")
    vsub = p_voices.add_subparsers(dest="voices_command", required=True)
    v_add = vsub.add_parser("add", help="注册音色（参考音 / LoRA / 预设）")
    v_add.add_argument("--name", required=True, help="音色名称")
    v_add.add_argument("--kind", default="reference", choices=["reference", "lora", "preset"])
    v_add.add_argument("path", nargs="?", help="参考音频或 LoRA 文件路径")
    v_add.add_argument("--voice-id", help="preset 类型的供应商音色 ID")
    v_add.add_argument("--ref-text", default="", help="参考音频的转写文本（Qwen 克隆需要）")
    v_add.add_argument("--desc", default="", help="音色描述")
    vsub.add_parser("list", help="列出音色资产")
    v_assign = vsub.add_parser("assign", help="角色 → 音色映射")
    v_assign.add_argument("book", help="书籍文件路径")
    v_assign.add_argument("character", help="角色名或别称")
    v_assign.add_argument("voice", help="音色名称")

    args = parser.parse_args(argv)
    if args.command == "parse":
        return _cmd_parse(args)
    if args.command == "characters":
        return _cmd_characters(args)
    if args.command == "add-character":
        return _cmd_add_character(args)
    if args.command == "annotate":
        return _cmd_annotate(args)
    if args.command == "synth":
        return _cmd_synth(args)
    if args.command == "m4b":
        return _cmd_m4b(args)
    if args.command == "epub":
        return _cmd_epub(args)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "evaluate":
        return _cmd_evaluate(args)
    if args.command == "review":
        return _cmd_review(args)
    if args.command == "confirm":
        return _cmd_confirm(args)
    if args.command == "gold":
        return _cmd_gold(args)
    if args.command == "fix":
        return _cmd_fix(args)
    if args.command == "voices":
        return _cmd_voices(args)
    return 1