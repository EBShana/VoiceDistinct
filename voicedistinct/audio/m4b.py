import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .assemble import AssembleError, _require_ffmpeg, _run


def _probe_duration(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    return float(proc.stdout.strip()) if proc.stdout.strip() else 0.0


def _concat_path(p: Path) -> str:
    # concat demuxer 单引号内的撇号必须写成 '\''（闭引号+转义引号+开引号）
    return p.resolve().as_posix().replace("'", "'\\''")


def _meta_escape(value: str) -> str:
    for ch in ("\\", "=", ";", "#", "\n"):
        value = value.replace(ch, "\\" + ch)
    return value


def _parse_srt_time(t: str) -> int:
    h, m, rest = t.split(":")
    s, ms = rest.split(",")
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def _fmt_srt_time(ms: int) -> str:
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _merge_srt(sources: list[tuple[Path, int]], out: Path) -> bool:
    """各章 SRT 按章节起点偏移合并为一条时间轴；无任何字幕时返回 False。"""
    entries = []
    for path, offset_ms in sources:
        if not path.exists():
            continue
        for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8").strip()):
            lines = block.strip().split("\n")
            if len(lines) < 3 or " --> " not in lines[1]:
                continue
            start, end = lines[1].split(" --> ")
            entries.append(
                f"{len(entries) + 1}\n"
                f"{_fmt_srt_time(_parse_srt_time(start) + offset_ms)} --> "
                f"{_fmt_srt_time(_parse_srt_time(end) + offset_ms)}\n"
                + "\n".join(lines[2:]) + "\n"
            )
    if not entries:
        return False
    out.write_text("\n".join(entries), encoding="utf-8")
    return True


def build_m4b(
    chapters: list[tuple[Path, str]],
    out_path: Path,
    *,
    title: str,
    artist: str = "",
    bitrate: str = "64k",
    subtitles: list[Path] | None = None,
    cover: Path | None = None,
) -> float:
    """章节 MP3 → AAC/M4B，写入 QuickTime 章节轨，返回总时长（秒）。

    subtitles 与 chapters 一一对应（各章 SRT 路径），存在则合并偏移后
    内封为 mov_text 文本轨；缺失的章跳过。cover 为封面图，内封为
    attached_pic（MP4 covr atom）。
    """
    _require_ffmpeg()
    if not chapters:
        raise AssembleError("没有可合并的章节音频")
    if subtitles is not None and len(subtitles) != len(chapters):
        raise AssembleError("字幕文件数与章节数不一致")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="vd_m4b_", dir=out_path.parent))
    try:
        list_file = tmp / "concat.txt"
        list_file.write_text(
            "\n".join(f"file '{_concat_path(p)}'" for p, _ in chapters),
            encoding="utf-8",
        )
        meta = [";FFMETADATA1", f"title={_meta_escape(title)}"]
        if artist:
            meta.append(f"artist={_meta_escape(artist)}")
        pos_ms = 0
        starts = []
        for p, ch_title in chapters:
            dur_ms = round(_probe_duration(p) * 1000)
            starts.append(pos_ms)
            meta += [
                "[CHAPTER]", "TIMEBASE=1/1000",
                f"START={pos_ms}", f"END={pos_ms + dur_ms}",
                f"title={_meta_escape(ch_title)}",
            ]
            pos_ms += dur_ms
        meta_file = tmp / "metadata.txt"
        meta_file.write_text("\n".join(meta), encoding="utf-8")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-i", str(meta_file),
        ]
        has_subs = False
        sub_idx = cover_idx = None
        next_idx = 2
        if subtitles is not None:
            merged = tmp / "subtitles.srt"
            has_subs = _merge_srt(list(zip(subtitles, starts)), merged)
            if has_subs:
                cmd += ["-i", str(merged)]
                sub_idx = next_idx
                next_idx += 1
        if cover is not None and cover.exists():
            cmd += ["-i", str(cover)]
            cover_idx = next_idx
        cmd += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
        if has_subs:
            cmd += ["-map", f"{sub_idx}:s", "-c:s", "mov_text"]
        if cover_idx is not None:
            cmd += ["-map", f"{cover_idx}:v", "-c:v", "mjpeg",
                    "-disposition:v", "attached_pic"]
        cmd += [
            "-c:a", "aac", "-b:a", bitrate, "-ar", "44100", "-ac", "1",
            "-movflags", "+faststart", str(out_path),
        ]
        _run(cmd)
        return _probe_duration(out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def probe_chapters(path: Path) -> list[dict]:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    return json.loads(proc.stdout).get("chapters", [])