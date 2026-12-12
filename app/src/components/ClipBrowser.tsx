import { useEffect, useMemo, useRef, useState } from "react";
import { api, formatDuration } from "../api";
import type { MediaItem, PreviewData } from "../types";

export type ClipView = "list" | "tiles";

interface ClipBrowserProps {
  items: MediaItem[];
  excluded: Set<string>;
  view: ClipView;
  onToggle: (path: string) => void;
  onToggleAll: (include: boolean) => void;
}

function captureLabel(item: MediaItem): string {
  if (!item.creation_time) return "unknown";
  const date = new Date(item.creation_time);
  if (Number.isNaN(date.getTime())) return item.creation_time;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function clipClasses(item: MediaItem, excluded: Set<string>): string {
  return [
    item.error ? "row-broken" : "",
    item.timestamp_source === "mtime" ? "row-mtime" : "",
    excluded.has(item.path) ? "row-excluded" : "",
  ]
    .filter(Boolean)
    .join(" ");
}

function Unreadable({ items }: { items: MediaItem[] }) {
  if (items.length === 0) return null;
  return (
    <div className="unreadable">
      <p>{items.length} file(s) could not be read and will be skipped:</p>
      <ul>
        {items.map((item) => (
          <li key={item.path}>
            <span className="mono">{item.name}</span> - {item.error}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ListView({ items, excluded, onToggle, onToggleAll }: Omit<ClipBrowserProps, "view">) {
  const selectable = items.filter((item) => !item.error);
  const allIncluded = selectable.length > 0 && selectable.every((item) => !excluded.has(item.path));
  const someIncluded = selectable.some((item) => !excluded.has(item.path));

  return (
    <div className="table-wrap">
      <table className="clip-table">
        <thead>
          <tr>
            <th className="col-check">
              <input
                type="checkbox"
                checked={allIncluded}
                disabled={selectable.length === 0}
                ref={(node) => {
                  if (node) node.indeterminate = !allIncluded && someIncluded;
                }}
                onChange={() => onToggleAll(!allIncluded)}
                aria-label={allIncluded ? "Exclude all clips" : "Include all clips"}
                title={allIncluded ? "Exclude all" : "Include all"}
              />
            </th>
            <th className="col-order">#</th>
            <th>Captured</th>
            <th className="col-kind">Kind</th>
            <th className="col-num">Length</th>
            <th className="col-num">Rate</th>
            <th className="col-num">Size</th>
            <th>File</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item, index) => (
            <tr key={item.path} className={clipClasses(item, excluded)}>
              <td className="col-check">
                <input
                  type="checkbox"
                  checked={!item.error && !excluded.has(item.path)}
                  disabled={Boolean(item.error)}
                  onChange={() => onToggle(item.path)}
                  aria-label={`Include ${item.name}`}
                />
              </td>
              <td className="col-order">{index + 1}</td>
              <td>
                <span className="mono">{captureLabel(item)}</span>
                {item.timestamp_source === "mtime" && (
                  <span
                    className="badge badge-warn"
                    title="No capture timestamp in the file. Ordering uses the file's modified time - check this clip."
                  >
                    mtime
                  </span>
                )}
              </td>
              <td>
                <span className={`pill pill-${item.kind}`}>{item.kind}</span>
              </td>
              <td className="col-num mono">{formatDuration(item.duration)}</td>
              <td className="col-num mono">{item.fps ? `${item.fps.toFixed(2)}` : "-"}</td>
              <td className="col-num mono">{(item.size_bytes / 1024 / 1024).toFixed(0)} MB</td>
              <td className="col-name" title={item.path}>
                {item.name}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {items.length === 0 && <p className="empty">No media found in this folder.</p>}
      <Unreadable items={items.filter((item) => item.error)} />
    </div>
  );
}

type PreviewState = { status: "loading" | "ready" | "error"; data?: PreviewData };

function usePreviews(items: MediaItem[], enabled: boolean): Map<string, PreviewState> {
  const [previews, setPreviews] = useState<Map<string, PreviewState>>(new Map());
  const previewsRef = useRef(previews);
  previewsRef.current = previews;

  const key = useMemo(
    () => items.filter((item) => !item.error).map((item) => item.path).join("\n"),
    [items],
  );

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const wanted = items.filter((item) => !item.error);

    setPreviews((current) => {
      const next = new Map<string, PreviewState>();
      for (const item of wanted) {
        const existing = current.get(item.path);
        if (existing) next.set(item.path, existing);
      }
      return next;
    });

    const queue = wanted.filter((item) => !previewsRef.current.has(item.path));
    let index = 0;

    const runNext = async () => {
      while (!cancelled) {
        const current = index;
        index += 1;
        if (current >= queue.length) return;
        const item = queue[current];
        setPreviews((prev) => {
          if (prev.has(item.path)) return prev;
          const next = new Map(prev);
          next.set(item.path, { status: "loading" });
          return next;
        });
        try {
          const response = await api.preview(item.path);
          if (cancelled) return;
          setPreviews((prev) => {
            const next = new Map(prev);
            if (response.ok && response.data) {
              next.set(item.path, { status: "ready", data: response.data });
            } else {
              next.set(item.path, { status: "error" });
            }
            return next;
          });
        } catch {
          if (cancelled) return;
          setPreviews((prev) => {
            const next = new Map(prev);
            next.set(item.path, { status: "error" });
            return next;
          });
        }
      }
    };

    // A small amount of parallelism keeps the UI responsive without spawning too
    // many ffmpeg processes at once.
    const workers = Array.from({ length: Math.min(2, queue.length) }, () => runNext());
    void Promise.all(workers);

    return () => {
      cancelled = true;
    };
  }, [enabled, key, items]);

  return previews;
}

export function Waveform({ peaks }: { peaks: number[] }) {
  const width = Math.max(peaks.length, 1);
  const height = 56;
  const mid = height / 2;
  const barWidth = width / peaks.length;
  return (
    <svg
      className="clip-waveform"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      aria-hidden
    >
      <line className="clip-waveform-mid" x1="0" y1={mid} x2={width} y2={mid} />
      {peaks.map((peak, index) => {
        const value = Math.max(0.02, Math.min(1, peak));
        const barHeight = value * (height * 0.42);
        const x = index * barWidth + barWidth * 0.18;
        const w = Math.max(0.6, barWidth * 0.64);
        return (
          <rect
            key={index}
            className="clip-waveform-bar"
            x={x}
            y={mid - barHeight}
            width={w}
            height={barHeight * 2}
            rx={Math.min(w, 1.2)}
          />
        );
      })}
    </svg>
  );
}

function TilesView({ items, excluded, onToggle }: Omit<ClipBrowserProps, "view" | "onToggleAll">) {
  const previews = usePreviews(items, true);

  return (
    <>
      <div className="clip-grid">
        {items.map((item) => {
          const off = excluded.has(item.path);
          const preview = previews.get(item.path);
          const thumb = preview?.data?.thumbnail;
          const waveform =
            preview?.data?.waveform && preview.data.waveform.length > 0
              ? preview.data.waveform
              : null;

          return (
            <article
              key={item.path}
              className={[
                "clip-tile",
                `clip-tile-${item.kind}`,
                off ? "clip-tile-off" : "",
                item.error ? "clip-tile-broken" : "",
              ]
                .filter(Boolean)
                .join(" ")}
            >
              <div className={`clip-tile-thumb clip-tile-thumb-${item.kind}`}>
                <input
                  className="clip-tile-check"
                  type="checkbox"
                  checked={!item.error && !off}
                  disabled={Boolean(item.error)}
                  onChange={() => onToggle(item.path)}
                  aria-label={`Include ${item.name}`}
                />
                <span className="clip-tile-kind">{item.kind}</span>

                {item.kind === "video" && thumb ? (
                  <>
                    <img className="clip-tile-image" src={thumb} alt="" loading="lazy" />
                    {waveform && (
                      <div className="clip-tile-video-wave">
                        <Waveform peaks={waveform} />
                      </div>
                    )}
                  </>
                ) : item.kind === "video" ? (
                  <svg className="clip-tile-glyph" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
                    <path d="M8 5v14l11-7z" />
                  </svg>
                ) : waveform ? (
                  <Waveform peaks={waveform} />
                ) : (
                  <svg className="clip-tile-glyph" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
                    <path d="M4 9h2v6H4zM8 5h2v14H8zM12 8h2v8h-2zM16 4h2v16h-2zM20 10h2v4h-2z" />
                  </svg>
                )}

                {preview?.status === "loading" && !thumb && !waveform && !item.error && (
                  <span className="clip-tile-loading" aria-hidden />
                )}

                <span className="clip-tile-duration mono">{formatDuration(item.duration)}</span>
                {off && <span className="clip-tile-off-label">Excluded</span>}
              </div>
              <div className="clip-tile-body">
                <span className="clip-tile-name" title={item.path}>
                  {item.name}
                </span>
                <span className="clip-tile-line mono">{captureLabel(item)}</span>
                <span className="clip-tile-line">
                  {item.fps ? `${item.fps.toFixed(2)} fps · ` : ""}
                  {item.width > 0 ? `${item.width}x${item.height} · ` : ""}
                  {(item.size_bytes / 1024 / 1024).toFixed(0)} MB
                </span>
                {item.timestamp_source === "mtime" && (
                  <span className="badge badge-warn" title="Ordered by file modified time">
                    mtime
                  </span>
                )}
                {item.error && (
                  <span className="clip-tile-error" title={item.error}>
                    {item.error}
                  </span>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {items.length === 0 && <p className="empty">No media found in this folder.</p>}
      <Unreadable items={items.filter((item) => item.error)} />
    </>
  );
}

export function ClipBrowser(props: ClipBrowserProps) {
  if (props.view === "tiles") {
    return (
      <TilesView
        items={props.items}
        excluded={props.excluded}
        onToggle={props.onToggle}
      />
    );
  }
  return (
    <ListView
      items={props.items}
      excluded={props.excluded}
      onToggle={props.onToggle}
      onToggleAll={props.onToggleAll}
    />
  );
}
