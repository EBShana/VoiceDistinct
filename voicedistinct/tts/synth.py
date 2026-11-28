import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..attribution.anchors import strip_speech_tag
from .base import TTSBackend, VoiceSpec
from .pronunciation import apply_pronunciation


@dataclass
class SynthOutcome:
    wav_paths: list[Path] = field(default_factory=list)
    segments: list[dict] = field(default_factory=list)
    synthesized: int = 0
    cached: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)


@lru_cache(maxsize=128)
def _ref_fingerprint(path_str: str, mtime_ns: int) -> str:
    return hashlib.sha256(Path(path_str).read_bytes()).hexdigest()[:16]


def _voice_fingerprint(voice: VoiceSpec) -> str:
    ref = ""
    if voice.kind == "reference" and voice.ref_audio:
        p = Path(voice.ref_audio)
        ref = _ref_fingerprint(str(p), p.stat().st_mtime_ns)
    return "\x00".join([voice.kind, voice.voice_id, ref, voice.ref_text, voice.style])


def cache_key(backend: TTSBackend, seg: dict, voice: VoiceSpec) -> str:
    parts = [
        backend.name, backend.model_id, seg["text"], seg["speaker"],
        seg.get("instruct", ""), _voice_fingerprint(voice),
    ]
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:32]


def _normalize_text(text: str) -> str:
    text = text.strip()
    if text and text[-1] not in "。！？.!?…~～”」』":
        text += "。"
    return text


def _expand_narration(segments: list[dict]) -> list[dict]:
    # 归属完成后把多段旁白按段落拆开，段落间获得自然停顿
    out = []
    for seg in segments:
        if seg["kind"] == "narration" and "\n" in seg["text"]:
            for part in seg["text"].split("\n"):
                if part.strip():
                    out.append({**seg, "text": part.strip()})
        else:
            out.append(seg)
    return [{**s, "index": i} for i, s in enumerate(out)]


def prepare_segments(
    segments: list[dict], pronunciation: dict[str, str] | None = None
) -> list[tuple[dict, str]]:
    """展开旁白段落、去提示语/读音替换/补句末标点，返回 (段, 合成文本) 有序列表。"""
    out = []
    for seg in _expand_narration(segments):
        text = seg["text"]
        if seg["kind"] == "narration":
            text = strip_speech_tag(text)
        text = apply_pronunciation(text, pronunciation or {})
        text = _normalize_text(text)
        if not text:
            continue
        out.append((seg, text))
    return out


def synth_chapter(
    backend: TTSBackend,
    segments: list[dict],
    voices: dict[str, VoiceSpec],
    cache_dir: Path,
    *,
    concurrency: int = 3,
    on_progress=None,
    pronunciation: dict[str, str] | None = None,
) -> SynthOutcome:
    """按段合成，哈希缓存命中则跳过；失败段记录后继续，重跑即续传。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    outcome = SynthOutcome()
    lock = threading.Lock()

    jobs = []
    for seg, text in prepare_segments(segments, pronunciation):
        voice = voices.get(seg["speaker"]) or VoiceSpec(seg["speaker"])
        key = cache_key(backend, {**seg, "text": text}, voice)
        jobs.append((seg, text, voice, cache_dir / f"{key}.wav"))

    def run(job):
        seg, text, voice, wav_path = job
        if wav_path.exists() and wav_path.stat().st_size > 0:
            return seg, wav_path, True, ""
        try:
            data = backend.synthesize(text, voice, seg.get("instruct", ""))
            tmp = wav_path.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(wav_path)
            return seg, wav_path, False, ""
        except Exception as exc:
            return seg, wav_path, False, str(exc)

    # 同文本同音色的段共享缓存路径：只合成一次，其余段复用结果
    unique: dict[Path, tuple] = {}
    for job in jobs:
        unique.setdefault(job[3], job)

    done = 0
    seen: set[Path] = set()
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {p: pool.submit(run, j) for p, j in unique.items()}
        for seg, text, _, wav_path in jobs:
            _, _, cached, error = futures[wav_path].result()
            if wav_path in seen:
                cached = True
            seen.add(wav_path)
            with lock:
                done += 1
                if error:
                    outcome.failed.append((seg["index"], error))
                else:
                    outcome.wav_paths.append(wav_path)
                    # 保留实际朗读文本，供字幕与音频保持一致
                    outcome.segments.append({**seg, "spoken_text": text})
                    if cached:
                        outcome.cached += 1
                    else:
                        outcome.synthesized += 1
                if on_progress:
                    on_progress(done, len(jobs), seg["index"], cached, error)
    return outcome