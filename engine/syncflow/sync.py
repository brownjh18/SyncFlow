"""Waveform alignment: find the time offset between two recordings of the same audio.

Approach: decode both files to mono PCM, pick the highest-energy window from the
reference, then locate it inside the target with a phase-transform (GCC-PHAT)
correlation. The peak gives a sample-accurate lag; the Pearson correlation of
the overlapped audio at that lag gives an interpretable 0..1 confidence.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .ffbin import find_ffmpeg

DEFAULT_SR = 8000
DEFAULT_WINDOW = 20.0
DEFAULT_MAX_OFFSET = 300.0
_MIN_PEAK_RATIO = 1.5

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class SyncError(RuntimeError):
    pass


@dataclass
class SyncResult:
    offset: float  # seconds: position inside the target that matches ref time 0
    confidence: float  # Pearson r of the aligned overlap, -1..1
    peak_ratio: float  # correlation peak vs. median floor
    window_start: float  # where in the reference the winning window sat
    sample_rate: int
    ref_path: str
    tgt_path: str

    @property
    def ok(self) -> bool:
        return self.confidence >= 0.2 and self.peak_ratio >= _MIN_PEAK_RATIO

    def to_dict(self) -> dict[str, Any]:
        d = {
            "offset": self.offset,
            "offset_ms": round(self.offset * 1000, 3),
            "confidence": round(self.confidence, 4),
            "peak_ratio": round(self.peak_ratio, 2),
            "window_start": round(self.window_start, 3),
            "sample_rate": self.sample_rate,
            "ref_path": self.ref_path,
            "tgt_path": self.tgt_path,
            "ok": self.ok,
        }
        return d


# --------------------------------------------------------------------------
# PCM extraction
# --------------------------------------------------------------------------

def _ffmpeg_pcm(path: str, sr: int, start: float = 0.0, duration: float | None = None) -> np.ndarray:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise SyncError("ffmpeg not found; cannot decode audio")
    cmd = [ffmpeg, "-nostdin", "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.6f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.6f}"]
    cmd += [
        "-i", path,
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", str(sr), "-f", "f32le", "-",
    ]
    proc = subprocess.run(
        cmd, capture_output=True, creationflags=_CREATE_NO_WINDOW
    )
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise SyncError(detail[-1] if detail else "ffmpeg failed to decode audio")
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32, copy=False)


def _pyav_pcm(path: str, sr: int, start: float = 0.0, duration: float | None = None) -> np.ndarray:
    import av

    chunks: list[np.ndarray] = []
    with av.open(path) as container:
        if not container.streams.audio:
            raise SyncError(f"no audio stream in {path}")
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=sr)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))

    if not chunks:
        return np.zeros(0, dtype=np.float32)
    data = np.concatenate(chunks).astype(np.float32, copy=False)
    begin = int(round(start * sr))
    if begin:
        data = data[begin:]
    if duration is not None:
        data = data[: int(round(duration * sr))]
    return data


def extract_pcm(
    path: str | Path,
    sr: int = DEFAULT_SR,
    start: float = 0.0,
    duration: float | None = None,
) -> np.ndarray:
    """Decode to mono float32 PCM at ``sr``."""
    path = str(path)
    try:
        return _ffmpeg_pcm(path, sr, start, duration)
    except (SyncError, OSError):
        return _pyav_pcm(path, sr, start, duration)


# --------------------------------------------------------------------------
# Correlation
# --------------------------------------------------------------------------

def _next_pow2(n: int) -> int:
    return 1 << max(1, (n - 1).bit_length())


def _pick_window(signal: np.ndarray, sr: int, window: float, candidates: int = 8) -> tuple[int, int]:
    """Choose the loudest ``window``-second slice, so we correlate speech/music
    rather than room tone."""
    total = int(window * sr)
    if len(signal) <= total:
        return 0, len(signal)

    hop = max(1, (len(signal) - total) // max(1, candidates - 1))
    best_start, best_energy = 0, -1.0
    for i in range(candidates):
        start = min(i * hop, len(signal) - total)
        chunk = signal[start : start + total]
        energy = float(np.mean(np.square(chunk, dtype=np.float64)))
        if energy > best_energy:
            best_start, best_energy = start, energy
    return best_start, total


def _correlate(a: np.ndarray, b: np.ndarray, max_lag: int) -> tuple[np.ndarray, int]:
    """GCC-PHAT correlation for lags ``-max_lag .. +max_lag``.

    Returns ``(values, max_lag_used)``. The transform is sized so the whole lag
    range is representable: negative lags live at the tail, so it must be at
    least ``2 * (max_lag + 1)`` long.

    Index mapping: ``values[i]`` is the score for lag ``i - max_lag_used``,
    where lag L means ``b[L + n] ~ a[n]``.
    """
    max_lag = int(min(max_lag, len(b) - 1))
    if max_lag < 1:
        return np.zeros(1), 0

    nfft = _next_pow2(max(len(a) + len(b), 2 * (max_lag + 1)))
    a64 = a.astype(np.float64, copy=False)
    b64 = b.astype(np.float64, copy=False)
    spec = np.fft.rfft(b64, nfft) * np.conj(np.fft.rfft(a64, nfft))
    magnitude = np.abs(spec)
    peak = float(magnitude.max()) if magnitude.size else 0.0
    if peak <= 1e-20:
        return np.zeros(2 * max_lag + 1), max_lag
    # Whitening amplifies bins with no real energy into pure numerical noise, so
    # only honor bins that are meaningfully above the spectral floor.
    floor = peak * 1e-4
    mask = magnitude > floor
    spec = np.where(mask, spec / np.where(mask, magnitude, 1.0), 0.0)
    corr = np.fft.irfft(spec, nfft)

    pos = corr[: max_lag + 1]
    neg = corr[nfft - max_lag :]
    return np.concatenate([neg, pos]), max_lag


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    n = min(len(a), len(b))
    if n < 16:
        return 0.0
    a = a[:n].astype(np.float64)
    b = b[:n].astype(np.float64)
    a -= a.mean()
    b -= b.mean()
    denom = math.sqrt(float(np.dot(a, a)) * float(np.dot(b, b)))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def _decimate(signal: np.ndarray, factor: int) -> np.ndarray:
    """Block-average downsampling, enough to make the coarse pass cheap."""
    if factor <= 1:
        return signal
    usable = (len(signal) // factor) * factor
    if usable < factor:
        return signal
    return signal[:usable].reshape(-1, factor).mean(axis=1).astype(np.float32)


def _overlap_score(a: np.ndarray, b: np.ndarray, lag: int) -> float:
    """Normalized correlation of ``a`` against ``b`` shifted by ``lag``."""
    if lag >= 0:
        bb = b[lag : lag + len(a)]
        aa = a[: len(bb)]
    else:
        bb = b[: len(a) + lag]
        aa = a[-lag : -lag + len(bb)]
    return _pearson(aa, bb)


def _top_peaks(values: np.ndarray, max_lag: int, count: int = 6, min_sep: int = 50) -> list[float]:
    """Indices of the strongest, well-separated coarse correlation peaks."""
    if values.size == 0:
        return []
    order = np.argsort(np.abs(values))[::-1]
    chosen: list[int] = []
    for index in order:
        index = int(index)
        if len(chosen) >= count:
            break
        if all(abs(index - other) >= min_sep for other in chosen):
            chosen.append(index)
    return [float(idx - max_lag) for idx in chosen]


def align_arrays(
    ref: np.ndarray,
    tgt: np.ndarray,
    sr: int = DEFAULT_SR,
    window: float = DEFAULT_WINDOW,
    max_offset: float = DEFAULT_MAX_OFFSET,
) -> tuple[float, float, float]:
    """Align two PCM arrays.

    A coarse pass runs on a 1 kHz copy (so a long recorder file stays cheap).
    The strongest few coarse peaks are then verified at full rate with a real
    normalized correlation, and the best one wins - which matters for music,
    where repeated phrases create convincing-looking false peaks.

    Returns ``(offset_samples, confidence, peak_ratio)`` where
    ``offset_samples`` is the index in ``tgt`` that lines up with ``ref[0]``.
    Negative offsets mean the reference starts before the target does.
    """
    if len(ref) < sr // 2 or len(tgt) < sr // 2:
        raise SyncError("clip too short to align (need at least 0.5 s of audio)")

    window_samples = min(int(window * sr), len(ref), len(tgt))
    w0, wlen = _pick_window(ref, sr, window_samples / sr)
    a = ref[w0 : w0 + wlen]

    max_lag = min(int(max_offset * sr), len(tgt) - 1)
    if max_lag < 1:
        raise SyncError("target too short for the requested offset range")

    factor = 8 if max_offset > 20 else 1
    factor = min(factor, max(1, sr // 1000))
    coarse_sr = sr // factor
    a_c = _decimate(a, factor)
    b_c = _decimate(tgt, factor)
    coarse_max_lag = min(int(max_offset * coarse_sr), len(b_c) - 1)
    vals, coarse_max_lag = _correlate(a_c, b_c, coarse_max_lag)
    if vals.size <= 1:
        raise SyncError("could not correlate: no usable audio")

    peak_idx = int(np.argmax(np.abs(vals)))
    peak = float(abs(vals[peak_idx]))
    floor = float(np.median(np.abs(vals))) or 1e-12
    peak_ratio = peak / floor

    # Verify each plausible coarse peak against the actual waveforms.
    best_lag, best_score = 0, -2.0
    slack = factor + 4
    for coarse_lag in _top_peaks(vals, coarse_max_lag):
        centre = int(round(coarse_lag * factor))
        for delta in range(-slack, slack + 1):
            candidate = centre + delta
            if candidate < -(len(a) - 16) or candidate > len(tgt) - 16:
                continue
            score = _overlap_score(a, tgt, candidate)
            if score > best_score:
                best_lag, best_score = candidate, score

    if best_score < -1.0:
        raise SyncError("no overlap between the two recordings")

    return best_lag - w0, best_score, peak_ratio


def align(
    ref_path: str | Path,
    tgt_path: str | Path,
    *,
    sr: int = DEFAULT_SR,
    window: float = DEFAULT_WINDOW,
    max_offset: float = DEFAULT_MAX_OFFSET,
    ref_start: float = 0.0,
    ref_duration: float | None = None,
) -> SyncResult:
    """Find where the reference recording sits inside the target recording."""
    ref = extract_pcm(ref_path, sr, ref_start, ref_duration)
    tgt = extract_pcm(tgt_path, sr, duration=max_offset + window + 30.0)

    if len(tgt) < sr // 2:
        raise SyncError(f"no usable audio in {tgt_path}")

    lag, confidence, peak_ratio = align_arrays(
        ref, tgt, sr=sr, window=window, max_offset=max_offset
    )
    offset = lag / sr
    return SyncResult(
        offset=offset,
        confidence=confidence,
        peak_ratio=peak_ratio,
        window_start=0.0,
        sample_rate=sr,
        ref_path=str(Path(ref_path).resolve()),
        tgt_path=str(Path(tgt_path).resolve()),
    )


def measure_drift(ref_path: str | Path, tgt_path: str | Path, result: SyncResult) -> float:
    """Estimate clock drift in parts-per-million between the two recorders.

    Compares the offset found near the start of the reference with the offset
    found near its end. Non-zero values mean one device's clock ran fast/slow,
    which shows up as audio slipping out of sync over a long take.
    """
    sr = result.sample_rate
    ref = extract_pcm(ref_path, sr)
    tgt = extract_pcm(tgt_path, sr, duration=result.offset + len(ref) / sr + 10.0)
    if len(ref) < sr * 40:
        return 0.0

    window = min(20.0, len(ref) / sr / 3)
    window_samples = int(window * sr)
    head = ref[:window_samples]
    tail_start = len(ref) - window_samples
    tail = ref[tail_start:]

    offset_h, conf_h, _ = align_arrays(head, tgt, sr=sr, window=window, max_offset=len(tgt) / sr)
    offset_t, conf_t, _ = align_arrays(tail, tgt, sr=sr, window=window, max_offset=len(tgt) / sr)
    if conf_h < 0.3 or conf_t < 0.3:
        return 0.0

    # Both offsets are relative to their own slice start, so the expected
    # difference is exactly the distance between the slice starts.
    delta = (offset_t - offset_h - tail_start) / sr
    elapsed = tail_start / sr
    if elapsed <= 0:
        return 0.0
    return delta / elapsed * 1e6
