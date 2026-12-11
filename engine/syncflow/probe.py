"""Probe media files for capture time, duration, frame rate, and stream layout."""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

import av

from .util import AUDIO_EXT, VIDEO_EXT, parse_timestamp, snap_fps

log = logging.getLogger(__name__)

# Order matters: the Apple tag keeps local offset information, which ffmpeg
# normalizes into UTC when it exposes ``creation_time``.
TIMESTAMP_KEYS = (
    "com.apple.quicktime.creationdate",
    "creation_time",
    "date_time_original",
    "datetimeoriginal",
    "date_original",
    "original_date",
    "date_created",
    "date",
    "time_created",
)

# Container timestamps before this year are almost always sentinel values
# (QuickTime's 1904 epoch, or zeroed clocks on cheap recorders).
MIN_PLAUSIBLE_YEAR = 1990


@dataclass
class MediaInfo:
    path: str
    name: str
    kind: str  # "video" | "audio"
    duration: float
    fps: float | None
    width: int
    height: int
    vcodec: str | None
    acodec: str | None
    sample_rate: int | None
    channels: int | None
    creation_time: str | None  # ISO-8601 UTC
    timestamp_source: str  # "metadata" | "mtime" | "none"
    timestamp_raw: str | None
    size_bytes: int
    mtime: str | None
    container: str
    error: str | None = None

    # ---- convenience -----------------------------------------------------
    @property
    def start_dt(self) -> datetime | None:
        if not self.creation_time:
            return None
        return datetime.fromisoformat(self.creation_time)

    @property
    def start_epoch(self) -> float | None:
        dt = self.start_dt
        return dt.timestamp() if dt else None

    @property
    def has_video(self) -> bool:
        return self.kind == "video"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["start_epoch"] = self.start_epoch
        return d


def _clean_meta(meta: dict[str, str]) -> dict[str, str]:
    return {str(k).lower(): v for k, v in (meta or {}).items() if v}


def _plausible(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.year < MIN_PLAUSIBLE_YEAR or dt.year > 2200:
        return None
    return dt


def _pick_timestamp(metadata: dict[str, str]) -> tuple[datetime | None, str | None]:
    for key in TIMESTAMP_KEYS:
        raw = metadata.get(key)
        if not raw:
            continue
        dt = _plausible(parse_timestamp(raw))
        if dt is not None:
            return dt, raw
    return None, None


def _file_mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def _guess_kind(path: Path, has_video: bool, has_audio: bool) -> str:
    if has_video:
        return "video"
    if has_audio:
        return "audio"
    # Fall back to extension so a broken file is still classified sensibly.
    suffix = path.suffix.lower()
    if suffix in AUDIO_EXT and suffix not in VIDEO_EXT:
        return "audio"
    return "video"


def probe(path: str | Path, use_mtime_fallback: bool = True) -> MediaInfo:
    """Inspect one file. Never raises: failures come back in ``error``."""
    p = Path(path)
    name = p.name
    stat = None
    try:
        stat = p.stat()
    except OSError as exc:
        return MediaInfo(
            path=str(p), name=name, kind="video", duration=0.0, fps=None,
            width=0, height=0, vcodec=None, acodec=None, sample_rate=None,
            channels=None, creation_time=None, timestamp_source="none",
            timestamp_raw=None, size_bytes=0, mtime=None, container="",
            error=f"cannot stat: {exc}",
        )

    result = MediaInfo(
        path=str(p.resolve()),
        name=name,
        kind="audio",
        duration=0.0,
        fps=None,
        width=0,
        height=0,
        vcodec=None,
        acodec=None,
        sample_rate=None,
        channels=None,
        creation_time=None,
        timestamp_source="none",
        timestamp_raw=None,
        size_bytes=stat.st_size,
        mtime=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        container="",
    )

    video_stream = None
    audio_stream = None
    container_meta: dict[str, str] = {}
    stream_meta: dict[str, str] = {}

    try:
        with av.open(str(p), mode="r", options={"metadata_errors": "ignore"}) as container:
            result.container = container.format.name or ""
            container_meta = _clean_meta(container.metadata)
            for stream in container.streams:
                smeta = _clean_meta(stream.metadata)
                stream_meta.update({k: v for k, v in smeta.items() if k not in stream_meta})
                if stream.type == "video":
                    # PyAV exposes disposition as a bitfield. Older builds were
                    # objects with attributes, so go through the integer value.
                    try:
                        is_attached_pic = bool(int(getattr(stream, "disposition", 0)) & 0x400)
                    except (TypeError, ValueError):
                        is_attached_pic = bool(getattr(getattr(stream, "disposition", None), "attached_pic", False))
                    if is_attached_pic:
                        continue  # cover art, not a real video track
                    if video_stream is None:
                        video_stream = stream
                elif stream.type == "audio" and audio_stream is None:
                    audio_stream = stream

            if video_stream is not None:
                cc = video_stream.codec_context
                result.vcodec = cc.name
                result.width = int(cc.width or 0)
                result.height = int(cc.height or 0)
                rate = getattr(video_stream, "average_rate", None) or getattr(
                    video_stream, "guessed_rate", None
                )
                if rate:
                    result.fps = float(snap_fps(Fraction(rate)))

            if audio_stream is not None:
                acc = audio_stream.codec_context
                result.acodec = acc.name
                result.sample_rate = int(getattr(acc, "sample_rate", 0) or 0) or None
                channels = getattr(acc, "channels", None)
                result.channels = int(channels) if channels else None

            # Duration: container first, then the longest stream.
            if container.duration:
                result.duration = float(container.duration) / 1_000_000.0
            else:
                candidates = []
                for stream in (video_stream, audio_stream):
                    if stream is not None and stream.duration and stream.time_base:
                        candidates.append(float(stream.duration * stream.time_base))
                if candidates:
                    result.duration = max(candidates)

        result.kind = _guess_kind(p, video_stream is not None, audio_stream is not None)
    except Exception as exc:  # noqa: BLE001 - probe must never take down a scan
        log.debug("probe failed for %s: %s", p, exc)
        result.error = str(exc)
        result.kind = _guess_kind(p, False, False)

    dt, raw = _pick_timestamp(container_meta)
    if dt is None:
        dt, raw = _pick_timestamp(stream_meta)
    if dt is not None:
        result.creation_time = dt.isoformat()
        result.timestamp_source = "metadata"
        result.timestamp_raw = raw
    elif use_mtime_fallback:
        fallback = _file_mtime(p)
        result.creation_time = fallback.isoformat()
        result.timestamp_source = "mtime"
        result.timestamp_raw = None

    if result.error is None and result.duration <= 0:
        result.error = "zero duration"

    return result
