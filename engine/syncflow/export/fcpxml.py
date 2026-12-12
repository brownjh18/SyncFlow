"""FCPXML 1.9 writer.

The same document imports into Premiere Pro (File > Import) and DaVinci Resolve
(File > Import > Timeline). Resolve's scripting API can also ingest it, which is
how ``syncflow import-resolve`` works.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from ..timeline import Clip, Timeline, Track
from ..util import fcpxml_time, frame_duration, pathurl, xml_escape

FCPXML_VERSION = "1.9"
# Standard 01:00:00:00 origin. Resolve's FCPXML importer rejects 0s in some cases.
TC_START = Fraction(3600, 1)


class _Resources:
    def __init__(self) -> None:
        self._items: list[str] = []
        self._formats: dict[tuple[int, int, int, int], str] = {}
        self._assets: dict[str, str] = {}
        self._next = 1

    def _id(self) -> str:
        rid = f"r{self._next}"
        self._next += 1
        return rid

    def format_id(self, width: int, height: int, fps_num: int, fps_den: int) -> str:
        key = (width, height, fps_num, fps_den)
        if key in self._formats:
            return self._formats[key]
        rid = self._id()
        fd = Fraction(fps_den, fps_num) if fps_num else Fraction(1, 25)
        rate = round(fps_num / fps_den) if fps_den else 25
        if width >= height:
            name = f"FFVideoFormat{height}p{rate}"
        else:
            name = f"FFVideoFormat{width}x{height}p{rate}"
        self._items.append(
            f'    <format id="{rid}" name="{name}" frameDuration="{fcpxml_time(fd)}" '
            f'width="{width}" height="{height}"/>'
        )
        self._formats[key] = rid
        return rid

    def asset_id(self, clip: Clip, sequence_fd: Fraction) -> str:
        if clip.path in self._assets:
            return self._assets[clip.path]
        rid = self._id()
        duration = fcpxml_time(Fraction(clip.media_duration) * sequence_fd)
        attrs = [
            f'id="{rid}"',
            f'name="{xml_escape(clip.name)}"',
            f'start="{fcpxml_time(TC_START)}"',
            f'duration="{duration}"',
            f'hasVideo="{1 if clip.kind == "video" else 0}"',
            f'hasAudio="{1 if clip.has_audio else 0}"',
        ]
        if clip.kind == "video" and clip.media_width and clip.media_height:
            fmt = self.format_id(
                clip.media_width, clip.media_height, clip.media_fps_num or 25, clip.media_fps_den or 1
            )
            attrs.append(f'format="{fmt}"')
        if clip.has_audio:
            attrs += [
                'audioSources="1"',
                f'audioChannels="{max(1, clip.channels)}"',
                'audioRate="48k"',
            ]
        media = f'      <media-rep kind="original-media" src="{pathurl(clip.path)}"/>'
        self._items.append(f'    <asset {" ".join(attrs)}>\n{media}\n    </asset>')
        self._assets[clip.path] = rid
        return rid

    def render(self) -> str:
        return "\n".join(self._items)


def _clip_element(
    clip: Clip,
    ref: str,
    sequence_fd: Fraction,
    lane: int | None,
) -> str:
    def t(frames: int) -> str:
        return fcpxml_time(TC_START + Fraction(frames) * sequence_fd)

    def d(frames: int) -> str:
        return fcpxml_time(Fraction(frames) * sequence_fd)

    attrs = [
        f'ref="{ref}"',
        f'offset="{t(clip.record_in)}"',
        f'start="{t(clip.source_in)}"',
        f'duration="{d(clip.duration)}"',
        f'name="{xml_escape(clip.name)}"',
    ]
    if lane is not None:
        attrs.append(f'lane="{lane}"')
    if clip.src_enable != "all":
        attrs.append(f'srcEnable="{clip.src_enable}"')
    return f'        <asset-clip {" ".join(attrs)}/>'


def build(timeline: Timeline, *, include_connected_audio: bool = False) -> str:
    """Render the timeline as an FCPXML 1.9 document."""
    fps_num, fps_den = timeline.fps_num, timeline.fps_den
    fps = timeline.fps
    sequence_fd = frame_duration(fps)

    resources = _Resources()
    seq_fmt = resources.format_id(
        max(1, timeline.width), max(1, timeline.height), fps_num, fps_den
    )

    # Pick the primary storyline track: video 1 if present, else audio 1.
    primary: Track | None = timeline.track("video", 1) or timeline.track("audio", 1)
    lane_of: dict[int, int | None] = {}
    for track in timeline.tracks:
        if track is primary:
            lane_of[id(track)] = None
        elif track.kind == "audio":
            lane_of[id(track)] = -track.index
        else:
            lane_of[id(track)] = track.index - 1

    elements: list[tuple[int, str]] = []  # (sort key, xml)
    for track in timeline.tracks:
        lane = lane_of[id(track)]
        for clip in track.clips:
            # Connected audio-only clips are unreliable in Resolve FCPXML import
            # (can become unlinked/misaligned). Resolve handoff places them via API.
            # Premiere XML export can include them.
            if lane is not None and clip.kind == "audio" and not include_connected_audio:
                continue
            ref = resources.asset_id(clip, sequence_fd)
            elements.append((clip.record_in, _clip_element(clip, ref, sequence_fd, lane)))

    elements.sort(key=lambda pair: pair[0])

    duration = fcpxml_time(Fraction(max(1, timeline.duration_frames)) * sequence_fd)
    spine = "\n".join(xml for _, xml in elements)

    doc = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="{FCPXML_VERSION}">
  <resources>
{resources.render()}
  </resources>
  <library>
    <event name="{xml_escape(timeline.name)}">
      <project name="{xml_escape(timeline.name)}">
        <sequence format="{seq_fmt}" duration="{duration}" tcStart="{fcpxml_time(TC_START)}" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
{spine}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
    return doc


def write(timeline: Timeline, path: str | Path, *, include_connected_audio: bool = False) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(build(timeline, include_connected_audio=include_connected_audio), encoding="utf-8")
    return p
