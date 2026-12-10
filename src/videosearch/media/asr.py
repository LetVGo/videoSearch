from __future__ import annotations

import json
import re
import subprocess
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np

from videosearch.core.config import settings

SENSEVOICE_MIRRORS = [
    "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main",
    "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main",
]

_TAG_PATTERN = re.compile(r"<\|([^|]+)\|>")
_RECOGNIZER_CACHE: dict[str, Any] = {}
_BILI_OPENCLI_CIRCUIT_OPEN: bool = False


@dataclass
class AsrChunk:
    start_sec: float
    end_sec: float
    text: str
    tags: list[str] = field(default_factory=list)


@dataclass
class AsrResult:
    source: str  # native_bilibili | native_youtube | sensevoice_onnx
    full_text: str
    hook_first_3s_text: str
    chunks: list[AsrChunk] = field(default_factory=list)
    effective_speech_sec: float = 0.0
    speech_wpm: Optional[int] = None
    audio_events: list[str] = field(default_factory=list)


def _count_speech_units(text: str) -> int:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin_words = len(re.findall(r"[A-Za-z0-9]+", text))
    return cjk + latin_words


def _strip_sensevoice_tags(raw_text: str) -> tuple[str, list[str]]:
    tags = _TAG_PATTERN.findall(raw_text or "")
    cleaned = _TAG_PATTERN.sub("", raw_text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned, tags


def _download_file_with_fallback(urls: list[str], dest: Path, min_bytes: int) -> bool:
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for url in urls:
        try:
            with httpx.Client(timeout=180.0, follow_redirects=True) as client:
                with client.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        continue
                    with open(part, "wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=262144):
                            if chunk:
                                fh.write(chunk)
            if part.is_file() and part.stat().st_size >= min_bytes:
                part.replace(dest)
                return True
        except Exception:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
    return False


def ensure_sensevoice_model(model_dir: Optional[Path] = None) -> Optional[tuple[Path, Path]]:
    """Ensure SenseVoiceSmall INT8 ONNX + tokens.txt exist locally under `data/models/sensevoice/`."""
    target_dir = model_dir or (settings.models_dir / "sensevoice")
    tokens_path = target_dir / "tokens.txt"
    model_path = target_dir / "model.int8.onnx"

    ok_tokens = _download_file_with_fallback(
        [f"{base}/tokens.txt" for base in SENSEVOICE_MIRRORS],
        tokens_path,
        min_bytes=50_000,
    )
    if not ok_tokens:
        return None

    ok_model = _download_file_with_fallback(
        [f"{base}/model.int8.onnx" for base in SENSEVOICE_MIRRORS],
        model_path,
        min_bytes=120_000_000,
    )
    if not ok_model:
        return None

    return model_path, tokens_path


def _get_sensevoice_recognizer(model_dir: Optional[Path] = None) -> Any:
    cache_key = str(model_dir or "default")
    if cache_key in _RECOGNIZER_CACHE:
        return _RECOGNIZER_CACHE[cache_key]

    paths = ensure_sensevoice_model(model_dir=model_dir)
    if not paths:
        return None
    model_path, tokens_path = paths

    import sherpa_onnx

    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_path),
        tokens=str(tokens_path),
        num_threads=4,
        use_itn=True,
        debug=False,
    )
    _RECOGNIZER_CACHE[cache_key] = recognizer
    return recognizer


def extract_16k_mono_pcm(video_path: Path, max_duration_sec: float = 90.0) -> Optional[tuple[np.ndarray, int]]:
    """Decode video audio track into 16kHz mono float32 waveform [-1.0, 1.0] using FFmpeg."""
    ffmpeg = settings.get_ffmpeg()
    if not ffmpeg or not video_path.is_file():
        return None

    with tempfile.TemporaryDirectory(prefix="vs_asr_") as tmp:
        wav_path = Path(tmp) / "audio_16k.wav"
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-t",
            f"{max_duration_sec:.1f}",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-acodec",
            "pcm_s16le",
            "-y",
            str(wav_path),
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=30, check=False)
            if not wav_path.is_file() or wav_path.stat().st_size < 1024:
                return None
            with wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                raw = wf.readframes(n_frames)
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            return samples, sr
        except Exception:
            return None


def fetch_native_platform_subtitles(
    source_url: Optional[str],
    platform: Optional[str] = None,
) -> Optional[AsrResult]:
    """Tier 1 zero-compute subtitle puller (Bilibili OpenCLI session / YouTube auto-sub json3)."""
    if not source_url:
        return None
    plat = (platform or "").lower()

    # 1. Bilibili native AI / CC subtitle via OpenCLI when logged-in browser session exists
    global _BILI_OPENCLI_CIRCUIT_OPEN
    if not _BILI_OPENCLI_CIRCUIT_OPEN and (plat == "bilibili" or "bilibili.com/video/BV" in source_url):
        m = re.search(r"(BV[0-9A-Za-z]{10})", source_url)
        opencli = settings.get_opencli()
        if m and opencli:
            try:
                proc = subprocess.run(
                    [opencli, "bilibili", "subtitle", m.group(1), "-f", "json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                    check=False,
                )
                raw = (proc.stdout or "").strip()
                arr_start = raw.find("[")
                arr_end = raw.rfind("]")
                if arr_start != -1 and arr_end > arr_start:
                    items = json.loads(raw[arr_start : arr_end + 1])
                    chunks: list[AsrChunk] = []
                    for row in items:
                        if not isinstance(row, dict):
                            continue
                        txt = str(row.get("content") or row.get("text") or "").strip()
                        if not txt:
                            continue
                        st = float(row.get("from") or row.get("start") or 0.0)
                        ed = float(row.get("to") or row.get("end") or (st + 2.0))
                        chunks.append(AsrChunk(start_sec=round(st, 2), end_sec=round(ed, 2), text=txt))
                    if chunks:
                        return _finalize_asr_chunks(chunks, source="native_bilibili")
                elif proc.returncode != 0:
                    _BILI_OPENCLI_CIRCUIT_OPEN = True
            except subprocess.TimeoutExpired:
                _BILI_OPENCLI_CIRCUIT_OPEN = True
            except Exception:
                _BILI_OPENCLI_CIRCUIT_OPEN = True

    # 2. YouTube native / auto-generated captions via yt-dlp json3
    if plat == "youtube" or "youtube.com/" in source_url or "youtu.be/" in source_url:
        ytdlp = settings.get_ytdlp()
        if ytdlp:
            with tempfile.TemporaryDirectory(prefix="vs_ytsub_") as tmp:
                out_tpl = str(Path(tmp) / "sub")
                cmd = [
                    ytdlp,
                    "--skip-download",
                    "--no-warnings",
                    "--no-update",
                    "--js-runtimes",
                    "node",
                    "--write-sub",
                    "--write-auto-sub",
                    "--sub-langs",
                    "zh.*,en.*",
                    "--sub-format",
                    "json3",
                    "-o",
                    out_tpl,
                ]
                proxy = settings.get_outbound_proxy(source_url)
                if proxy:
                    cmd.extend(["--proxy", proxy])
                cmd.append(source_url)
                try:
                    subprocess.run(cmd, capture_output=True, timeout=20, check=False)
                    json3_files = list(Path(tmp).glob("*.json3"))
                    if json3_files:
                        data = json.loads(json3_files[0].read_text(encoding="utf-8", errors="replace"))
                        chunks = []
                        for ev in data.get("events") or []:
                            segs = ev.get("segs") or []
                            txt = "".join(str(s.get("utf8") or "") for s in segs).strip()
                            txt = re.sub(r"\s+", " ", txt)
                            if not txt:
                                continue
                            st = float(ev.get("tStartMs") or 0) / 1000.0
                            dur = float(ev.get("dDurationMs") or 2000) / 1000.0
                            chunks.append(AsrChunk(start_sec=round(st, 2), end_sec=round(st + dur, 2), text=txt))
                        if chunks:
                            return _finalize_asr_chunks(chunks, source="native_youtube")
                except Exception:
                    pass

    return None


def transcribe_video_sensevoice(
    video_path: Path,
    max_duration_sec: float = 90.0,
    model_dir: Optional[Path] = None,
) -> Optional[AsrResult]:
    """Tier 2 local high-speed offline ASR via `sherpa-onnx` + `SenseVoiceSmall` INT8.

    Slices audio into:
      - Window 1: `0.0s .. 3.0s` (isolates exact opening golden hook line)
      - Subsequent windows: `8.0s` intervals up to `max_duration_sec` for segment timeline alignment & effective WPM.
    """
    decoded = extract_16k_mono_pcm(video_path, max_duration_sec=max_duration_sec)
    if not decoded:
        return None
    samples, sr = decoded
    total_sec = len(samples) / float(sr)
    if total_sec < 0.4:
        return None

    recognizer = _get_sensevoice_recognizer(model_dir=model_dir)
    if recognizer is None:
        return None

    # Build time windows: [0.0, 3.0], then 8-second body windows
    windows: list[tuple[float, float]] = []
    hook_end = min(3.0, total_sec)
    windows.append((0.0, hook_end))
    cursor = hook_end
    step_sec = 8.0
    while cursor < total_sec - 0.35:
        nxt = min(total_sec, cursor + step_sec)
        windows.append((round(cursor, 2), round(nxt, 2)))
        cursor = nxt

    streams = []
    valid_windows: list[tuple[float, float]] = []
    for st, ed in windows:
        i0 = int(st * sr)
        i1 = int(ed * sr)
        seg_pcm = samples[i0:i1]
        if len(seg_pcm) < int(0.25 * sr):
            continue
        # Skip near-digital-silence windows to avoid noise hallucinations & tighten WPM denominator
        rms = float(np.sqrt(np.mean(np.square(seg_pcm))))
        if rms < 0.0015:
            continue
        s = recognizer.create_stream()
        s.accept_waveform(sr, seg_pcm)
        streams.append(s)
        valid_windows.append((st, ed))

    if not streams:
        return None

    recognizer.decode_streams(streams)

    chunks: list[AsrChunk] = []
    all_events: set[str] = set()
    for (st, ed), stream in zip(valid_windows, streams):
        raw_txt = getattr(stream.result, "text", "") or ""
        cleaned, tags = _strip_sensevoice_tags(raw_txt)
        for t in tags:
            if t.upper() in ("BGM", "APPLAUSE", "LAUGHTER", "MUSIC"):
                all_events.add(t.upper())
        if cleaned:
            chunks.append(AsrChunk(start_sec=st, end_sec=ed, text=cleaned, tags=tags))

    if not chunks:
        return None

    return _finalize_asr_chunks(chunks, source="sensevoice_onnx", extra_events=sorted(all_events))


def _finalize_asr_chunks(
    chunks: list[AsrChunk],
    source: str,
    extra_events: Optional[list[str]] = None,
) -> AsrResult:
    full_text = " ".join(c.text for c in chunks).strip()
    hook_parts = [c.text for c in chunks if c.start_sec < 3.0]
    hook_text = " ".join(hook_parts).strip()
    if not hook_text and chunks:
        hook_text = chunks[0].text[:60]

    eff_sec = sum(max(0.4, c.end_sec - c.start_sec) for c in chunks if _count_speech_units(c.text) >= 2)
    units = _count_speech_units(full_text)
    wpm: Optional[int] = None
    if units >= 5 and eff_sec >= 1.5:
        wpm = int(round((units / eff_sec) * 60.0))

    return AsrResult(
        source=source,
        full_text=full_text,
        hook_first_3s_text=hook_text,
        chunks=chunks,
        effective_speech_sec=round(eff_sec, 2),
        speech_wpm=wpm,
        audio_events=extra_events or [],
    )


def transcribe_video_best_effort(
    video_path: Optional[Path],
    source_url: Optional[str] = None,
    platform: Optional[str] = None,
    enable_offline_asr: bool = True,
) -> Optional[AsrResult]:
    """Unified ASR entrypoint: Tier 1 Native Platform Subtitles -> Tier 2 SenseVoiceSmall Offline ONNX."""
    native = fetch_native_platform_subtitles(source_url=source_url, platform=platform)
    if native and native.full_text:
        return native
    if enable_offline_asr and video_path and video_path.is_file():
        return transcribe_video_sensevoice(video_path)
    return None


def align_asr_to_segment_window(asr: Optional[AsrResult], start_sec: float, end_sec: float) -> Optional[str]:
    """Collect spoken transcript chunks overlapping `[start_sec, end_sec]` for timeline segment binding."""
    if not asr or not asr.chunks:
        return None
    matched: list[str] = []
    for c in asr.chunks:
        overlap = min(end_sec, c.end_sec) - max(start_sec, c.start_sec)
        if overlap > 0.25 or (c.start_sec >= start_sec and c.start_sec < end_sec):
            matched.append(c.text)
    out = " ".join(matched).strip()
    return out[:220] if out else None
