"""The timeline model: frame-accurate clips that every exporter consumes.

Frames are the canonical unit. Timestamps and durations come in as seconds but
are quantized once, here, so FCPXML, EDL, and the Resolve API all agree.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

from .probe import MediaInfo
from .sync import SyncResult
from .util import snap_fps


@dataclass
class Clip:
    id: str
    kind: str  # "video" | "audio"
    path: str
    name: str
    record_in: int  # frames from timeline start
    source_in: int  # frames trimmed from the head of the media
    duration: int  # frames used
    media_duration: int  # frames available in the file
    group: str | None = None
    confidence: float | None = None
    residual_ms: float = 0.0
    note: str = ""
    # "all" | "video" | "audio" - lets an exporter drop camera scratch audio
    # when a separately recorded track replaces it.
    src_enable: str = "all"
    # Enough media info for an exporter to describe the asset itself.
    media_width: int = 0
    media_height: int = 0
    media_fps_num: int = 0
    media_fps_den: int = 1
    channels: int = 2
    has_audio: bool = False

    @property
    def record_out(self) -> int:
        return self.record_in + self.duration

    @property
    def source_out(self) -> int:
        return self.source_in + self.duration


@dataclass
class Track:
    kind: str
    name: str
    index: int  # 1-based, matches the NLE track numbering
    clips: list[Clip] = field(default_factory=list)

    @property
    def end(self) -> int:
        return max((c.record_out for c in self.clips), default=0)


@dataclass
class Timeline:
    name: str
    fps_num: int
    fps_den: int
    width: int
    height: int
    sample_rate: int
    mode: str
    source_dir: str
    tracks: list[Track] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created: str = ""

    # ---- basics ----------------------------------------------------------
    @property
    def fps(self) -> Fraction:
        return Fraction(self.fps_num, self.fps_den)

    @property
    def fps_float(self) -> float:
        return float(self.fps)

    @property
    def duration_frames(self) -> int:
        return max((t.end for t in self.tracks), default=0)

    @property
    def duration_seconds(self) -> float:
        return self.duration_frames / self.fps_float

    def track(self, kind: str, index: int = 1) -> Track | None:
        for t in self.tracks:
            if t.kind == kind and t.index == index:
                return t
        return None

    def all_clips(self) -> Iterable[Clip]:
        for track in self.tracks:
            yield from track.clips

    # ---- serialization ---------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["fps"] = self.fps_float
        data["duration_frames"] = self.duration_frames
        data["duration_seconds"] = self.duration_seconds
        data["track_summary"] = [
            {"kind": t.kind, "index": t.index, "name": t.name, "clips": len(t.clips)}
            for t in self.tracks
        ]
        # Drop clips from the duplicated flat fields; they live under tracks.
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Timeline":
        tracks = [
            Track(
                kind=t["kind"],
                name=t["name"],
                index=int(t["index"]),
                clips=[Clip(**c) for c in t.get("clips", [])],
            )
            for t in data.get("tracks", [])
        ]
        return cls(
            name=data["name"],
            fps_num=int(data["fps_num"]),
            fps_den=int(data["fps_den"]),
            width=int(data["width"]),
            height=int(data["height"]),
            sample_rate=int(data.get("sample_rate", 48000)),
            mode=data.get("mode", "sort"),
            source_dir=data.get("source_dir", ""),
            tracks=tracks,
            warnings=list(data.get("warnings", [])),
            created=data.get("created", ""),
        )

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: str | Path) -> "Timeline":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------

def _frames(seconds: float, fps: Fraction) -> int:
    return int(round(seconds * float(fps)))


def _clip_from(
    info: MediaInfo,
    fps: Fraction,
    record_in: int,
    source_in: int = 0,
    duration: int | None = None,
    group: str | None = None,
    confidence: float | None = None,
    residual_ms: float = 0.0,
    src_enable: str = "all",
) -> Clip:
    media_frames = max(1, _frames(info.duration, fps))
    source_in = max(0, min(source_in, media_frames - 1))
    if duration is None:
        duration = media_frames - source_in
    duration = max(1, duration)
    media_fps = snap_fps(info.fps) if info.fps else fps
    return Clip(
        id=uuid.uuid4().hex[:12],
        kind=info.kind,
        path=info.path,
        name=info.name,
        record_in=max(0, record_in),
        source_in=source_in,
        duration=duration,
        media_duration=media_frames,
        group=group,
        confidence=confidence,
        residual_ms=round(residual_ms, 3),
        src_enable=src_enable,
        media_width=info.width,
        media_height=info.height,
        media_fps_num=media_fps.numerator,
        media_fps_den=media_fps.denominator,
        channels=info.channels or 2,
        has_audio=info.kind == "audio" or info.acodec is not None,
    )


def _empty_timeline(name: str, fps: Fraction, width: int, height: int, mode: str, source_dir: str) -> Timeline:
    return Timeline(
        name=name,
        fps_num=fps.numerator,
        fps_den=fps.denominator,
        width=width,
        height=height,
        sample_rate=48000,
        mode=mode,
        source_dir=str(source_dir),
        created=datetime.now(timezone.utc).isoformat(),
    )


def _ensure_track(timeline: Timeline, kind: str, index: int = 1) -> Track:
    existing = timeline.track(kind, index)
    if existing:
        return existing
    name = f"V{index}" if kind == "video" else f"A{index}"
    track = Track(kind=kind, name=name, index=index)
    timeline.tracks.append(track)
    return track


def _guess_sequence_size(videos: list[MediaInfo]) -> tuple[int, int]:
    for info in videos:
        if info.width and info.height:
            w, h = info.width, info.height
            # Keep the long edge as shot; portrait phone footage stays portrait.
            return w, h
    return 1920, 1080


def build_sorted(
    videos: list[MediaInfo],
    audios: list[MediaInfo],
    fps: Fraction,
    *,
    name: str = "SyncFlow Sort",
    mode: str = "sequential",
    gap_cap: float | None = 5.0,
    start: float = 0.0,
    source_dir: str = "",
) -> Timeline:
    """Lay clips out in capture-time order.

    ``mode="sequential"`` butt-joins clips. ``mode="absolute"`` keeps the real
    clock distance between them, clamped by ``gap_cap`` seconds.
    Overlapping same-time videos get their own video/audio tracks.
    """
    width, height = _guess_sequence_size(videos)
    timeline = _empty_timeline(name, fps, width, height, "sort", source_dir)
    start_frames = _frames(start, fps)
    gap_frames = _frames(gap_cap, fps) if gap_cap is not None else None

    ordered_all = sorted(
        [i for i in (videos + audios) if i.start_epoch is not None],
        key=lambda i: (i.start_epoch, i.path.lower()),
    )
    t0 = ordered_all[0].start_epoch if ordered_all else 0.0

    def _free_track(kind: str, record_in: int, start_index: int = 1) -> Track:
        tracks = [t for t in timeline.tracks if t.kind == kind and t.index >= start_index]
        for track in sorted(tracks, key=lambda t: t.index):
            last = max((c.record_out for c in track.clips), default=-1)
            if last <= record_in:
                return track
        next_index = (max((t.index for t in tracks), default=start_index - 1) + 1)
        return _ensure_track(timeline, kind, next_index)

    # Place videos; align by capture timestamp so same-time recordings stack on V1/V2/V3...
    cursor = start_frames
    prev_epoch: float | None = None
    for info in sorted(
        (i for i in videos if i.start_epoch is not None),
        key=lambda i: (i.start_epoch, i.path.lower()),
    ):
        record = start_frames + _frames(info.start_epoch - t0, fps)
        if gap_frames is not None and prev_epoch is not None:
            # In sequential mode remove dead air; in absolute mode cap long gaps.
            max_gap = gap_frames if mode == "absolute" else 0
            if record > cursor + max_gap:
                record = cursor + max_gap
        if record < 0:
            record = 0

        v_track = _free_track("video", record)
        # Keep embedded camera audio enabled (same as normal Resolve import).
        clip = _clip_from(info, fps, record, src_enable="all")
        v_track.clips.append(clip)

        cursor = max(cursor, clip.record_out)
        prev_epoch = info.start_epoch

    # Standalone audio files from the selected folder go on their own track(s), timestamp-aligned.
    cursor = start_frames
    prev_epoch = None
    for info in sorted(
        (i for i in audios if i.start_epoch is not None),
        key=lambda i: (i.start_epoch, i.path.lower()),
    ):
        record = start_frames + _frames(info.start_epoch - t0, fps)
        if gap_frames is not None and prev_epoch is not None:
            max_gap = gap_frames if mode == "absolute" else 0
            if record > cursor + max_gap:
                record = cursor + max_gap
        if record < 0:
            record = 0
        a_track = _free_track("audio", record, start_index=1)
        clip = _clip_from(info, fps, record)
        a_track.clips.append(clip)
        cursor = max(cursor, clip.record_out)
        prev_epoch = info.start_epoch

    # If there were no videos (audio-only sort), keep audio tracks starting at A1.
    if not videos and audios:
        audio_tracks = sorted([t for t in timeline.tracks if t.kind == "audio"], key=lambda t: t.index)
        for n, track in enumerate(audio_tracks, start=1):
            track.index = n
            track.name = f"A{n}"

    if not videos and not audios:
        timeline.warnings.append("no media found")
    return timeline


@dataclass
class Pair:
    video: MediaInfo
    audio: MediaInfo | None
    sync: SyncResult | None = None
    group: str = ""


def _name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, Path(a).stem.lower(), Path(b).stem.lower()).ratio()


def pair_by_time(
    videos: list[MediaInfo],
    audios: list[MediaInfo],
    window: float = 3600.0,
    name_weight: float = 0.0,
    reuse_audio: bool | None = None,
) -> list[Pair]:
    """Greedily pair each video with the most plausible audio recording.

    Score combines clock proximity with filename similarity, so ``C0001.MP4``
    and ``C0001_ZOOM0001.WAV`` still win over a closer but unrelated file.

    ``reuse_audio`` controls whether one recorder file may serve several
    cameras. When left as ``None`` it is enabled only if there are fewer audio
    files than videos, or the audio runs much longer than the clip - the
    single-long-recorder case.
    """
    available = [a for a in audios if a.start_epoch is not None]
    pairs: list[Pair] = []
    for video in sorted(
        (v for v in videos if v.start_epoch is not None),
        key=lambda v: (v.start_epoch, v.path.lower()),
    ):
        allow_reuse = reuse_audio
        if allow_reuse is None:
            allow_reuse = len(audios) < len(videos)

        best: MediaInfo | None = None
        best_score = -1.0
        for audio in available:
            gap = abs(audio.start_epoch - video.start_epoch)
            if window > 0 and gap > window:
                continue
            proximity = 1.0 - min(gap / window, 1.0) if window > 0 else 0.5
            score = (1.0 - name_weight) * proximity + name_weight * _name_similarity(video.path, audio.path)
            if score > best_score:
                best, best_score = audio, score
        if best is not None and not allow_reuse:
            available.remove(best)
        pairs.append(Pair(video=video, audio=best, group=f"g{len(pairs) + 1:03d}"))
    return pairs


def _candidate_order(
    video: MediaInfo,
    audios: list[MediaInfo],
    window: float,
    name_weight: float,
) -> list[MediaInfo]:
    """Rank audios for one video: clock-neighbours first, then by name."""
    def key(audio: MediaInfo):
        gap = None
        if audio.start_epoch is not None and video.start_epoch is not None:
            gap = abs(audio.start_epoch - video.start_epoch)
        in_window = gap is not None and (window <= 0 or gap <= window)
        proximity = 0.0
        if gap is not None and window > 0:
            proximity = 1.0 - min(gap / window, 1.0)
        name = _name_similarity(video.path, audio.path)
        return (0 if in_window else 1, -(0.65 * proximity + 0.35 * name))

    return sorted(audios, key=key)


def resolve_pairs(
    videos: list[MediaInfo],
    audios: list[MediaInfo],
    *,
    window: float = 3600.0,
    name_weight: float = 0.35,
    max_offset: float = 300.0,
    reuse_audio: bool | None = None,
    attempts: int = 4,
    on_result=None,
) -> list[Pair]:
    """Pair clips and actually align them, letting the waveform decide.

    Clock proximity is only a hint: recorders often have no creation metadata,
    so their timestamp falls back to file mtime and can be years off. Each video
    tries its best few candidates and keeps the highest-confidence alignment.
    """
    from .sync import SyncError, align

    pairs: list[Pair] = []
    used: set[str] = set()
    ordered = sorted(
        videos,
        key=lambda v: (v.start_epoch if v.start_epoch is not None else float("inf"), v.path.lower()),
    )

    for index, video in enumerate(ordered, start=1):
        allow_reuse = reuse_audio
        if allow_reuse is None:
            allow_reuse = len(audios) < len(ordered)
        pool = audios if allow_reuse else [a for a in audios if a.path not in used]

        best: Pair | None = None
        for audio in _candidate_order(video, pool, window, name_weight)[:attempts]:
            try:
                result = align(video.path, audio.path, max_offset=max_offset)
            except SyncError:
                continue
            if best is None or result.confidence > (best.sync.confidence if best.sync else -2):
                best = Pair(video=video, audio=audio, sync=result, group=f"g{index:03d}")
            if result.ok:
                break
        if best is None:
            best = Pair(video=video, audio=None, group=f"g{index:03d}")
        if best.audio is not None and not allow_reuse:
            used.add(best.audio.path)

        pairs.append(best)
        if on_result is not None:
            on_result(best, index, len(ordered))

    return pairs


def build_synced(
    pairs: list[Pair],
    fps: Fraction,
    *,
    name: str = "SyncFlow Sync",
    start: float = 0.0,
    source_dir: str = "",
    drift: dict[str, float] | None = None,
) -> Timeline:
    """Build a timeline where audio is waveform-aligned to picture.

    Videos are placed at waveform-aligned positions (stacking on V1/V2/V3 when
    they overlap in time). Matched recorder audio is placed on A tracks aligned
    to the same timeline.
    """
    videos = [p.video for p in pairs]
    width, height = _guess_sequence_size(videos)
    timeline = _empty_timeline(name, fps, width, height, "sync", source_dir)
    start_frames = _frames(start, fps)

    def _free_track(kind: str, record_in: int, start_index: int = 1) -> Track:
        tracks = [t for t in timeline.tracks if t.kind == kind and t.index >= start_index]
        for track in sorted(tracks, key=lambda t: t.index):
            last = max((c.record_out for c in track.clips), default=-1)
            if last <= record_in:
                return track
        next_index = (max((t.index for t in tracks), default=start_index - 1) + 1)
        return _ensure_track(timeline, kind, next_index)

    # Determine timeline positions.
    has_sync = any(p.sync is not None and p.audio is not None for p in pairs)
    audio_paths = {p.audio.path for p in pairs if p.audio is not None}
    shared_audio = len(audio_paths) == 1

    # Shared recorder audio: align all videos by waveform offsets to that audio.
    min_video_offset = 0
    if has_sync and shared_audio:
        offsets = []
        for p in pairs:
            if p.sync is not None and p.audio is not None:
                offsets.append(_frames(p.sync.offset, fps))
        if offsets:
            min_video_offset = min(0, min(offsets))

    audio_base = start_frames + (-min_video_offset)
    placed_audio: dict[str, int] = {}
    cursor = start_frames

    for pair in pairs:
        group = pair.group or uuid.uuid4().hex[:8]
        sync = pair.sync

        if sync is not None and pair.audio is not None and shared_audio:
            lag_frames = _frames(sync.offset, fps)
            residual_ms = (sync.offset - lag_frames / float(fps)) * 1000.0
            v_record = max(0, audio_base + lag_frames)

            v_track = _free_track("video", v_record)
            video_clip = _clip_from(
                pair.video, fps, v_record, source_in=0, group=group,
                confidence=sync.confidence, src_enable="all",
            )
            v_track.clips.append(video_clip)

            a_path = pair.audio.path
            if a_path not in placed_audio:
                a_record = audio_base
                a_track = _free_track("audio", a_record, start_index=1)
                a_clip = _clip_from(
                    pair.audio, fps, a_record, source_in=0, duration=None,
                    group=group, confidence=sync.confidence, residual_ms=residual_ms,
                )
                if not sync.ok:
                    a_clip.note = "low sync confidence - verify by ear"
                    timeline.warnings.append(
                        f"{pair.video.name}: weak waveform match (r={sync.confidence:.2f})"
                    )
                a_track.clips.append(a_clip)
                placed_audio[a_path] = a_record
            elif not sync.ok:
                timeline.warnings.append(
                    f"{pair.video.name}: weak waveform match (r={sync.confidence:.2f})"
                )

            if drift:
                ppm = drift.get(pair.audio.path, 0.0)
                if abs(ppm) > 50:
                    timeline.warnings.append(
                        f"{pair.audio.name}: clock drift ~{ppm:+.0f} ppm; long takes may slip"
                    )
            cursor = max(cursor, video_clip.record_out)

        elif sync is not None and pair.audio is not None:
            # Different audio per video: align each pair, place sequentially but keep overlap-safe tracks.
            lag_frames = _frames(sync.offset, fps)
            residual_ms = (sync.offset - lag_frames / float(fps)) * 1000.0
            v_src = 0
            a_src = 0
            if sync.offset >= 0:
                a_src = max(0, lag_frames)
            else:
                v_src = max(0, -lag_frames)

            v_track = _free_track("video", cursor)
            video_clip = _clip_from(
                pair.video, fps, cursor, source_in=v_src, group=group,
                confidence=sync.confidence, src_enable="all",
            )
            v_track.clips.append(video_clip)

            a_track = _free_track("audio", cursor, start_index=1)
            a_clip = _clip_from(
                pair.audio, fps, cursor, source_in=a_src, duration=video_clip.duration,
                group=group, confidence=sync.confidence, residual_ms=residual_ms,
            )
            if not sync.ok:
                a_clip.note = "low sync confidence - verify by ear"
                timeline.warnings.append(
                    f"{pair.video.name}: weak waveform match (r={sync.confidence:.2f})"
                )
            a_track.clips.append(a_clip)
            cursor = max(cursor, video_clip.record_out)

        else:
            # No sync/audio match: place sequentially on a free track.
            v_track = _free_track("video", cursor)
            video_clip = _clip_from(
                pair.video, fps, cursor, source_in=0, group=group,
                confidence=sync.confidence if sync else None,
                src_enable="all",
            )
            v_track.clips.append(video_clip)
            if pair.audio is None and not any("no audio" in w for w in timeline.warnings):
                timeline.warnings.append(f"{pair.video.name}: no matching audio found")
            cursor = max(cursor, video_clip.record_out)

    # Remove empty audio tracks (shouldn't happen, but safe)
    timeline.tracks = [t for t in timeline.tracks if not (t.kind == "audio" and len(t.clips) == 0)]

    return timeline

