import { useEffect, useRef, useState } from "react";
import { formatDuration } from "../api";
import type { Clip, Timeline, Track } from "../types";

function ClipBlock({ clip, fps, total }: { clip: Clip; fps: number; total: number }) {
  const left = total > 0 ? (clip.record_in / total) * 100 : 0;
  const width = total > 0 ? Math.max((clip.duration / total) * 100, 0.35) : 0.35;
  const weak = clip.confidence !== null && clip.confidence < 0.5;
  const title = [
    clip.name,
    `starts ${formatDuration(clip.record_in / fps)}`,
    `length ${formatDuration(clip.duration / fps)}`,
    clip.source_in > 0 ? `trimmed ${formatDuration(clip.source_in / fps)} off head` : null,
    clip.confidence !== null ? `match ${(clip.confidence * 100).toFixed(0)}%` : null,
    clip.note || null,
  ]
    .filter(Boolean)
    .join("\n");

  return (
    <div
      className={`clip-block clip-block-${clip.kind}${weak ? " clip-block-weak" : ""}`}
      style={{ left: `${left}%`, width: `${width}%` }}
      title={title}
    >
      <span className="clip-block-name">{clip.name}</span>
      {weak && <span className="clip-block-flag">?</span>}
    </div>
  );
}

function Ruler({ total, fps }: { total: number; fps: number }) {
  const marks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <div className="ruler-row track-row">
      <div className="track-label-spacer" />
      <div className="ruler track-lane-ruler">
        {marks.map((mark) => (
          <span key={mark} className="ruler-mark" style={{ left: `${mark * 100}%` }}>
            {formatDuration((total / fps) * mark)}
          </span>
        ))}
      </div>
      <div />
    </div>
  );
}

function TrackRow({ track, fps, total }: { track: Track; fps: number; total: number }) {
  const clips = [...track.clips].sort((a, b) => a.record_in - b.record_in);
  return (
    <div className="track-row">
      <div className={`track-label track-label-${track.kind}`}>{track.name}</div>
      <div className="track-lane">
        {clips.map((clip) => (
          <ClipBlock key={clip.id} clip={clip} fps={fps} total={total} />
        ))}
      </div>
      <div className="track-count">{clips.length}</div>
    </div>
  );
}

function withEmbeddedAudioTracks(timeline: Timeline): Track[] {
  const tracks = timeline.tracks.map((track) => ({ ...track, clips: [...track.clips] }));
  const hasAudioClips = tracks.some((t) => t.kind === "audio" && t.clips.length > 0);
  const videoTracks = tracks.filter((t) => t.kind === "video");

  const explicitCamAudio = tracks.some(
    (t) => t.kind === "audio" && t.clips.some((c) => c.note === "camera audio" || c.src_enable === "audio"),
  );
  if (explicitCamAudio) return tracks;

  const extra: Track[] = [];
  for (const vTrack of videoTracks) {
    const embedded = vTrack.clips.filter((c) => c.has_audio && c.src_enable !== "video");
    if (embedded.length === 0) continue;
    extra.push({
      kind: "audio",
      name: hasAudioClips ? `A${vTrack.index} cam` : `A${vTrack.index}`,
      index: vTrack.index,
      clips: embedded.map((clip) => ({
        ...clip,
        id: `${clip.id}-cam`,
        kind: "audio" as const,
        src_enable: "audio" as const,
        note: clip.note || "camera audio",
      })),
    });
  }

  if (extra.length === 0) return tracks;
  const video = tracks.filter((t) => t.kind === "video");
  const audio = tracks.filter((t) => t.kind === "audio");
  const mergedAudio = [...extra, ...audio].sort((a, b) => a.index - b.index || a.name.localeCompare(b.name));
  mergedAudio.forEach((track, i) => {
    if (track.name.endsWith(" cam")) return;
    if (mergedAudio.length > 1) track.name = track.name.startsWith("A") ? track.name : `A${i + 1}`;
  });
  return [...video, ...mergedAudio];
}

export function TimelineBar({ timeline }: { timeline: Timeline }) {
  const fps = timeline.fps || 25;
  const total = Math.max(timeline.duration_frames, 1);
  const tracks = withEmbeddedAudioTracks(timeline);
  const [zoom, setZoom] = useState(1);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const zoomIn = () => setZoom((z) => Math.min(8, +(z * 1.25).toFixed(2)));
  const zoomOut = () => setZoom((z) => Math.max(1, +(z / 1.25).toFixed(2)));
  const zoomReset = () => setZoom(1);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      // Touchpad pinch often arrives as ctrl+wheel; also support meta+wheel.
      const isPinch = e.ctrlKey || e.metaKey;
      const isVerticalWheel = Math.abs(e.deltaY) >= Math.abs(e.deltaX) && e.deltaY !== 0;
      // Zoom on pinch, or on mousewheel/vertical wheel over the timeline.
      // Leave horizontal trackpad scrolling alone.
      if (!isPinch && !isVerticalWheel) return;
      e.preventDefault();
      const delta = e.deltaY;
      if (delta === 0) return;
      const factor = delta < 0 ? 1.1 : 0.9;
      const rect = el.getBoundingClientRect();
      const cursorX = e.clientX - rect.left + el.scrollLeft;
      const ratio = cursorX / Math.max(el.scrollWidth, 1);

      setZoom((prev) => {
        const next = Math.min(8, Math.max(1, +(prev * factor).toFixed(3)));
        // adjust scroll so zoom focuses around cursor
        requestAnimationFrame(() => {
          const node = scrollRef.current;
          if (!node) return;
          const nextCursor = ratio * node.scrollWidth;
          node.scrollLeft = Math.max(0, nextCursor - (e.clientX - node.getBoundingClientRect().left));
        });
        return next;
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  return (
    <div className="timeline">
      <div className="timeline-header">
        <div>
          <span className="timeline-name">{timeline.name}</span>
          <span className="timeline-meta">
            {fps.toFixed(fps % 1 === 0 ? 0 : 3)} fps · {timeline.width}x{timeline.height} ·{" "}
            {formatDuration(timeline.duration_seconds)} · {timeline.duration_frames} frames
          </span>
        </div>
        <div className="timeline-header-right">
          <div className="timeline-zoom">
            <button type="button" className="btn-secondary timeline-zoom-btn" onClick={zoomOut} disabled={zoom <= 1} title="Zoom out">−</button>
            <button type="button" className="btn-secondary timeline-zoom-btn timeline-zoom-label" onClick={zoomReset} title="Reset zoom">{Math.round(zoom * 100)}%</button>
            <button type="button" className="btn-secondary timeline-zoom-btn" onClick={zoomIn} disabled={zoom >= 8} title="Zoom in">+</button>
          </div>
          <span className={`pill pill-mode`}>{timeline.mode}</span>
        </div>
      </div>

      <div className="timeline-body">
        <div className="timeline-scroll" ref={scrollRef}>
          <div className="timeline-canvas" style={{ width: `${zoom * 100}%` }}>
            <Ruler total={total} fps={fps} />
            {tracks.map((track) => (
              <TrackRow key={`${track.kind}${track.index}-${track.name}`} track={track} fps={fps} total={total} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

