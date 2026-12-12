export type TimestampSource = "metadata" | "mtime" | "none";

export interface MediaItem {
  path: string;
  name: string;
  kind: "video" | "audio";
  duration: number;
  fps: number | null;
  width: number;
  height: number;
  vcodec: string | null;
  acodec: string | null;
  sample_rate: number | null;
  channels: number | null;
  creation_time: string | null;
  timestamp_source: TimestampSource;
  timestamp_raw: string | null;
  size_bytes: number;
  mtime: string | null;
  container: string;
  error: string | null;
  start_epoch: number | null;
}

export interface Clip {
  id: string;
  kind: "video" | "audio";
  path: string;
  name: string;
  record_in: number;
  source_in: number;
  duration: number;
  media_duration: number;
  group: string | null;
  confidence: number | null;
  residual_ms: number;
  note: string;
  src_enable: "all" | "video" | "audio";
  media_width: number;
  media_height: number;
  media_fps_num: number;
  media_fps_den: number;
  channels: number;
  has_audio: boolean;
}

export interface Track {
  kind: "video" | "audio";
  name: string;
  index: number;
  clips: Clip[];
}

export interface Timeline {
  name: string;
  fps_num: number;
  fps_den: number;
  fps: number;
  width: number;
  height: number;
  sample_rate: number;
  mode: "sort" | "sync";
  source_dir: string;
  tracks: Track[];
  warnings: string[];
  created: string;
  duration_frames: number;
  duration_seconds: number;
}

export interface BuildPayload {
  timeline: Timeline;
  timeline_json: string;
  files: Record<string, string>;
  report: string;
  warnings: string[];
}

export interface EngineResult<T> {
  ok: boolean;
  code: number;
  data: T | null;
  stdout: string;
  stderr: string;
  error?: string;
}

export interface BuildOptions {
  dir: string;
  out: string;
  mode: "sort" | "sync";
  layout: "sequential" | "absolute";
  gapCap: number;
  maxOffset: number;
  pairWindow: number;
  reuseAudio: boolean | null;
  drift: boolean;
  fps: string;
  formats: string[];
  name: string;
  exclude: string[];
}

export interface PreviewData {
  path: string;
  kind: "video" | "audio";
  thumbnail?: string;
  thumbnail_error?: string;
  waveform?: number[] | null;
  duration?: number;
}

export interface AppInfo {
  repoRoot: string;
  engineCommand: string;
  packaged: boolean;
  platform: string;
}

export type Theme = "light" | "dark";

export interface SyncFlowProjectData {
  version: 1;
  folder: string | null;
  name: string;
  mode: "sort" | "sync";
  layout: "sequential" | "absolute";
  gapCap: number;
  maxOffset: number;
  pairWindow: number;
  reuseAudio: "auto" | "yes" | "no";
  drift: boolean;
  fps: string;
  formats: string[];
  excluded: string[];
  result: BuildPayload | null;
}

export interface SyncFlowApi {
  pickFolder(): Promise<string | null>;
  scan(dir: string): Promise<EngineResult<MediaItem[]>>;
  build(options: BuildOptions): Promise<EngineResult<BuildPayload>>;
  sync(payload: {
    reference: string;
    target: string;
    maxOffset?: number;
  }): Promise<EngineResult<unknown>>;
  importResolve(payload: {
    file: string;
    name?: string;
    project?: string;
    sameProject?: boolean;
    timelineJson?: string;
  }): Promise<EngineResult<unknown>>;
  preview(target: string): Promise<EngineResult<PreviewData>>;
  doctor(): Promise<EngineResult<unknown>>;
  reveal(target: string): Promise<boolean>;
  openFolder(target: string): Promise<string>;
  pathForFile(file: File): string;
  pathKind(target: string): Promise<"directory" | "file" | "missing">;
  setTheme(theme: Theme): Promise<boolean>;
  info(): Promise<AppInfo>;
  projectOpen(): Promise<{ path: string; data: SyncFlowProjectData } | null>;
  projectSave(payload: { path: string; data: SyncFlowProjectData }): Promise<string | null>;
  projectSaveAs(payload: { suggestedName?: string; data: SyncFlowProjectData }): Promise<string | null>;
  onMenuAction(handler: (payload: { action: string; payload?: unknown }) => void): () => void;
}

declare global {
  interface Window {
    syncflow: SyncFlowApi;
  }
}
