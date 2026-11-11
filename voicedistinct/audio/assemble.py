import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


class AssembleError(RuntimeError):
    pass


def _require_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise SystemExit("未找到 ffmpeg/ffprobe：请安装 ffmpeg（Docker 镜像已内置）")


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssembleError(f"ffmpeg 失败：{' '.join(cmd[:6])}...\n{proc.stderr[-800:]}")
    return proc.stderr


def _normalize_batch(wavs: list[Path], out_dir: Path, batch_size: int = 100) -> list[Path]:
    """统一为 24kHz 单声道 s16le，concat demuxer 要求参数一致。"""
    normalized: list[Path] = []
    for start in range(0, len(wavs), batch_size):
        batch = wavs[start : start + batch_size]
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        for p in batch:
            cmd += ["-i", str(p)]
        for k, p in enumerate(batch):
            out = out_dir / f"n_{start + k:05d}.wav"
            cmd += ["-map", f"{k}:a", "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out)]
            normalized.append(out)
        _run(cmd)
    return normalized


def _loudnorm_measure(wav: Path, target_i: float) -> dict:
    stderr = _run([
        "ffmpeg", "-hide_banner", "-i", str(wav),
        "-af", f"loudnorm=I={target_i}:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ])
    blocks = re.findall(r"\{[^{}]*\}", stderr)
    if not blocks:
        raise AssembleError("loudnorm 测量失败：未找到 JSON 输出")
    return json.loads(blocks[-1])


def assemble_chapter(
    wav_paths: list[Path],
    out_mp3: Path,
    *,
    pause: float = 0.35,
    target_i: float = -16.0,
) -> float:
    """段间插停顿，两遍 loudnorm 归一到目标响度，输出 MP3，返回时长（秒）。"""
    _require_ffmpeg()
    if not wav_paths:
        raise AssembleError("没有可拼接的音频段")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="vd_asm_", dir=out_mp3.parent))
    try:
        normalized = _normalize_batch(wav_paths, tmp)
        silence = tmp / "silence.wav"
        _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", str(pause), "-c:a", "pcm_s16le", str(silence),
        ])
        list_file = tmp / "concat.txt"
        lines = []
        for i, p in enumerate(normalized):
            if i > 0:
                lines.append(f"file '{silence.as_posix()}'")
            lines.append(f"file '{p.as_posix()}'")
        list_file.write_text("\n".join(lines), encoding="utf-8")
        joined = tmp / "joined.wav"
        _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c:a", "pcm_s16le", str(joined),
        ])
        m = _loudnorm_measure(joined, target_i)
        # 音频过短时 loudnorm 测量返回 -inf，退回单遍动态归一
        try:
            valid = math.isfinite(float(m["input_i"])) and math.isfinite(float(m["input_tp"]))
        except (KeyError, TypeError, ValueError):
            valid = False
        af = f"loudnorm=I={target_i}:TP=-1.5:LRA=11"
        if valid:
            af += (
                f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
                f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
                f":offset={m['target_offset']}:linear=true"
            )
        _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(joined),
            "-af", af,
            "-ar", "44100", "-ac", "1", "-b:a", "128k", str(out_mp3),
        ])
        duration = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(out_mp3)],
            capture_output=True, text=True,
        ).stdout.strip()
        return float(duration) if duration else 0.0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)