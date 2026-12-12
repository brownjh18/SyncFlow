"use strict";

const { contextBridge, ipcRenderer, webUtils } = require("electron");

contextBridge.exposeInMainWorld("syncflow", {
  pickFolder: () => ipcRenderer.invoke("dialog:folder"),
  scan: (dir) => ipcRenderer.invoke("engine:scan", dir),
  build: (options) => ipcRenderer.invoke("engine:build", options),
  sync: (payload) => ipcRenderer.invoke("engine:sync", payload),
  importResolve: (payload) => ipcRenderer.invoke("engine:importResolve", payload),
  preview: (target) => ipcRenderer.invoke("engine:preview", target),
  doctor: () => ipcRenderer.invoke("engine:doctor"),
  reveal: (target) => ipcRenderer.invoke("shell:reveal", target),
  openFolder: (target) => ipcRenderer.invoke("shell:openFolder", target),
  pathForFile: (file) => {
    try {
      return webUtils.getPathForFile(file);
    } catch {
      return "";
    }
  },
  pathKind: (target) => ipcRenderer.invoke("path:kind", target),
  setTheme: (theme) => ipcRenderer.invoke("app:setTheme", theme),
  info: () => ipcRenderer.invoke("app:info"),
  projectOpen: () => ipcRenderer.invoke("project:open"),
  projectSaveExport: (payload) => ipcRenderer.invoke("project:saveExport", payload),
  projectSaveExportAs: (payload) => ipcRenderer.invoke("project:saveExportAs", payload),
  onMenuAction: (handler) => {
    const listener = (_event, payload) => handler(payload);
    ipcRenderer.on("menu:action", listener);
    return () => ipcRenderer.removeListener("menu:action", listener);
  },
  onProgress: (handler) => {
    const listener = (_event, payload) => handler(payload);
    ipcRenderer.on("engine:progress", listener);
    return () => ipcRenderer.removeListener("engine:progress", listener);
  },
});

