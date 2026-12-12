import { pairOffsetSeconds } from "../api";
import type { Clip, Timeline } from "../types";

interface PairRow {
  group: string;
  video?: Clip;
  audio?: Clip;
}

function collectPairs(timeline: Timeline): PairRow[] {
  const rows = new Map<string, PairRow>();
  for (const track of timeline.tracks) {
    for (const clip of track.clips) {
      if (!clip.group) continue;
      const row = rows.get(clip.group) ?? { group: clip.group };
      if (clip.kind === "video") row.video = clip;
      if (clip.kind === "audio") row.audio = clip;
      rows.set(clip.group, row);
    }
  }
  return [...rows.values()].sort((a, b) => (a.video?.record_in ?? 0) - (b.video?.record_in ?? 0));
}

function Confidence({ value }: { value: number | null }) {
  if (value === null) return <span className="muted">-</span>;
  const percent = Math.max(0, Math.min(1, value)) * 100;
  const level = value >= 0.7 ? "good" : value >= 0.35 ? "fair" : "poor";
  return (
    <span className={`confidence confidence-${level}`}>
      <span className="confidence-track">
        <span className="confidence-fill" style={{ width: `${percent}%` }} />
      </span>
      <span className="mono">{percent.toFixed(0)}%</span>
    </span>
  );
}

export function SyncPanel({ timeline }: { timeline: Timeline }) {
  if (timeline.mode !== "sync") return null;
  const pairs = collectPairs(timeline);
  const fps = timeline.fps || 25;

  return (
    <details className="card">
      <summary className="card-head collapsible-head">
        <h2>Waveform matches</h2>
        <span className="muted">{pairs.length} pair(s)</span>
      </summary>
      <div className="collapsible-body">
        <table className="sync-table">
          <thead>
            <tr>
              <th>Camera</th>
              <th>Recorder</th>
              <th className="col-num">Offset</th>
              <th>Confidence</th>
              <th className="col-num">Residual</th>
            </tr>
          </thead>
          <tbody>
            {pairs.map((pair) => {
              const offset =
                pair.video && pair.audio ? pairOffsetSeconds(pair.audio, pair.video, fps) : null;
              return (
                <tr key={pair.group}>
                  <td className="mono" title={pair.video?.path}>
                    {pair.video?.name ?? "-"}
                  </td>
                  <td className="mono" title={pair.audio?.path}>
                    {pair.audio?.name ?? <span className="muted">no match</span>}
                  </td>
                  <td className="col-num mono">
                    {offset === null ? "-" : `${offset >= 0 ? "+" : ""}${offset.toFixed(3)}s`}
                  </td>
                  <td>
                    <Confidence value={pair.audio?.confidence ?? null} />
                  </td>
                  <td className="col-num mono">
                    {pair.audio && Math.abs(pair.audio.residual_ms) >= 0.05
                      ? `${pair.audio.residual_ms > 0 ? "+" : ""}${pair.audio.residual_ms.toFixed(1)}ms`
                      : "-"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="hint">
          Offset is how far into the recorder the camera clip begins. A positive value means the recorder
          started earlier, so its head was trimmed.
        </p>
      </div>
    </details>
  );
}
