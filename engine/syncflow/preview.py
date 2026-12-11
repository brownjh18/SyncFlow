"""Generate lightweight previews for the desktop UI.

Videos get a single JPEG thumbnail frame; audio gets downsampled waveform peaks.
The engine owns this work so the renderer does not depend on browser codecs.
"""

from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .ffbin import find_ffmpeg
from .probe import probe
from .sync import extract_pcm

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(cmd: list[str]) -> bytes:
    proc = subprocess.run(cmd, capture_output=True, creationflags=_CREATE_NO_WINDOW)
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else "preview command failed")
    return proc.stdout


def video_thumbnail(path: str | Path, *, width: int = 480, at: float | None = None) -> str:
    """Return a data: JPEG thumbnail for ``path``."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found; cannot generate thumbnail")

    source = str(path)
    duration = None
    if at is None:
        info = probe(source, use_mtime_fallback=False)
        duration = info.duration if info.duration and info.duration > 0 else None
        # Pick a frame a bit in so we avoid black leader; clamp for short clips.
        if duration:
            at = min(max(duration * 0.12, 0.2), max(duration - 0.05, 0.0))
        else:
            at = 0.5

    # Scale keeps aspect ratio; even dimensions keep codecs happy.
    vf = f"scale='min({int(width)},iw)':-2:flags=lanczos"
    attempts = [
        [ffmpeg, "-nostdin", "-v", "error", "-ss", f"{max(0.0, at):.3f}", "-i", source,
         "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn", "-vf", vf,
         "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"],
        # Fallback: some files dislike seeking before input; try after input / frame 0.
        [ffmpeg, "-nostdin", "-v", "error", "-i", source,
         "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn", "-vf", vf,
         "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"],
    ]

    last_error: Exception | None = None
    for cmd in attempts:
        try:
            data = _run(cmd)
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(str(last_error) if last_error else "thumbnail failed")


def audio_waveform(path: str | Path, *, buckets: int = 160, sr: int = 2000) -> list[float]:
    """Return normalized peak amplitudes (0..1) for ``path``."""
    pcm = extract_pcm(path, sr=sr)
    if pcm.size == 0:
        return [0.0] * buckets

    # Use absolute amplitude peaks per bucket; looks like a media-pool waveform.
    total = pcm.size
    bucket_size = max(1, int(np.ceil(total / buckets)))
    padded = np.pad(np.abs(pcm), (0, (-total) % bucket_size))
    peaks = padded.reshape(-1, bucket_size).max(axis=1)
    if peaks.size > buckets:
        peaks = peaks[:buckets]
    elif peaks.size < buckets:
        peaks = np.pad(peaks, (0, buckets - peaks.size))

    # Gentle compression so quiet speech is still visible.
    peaks = np.power(peaks.astype(np.float32), 0.65)
    ceiling = float(np.percentile(peaks, 99)) if peaks.size else 0.0
    if ceiling <= 1e-6:
        ceiling = float(peaks.max()) if peaks.size else 1.0
    if ceiling <= 1e-6:
        ceiling = 1.0
    peaks = np.clip(peaks / ceiling, 0.0, 1.0)
    return [round(float(v), 4) for v in peaks]


def build_preview(path: str | Path, *, buckets: int = 160, width: int = 480) -> dict[str, Any]:
    """Build preview payload for a media file."""
    source = str(Path(path))
    info = probe(source, use_mtime_fallback=False)

    if info.error and info.duration <= 0:
        raise RuntimeError(info.error)

    if info.kind == "audio":
        return {
            "path": source,
            "kind": "audio",
            "waveform": audio_waveform(source, buckets=buckets),
            "duration": info.duration,
        }

    payload: dict[str, Any] = {
        "path": source,
        "kind": "video",
        "duration": info.duration,
    }
    try:
        payload["thumbnail"] = video_thumbnail(source, width=width, at=None)
    except Exception as exc:  # noqa: BLE001
        payload["thumbnail_error"] = str(exc)

    # A video can also carry useful audio; include waveform when present.
    if info.acodec:
        try:
            payload["waveform"] = audio_waveform(source, buckets=buckets)
        except Exception:
            payload["waveform"] = None
    return payload
