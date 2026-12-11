"""CMX3600 EDL writer - the most universally importable cut list.

Every NLE reads EDL, which makes it the safety net when XML import misbehaves.
It carries only source/record timecode, so sync offsets survive but the timeline
is limited to V + A tracks.
"""

from __future__ import annotations

from pathlib import Path

from ..timeline import Timeline
from ..util import frames_to_timecode, snap_fps

MAX_EVENTS = 999


def _is_drop_frame(timeline: Timeline) -> bool:
    fps = timeline.fps
    return fps.denominator == 1001 and int(round(float(fps))) in (30, 60)


def build(timeline: Timeline, drop_frame: bool | None = None) -> str:
    fps = snap_fps(timeline.fps)
    if drop_frame is None:
        drop_frame = _is_drop_frame(timeline)

    def tc(frames: int) -> str:
        return frames_to_timecode(frames, fps, drop_frame=drop_frame)

    events = []
    for track in timeline.tracks:
        for clip in track.clips:
            if track.kind == "video":
                label = "V" if track.index == 1 else f"V{track.index}"
            else:
                label = "A" if track.index == 1 else f"A{track.index + 1}"
            events.append(
                (clip.record_in, 0 if track.kind == "video" else 1, label, clip)
            )
    events.sort(key=lambda e: (e[0], e[1]))

    lines = [
        f"TITLE: {timeline.name}",
        f"FCM: {'DROP FRAME' if drop_frame else 'NON-DROP FRAME'}",
        "",
    ]

    for number, (_, _, label, clip) in enumerate(events[:MAX_EVENTS], start=1):
        lines.append(
            f"{number:03d}  {'AX':<8} {label:<5} C        "
            f"{tc(clip.source_in)} {tc(clip.source_out)} "
            f"{tc(clip.record_in)} {tc(clip.record_out)}"
        )
        lines.append(f"* FROM CLIP NAME: {clip.name}")
        if clip.note:
            lines.append(f"* NOTE: {clip.note}")
        lines.append("")

    if len(events) > MAX_EVENTS:
        lines.append(f"* WARNING: {len(events) - MAX_EVENTS} events omitted (EDL limit is {MAX_EVENTS})")

    return "\n".join(lines).rstrip() + "\n"


def write(timeline: Timeline, path: str | Path, drop_frame: bool | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(build(timeline, drop_frame), encoding="utf-8")
    return p
