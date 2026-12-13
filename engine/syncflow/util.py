"""Time, timecode, and path helpers shared by the engine and the exporters."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote

VIDEO_EXT = {
    ".mp4", ".mov", ".m4v", ".mxf", ".mkv", ".avi", ".mts", ".m2ts", ".m2t",
    ".mpg", ".mpeg", ".webm", ".wmv", ".dv", ".ts", ".braw", ".r3d", ".crm",
    ".insv", ".lrv", ".3gp", ".ogv", ".flv",
}

AUDIO_EXT = {
    ".wav", ".bwf", ".rf64", ".w64", ".aif", ".aiff", ".aifc", ".flac",
    ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".caf", ".au",
}

MEDIA_EXT = VIDEO_EXT | AUDIO_EXT

# Standard broadcast rates, in preference order, for snapping a measured fps.
_STANDARD_RATES = (
    Fraction(24000, 1001),
    Fraction(24),
    Fraction(25),
    Fraction(30000, 1001),
    Fraction(30),
    Fraction(48000, 1001),
    Fraction(48),
    Fraction(50),
    Fraction(60000, 1001),
    Fraction(60),
    Fraction(100),
    Fraction(120),
)

_EPOCH_RE = re.compile(r"^\d{9,13}$")


def parse_timestamp(raw: str | None) -> datetime | None:
    """Parse a container timestamp into a timezone-aware UTC datetime.

    Handles ffmpeg's ``2024-05-12T18:33:02.000000Z``, ISO-8601 with ``+0000``
    or ``-04:00`` offsets, EXIF's ``2024:05:12 18:33:02``, and unix epochs.
    Naive values are assumed to be camera-local time, which is how cameras
    write them.
    """
    if raw is None:
        return None
    s = str(raw).strip().strip("\x00")
    if not s:
        return None

    if _EPOCH_RE.fullmatch(s):
        value = int(s)
        if value > 10**11:  # milliseconds
            value /= 1000.0
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    # "+0000" -> "+00:00" so fromisoformat accepts it
    if re.search(r"[+-]\d{4}$", s):
        s = s[:-2] + ":" + s[-2:]

    dt: datetime | None = None
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y:%m:%d %H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y:%m:%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            break
        except ValueError:
            continue

    if dt is None:
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None

    if dt.tzinfo is None:
        # Camera clocks are local time. Interpret against the machine's zone so
        # files from one shoot still order consistently.
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc)


def snap_fps(fps: float | Fraction | None) -> Fraction:
    """Snap a measured frame rate onto a broadcast-standard rational."""
    if fps is None:
        return Fraction(25)
    if isinstance(fps, Fraction):
        value = float(fps)
    else:
        value = float(fps)
    if value <= 0:
        return Fraction(25)
    for candidate in _STANDARD_RATES:
        if abs(float(candidate) - value) < 0.01:
            return candidate
    return Fraction(value).limit_denominator(1001)


def frame_duration(fps: float | Fraction) -> Fraction:
    """Duration of a single frame, as a rational number of seconds."""
    return Fraction(1, 1) / snap_fps(fps)


def seconds_to_frames(seconds: float, fps: float | Fraction) -> int:
    """Quantize a duration to whole frames, rounding half up."""
    return int(round(float(seconds) * float(snap_fps(fps))))


def frames_to_seconds(frames: int, fps: float | Fraction) -> float:
    return float(frames) / float(snap_fps(fps))


def frames_to_timecode(frames: int, fps: float | Fraction, drop_frame: bool = False) -> str:
    """Format a frame count as HH:MM:SS:FF (``;`` separator when drop-frame)."""
    fps = snap_fps(fps)
    nominal = int(round(float(fps)))
    frames = max(0, int(frames))

    if drop_frame and nominal in (30, 60):
        # SMPTE drop-frame: skip frame numbers 0,1 (0-3 at 60p) at the top of
        # every minute except every tenth minute, so labels track real time.
        drop = 2 if nominal == 30 else 4
        frames_per_min = nominal * 60
        frames_per_10min = frames_per_min * 10 - drop * 9
        blocks, rem = divmod(frames, frames_per_10min)
        added = blocks * drop * 9
        if rem >= frames_per_min:
            added += drop * ((rem - frames_per_min) // (frames_per_min - drop) + 1)
        frames += added
        sep = ";"
    else:
        sep = ":"

    ff = frames % nominal
    total_seconds = frames // nominal
    ss = total_seconds % 60
    mm = (total_seconds // 60) % 60
    hh = total_seconds // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"


def fcpxml_time(value: Fraction) -> str:
    """Render a rational number of seconds the way FCPXML expects it."""
    value = Fraction(value)
    if value.denominator == 1:
        return f"{value.numerator}s"
    return f"{value.numerator}/{value.denominator}s"


def frames_to_fcpxml(frames: int, fps: float | Fraction) -> str:
    return fcpxml_time(Fraction(int(frames), 1) * frame_duration(fps))


def pathurl(path: str | Path) -> str:
    """Absolute file path as an FCPXML ``media-rep`` URL."""
    p = Path(path).resolve()
    posix = p.as_posix()
    # Windows drive paths become /D:/... from as_posix(); file:///D:/... is valid.
    if re.match(r"^[A-Za-z]:", posix):
        posix = "/" + posix
    elif not posix.startswith("/"):
        posix = "/" + posix
    return "file://" + quote(posix, safe="/:")


def xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def safe_stem(path: str | Path) -> str:
    return Path(path).stem
