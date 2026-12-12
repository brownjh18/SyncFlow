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

DEFAULT_SR = 16000
DEFAULT_WINDOW = 30.0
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



def _preemphasis(signal: np.ndarray, coeff: float = 0.97) -> np.ndarray:
    """Boost transients/speech onsets; helps matching across different mics."""
    if len(signal) < 2:
        return signal.astype(np.float32, copy=False)
    y = np.empty_like(signal, dtype=np.float32)
    y[0] = signal[0]
    y[1:] = signal[1:] - coeff * signal[:-1]
    return y


def _onset_envelope(signal: np.ndarray, sr: int, frame_ms: float = 40.0, hop_ms: float = 10.0) -> np.ndarray:
    """Positive energy-onset envelope (good for music beats and speech syllables)."""
    frame = max(16, int(sr * frame_ms / 1000.0))
    hop = max(8, int(sr * hop_ms / 1000.0))
    if len(signal) < frame + hop:
        x = np.abs(signal.astype(np.float64))
        if x.size == 0:
            return np.zeros(0, dtype=np.float32)
        x /= (x.max() + 1e-12)
        return x.astype(np.float32)
    n = 1 + (len(signal) - frame) // hop
    shape = (n, frame)
    strides = (signal.strides[0] * hop, signal.strides[0])
    frames = np.lib.stride_tricks.as_strided(signal[: (n - 1) * hop + frame], shape=shape, strides=strides)
    energy = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    if energy.size >= 3:
        kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
        energy = np.convolve(energy, kernel, mode="same")
    onset = np.diff(energy)
    onset = np.maximum(onset, 0.0)
    peak = float(onset.max()) if onset.size else 0.0
    if peak > 1e-12:
        onset = onset / peak
    return onset.astype(np.float32)


def _pick_windows(signal: np.ndarray, sr: int, window: float, count: int = 4) -> list[tuple[int, int]]:
    """Pick several energetic windows at different positions (music/speech friendly)."""
    total = int(window * sr)
    if len(signal) <= total:
        return [(0, len(signal))]
    candidates = 10
    hop = max(1, (len(signal) - total) // max(1, candidates - 1))
    scored: list[tuple[float, int]] = []
    for i in range(candidates):
        start = min(i * hop, len(signal) - total)
        chunk = signal[start : start + total]
        rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64)) + 1e-12))
        onset = _onset_envelope(chunk, sr)
        activity = float(np.mean(onset)) if onset.size else 0.0
        score = rms * (0.7 + 0.3 * activity)
        scored.append((score, start))
    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[int] = []
    min_sep = max(int(2 * sr), total // 3)
    for _score, start in scored:
        if all(abs(start - p) >= min_sep for p in picked):
            picked.append(start)
        if len(picked) >= count:
            break
    if not picked:
        picked = [scored[0][1]]
    return [(s, total) for s in picked]


def align_arrays(
    ref: np.ndarray,
    tgt: np.ndarray,
    sr: int = DEFAULT_SR,
    window: float = DEFAULT_WINDOW,
    max_offset: float = DEFAULT_MAX_OFFSET,
) -> tuple[float, float, float]:
    """Align two PCM arrays.

    Uses multi-window GCC-PHAT plus onset-envelope correlation for better
    speech/music/waveform matching across different microphones/recorders.
    Returns ``(offset_samples, confidence, peak_ratio)`` where offset is the
    index in ``tgt`` that lines up with ``ref[0]``.
    """
    if len(ref) < sr // 2 or len(tgt) < sr // 2:
        raise SyncError("clip too short to align (need at least 0.5 s of audio)")

    window_samples = min(int(window * sr), len(ref), len(tgt))
    windows = _pick_windows(ref, sr, window_samples / sr, count=4)

    max_lag = min(int(max_offset * sr), len(tgt) - 1)
    if max_lag < 1:
        raise SyncError("target too short for the requested offset range")

    # Downsample factor for coarse search (keeps long files fast).
    factor = 8 if sr >= 16000 else 4
    factor = min(factor, max(1, sr // 1000))

    # Precompute onset envelopes for music/speech matching.
    onset_sr = 100  # 10ms hop
    hop = max(1, sr // onset_sr)
    ref_onset = _onset_envelope(ref, sr, frame_ms=40.0, hop_ms=1000.0 / onset_sr)
    tgt_onset = _onset_envelope(tgt, sr, frame_ms=40.0, hop_ms=1000.0 / onset_sr)
    onset_max_lag = min(int(max_offset * onset_sr), max(0, len(tgt_onset) - 1))

    best_lag, best_score, best_peak_ratio = 0, -2.0, 0.0
    best_w0 = windows[0][0]

    for w0, wlen in windows:
        a = ref[w0 : w0 + wlen]
        if len(a) < sr // 2:
            continue
        a = _preemphasis(a)

        # 1) Waveform GCC-PHAT coarse + fine verify.
        a_c = _decimate(a, factor)
        tgt_pe = _preemphasis(tgt)
        b_c = _decimate(tgt_pe, factor)
        coarse_sr = sr // factor
        coarse_max_lag = min(int(max_offset * coarse_sr), len(b_c) - 1)
        vals, coarse_max_lag = _correlate(a_c, b_c, coarse_max_lag)
        if vals.size > 1:
            floor = float(np.median(np.abs(vals))) or 1e-12
            slack = factor + 6
            for coarse_lag in _top_peaks(vals, coarse_max_lag, count=8):
                centre = int(round(coarse_lag * factor))
                local_peak = float(abs(vals[min(len(vals) - 1, max(0, int(round(coarse_lag + coarse_max_lag))))]))
                local_ratio = local_peak / floor
                for delta in range(-slack, slack + 1):
                    candidate = centre + delta
                    if candidate < -(len(a) - 16) or candidate > len(tgt) - 16:
                        continue
                    score = _overlap_score(a, tgt_pe, candidate)
                    combined = score + min(0.05, (local_ratio - 1.0) * 0.002)
                    if combined > best_score:
                        best_lag, best_score, best_peak_ratio = candidate - w0, score, local_ratio
                        best_w0 = w0

        # 2) Onset-envelope correlation (robust for music beats/speech rhythms).
        a_on = ref_onset[max(0, w0 // hop) : max(0, (w0 + wlen) // hop)]
        if a_on.size >= 20 and tgt_onset.size > a_on.size and onset_max_lag > 0:
            ov, omax = _correlate(a_on.astype(np.float64), tgt_onset.astype(np.float64), onset_max_lag)
            if ov.size > 1:
                ofloor = float(np.median(np.abs(ov))) or 1e-12
                for coarse_lag in _top_peaks(ov, omax, count=6, min_sep=max(5, onset_sr // 4)):
                    centre = int(round(coarse_lag * hop))
                    local_peak = float(abs(ov[min(len(ov) - 1, max(0, int(round(coarse_lag + omax))))]))
                    local_ratio = local_peak / ofloor
                    slack2 = hop + 8
                    for delta in range(-slack2, slack2 + 1):
                        candidate = centre + delta
                        if candidate < -(len(a) - 16) or candidate > len(tgt) - 16:
                            continue
                        score = _overlap_score(a, tgt_pe, candidate)
                        combined = score + min(0.05, (local_ratio - 1.0) * 0.003)
                        if combined > best_score:
                            best_lag, best_score, best_peak_ratio = candidate - w0, score, max(best_peak_ratio, local_ratio)
                            best_w0 = w0

    if best_score < -1.0:
        raise SyncError("no overlap between the two recordings")

    return best_lag, best_score, best_peak_ratio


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
