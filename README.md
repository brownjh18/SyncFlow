# SyncFlow

Sort camera and recorder media by the moment it was captured, then hand the result
straight to **DaVinci Resolve** or **Premiere Pro** as a real timeline.

Built for the case where a shoot is a pile of `C0001.MP4`, `MVI_0421.MOV`, and
`TAKE01.WAV` and you just want them in order - and for the case where the camera's
scratch audio needs to be matched to a proper recorder, frame-accurately.

```
engine/        Python: scanning, timestamp sorting, waveform sync, timeline export
app/           Electron + React desktop shell
tools/         test-media generator
docs/          screenshots
dev.ps1        one-shot launcher (installs what is missing, then runs the app)
```

## Screenshots

| Dark | Light | Resolve handoff |
|---|---|---|
| ![SyncFlow dark theme](docs/screenshot-dark.png) | ![SyncFlow light theme](docs/screenshot-light.png) | ![Send to DaVinci Resolve sheet](docs/screenshot-resolve.png) |

## What it does

| Feature | How |
|---|---|
| Capture-time sorting | Reads `com.apple.quicktime.creationdate` / `creation_time` / EXIF-style dates; falls back to file mtime and marks it |
| Clip selection | Tick the clips to include before building; excluded files stay on disk but never reach the timeline |
| List or tiles | Switch the clip browser between a compact table and media cards; video tiles show a real thumbnail and audio tiles show a real waveform |
| Video + audio timelines | Video on V1, audio on A1, butt-joined or with real clock gaps |
| Waveform sync | GCC-PHAT coarse pass at 1 kHz, verified against the real waveform at 8 kHz, per-pair confidence score |
| Recorder reuse | One long recorder file can serve many camera clips |
| Resolve: new project | Launches Resolve if needed, saves/closes the open project, creates and saves a fresh named project, then imports |
| Resolve: current project | Adds a new, uniquely named timeline to the project that is already open - existing timelines are untouched |
| Premiere handoff | Same document as an `.xml` FCPXML, plus a CMX3600 EDL fallback |
| Honest reporting | Per-clip confidence, sub-frame residuals, low-match warnings, clock-drift estimate |

Deliberately **not** in v1: CapCut (no scripting API or import format - it needs
fragile draft-file injection).

## Install

The fast path:

```powershell
cd D:\Studies\SyncFlow
.\dev.ps1
```

That creates `.venv`, installs the engine with `ffmpeg`, runs a health check, installs
the app's npm dependencies, and launches the window.

Manual equivalent:

```powershell
cd D:\Studies\SyncFlow
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ffmpeg]"
.\.venv\Scripts\python.exe -m syncflow doctor
cd app
npm install
npm run start        # build the UI, then launch Electron
npm run dev          # hot-reloading Vite + Electron
```

`ffmpeg` is resolved from `SYNCFLOW_FFMPEG`, a bundled binary, the
`imageio-ffmpeg` wheel, or `PATH`. Metadata and audio decoding use PyAV, so
probing works even without an ffmpeg binary.

## The desktop app

1. **Choose or drop a folder.** Every clip appears with its capture timestamp. A
   clip with no capture tag is marked `mtime` and highlighted, so you know the
   order came from the filesystem.
2. **Choose what goes in.** Untick any clip to leave it out of the build; use
   *Select all* / *Select none* for the whole set. Switch between **List** and
   **Tiles** with the toggle above the clips - tiles show duration, capture time,
   resolution, and size at a glance. The layout is remembered between launches.
3. **Pick a mode.** *Sort by time* lays video on V1 and audio on A1 - butt-joined,
   or with real clock gaps capped at a maximum. *Sync by waveform* pairs each
   camera with a recorder take.
4. **Build timeline.** The Timeline tab shows the lanes and, in sync mode, a match
   table with each pair's offset, a confidence bar, and the sub-frame residual.
5. **Outputs.** Reveal the FCPXML/XML/EDL/JSON/CSV, open the output folder, or
   click **Send to Resolve**. A sheet asks where the timeline should land:
   - **New project** (default): SyncFlow starts Resolve if it is closed, saves and
     closes the project you have open, creates a fresh project named after the
     timeline, imports, and saves it. If the name is already taken, a date/time
     suffix is added.
   - **Current project**: leaves the open project alone and adds a new timeline to
     it. Existing timelines are untouched; a duplicate timeline name gets a
     date/time suffix.

   Files land in a `_syncflow` folder inside the shoot folder.

The UI only orchestrates the CLI (`--json` summaries), so anything you can click
you can also script.

### Themes and design

SyncFlow ships with a light (white) and a dark (black) theme. The toggle lives in
the top bar, the choice is stored in `localStorage`, and on first launch it
follows your system appearance. The window chrome and the logo update with the
theme, and the choice survives restarts.

The shell is a macOS-inspired **liquid glass** interface: floating translucent
panes over a soft aurora background, backdrop blur and saturation on every card,
specular top edges, rounded segmented controls, and system typography. Both
themes keep the glass effect - the light theme uses white glass, the dark theme
uses smoked glass - and panels lift slightly on hover.

## Commands

```powershell
# what is in this folder, and when was it shot?
syncflow scan D:\shoot

# capture order -> timeline files
syncflow build D:\shoot -o D:\shoot\_timeline --mode sort
syncflow build D:\shoot -o D:\shoot\_timeline --mode sort --layout absolute --gap-cap 5

# waveform sync: cameras aligned to the recorder
syncflow build D:\shoot -o D:\shoot\_timeline --mode sync --max-offset 300

# leave specific files out of the timeline
syncflow build D:\shoot -o D:\shoot\_timeline --mode sync --exclude D:\shoot\cam\C0002.MP4

# check one pair before committing
syncflow sync D:\shoot\cam\C0001.MP4 D:\shoot\rec\TAKE01.WAV --drift

# launch Resolve if needed, create/save a named project, import the timeline
syncflow import-resolve D:\shoot\_timeline\timeline.fcpxml --name "Take 1" --project "Take 1"

# or keep the open project and add a new timeline to it
syncflow import-resolve D:\shoot\_timeline\timeline.fcpxml --name "Take 2" --same-project
```

`build` accepts repeated `--exclude PATH` arguments (the desktop app sends every
unchecked clip this way). `import-resolve` accepts `--project` for the Resolve
project name, `--same-project` to add to the open project, and `--no-launch` to
fail instead of starting Resolve.

`build` writes `timeline.json` (the portable model), `*.fcpxml`, `*.xml`
(Premiere), `*.edl`, and `report.csv`. Add `--json` for a machine-readable
summary - that is what the desktop app consumes.

### Importing

- **Resolve**: click **Send to Resolve** in the Outputs tab, pick *New project* or
  *Current project*, and SyncFlow handles the rest. Both modes start Resolve when
  it is closed and save afterwards. If you prefer to do it by hand, `File >
  Import > Timeline` still works - but external scripting must be enabled
  (`Preferences > System > General`) for the automatic path.
- **Premiere**: `File > Import` the `.xml`. If a version quirk bites, the `.edl`
  imports everywhere.

## How the timestamp fallback works

`creation_time` is normalized to UTC by the demuxer, so ordering is on absolute
instants. When a file has no tag (many recorders, all re-encoded exports), the
file mtime is used and the source is reported as `mtime` so you can see it in the
clip list and override the order in the UI. Test files created by
`tools/make_test_shoot.py` reproduce both cases.

## How waveform sync works

1. Decode both files to mono 8 kHz float PCM (ffmpeg, or PyAV as a fallback).
2. Pick the loudest 20 s window of the camera clip - speech/music, not room tone.
3. Coarse GCC-PHAT correlation at 1 kHz across the whole search range.
4. Take the strongest few peaks, verify each with a true normalized correlation
   at 8 kHz, and keep the best. This is what stops a repeated musical phrase from
   producing a plausible but wrong offset.
5. Offset `> 0` means the recorder started earlier, so its head is trimmed
   (`source_in = offset`). The camera's own audio is disabled in the export
   (`srcEnable="video"`) so you do not get two slightly out-of-phase tracks.

Offsets are quantized to the timeline frame rate, so a residual of a few
milliseconds is reported in `report.csv` and on the clip. `--drift` compares the
offset at the head and tail of a take to estimate ppm clock drift between devices.

## Known limits

- Frame quantization: an NLE cannot place audio on a sub-frame boundary, so
  residuals up to one frame remain (≈40 ms at 25p, 17 ms at 60p).
- FCPXML import deserves a first-run check in *your* NLE version; the EDL is the
  fallback that always works, and Resolve's API path avoids the importer entirely.
- EDL is capped at 999 events by the format.
- Variable-frame-rate phone footage is probed by average rate; sorting is
  unaffected, but very long VFR clips can drift inside a single clip.
- Mixed frame rates are exported with per-asset formats and left to the NLE's
  conform behavior.

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest          # 44 tests, no media required
$env:PYTHONPATH="engine"
.\.venv\Scripts\python.exe tools\make_test_shoot.py $env:TEMP\shoot
.\.venv\Scripts\python.exe -m syncflow build $env:TEMP\shoot -o $env:TEMP\out --mode sync --max-offset 120
```

The desktop UI can be exercised headlessly to catch layout regressions:

```powershell
cd app
$env:SYNCFLOW_START_FOLDER="$env:TEMP\shoot"
$env:SYNCFLOW_SCREENSHOT="$env:TEMP\ui.png"
$env:SYNCFLOW_SMOKE_FILE="$PWD\scripts\smoke-build.js"
npx electron .
```

`SYNCFLOW_SMOKE_FILE` runs a snippet before the capture, so the smoke script can
click through a real build.

## Roadmap

- [x] Engine: probe, timestamp sort, waveform sync, FCPXML/EDL export
- [x] Electron shell: folder picker, clip list, timeline preview, one-click export
- [x] SyncFlow branding, light/dark themes, app icon
- [x] Clip selection, list/tile browser, macOS liquid-glass design
- [x] Resolve handoff: new project or add a timeline to the open project
- [ ] Manual pairing overrides and per-clip timestamp editing
- [ ] Waveform display with drag-to-nudge offsets
- [ ] CapCut draft writer (best effort, version-pinned)
