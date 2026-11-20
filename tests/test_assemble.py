import math
import shutil
import struct
import subprocess
import wave

import pytest

from voicedistinct.audio.assemble import AssembleError, assemble_chapter

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="需要 ffmpeg"
)


def _wav(path, seconds=0.3, freq=440):
    sr = 24000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / sr)))
            for i in range(int(sr * seconds))
        ))
    return path


def test_assemble_three_segments_with_pauses(tmp_path):
    wavs = [_wav(tmp_path / f"{i}.wav", freq=300 + i * 100) for i in range(3)]
    mp3 = tmp_path / "out" / "chapter.mp3"
    duration = assemble_chapter(wavs, mp3, pause=0.2)
    assert mp3.exists()
    # 3×0.3s 音频 + 2×0.2s 停顿 ≈ 1.3s（MP3 帧填充容差）
    assert 1.1 <= duration <= 1.6


def test_assemble_single_segment(tmp_path):
    wav = _wav(tmp_path / "solo.wav", seconds=0.5)
    mp3 = tmp_path / "solo.mp3"
    duration = assemble_chapter([wav], mp3)
    assert mp3.exists()
    assert 0.4 <= duration <= 0.8


def test_loudness_near_target(tmp_path):
    wavs = [_wav(tmp_path / f"{i}.wav", seconds=0.5, freq=300 + i * 80) for i in range(2)]
    mp3 = tmp_path / "loud.mp3"
    assemble_chapter(wavs, mp3, target_i=-16.0)
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(mp3),
         "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    import json
    import re
    block = re.findall(r"\{[^{}]*\}", proc.stderr)[-1]
    measured = float(json.loads(block)["input_i"])
    assert -18.0 <= measured <= -14.0


def test_empty_raises(tmp_path):
    with pytest.raises(AssembleError):
        assemble_chapter([], tmp_path / "x.mp3")


def test_temp_cleaned_up(tmp_path):
    wav = _wav(tmp_path / "a.wav")
    out_dir = tmp_path / "out"
    assemble_chapter([wav], out_dir / "a.mp3")
    assert list(out_dir.glob("vd_asm_*")) == []


def test_srt_timeline_matches_segments_and_pauses(tmp_path):
    wavs = [_wav(tmp_path / f"{i}.wav", seconds=0.3) for i in range(3)]
    mp3 = tmp_path / "ch.mp3"
    assemble_chapter(wavs, mp3, pause=0.2, subtitles=["甲。", "乙。", "丙。"])
    srt = mp3.with_suffix(".srt").read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:00,300\n甲。" in srt
    assert "00:00:00,500 --> 00:00:00,800\n乙。" in srt
    assert "00:00:01,000 --> 00:00:01,300\n丙。" in srt


def test_srt_not_written_without_subtitles(tmp_path):
    wav = _wav(tmp_path / "a.wav")
    mp3 = tmp_path / "a.mp3"
    assemble_chapter([wav], mp3)
    assert not mp3.with_suffix(".srt").exists()


def test_subtitle_count_mismatch_raises(tmp_path):
    wav = _wav(tmp_path / "a.wav")
    with pytest.raises(AssembleError):
        assemble_chapter([wav], tmp_path / "a.mp3", subtitles=["甲。", "乙。"])