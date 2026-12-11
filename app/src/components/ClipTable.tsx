import { formatDuration } from "../api";
import type { MediaItem } from "../types";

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

export function ClipTable({ items }: { items: MediaItem[] }) {
  const unreadable = items.filter((item) => item.error);

  return (
    <div className="table-wrap">
      <table className="clip-table">
        <thead>
          <tr>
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
            <tr
              key={item.path}
              className={[item.error ? "row-broken" : "", item.timestamp_source === "mtime" ? "row-mtime" : ""]
                .filter(Boolean)
                .join(" ")}
            >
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

      {unreadable.length > 0 && (
        <div className="unreadable">
          <p>{unreadable.length} file(s) could not be read and will be skipped:</p>
          <ul>
            {unreadable.map((item) => (
              <li key={item.path}>
                <span className="mono">{item.name}</span> - {item.error}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
