import shutil
import subprocess
from pathlib import Path

import pytest

from voicedistinct.audio.assemble import AssembleError
from voicedistinct.audio.m4b import _concat_path, build_m4b, probe_chapters

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="需要 ffmpeg"
)


def _mp3(path, seconds, freq=300):
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
         "-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "128k", str(path)],
        check=True,
    )
    return path


def test_m4b_chapters_and_metadata(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    b = _mp3(tmp_path / "b.mp3", 2, freq=500)
    out = tmp_path / "book.m4b"
    duration = build_m4b([(a, "第一章 起点"), (b, "第二章 离别")], out, title="测试书", artist="作者")
    assert out.exists()
    assert 2.7 <= duration <= 3.4
    chapters = probe_chapters(out)
    assert [c["tags"]["title"] for c in chapters] == ["第一章 起点", "第二章 离别"]
    starts = [float(c["start_time"]) for c in chapters]
    assert starts[0] == 0
    assert 0.9 <= starts[1] <= 1.1
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags=title,artist",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True,
    )
    assert "测试书" in proc.stdout
    assert "作者" in proc.stdout


def test_m4b_special_chars_in_title(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    out = tmp_path / "book.m4b"
    build_m4b([(a, "第=一;章#")], out, title="书=名;#")
    chapters = probe_chapters(out)
    assert chapters[0]["tags"]["title"] == "第=一;章#"


def test_concat_path_escapes_apostrophe(tmp_path):
    p = tmp_path / "it's.mp3"
    assert _concat_path(p) == p.resolve().as_posix().replace("'", "'\\''")


def test_m4b_apostrophe_filename(tmp_path):
    a = _mp3(tmp_path / "it's a chapter.mp3", 1)
    out = tmp_path / "book.m4b"
    build_m4b([(a, "章")], out, title="t")
    assert out.exists()


def test_m4b_empty_raises(tmp_path):
    with pytest.raises(AssembleError):
        build_m4b([], tmp_path / "x.m4b", title="t")


def test_m4b_temp_cleaned_up(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    out_dir = tmp_path / "out"
    build_m4b([(a, "章")], out_dir / "book.m4b", title="t")
    assert list(out_dir.glob("vd_m4b_*")) == []


def test_m4b_relative_paths(tmp_path, monkeypatch):
    _mp3(tmp_path / "a.mp3", 1)
    monkeypatch.chdir(tmp_path)
    build_m4b([(Path("a.mp3"), "章")], Path("out/book.m4b"), title="t")
    assert (tmp_path / "out/book.m4b").exists()


def test_m4b_embedded_subtitles_shifted_by_chapter(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    b = _mp3(tmp_path / "b.mp3", 2, freq=500)
    (tmp_path / "a.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n甲。\n", encoding="utf-8"
    )
    (tmp_path / "b.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n乙。\n", encoding="utf-8"
    )
    out = tmp_path / "book.m4b"
    build_m4b(
        [(a, "第一章"), (b, "第二章")], out, title="t",
        subtitles=[tmp_path / "a.srt", tmp_path / "b.srt"],
    )
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s",
         "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True,
    )
    assert proc.stdout.strip() == "mov_text"
    extracted = tmp_path / "extracted.srt"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(out), "-map", "0:s:0", str(extracted)],
        check=True,
    )
    text = extracted.read_text(encoding="utf-8")
    assert "甲。" in text and "乙。" in text
    # 第二章字幕应偏移到约 1s 处
    assert "00:00:01,000 --> 00:00:03,000" in text


def test_m4b_missing_srt_skipped(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    out = tmp_path / "book.m4b"
    build_m4b([(a, "章")], out, title="t", subtitles=[tmp_path / "missing.srt"])
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s",
         "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True,
    )
    assert proc.stdout.strip() == ""


def _jpeg(path):
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1",
         "-frames:v", "1", str(path)],
        check=True,
    )
    return path


def test_m4b_cover_embedded(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    cover = _jpeg(tmp_path / "cover.jpg")
    out = tmp_path / "book.m4b"
    build_m4b([(a, "章")], out, title="t", cover=cover)
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v",
         "-show_entries", "stream=codec_name:stream_disposition=attached_pic",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True,
    )
    assert "mjpeg" in proc.stdout
    assert "1" in proc.stdout


def test_m4b_cover_with_subtitles(tmp_path):
    a = _mp3(tmp_path / "a.mp3", 1)
    (tmp_path / "a.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n甲。\n", encoding="utf-8"
    )
    cover = _jpeg(tmp_path / "cover.jpg")
    out = tmp_path / "book.m4b"
    build_m4b([(a, "章")], out, title="t",
              subtitles=[tmp_path / "a.srt"], cover=cover)
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True,
    )
    assert "mov_text" in proc.stdout
    assert "mjpeg" in proc.stdout