import type { EngineResult } from "./types";

export const api = window.syncflow;

export class EngineError extends Error {
  detail: string;
  constructor(message: string, detail = "") {
    super(message);
    this.name = "EngineError";
    this.detail = detail;
  }
}

/** Turn a failed engine result into a readable message. */
export function describeFailure(result: EngineResult<unknown>): string {
  if (result.error) return result.error;
  const stderr = (result.stderr || "").trim();
  if (stderr) {
    const lines = stderr
      .split(/\r?\n/)
      .map((l) => l.trimEnd())
      .filter((l) => l && !l.startsWith("SYNCFLOW_PROGRESS "));
    if (lines.length > 0) return lines.slice(-6).join("\n");
  }
  const stdout = (result.stdout || "").trim();
  if (stdout) {
    const lines = stdout.split(/\r?\n/).filter(Boolean);
    return lines.slice(-4).join("\n");
  }
  return `Engine exited with code ${result.code}.`;
}

export function unwrap<T>(result: EngineResult<T>): T {
  if (!result.ok || result.data === null) {
    throw new EngineError(describeFailure(result), result.stderr);
  }
  return result.data;
}

/** Frames -> seconds, using the timeline's rational rate. */
export function frameToSeconds(frames: number, fps: number): number {
  return frames / (fps || 25);
}

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

export function formatSeconds(seconds: number, digits = 2): string {
  return `${seconds.toFixed(digits)}s`;
}

/** Offset label for a sync pair, derived from the trimmed heads. */
export function pairOffsetSeconds(
  audio: { source_in: number },
  video: { source_in: number },
  fps: number,
): number {
  return (audio.source_in - video.source_in) / (fps || 25);
}

export function basename(filePath: string): string {
  const parts = filePath.split(/[\\/]/);
  return parts[parts.length - 1] || filePath;
}

export function joinPath(dir: string, name: string): string {
  const separator = dir.includes("\\") ? "\\" : "/";
  return dir.endsWith(separator) ? `${dir}${name}` : `${dir}${separator}${name}`;
}
