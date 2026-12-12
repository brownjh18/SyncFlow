"use strict";

const { app, BrowserWindow, dialog, ipcMain, shell, Menu, nativeTheme } = require("electron");
const { spawn } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");

// app/ lives inside SyncFlow/, next to engine/ and .venv/
const REPO_ROOT = process.env.SYNCFLOW_REPO
  ? path.resolve(process.env.SYNCFLOW_REPO)
  : (app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..", ".."));
const ENGINE_DIR = fs.existsSync(path.join(process.resourcesPath || "", "engine"))
  ? path.join(process.resourcesPath, "engine")
  : path.join(REPO_ROOT, "engine");

function findEngine() {
  const candidates = [];
  if (process.env.SYNCFLOW_PYTHON) candidates.push(process.env.SYNCFLOW_PYTHON);

  if (app.isPackaged) {
    candidates.push(path.join(process.resourcesPath, "engine", "syncflow.exe"));
    candidates.push(path.join(process.resourcesPath, "python", "python.exe"));
  }

  candidates.push(path.join(REPO_ROOT, ".venv", "Scripts", "python.exe"));
  candidates.push(path.join(REPO_ROOT, ".venv", "bin", "python"));
  candidates.push(path.join(REPO_ROOT, ".venv", "bin", "python3"));

  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate)) {
        const isStandalone = /syncflow(\.exe)?$/i.test(candidate);
        return { command: candidate, prefix: isStandalone ? [] : ["-m", "syncflow"] };
      }
    } catch {
      /* keep looking */
    }
  }
  return { command: process.platform === "win32" ? "python" : "python3", prefix: ["-m", "syncflow"] };
}

function runEngine(args, opts = {}) {
  const sender = opts.sender || null;
  const op = opts.op || "";
  const { command, prefix } = findEngine();
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(command, [...prefix, ...args], {
        cwd: REPO_ROOT,
        env: {
          ...process.env,
          PYTHONPATH: ENGINE_DIR,
          PYTHONIOENCODING: "utf-8",
          PYTHONUNBUFFERED: "1",
        },
        windowsHide: true,
      });
    } catch (error) {
      resolve({ ok: false, code: -1, error: String(error), stdout: "", stderr: "" });
      return;
    }

    let stdout = "";
    let stderr = "";
    let stderrBuf = "";
    const emitProgress = (payload) => {
      if (!sender || sender.isDestroyed()) return;
      sender.send("engine:progress", { op, ...payload });
    };
    child.stdout.on("data", (chunk) => (stdout += chunk.toString("utf8")));
    child.stderr.on("data", (chunk) => {
      const text = chunk.toString("utf8");
      stderr += text;
      stderrBuf += text;
      const lines = stderrBuf.split(/\r?\n/);
      stderrBuf = lines.pop() || "";
      for (const line of lines) {
        const m = line.match(/^SYNCFLOW_PROGRESS\s+(\{.*\})\s*$/);
        if (!m) continue;
        try { emitProgress(JSON.parse(m[1])); } catch {}
      }
    });
    child.on("error", (error) => {
      resolve({
        ok: false,
        code: -1,
        error: `Could not start the engine (${command}). Set SYNCFLOW_PYTHON to your Python path.\n${error}`,
        stdout,
        stderr,
      });
    });
    child.on("close", (code) => {
      const last = stderrBuf.match(/^SYNCFLOW_PROGRESS\s+(\{.*\})\s*$/);
      if (last) { try { emitProgress(JSON.parse(last[1])); } catch {} }
      const text = stdout.trim();
      let data = null;
      if (text.startsWith("{") || text.startsWith("[")) {
        try {
          data = JSON.parse(text);
        } catch {
          data = null;
        }
      }
      const cleanStderr = stderr
        .split(/\r?\n/)
        .filter((line) => !line.startsWith("SYNCFLOW_PROGRESS "))
        .join("\n")
        .trim();
      resolve({ ok: code === 0, code, data, stdout, stderr: cleanStderr });
    });
  });
}

function buildArgs(options) {
  const args = ["build", options.dir, "--out", options.out, "--mode", options.mode, "--json"];

  if (options.mode === "sort") {
    args.push("--layout", options.layout);
    if (options.layout === "absolute") args.push("--gap-cap", String(options.gapCap));
  } else {
    args.push("--max-offset", String(options.maxOffset));
    args.push("--pair-window", String(options.pairWindow));
    if (options.reuseAudio !== null && options.reuseAudio !== undefined) {
      args.push(options.reuseAudio ? "--reuse-audio" : "--no-reuse-audio");
    }
    if (options.drift) args.push("--drift");
  }

  if (options.fps && options.fps !== "auto") args.push("--fps", options.fps);
  if (Array.isArray(options.exclude) && options.exclude.length) {
    args.push("--exclude", ...options.exclude);
  }
  if (Array.isArray(options.formats) && options.formats.length) {
    args.push("--format", ...options.formats);
  }
  if (options.name) args.push("--name", options.name);
  return args;
}

const THEME_BG = { dark: "#0a0a0a", light: "#eef1f5" };
const TITLEBAR = {
  dark: { color: "#141414", symbolColor: "#e6e6e6", height: 40 },
  light: { color: "#f3f5f8", symbolColor: "#1a1a1a", height: 40 },
};

function findIcon() {
  const candidates = [
    path.join(__dirname, "..", "public", "syncflow.ico"),
    path.join(__dirname, "..", "public", "icon.png"),
    path.join(__dirname, "..", "dist", "syncflow.ico"),
    path.join(__dirname, "..", "dist", "icon.png"),
    path.join(process.resourcesPath || "", "syncflow.ico"),
    path.join(process.resourcesPath || "", "icon.png"),
  ];
  for (const candidate of candidates) {
    try {
      if (candidate && fs.existsSync(candidate)) return candidate;
    } catch {
      /* keep looking */
    }
  }
  return undefined;
}

let mainWindow = null;

function createWindow() {
  const dark = nativeTheme.shouldUseDarkColors;
  const tb = dark ? TITLEBAR.dark : TITLEBAR.light;
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1100,
    minHeight: 720,
    backgroundColor: dark ? THEME_BG.dark : THEME_BG.light,
    show: false,
    autoHideMenuBar: true,
    title: "SyncFlow",
    icon: findIcon(),
    titleBarStyle: process.platform === "win32" ? "hidden" : "hiddenInset",
    ...(process.platform === "win32"
      ? { titleBarOverlay: { color: tb.color, symbolColor: tb.symbolColor, height: tb.height } }
      : { trafficLightPosition: { x: 14, y: 12 } }),
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });

  mainWindow.once("ready-to-show", () => mainWindow.show());

  // Dev-only: capture the window to a PNG so the UI can be verified headlessly.
  // SYNCFLOW_SMOKE_JS optionally runs a snippet (e.g. click the build button)
  // before the capture.
  const screenshotPath = process.env.SYNCFLOW_SCREENSHOT;
  if (screenshotPath) {
    mainWindow.webContents.once("did-finish-load", async () => {
      try {
        const initialWait = Number(process.env.SYNCFLOW_SCREENSHOT_WAIT || 4000);
        await new Promise((resolve) => setTimeout(resolve, initialWait));
        let smoke = process.env.SYNCFLOW_SMOKE_JS;
        if (process.env.SYNCFLOW_SMOKE_FILE) {
          smoke = fs.readFileSync(process.env.SYNCFLOW_SMOKE_FILE, "utf8");
        }
        if (smoke) {
          await mainWindow.webContents.executeJavaScript(smoke);
          await new Promise((resolve) => setTimeout(resolve, 12000));
        }
        const image = await mainWindow.webContents.capturePage();
        fs.writeFileSync(screenshotPath, image.toPNG());
      } catch (error) {
        console.error("screenshot failed", error);
      } finally {
        app.quit();
      }
    });
  }

  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (devUrl) {
    mainWindow.loadURL(devUrl);
  } else {
    const startFolder = process.env.SYNCFLOW_START_FOLDER;
    mainWindow.loadFile(
      path.join(__dirname, "..", "dist", "index.html"),
      startFolder ? { query: { folder: startFolder } } : undefined,
    );
  }

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
}

function sendMenu(action, payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("menu:action", { action, payload });
  }
}

function buildMenu() {
  const template = [
    {
      label: "File",
      submenu: [
        {
          label: "Import...",
          accelerator: "CmdOrCtrl+O",
          click: () => sendMenu("import"),
        },
        { type: "separator" },
        {
          label: "Export to DaVinci Resolve...",
          click: () => sendMenu("export-resolve"),
        },
        {
          label: "Export to Premiere Pro...",
          click: () => sendMenu("export-premiere"),
        },
        { type: "separator" },
        {
          label: "Save Project",
          accelerator: "CmdOrCtrl+S",
          click: () => sendMenu("save-project"),
        },
        {
          label: "Save Project As...",
          accelerator: "CmdOrCtrl+Shift+S",
          click: () => sendMenu("save-project-as"),
        },
        { type: "separator" },
        { role: process.platform === "darwin" ? "close" : "quit" },
      ],
    },
    {
      label: "About",
      submenu: [
        {
          label: "About SyncFlow",
          click: () => sendMenu("about"),
        },
      ],
    },
  ];
  return Menu.buildFromTemplate(template);
}

app.setName("SyncFlow");
if (process.platform === "win32") {
  app.setAppUserModelId("com.syncflow.app");
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);
  nativeTheme.themeSource = "system";
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

// ---- IPC ----------------------------------------------------------------

ipcMain.handle("dialog:folder", async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "Choose a media folder",
    properties: ["openDirectory"],
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("engine:scan", (event, dir) => runEngine(["scan", dir, "--json"], { sender: event.sender, op: "scan" }));
ipcMain.handle("engine:build", (event, options) => runEngine(buildArgs(options), { sender: event.sender, op: "build" }));
ipcMain.handle("engine:sync", (_event, payload) =>
  runEngine([
    "sync",
    payload.reference,
    payload.target,
    "--json",
    "--max-offset",
    String(payload.maxOffset ?? 300),
  ]),
);
ipcMain.handle("engine:importResolve", (event, payload) =>
  runEngine(
    [
      "import-resolve",
      payload.file,
      ...(payload.name ? ["--name", payload.name] : []),
      ...(payload.project ? ["--project", payload.project] : []),
      ...(payload.sameProject ? ["--same-project"] : []),
      ...(payload.timelineJson ? ["--timeline-json", payload.timelineJson] : []),
    ],
    { sender: event.sender, op: "export" },
  ),
);
ipcMain.handle("engine:preview", (_event, target) =>
  runEngine(["preview", target, "--json", "--buckets", "160", "--width", "480"]),
);
ipcMain.handle("engine:doctor", () => runEngine(["doctor"]));

ipcMain.handle("path:kind", (_event, target) => {
  try {
    return fs.statSync(target).isDirectory() ? "directory" : "file";
  } catch {
    return "missing";
  }
});

ipcMain.handle("shell:reveal", (_event, target) => {
  shell.showItemInFolder(target);
  return true;
});
async function openInNle(target) {
  const ext = path.extname(String(target || "")).toLowerCase();
  if (ext === ".fcpxml") {
    // Use Resolve scripting import for reliable "open/import into Resolve".
    const result = await runEngine(["import-resolve", String(target)]);
    if (result.ok) return "";
    // fallback: just open the file
    return shell.openPath(target);
  }
  if (ext === ".xml") {
    const premiereCandidates = [
      "C:\\Program Files\\Adobe\\Adobe Premiere Pro 2025\\Adobe Premiere Pro.exe",
      "C:\\Program Files\\Adobe\\Adobe Premiere Pro 2024\\Adobe Premiere Pro.exe",
      "C:\\Program Files\\Adobe\\Adobe Premiere Pro 2023\\Adobe Premiere Pro.exe",
      "C:\\Program Files\\Adobe\\Adobe Premiere Pro 2022\\Adobe Premiere Pro.exe",
    ];
    for (const p of premiereCandidates) {
      if (fs.existsSync(p)) {
        try {
          spawn(p, [target], { detached: true, stdio: "ignore" }).unref();
          return "";
        } catch { /* fall back */ }
      }
    }
    return shell.openPath(target);
  }
  return shell.openPath(target);
}

ipcMain.handle("shell:openFolder", async (_event, target) => {
  return openInNle(target);
});

function applyThemeToWindow(theme) {
  const mode = theme === "system" ? (nativeTheme.shouldUseDarkColors ? "dark" : "light") : (theme === "light" ? "light" : "dark");
  nativeTheme.themeSource = theme === "system" ? "system" : mode;
  if (mainWindow) {
    mainWindow.setBackgroundColor(THEME_BG[mode]);
    if (process.platform === "win32" && mainWindow.setTitleBarOverlay) {
      const tb = TITLEBAR[mode];
      mainWindow.setTitleBarOverlay({ color: tb.color, symbolColor: tb.symbolColor, height: tb.height });
    }
  }
  return mode;
}

ipcMain.handle("app:setTheme", (_event, theme) => {
  return applyThemeToWindow(theme);
});

nativeTheme.on("updated", () => {
  if (nativeTheme.themeSource === "system") applyThemeToWindow("system");
});

ipcMain.handle("app:info", () => {
  const engine = findEngine();
  return {
    repoRoot: REPO_ROOT,
    engineCommand: engine.command,
    packaged: app.isPackaged,
    platform: process.platform,
  };
});

ipcMain.handle("project:open", async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "Open Project / Timeline",
    filters: [
      { name: "Timeline Files", extensions: ["fcpxml", "xml"] },
      { name: "DaVinci Resolve Timeline", extensions: ["fcpxml"] },
      { name: "Premiere Pro XML", extensions: ["xml"] },
    ],
    properties: ["openFile"],
  });
  if (result.canceled || !result.filePaths[0]) return null;
  const filePath = result.filePaths[0];
  const err = await openInNle(filePath);
  return { path: filePath, error: err || null };
});

ipcMain.handle("project:saveExportAs", async (_event, payload) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    title: "Save Project As",
    defaultPath: payload?.suggestedName || "timeline.fcpxml",
    filters: [
      { name: "DaVinci Resolve Timeline (*.fcpxml)", extensions: ["fcpxml"] },
      { name: "Premiere Pro XML (*.xml)", extensions: ["xml"] },
    ],
  });
  if (result.canceled || !result.filePath) return null;
  const dest = result.filePath;
  const ext = path.extname(dest).toLowerCase();
  const source =
    ext === ".xml"
      ? payload?.premierePath
      : payload?.fcpxmlPath || payload?.sourcePath;
  if (source && fs.existsSync(source)) {
    fs.copyFileSync(source, dest);
  } else {
    return null;
  }
  return dest;
});

ipcMain.handle("project:saveExport", async (_event, payload) => {
  const dest = payload?.path;
  const source = payload?.sourcePath;
  if (!dest || !source || !fs.existsSync(source)) return null;
  fs.copyFileSync(source, dest);
  return dest;
});


