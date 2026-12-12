import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent as ReactDragEvent } from "react";
import { api, describeFailure, joinPath } from "./api";
import type { AppInfo, BuildOptions, BuildPayload, MediaItem, PreviewData, Theme } from "./types";
import { ClipBrowser, Waveform } from "./components/ClipBrowser";
import type { ClipView } from "./components/ClipBrowser";
import { TimelineBar } from "./components/TimelineBar";
import { SyncPanel } from "./components/SyncPanel";
import logoUrl from "./assets/syncflow-mark.png";
import "./styles.css";

type Tab = "clips" | "timeline";

function initialTheme(): Theme {
  try {
    const stored = localStorage.getItem("syncflow-theme");
    if (stored === "light" || stored === "dark" || stored === "system") return stored;
  } catch {}
  return "dark";
}

function resolvedTheme(theme: Theme): "light" | "dark" {
  if (theme === "system") return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  return theme;
}

function initialView(): ClipView {
  try {
    return localStorage.getItem("syncflow-view") === "tiles" ? "tiles" : "list";
  } catch {
    return "list";
  }
}

const FORMATS = [
  { id: "fcpxml", label: "FCPXML", hint: "Resolve: File > Import > Timeline" },
  { id: "premiere", label: "Premiere XML", hint: "Premiere: File > Import" },
  { id: "edl", label: "EDL", hint: "Universal cut-list fallback" },
];

export default function App() {
  const [folder, setFolder] = useState<string | null>(null);
  const [items, setItems] = useState<MediaItem[] | null>(null);
  const [result, setResult] = useState<BuildPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"scan" | "build" | null>(null);
  const [progress, setProgress] = useState<{ op: string; percent: number; stage: string } | null>(null);
  const [tab, setTab] = useState<Tab>("clips");
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [diagnostics, setDiagnostics] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [view, setView] = useState<ClipView>(initialView);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [resolving, setResolving] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [resolveOpen, setResolveOpen] = useState(false);
  const [resolveMode, setResolveMode] = useState<"new" | "current">("new");
  const [resolveName, setResolveName] = useState("");
  const [projectPath, setProjectPath] = useState<string | null>(null);
  const [aboutOpen, setAboutOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [droppedPaths, setDroppedPaths] = useState<{ path: string; kind: "file" | "directory" | "unknown" }[]>([]);
  const [droppedPreviews, setDroppedPreviews] = useState<Map<string, { status: "loading" | "ready" | "error"; data?: PreviewData }>>(new Map());
  const droppedPreviewsRef = useRef(droppedPreviews);
  droppedPreviewsRef.current = droppedPreviews;
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const [fileMenuOpen, setFileMenuOpen] = useState(false);

  const [mode, setMode] = useState<"sort" | "sync">("sort");
  const [layout, setLayout] = useState<"sequential" | "absolute">("sequential");
  const [gapCap, setGapCap] = useState(5);
  const [maxOffset, setMaxOffset] = useState(300);
  const [pairWindow, setPairWindow] = useState(3600);
  const [reuseAudio, setReuseAudio] = useState<"auto" | "yes" | "no">("auto");
  const [drift, setDrift] = useState(false);
  const [fps, setFps] = useState("auto");
  const [formats, setFormats] = useState<string[]>(["fcpxml", "premiere", "edl"]);
  const [name, setName] = useState("");

  useEffect(() => {
    api.info().then(setInfo).catch(() => undefined);
  }, []);

  useEffect(() => {
    const apply = () => {
      const actual = resolvedTheme(theme);
      document.documentElement.dataset.theme = actual;
      document.documentElement.style.colorScheme = actual;
    };
    apply();
    try { localStorage.setItem("syncflow-theme", theme); } catch {}
    void api.setTheme(theme);
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => apply();
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [theme]);

  useEffect(() => {
    try {
      localStorage.setItem("syncflow-view", view);
    } catch {
      /* storage may be unavailable */
    }
  }, [view]);

  useEffect(() => {
    if (!resolveOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !resolving) setResolveOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [resolveOpen, resolving]);

  useEffect(() => {
    if (!api.onProgress) return;
    return api.onProgress((p) => {
      setProgress({
        op: String(p.op || ""),
        percent: Math.max(0, Math.min(100, Number(p.percent) || 0)),
        stage: String(p.stage || ""),
      });
    });
  }, []);

  const outDir = folder ? joinPath(folder, "_syncflow") : null;

  const droppedPathsKey = useMemo(
    () => droppedPaths.map((d) => `${d.kind}:${d.path}`).join("\n"),
    [droppedPaths],
  );

  useEffect(() => {
    if (!importOpen) return;
    let cancelled = false;
    const wanted = droppedPaths.filter((d) => d.kind !== "directory");
    const queue = wanted.filter((d) => !droppedPreviewsRef.current.has(d.path));
    if (queue.length === 0) return;
    setDroppedPreviews((prev) => {
      const next = new Map(prev);
      let changed = false;
      for (const item of queue) {
        if (!next.has(item.path)) {
          next.set(item.path, { status: "loading" });
          changed = true;
        }
      }
      return changed ? next : prev;
    });
    void (async () => {
      for (const item of queue) {
        if (cancelled) return;
        try {
          const res = await api.preview(item.path);
          if (cancelled) return;
          setDroppedPreviews((prev) => {
            const next = new Map(prev);
            next.set(item.path, res.ok && res.data ? { status: "ready", data: res.data } : { status: "error" });
            return next;
          });
        } catch {
          if (cancelled) return;
          setDroppedPreviews((prev) => {
            const next = new Map(prev);
            next.set(item.path, { status: "error" });
            return next;
          });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [importOpen, droppedPathsKey, droppedPaths]);

  const folderLabel = useMemo(() => {
    if (!folder) return "Import / drag and drop .......";
    const parts = folder.split(/[\\/]/).filter(Boolean);
    return parts.length <= 2 ? folder : `â€¦\\${parts.slice(-2).join("\\")}`;
  }, [folder]);

  const scanFolder = useCallback(async (dir: string, onlyPaths?: string[] | null, merge = false) => {
    setBusy("scan");
    setProgress({ op: "scan", percent: 0, stage: "Starting scan..." });
    setError(null);
    setNotice(null);
    if (!merge) {
      setResult(null);
      setExcluded(new Set());
    }
    setResolveOpen(false);
    try {
      const response = await api.scan(dir);
      if (response.ok && response.data) {
        const allowed = onlyPaths && onlyPaths.length > 0 ? new Set(onlyPaths.map((p) => p.toLowerCase())) : null;
        const data = allowed
          ? response.data.filter((item) => allowed.has(item.path.toLowerCase()))
          : response.data;
        setItems((prev) => {
          if (!merge || !prev) return data;
          const seen = new Set(prev.map((i) => i.path.toLowerCase()));
          const added = data.filter((i) => !seen.has(i.path.toLowerCase()));
          if (added.length === 0) return prev;
          return [...prev, ...added];
        });
        setTab("clips");
        if (allowed && data.length === 0) {
          setNotice("No supported media files were found in the dropped selection.");
        } else if (merge) {
          setNotice((prevNotice) => prevNotice); // keep any skip notice
        }
      } else {
        if (!merge) setItems([]);
        const msg = describeFailure(response);
        if (onlyPaths && onlyPaths.length > 0 && /no media found/i.test(msg)) {
          setError("The dropped file(s) are not supported media files (or they are in an unsupported folder). Drop video/audio files to import them.");
        } else {
          setError(msg);
        }
      }
    } catch (err) {
      if (!merge) setItems([]);
      setError(String(err));
    } finally {
      setBusy(null);
      setProgress(null);
    }
  }, []);

  // Deep link support: index.html?folder=C:\shoot opens and scans that folder.
  useEffect(() => {
    const initial = new URLSearchParams(window.location.search).get("folder");
    if (!initial) return;
    setFolder(initial);
    void scanFolder(initial);
  }, [scanFolder]);

  const saveProject = useCallback(async (saveAs: boolean) => {
    if (!result?.files?.fcpxml && !result?.files?.premiere) {
      setError("Build a timeline first, then save a Resolve/Premiere timeline file.");
      return;
    }
    const base = (name.trim() || result.timeline.name || "timeline").replace(/[\\/:*?"<>|]+/g, "-");
    const sourcePath = result.files.fcpxml || result.files.premiere || "";
    const saved = !saveAs && projectPath
      ? await api.projectSaveExport({ path: projectPath, sourcePath })
      : await api.projectSaveExportAs({
          suggestedName: `${base}.fcpxml`,
          fcpxmlPath: result.files.fcpxml,
          premierePath: result.files.premiere,
          sourcePath,
        });
    if (saved) {
      setProjectPath(saved);
      setNotice(`Timeline saved: ${saved}`);
      // Open in default app (Resolve/Premiere) when associated.
      await api.openFolder(saved);
    }
  }, [result, projectPath, name]);

  const openProject = useCallback(async () => {
    const opened = await api.projectOpen();
    if (!opened) return;
    setNotice(`Opened: ${opened.path}`);
  }, []);

  const chooseFolder = useCallback(async () => {
    const dir = await api.pickFolder();
    if (!dir) return;
    setFolder((prev) => prev ?? dir);
    setName("");
    await scanFolder(dir, null, true);
  }, [scanFolder]);

  const addDroppedFiles = useCallback((fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const paths: string[] = [];
    for (let i = 0; i < fileList.length; i++) {
      const p = api.pathForFile(fileList[i]);
      if (p) paths.push(p);
    }
    if (paths.length === 0) return;

    const alreadyImported = new Set((itemsRef.current ?? []).map((i) => i.path));
    const fresh = paths.filter((p) => !alreadyImported.has(p));
    const skipped = paths.length - fresh.length;
    if (fresh.length === 0) {
      setNotice("Those files are already imported.");
      return;
    }
    if (skipped > 0) {
      setNotice(`${skipped} file${skipped === 1 ? "" : "s"} already imported (skipped).`);
    }

    setDroppedPaths((prev) => {
      const next = [...prev];
      for (const p of fresh) {
        if (!next.some((x) => x.path === p)) next.push({ path: p, kind: "unknown" });
      }
      return next;
    });
    setImportOpen(true);
    // Resolve kinds asynchronously for nicer tiles.
    void (async () => {
      const resolved = await Promise.all(
        fresh.map(async (p) => {
          try {
            const k = await api.pathKind(p);
            return { path: p, kind: (k === "directory" ? "directory" : "file") as "file" | "directory" };
          } catch {
            return { path: p, kind: "file" as const };
          }
        }),
      );
      setDroppedPaths((prev) =>
        prev.map((item) => {
          const r = resolved.find((x) => x.path === item.path);
          return r ? { ...item, kind: r.kind } : item;
        }),
      );
    })();
  }, []);

  const onDrop = useCallback(
    async (event: ReactDragEvent) => {
      event.preventDefault();
      setDragging(false);
      addDroppedFiles(event.dataTransfer.files);
    },
    [addDroppedFiles],
  );

  const importDropped = useCallback(async () => {
    if (droppedPaths.length === 0) return;

    // Resolve kinds.
    const resolved: { path: string; kind: "file" | "directory" }[] = [];
    for (const item of droppedPaths) {
      const kind = item.kind !== "unknown" ? item.kind : await api.pathKind(item.path);
      resolved.push({ path: item.path, kind: kind === "directory" ? "directory" : "file" });
    }

    const droppedDirs = resolved.filter((r) => r.kind === "directory");
    const droppedFiles = resolved.filter((r) => r.kind === "file");

    setImportOpen(false);
    setDroppedPaths([]);
    setDroppedPreviews(new Map());
    setName("");

    // If a folder was dropped, scan that folder and add its clips.
    if (droppedDirs.length > 0) {
      const dir = droppedDirs[0].path;
      setFolder((prev) => prev ?? dir);
      await scanFolder(dir, null, true);
      return;
    }

    // Files only: scan their parent folder(s) but import only the dropped files.
    if (droppedFiles.length === 0) return;
    const byParent = new Map<string, string[]>();
    for (const f of droppedFiles) {
      const parent = f.path.replace(/[\\/][^\\/]*$/, "");
      if (!parent) continue;
      const arr = byParent.get(parent) ?? [];
      arr.push(f.path);
      byParent.set(parent, arr);
    }
    const parents = Array.from(byParent.keys());
    if (parents.length === 0) return;

    if (parents.length === 1) {
      const parent = parents[0];
      setFolder((prev) => prev ?? parent);
      await scanFolder(parent, byParent.get(parent) ?? [], true);
      return;
    }

    // Multiple parent folders: scan each and merge.
    setBusy("scan");
    setProgress({ op: "scan", percent: 0, stage: "Scanning dropped files..." });
    setError(null);
    setNotice(null);
    setResult(null);
    setExcluded(new Set());
    setResolveOpen(false);
    try {
      const merged: MediaItem[] = [];
      for (const parent of parents) {
        const response = await api.scan(parent);
        if (response.ok && response.data) {
          const allowed = new Set((byParent.get(parent) ?? []).map((p) => p.toLowerCase()));
          merged.push(...response.data.filter((item) => allowed.has(item.path.toLowerCase())));
        }
      }
      setFolder((prev) => prev ?? parents[0]);
      setItems((prev) => {
        const base = prev ?? [];
        const seen = new Set(base.map((i) => i.path.toLowerCase()));
        const added = merged.filter((i) => !seen.has(i.path.toLowerCase()));
        return [...base, ...added];
      });
      setTab("clips");
      if (merged.length === 0) setNotice("No supported media files were found in the dropped selection.");
    } catch (err) {
      setItems([]);
      setError(String(err));
    } finally {
      setBusy(null);
      setProgress(null);
    }
  }, [droppedPaths, scanFolder]);

  const clearImported = useCallback(() => {
    setFolder(null);
    setItems(null);
    setExcluded(new Set());
    setResult(null);
    setError(null);
    setNotice(null);
    setProjectPath(null);
    setName("");
    setResolveOpen(false);
    setImportOpen(false);
    setDroppedPaths([]);
    setDroppedPreviews(new Map());
    setTab("clips");
  }, []);

  const build = useCallback(async () => {
    if (!folder || formats.length === 0) return;
    const options: BuildOptions = {
      dir: folder,
      out: joinPath(folder, "_syncflow"),
      mode,
      layout,
      gapCap,
      maxOffset,
      pairWindow,
      reuseAudio: reuseAudio === "auto" ? null : reuseAudio === "yes",
      drift,
      fps,
      formats,
      name: name.trim(),
      exclude: [...excluded],
    };
    setBusy("build");
    setProgress({ op: "build", percent: 0, stage: "Starting build..." });
    setError(null);
    setNotice(null);
    try {
      const response = await api.build(options);
      if (response.ok && response.data) {
        setResult(response.data);
        setTab("timeline");
      } else {
        setError(describeFailure(response));
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(null);
      setProgress(null);
    }
  }, [folder, mode, layout, gapCap, maxOffset, pairWindow, reuseAudio, drift, fps, formats, name, excluded]);

  const openResolveSheet = useCallback(() => {
    if (!result?.files?.fcpxml) return;
    setResolveName(result.timeline.name || "SyncFlow");
    setResolveMode("new");
    setError(null);
    setResolveOpen(true);
  }, [result]);

  const sendToResolve = useCallback(async () => {
    const file = result?.files?.fcpxml;
    if (!file || resolving) return;
    const name = resolveName.trim() || result?.timeline.name || "SyncFlow";
    setError(null);
    setNotice(
      resolveMode === "new"
        ? `Starting DaVinci Resolve and creating the project "${name}"...`
        : `Adding a new timeline to the open DaVinci Resolve project...`,
    );
    setResolving(true);
    setProgress({ op: "export", percent: 0, stage: "Starting Resolve export..." });
    try {
      const response = await api.importResolve(
        resolveMode === "new"
          ? { file, name, project: name, timelineJson: result.timeline_json }
          : { file, name, sameProject: true, timelineJson: result.timeline_json },
      );
      if (response.ok) {
        setResolveOpen(false);
        setNotice(
          resolveMode === "new"
            ? "Created a new DaVinci Resolve project and imported the timeline."
            : "Added a new timeline to the open DaVinci Resolve project.",
        );
      } else {
        setNotice(null);
        setError(describeFailure(response));
      }
    } catch (err) {
      setNotice(null);
      setError(String(err));
    } finally {
      setResolving(false);
      setProgress(null);
    }
  }, [result, resolving, resolveMode, resolveName]);

  const checkSetup = useCallback(async () => {
    setDiagnostics("Checking engine...");
    const response = await api.doctor();
    setDiagnostics((response.stdout || response.stderr || "no output").trim());
  }, []);

  useEffect(() => {
    return api.onMenuAction(({ action }) => {
      if (action === "import") void chooseFolder();
      if (action === "export-resolve") {
        if (result?.files?.fcpxml) openResolveSheet();
        else setError("Build a timeline first, then export to DaVinci Resolve.");
      }
      if (action === "export-premiere") {
        const file = result?.files?.premiere;
        if (file) {
          void api.reveal(file);
          setNotice("Premiere XML is ready. In Premiere Pro: File > Import, then select the XML file.");
        } else {
          setError("Build a timeline first with Premiere XML output enabled.");
        }
      }
      if (action === "save-project") void saveProject(false);
      if (action === "save-project-as") void saveProject(true);
      if (action === "about") setAboutOpen(true);
    });
  }, [chooseFolder, openResolveSheet, result, saveProject]);

  const includedWorking = useMemo(
    () => (items ?? []).filter((item) => !item.error && !excluded.has(item.path)),
    [items, excluded],
  );

  const summary = useMemo(() => {
    const list = items ?? [];
    const working = list.filter((item) => !item.error);
    return {
      total: list.length,
      selectable: working.length,
      included: includedWorking.length,
      videos: working.filter((item) => item.kind === "video").length,
      audios: working.filter((item) => item.kind === "audio").length,
      includedVideos: includedWorking.filter((item) => item.kind === "video").length,
      mtime: working.filter((item) => item.timestamp_source === "mtime").length,
      broken: list.filter((item) => item.error).length,
    };
  }, [items, includedWorking]);

  const toggleFormat = (id: string) => {
    setFormats((current) =>
      current.includes(id) ? current.filter((entry) => entry !== id) : [...current, id],
    );
  };

  const toggleClip = useCallback((path: string) => {
    setExcluded((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }, []);

  const setAllClips = useCallback(
    (include: boolean) => {
      setExcluded(
        include
          ? new Set()
          : new Set((items ?? []).filter((item) => !item.error).map((item) => item.path)),
      );
    },
    [items],
  );

  const setClipsByKind = useCallback(
    (kind: "video" | "audio", include: boolean) => {
      const paths = (items ?? [])
        .filter((item) => !item.error && item.kind === kind)
        .map((item) => item.path);
      setExcluded((current) => {
        const next = new Set(current);
        for (const path of paths) {
          if (include) next.delete(path);
          else next.add(path);
        }
        return next;
      });
    },
    [items],
  );

  const canBuild =
    Boolean(folder) &&
    formats.length > 0 &&
    busy === null &&
    includedWorking.length > 0 &&
    (mode === "sort" || summary.includedVideos > 0);

  return (
    <div
      className={`app${dragging ? " app-dragging" : ""}`}
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      onClick={() => setFileMenuOpen(false)}
    >
      <div className="titlebar">
        <div className="titlebar-left">
          <img className="titlebar-logo" src={logoUrl} alt="" />
          <span className="titlebar-name">SyncFlow</span>
          <div className="titlebar-menus">
            <div className="menu-wrap">
              <button
                type="button"
                className={`titlebar-menu-btn${fileMenuOpen ? " active" : ""}`}
                onClick={(e) => { e.stopPropagation(); setFileMenuOpen((v) => !v); }}
              >
                File
              </button>
              {fileMenuOpen && (
                <div className="menu-pop" onClick={(e) => e.stopPropagation()}>
                  <button type="button" onClick={() => { setFileMenuOpen(false); void chooseFolder(); }}>Import...<span>Ctrl+O</span></button>
                  <div className="menu-sep" />
                  <button type="button" onClick={() => { setFileMenuOpen(false); if (result?.files?.fcpxml) openResolveSheet(); else setError("Build a timeline first, then export to DaVinci Resolve."); }}>Export to DaVinci Resolve...</button>
                  <button type="button" onClick={() => { setFileMenuOpen(false); const f = result?.files?.premiere; if (f) { void api.reveal(f); setNotice("Premiere XML is ready. In Premiere Pro: File > Import, then select the XML file."); } else { setError("Build a timeline first with Premiere XML output enabled."); } }}>Export to Premiere Pro...</button>
                  <div className="menu-sep" />
                  <button type="button" onClick={() => { setFileMenuOpen(false); void saveProject(false); }}>Save Timeline<span>Ctrl+S</span></button>
                  <button type="button" onClick={() => { setFileMenuOpen(false); void saveProject(true); }}>Save Timeline As...<span>Ctrl+Shift+S</span></button>
                </div>
              )}
            </div>
            <button type="button" className="titlebar-menu-btn" onClick={(e) => { e.stopPropagation(); setFileMenuOpen(false); setAboutOpen(true); }}>About</button>
          </div>
        </div>
        <div className="titlebar-drag" aria-hidden />
      </div>
      <div className="app-body">
      <aside className="sidebar">

        <button className="folder-pick" onClick={chooseFolder} type="button">
          <span className="folder-icon" aria-hidden>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
              <path d="M3.8 7.5a2 2 0 0 1 2-2h3.4l2 2h7a2 2 0 0 1 2 2v7.2a2 2 0 0 1-2 2h-12a2 2 0 0 1-2-2Z" />
              <path d="M3.8 10.2h16.4" />
            </svg>
          </span>
          <span className="folder-copy">
            <span className="folder-pick-label">Import</span>
            <span className="folder-pick-value" title={folder ?? undefined}>
              {folderLabel}
            </span>
          </span>
          <span className="folder-chevron" aria-hidden>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="m9 6 6 6-6 6" />
            </svg>
          </span>
        </button>

        <div className="group">
          <span className="group-title">Mode</span>
          <div className="segmented">
            <button
              type="button"
              className={mode === "sort" ? "active" : ""}
              onClick={() => setMode("sort")}
            >
              Sort by time
            </button>
            <button
              type="button"
              className={mode === "sync" ? "active" : ""}
              onClick={() => setMode("sync")}
            >
              Sync by waveform
            </button>
          </div>
          <p className="hint">
            {mode === "sort"
              ? "Lays video on V1 and audio on A1 in capture order."
              : "Pairs each camera with a recorder take and aligns it by audio."}
          </p>
        </div>

        {mode === "sort" ? (
          <div className="group">
            <span className="group-title">Layout</span>
            <div className="segmented">
              <button
                type="button"
                className={layout === "sequential" ? "active" : ""}
                onClick={() => setLayout("sequential")}
              >
                Butt-join
              </button>
              <button
                type="button"
                className={layout === "absolute" ? "active" : ""}
                onClick={() => setLayout("absolute")}
              >
                Keep gaps
              </button>
            </div>
            {layout === "absolute" && (
              <label className="field">
                <span>Max gap (s)</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={gapCap}
                  onChange={(event) => setGapCap(Number(event.target.value))}
                />
              </label>
            )}
          </div>
        ) : (
          <details className="group sidebar-group">
            <summary className="group-title">Sync</summary>
            <div className="group-body">
              <label className="field">
                <span>Search range (s)</span>
                <input
                  type="number"
                  min={5}
                  step={10}
                  value={maxOffset}
                  onChange={(event) => setMaxOffset(Number(event.target.value))}
                />
              </label>
              <label className="field">
                <span>Pair window (s)</span>
                <input
                  type="number"
                  min={0}
                  step={60}
                  value={pairWindow}
                  onChange={(event) => setPairWindow(Number(event.target.value))}
                />
              </label>
              <label className="field">
                <span>Reuse recorder</span>
                <select
                  value={reuseAudio}
                  onChange={(event) => setReuseAudio(event.target.value as "auto" | "yes" | "no")}
                >
                  <option value="auto">Auto</option>
                  <option value="yes">Yes - one take, many cameras</option>
                  <option value="no">No - one per clip</option>
                </select>
              </label>
              <label className="check">
                <input type="checkbox" checked={drift} onChange={(event) => setDrift(event.target.checked)} />
                <span>Measure clock drift (slower)</span>
              </label>
            </div>
          </details>
        )}

        <div className="group">
          <span className="group-title">Timeline</span>
          <label className="field">
            <span>Frame rate</span>
            <input
              type="text"
              value={fps}
              onChange={(event) => setFps(event.target.value)}
              placeholder="auto, 25, 29.97"
            />
          </label>
          <label className="field">
            <span>Name</span>
            <input
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="from folder name"
            />
          </label>
        </div>

        <details className="group sidebar-group">
          <summary className="group-title">Outputs</summary>
          <div className="group-body">
            {FORMATS.map((format) => (
              <label key={format.id} className="check check-format">
                <input
                  type="checkbox"
                  checked={formats.includes(format.id)}
                  onChange={() => toggleFormat(format.id)}
                />
                <span>
                  {format.label}
                  <em>{format.hint}</em>
                </span>
              </label>
            ))}
          </div>
        </details>

        <button className="build" type="button" onClick={build} disabled={!canBuild}>
          {busy === "build" ? "Building..." : "Build timeline"}
        </button>
        <button
          type="button"
          className="btn-secondary sidebar-clear sidebar-clear-below-build"
          onClick={clearImported}
          disabled={!folder && !items?.length && droppedPaths.length === 0}
          title="Clear imported files and reset"
        >
          Clear
        </button>
        {outDir && <p className="hint mono out-dir" title={outDir}>{outDir}</p>}

                <div className="sidebar-foot">
          <div className="sidebar-foot-left">
            <button type="button" className="link" onClick={checkSetup}>
              Check engine
            </button>
            {info && (
              <span className="mono muted" title={info.engineCommand}>
                {info.packaged ? "packaged" : "dev"} Â· {info.platform}
              </span>
            )}
          </div>
          <div className="theme-switch" aria-label="Theme">
            {(["system","dark","light"] as Theme[]).map((t) => (
              <button
                key={t}
                type="button"
                className={theme === t ? "active" : ""}
                onClick={() => setTheme(t)}
                title={t === "system" ? "System theme" : t === "dark" ? "Dark theme" : "Light theme"}
              >
                {t === "system" ? "System" : t === "dark" ? "Dark" : "Light"}
              </button>
            ))}
          </div>
        </div>
      </aside>

      <main className="content">
        <header className="topbar">
          <div className="tabs">
            {(["clips", "timeline"] as Tab[]).map((entry) => (
              <button
                key={entry}
                type="button"
                className={tab === entry ? "active" : ""}
                onClick={() => setTab(entry)}
                disabled={entry !== "clips" && !result}
              >
                {entry === "clips" ? "Clips" : "Timeline"}
              </button>
            ))}
          </div>
          <div className="topbar-right">
            <div className="summary">
              {items === null ? (
                <span className="muted">No folder selected</span>
              ) : (
                <>
                  <span>{summary.total} files</span>
                  <span className="dot" />
                  <span>{summary.included} of {summary.selectable} selected</span>
                  <span>{summary.videos} video</span>
                  <span>{summary.audios} audio</span>
                  {summary.mtime > 0 && <span className="warn-text">{summary.mtime} by mtime</span>}
                  {summary.broken > 0 && <span className="warn-text">{summary.broken} unreadable</span>}
                </>
              )}
            </div>
            
          </div>
        </header>

        {(error || notice) && (
          <div className={`banner ${error ? "banner-error" : "banner-ok"}`}>
            <div className="banner-text">
              <strong>{error ? "Engine error" : "Done"}</strong>
              <pre>{error ?? notice}</pre>
            </div>
            <button
              type="button"
              className="banner-close"
              onClick={() => (error ? setError(null) : setNotice(null))}
            >
              x
            </button>
          </div>
        )}

        {(busy || resolving) && (
          <div className="working progress-card">
            <div className="progress-top">
              <span>
                {progress?.stage ||
                  (busy === "scan"
                    ? "Scanning and probing media..."
                    : busy === "build"
                      ? mode === "sync"
                        ? "Decoding audio and matching waveforms..."
                        : "Building timeline..."
                      : "Sending to DaVinci Resolve...")}
              </span>
              <span className="mono">{Math.round(progress?.percent ?? 0)}%</span>
            </div>
            <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress?.percent ?? 0)}>
              <div className="progress-fill" style={{ width: `${Math.max(0, Math.min(100, progress?.percent ?? 0))}%` }} />
            </div>
          </div>
        )}

        <div className="panes">
          {tab === "clips" && items && (
            <div className="clips-toolbar">
              <div className="segmented view-switch" role="group" aria-label="Clip layout">
                <button
                  type="button"
                  className={view === "list" ? "active" : ""}
                  onClick={() => setView("list")}
                  title="List view"
                >
                  List
                </button>
                <button
                  type="button"
                  className={view === "tiles" ? "active" : ""}
                  onClick={() => setView("tiles")}
                  title="Tile view"
                >
                  Tiles
                </button>
              </div>
              <div className="selection-tools">
                <span className="muted">
                  {summary.included} of {summary.selectable} included
                </span>
                <button type="button" className="link" onClick={() => setAllClips(true)}>
                  Select all
                </button>
                <button type="button" className="link" onClick={() => setAllClips(false)}>
                  Select none
                </button>
                <button type="button" className="link" onClick={() => setClipsByKind("video", true)}>
                  Select video
                </button>
                <button type="button" className="link" onClick={() => setClipsByKind("audio", true)}>
                  Select audio
                </button>
              </div>
            </div>
          )}
          {tab === "clips" && items && (
            <ClipBrowser
              items={items}
              excluded={excluded}
              view={view}
              onToggle={toggleClip}
              onToggleAll={setAllClips}
            />
          )}
          {tab === "clips" && !items && (
            <div className="empty-state">
              <h2>Import / drag and drop media</h2>
              <p>
                SyncFlow reads each clip's capture timestamp, sorts it, and writes a timeline your
                editor can import. Nothing is moved, renamed, or re-encoded.
              </p>
            </div>
          )}

          {tab === "timeline" && result && (
            <div className="stack">
              <div className="card export-bar">
                <div className="card-head">
                  <div>
                    <h2>Timeline ready</h2>
                    <span className="muted">Export to your editor or save this timeline.</span>
                  </div>
                  <div className="actions" style={{ marginTop: 0 }}>
                    <button type="button" onClick={() => setExportOpen((v) => !v)}>
                      Export
                    </button>
                    <button type="button" className="secondary" onClick={() => void saveProject(false)}>
                      Save Timeline
                    </button>
                  </div>
                </div>
                {exportOpen && (
                  <div className="export-options">
                    <button
                      type="button"
                      className="export-option"
                      onClick={() => {
                        setExportOpen(false);
                        openResolveSheet();
                      }}
                      disabled={!result.files.fcpxml}
                    >
                      <strong>DaVinci Resolve</strong>
                      <span>Send timeline directly to Resolve (new timeline or current timeline).</span>
                    </button>
                    <button
                      type="button"
                      className="export-option"
                      onClick={() => {
                        setExportOpen(false);
                        const file = result.files.premiere;
                        if (file) {
                          void api.reveal(file);
                          setNotice("Premiere XML is ready. In Premiere Pro: File > Import, then select the XML file.");
                        } else {
                          setError("Premiere XML was not generated. Enable Premiere XML output and build again.");
                        }
                      }}
                      disabled={!result.files.premiere}
                    >
                      <strong>Premiere Pro</strong>
                      <span>Reveal Premiere XML for import (File &gt; Import in Premiere Pro).</span>
                    </button>
                  </div>
                )}
              </div>

              <TimelineBar timeline={result.timeline} />
              <SyncPanel timeline={result.timeline} />

              {result.warnings.length > 0 && (
                <div className="card warnings">
                  <div className="card-head">
                    <h2>Warnings</h2>
                  </div>
                  <ul>
                    {result.warnings.map((warning) => (
                      <li key={warning}>{warning}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="card">
                <div className="card-head">
                  <h2>Outputs</h2>
                  <button type="button" className="link" onClick={() => api.openFolder(outDir ?? "")}>
                    Open folder
                  </button>
                </div>
                <ul className="file-list">
                  {Object.entries(result.files).map(([format, file]) => (
                    <li key={format}>
                      <span className={`pill pill-${format}`}>{format}</span>
                      <span className="mono file-name" title={file}>
                        {file}
                      </span>
                      <button type="button" className="link" onClick={() => api.reveal(file)}>
                        Reveal
                      </button>
                    </li>
                  ))}
                  <li>
                    <span className="pill">json</span>
                    <span className="mono file-name" title={result.timeline_json}>
                      {result.timeline_json}
                    </span>
                    <button type="button" className="link" onClick={() => api.reveal(result.timeline_json)}>
                      Reveal
                    </button>
                  </li>
                  <li>
                    <span className="pill">csv</span>
                    <span className="mono file-name" title={result.report}>
                      {result.report}
                    </span>
                    <button type="button" className="link" onClick={() => api.reveal(result.report)}>
                      Reveal
                    </button>
                  </li>
                </ul>
                <div className="actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => api.reveal(result.files.fcpxml ?? result.report)}
                  >
                    Show FCPXML
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      const file = result.files.premiere;
                      if (file) void api.reveal(file);
                    }}
                    disabled={!result.files.premiere}
                  >
                    Show Premiere XML
                  </button>
                </div>
              </div>

              <details className="card">
                <summary>Harness / engine details</summary>
                {diagnostics ? (
                  <pre className="diagnostics">{diagnostics}</pre>
                ) : (
                  <p className="hint">Run "Check engine" in the sidebar to see what the engine finds.</p>
                )}
                {info && (
                  <ul className="file-list">
                    <li>
                      <span className="pill">root</span>
                      <span className="mono file-name">{info.repoRoot}</span>
                    </li>
                    <li>
                      <span className="pill">python</span>
                      <span className="mono file-name">{info.engineCommand}</span>
                    </li>
                  </ul>
                )}
              </details>
            </div>
          )}
        </div>
      </main>
      </div>

      {resolveOpen && (
        <div
          className="sheet-backdrop"
          onMouseDown={() => {
            if (!resolving) setResolveOpen(false);
          }}
        >
          <section
            className="sheet"
            role="dialog"
            aria-modal="true"
            aria-labelledby="resolve-sheet-title"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <button
              type="button"
              className="sheet-close"
              onClick={() => setResolveOpen(false)}
              disabled={resolving}
              aria-label="Close"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>

            <header className="sheet-head">
              <span className="sheet-icon" aria-hidden>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="2.5" y="5" width="19" height="14" rx="3" />
                  <path d="M2.5 9.5h19M8 5v14M16 5v14" />
                </svg>
              </span>
              <div>
                <h2 id="resolve-sheet-title">Send to DaVinci Resolve</h2>
                <p>Choose where the sorted timeline should land.</p>
              </div>
            </header>

            <div className="resolve-options" role="radiogroup" aria-label="Resolve destination">
              <label className={`resolve-option${resolveMode === "new" ? " active" : ""}`}>
                <input
                  type="radio"
                  name="resolve-mode"
                  value="new"
                  checked={resolveMode === "new"}
                  onChange={() => setResolveMode("new")}
                  disabled={resolving}
                />
                <span className="radio-dot" aria-hidden />
                <span className="resolve-option-copy">
                  <span className="resolve-option-title">New timeline</span>
                  <span className="resolve-option-hint">
                    Creates a new timeline and imports this sequence.
                  </span>
                </span>
                <span className="resolve-option-badge">Default</span>
              </label>

              <label className={`resolve-option${resolveMode === "current" ? " active" : ""}`}>
                <input
                  type="radio"
                  name="resolve-mode"
                  value="current"
                  checked={resolveMode === "current"}
                  onChange={() => setResolveMode("current")}
                  disabled={resolving}
                />
                <span className="radio-dot" aria-hidden />
                <span className="resolve-option-copy">
                  <span className="resolve-option-title">Current timeline</span>
                  <span className="resolve-option-hint">
                    Adds this as a timeline in the Resolve project that is already open.
                  </span>
                </span>
              </label>
            </div>

            <label className="sheet-field">
              <span>{resolveMode === "new" ? "Timeline name" : "Timeline name"}</span>
              <input
                type="text"
                value={resolveName}
                onChange={(event) => setResolveName(event.target.value)}
                placeholder={result?.timeline.name || "SyncFlow"}
                autoFocus
                disabled={resolving}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && resolveName.trim()) void sendToResolve();
                }}
              />
            </label>

            <p className="sheet-note">
              {resolveMode === "new"
                ? "Resolve is launched if it is closed. A new timeline is created for this export."
                : "The open project keeps its existing timelines. If the timeline name is taken, a date/time suffix is added."}
            </p>

            {resolving && (
              <div className="progress-card sheet-progress">
                <div className="progress-top">
                  <span>{progress?.stage || "Exporting to DaVinci Resolve..."}</span>
                  <span className="mono">{Math.round(progress?.percent ?? 0)}%</span>
                </div>
                <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress?.percent ?? 0)}>
                  <div className="progress-fill" style={{ width: `${Math.max(0, Math.min(100, progress?.percent ?? 0))}%` }} />
                </div>
              </div>
            )}

            <footer className="sheet-foot">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setResolveOpen(false)}
                disabled={resolving}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn-primary"
                onClick={sendToResolve}
                disabled={resolving || !resolveName.trim()}
              >
                {resolving ? "Sending..." : "Send to Resolve"}
              </button>
            </footer>
          </section>
        </div>
      )}

      {importOpen && (
        <div className="sheet-backdrop" onMouseDown={() => setImportOpen(false)}>
          <section className="sheet import-sheet" role="dialog" aria-modal="true" aria-labelledby="import-title" onMouseDown={(e) => e.stopPropagation()}>
            <button type="button" className="sheet-close" onClick={() => { setImportOpen(false); }} aria-label="Close">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
            <header className="sheet-head">
              <div>
                <h2 id="import-title">Import media</h2>
                <p>Drop folders or files here. You can add more before importing.</p>
              </div>
            </header>
            <div
              className={`import-dropzone ${droppedPaths.length > 0 ? "import-dropzone-has-items" : ""}`}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); }}
              onDrop={(e) => { e.preventDefault(); e.stopPropagation(); addDroppedFiles(e.dataTransfer.files); }}
            >
              {droppedPaths.length === 0 ? (
                <p className="muted">Drop files or folders here</p>
              ) : (
                <div className="import-grid clip-grid">
                  {droppedPaths.map((item) => {
                    const name = item.path.split(/[\\/]/).filter(Boolean).pop() ?? item.path;
                    const ext = name.includes(".") ? name.split(".").pop()?.toLowerCase() ?? "" : "";
                    const videoExt = new Set(["mp4","mov","mkv","avi","webm","m4v","mts","m2ts","mxf","mpg","mpeg","3gp"]);
                    const audioExt = new Set(["wav","mp3","aac","m4a","flac","ogg","aif","aiff","wma"]);
                    const mediaKind = item.kind === "directory" ? "folder" : videoExt.has(ext) ? "video" : audioExt.has(ext) ? "audio" : "file";
                    const preview = droppedPreviews.get(item.path);
                    const thumb = preview?.data?.thumbnail;
                    const waveform = preview?.data?.waveform && preview.data.waveform.length > 0 ? preview.data.waveform : null;
                    return (
                      <article key={item.path} className={`clip-tile clip-tile-${mediaKind === "video" ? "video" : "audio"} import-tile`}>
                        <div className={`clip-tile-thumb ${mediaKind === "video" ? "clip-tile-thumb-video" : "clip-tile-thumb-audio"}`}>
                          <span className="clip-tile-kind">{mediaKind}</span>

                          {mediaKind === "folder" ? (
                            <svg className="clip-tile-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                              <path d="M3.8 7.5a2 2 0 0 1 2-2h3.4l2 2h7a2 2 0 0 1 2 2v7.2a2 2 0 0 1-2 2h-12a2 2 0 0 1-2-2Z" />
                              <path d="M3.8 10.2h16.4" />
                            </svg>
                          ) : mediaKind === "video" && thumb ? (
                            <>
                              <img className="clip-tile-image" src={thumb} alt="" loading="lazy" />
                              {waveform && (
                                <div className="clip-tile-video-wave">
                                  <Waveform peaks={waveform} />
                                </div>
                              )}
                            </>
                          ) : mediaKind === "video" ? (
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

                          {preview?.status === "loading" && !thumb && !waveform && mediaKind !== "folder" && (
                            <span className="clip-tile-loading" aria-hidden />
                          )}

                          <button
                            type="button"
                            className="import-tile-remove"
                            onClick={() => setDroppedPaths((prev) => prev.filter((x) => x.path !== item.path))}
                            aria-label={`Remove ${name}`}
                            title="Remove"
                          >
                            Ã—
                          </button>
                        </div>
                        <div className="clip-tile-body">
                          <span className="clip-tile-name" title={item.path}>{name}</span>
                          <span className="clip-tile-line mono" title={item.path}>{mediaKind}</span>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
            <footer className="sheet-foot">
              <button type="button" className="btn-secondary" onClick={() => { setDroppedPaths([]); setDroppedPreviews(new Map()); setImportOpen(false); }}>Cancel</button>
              <button type="button" className="btn-secondary" onClick={async () => { const dir = await api.pickFolder(); if (!dir) return; const alreadyImported = new Set((itemsRef.current ?? []).map((i) => i.path.toLowerCase())); if (alreadyImported.has(dir.toLowerCase())) { setNotice("That folder/file is already imported."); return; } setDroppedPaths((prev) => prev.some((x) => x.path.toLowerCase() === dir.toLowerCase()) ? prev : [...prev, { path: dir, kind: "directory" }]); }}>Add folder...</button>
              <button type="button" className="btn-primary" onClick={() => void importDropped()} disabled={droppedPaths.length === 0}>Import</button>
            </footer>
          </section>
        </div>
      )}

      {aboutOpen && (
        <div className="sheet-backdrop" onMouseDown={() => setAboutOpen(false)}>
          <section className="sheet about-sheet" role="dialog" aria-modal="true" aria-labelledby="about-title" onMouseDown={(e) => e.stopPropagation()}>
            <button type="button" className="sheet-close" onClick={() => setAboutOpen(false)} aria-label="Close">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
            <header className="sheet-head">
              <img className="brand-logo about-logo" src={logoUrl} alt="SyncFlow logo" />
              <div>
                <h2 id="about-title">SyncFlow</h2>
                <p>Version 0.1.0</p>
              </div>
            </header>
            <p className="sheet-note" style={{ marginTop: 0 }}>
              SyncFlow sorts camera and recorder media by capture time, syncs by waveform, and exports timelines for DaVinci Resolve and Premiere Pro.
            </p>
            <ul className="file-list" style={{ marginTop: 12 }}>
              <li><span className="pill">Export</span><span className="file-name">DaVinci Resolve (Send to Resolve) and Premiere Pro XML</span></li>
              <li><span className="pill">Sync</span><span className="file-name">Waveform-based alignment with confidence reporting</span></li>
              <li><span className="pill">Sort</span><span className="file-name">Capture-time ordering with overlap-aware tracks</span></li>
            </ul>
            <footer className="sheet-foot">
              <button type="button" className="btn-primary" onClick={() => setAboutOpen(false)}>Close</button>
            </footer>
          </section>
        </div>
      )}

      {dragging && <div className="drop-veil">Drop a folder to scan</div>}
    </div>
  );
}



