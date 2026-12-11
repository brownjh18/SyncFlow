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
    <div className="ruler">
      {marks.map((mark) => (
        <span key={mark} className="ruler-mark" style={{ left: `${mark * 100}%` }}>
          {formatDuration((total / fps) * mark)}
        </span>
      ))}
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

export function TimelineBar({ timeline }: { timeline: Timeline }) {
  const fps = timeline.fps || 25;
  const total = Math.max(timeline.duration_frames, 1);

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
        <span className={`pill pill-mode`}>{timeline.mode}</span>
      </div>

      <div className="timeline-body">
        <Ruler total={total} fps={fps} />
        {timeline.tracks.map((track) => (
          <TrackRow key={`${track.kind}${track.index}`} track={track} fps={fps} total={total} />
        ))}
      </div>
    </div>
  );
}
