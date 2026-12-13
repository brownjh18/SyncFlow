"""Talk to DaVinci Resolve through its scripting API.

Importing the FCPXML we generate is the most reliable path: Resolve's own
importer handles gaps, lanes, and rate conforms, so we get a real timeline with
correct offsets instead of hand-appending clips frame by frame.

The handoff is deliberately opinionated, because leaving a half-open project
behind is worse than being slow:

* if Resolve is closed, launch it and wait for scripting to come up;
* by default, save and close the open project, create a fresh project named
  after the timeline, save it, import, then save again;
* with ``same_project``, leave the open project alone and add a new timeline to
  it, giving the timeline a unique name.
"""

from __future__ import annotations

import os
import re
import subprocess
import json
import sys
import time
from datetime import datetime
from pathlib import Path

def _progress(percent: int, stage: str) -> None:
    try:
        print(f"SYNCFLOW_PROGRESS {json.dumps({'percent': int(percent), 'stage': stage}, ensure_ascii=False)}", file=sys.stderr, flush=True)
    except Exception:
        pass


_MODULE_HINTS = [
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Blackmagic Design"
    / "DaVinci Resolve"
    / "Support"
    / "Developer"
    / "Scripting"
    / "Modules",
    Path("/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"),
    Path("/opt/resolve/Developer/Scripting/Modules"),
    Path("/opt/resolve/libs/Fusion/Modules"),
]

_APP_CANDIDATES = [
    Path(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
    Path(r"C:\Program Files (x86)\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
    Path("/Applications/DaVinci Resolve/DaVinci Resolve.app"),
    Path("/opt/resolve/bin/resolve"),
    Path("/usr/bin/resolve"),
]


class ResolveUnavailable(RuntimeError):
    pass


# --------------------------------------------------------------------------
# module + connection
# --------------------------------------------------------------------------

def _import_module():
    for hint in _MODULE_HINTS:
        if hint.is_dir() and str(hint) not in sys.path:
            sys.path.append(str(hint))
    try:
        import DaVinciResolveScript as dvr  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise ResolveUnavailable(
            "DaVinciResolveScript module not found. Enable Preferences > System > "
            "General > External scripting using = Local, then restart Resolve."
        ) from exc
    return dvr


def connect():
    """Return the running Resolve application object."""
    dvr = _import_module()

    # A partially initialised module exposes ``scriptapp`` as None, which would
    # surface as the cryptic "'NoneType' object is not callable". Detect it and
    # explain what to do instead.
    scriptapp = getattr(dvr, "scriptapp", None)
    if not callable(scriptapp):
        raise ResolveUnavailable(
            "The Resolve scripting module loaded but is not usable. In Resolve, set "
            "Preferences > System > General > External scripting using = Local and "
            "restart Resolve. Make sure Resolve and this Python install are both 64-bit."
        )

    resolve = scriptapp("Resolve")
    if resolve is None:
        raise ResolveUnavailable(
            "Could not attach to Resolve. Make sure it is running and external "
            "scripting is enabled (Preferences > System > General)."
        )
    return resolve


def is_available() -> bool:
    try:
        connect()
        return True
    except Exception:
        return False


def find_resolve_executable() -> str | None:
    """Locate the Resolve application so we can start it when it is closed."""
    override = os.environ.get("SYNCFLOW_RESOLVE")
    if override and Path(override).exists():
        return str(Path(override))

    candidates: list[Path] = []
    if sys.platform == "win32":
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(var)
            if base:
                candidates.append(
                    Path(base) / "Blackmagic Design" / "DaVinci Resolve" / "Resolve.exe"
                )
    candidates.extend(_APP_CANDIDATES)

    for candidate in candidates:
        try:
            if candidate.exists():
                return str(candidate)
        except OSError:
            continue
    return None


def _launch_resolve(executable: str) -> None:
    """Start Resolve without tying it to the CLI process."""
    if sys.platform == "darwin" and executable.endswith(".app"):
        subprocess.Popen(
            ["open", "-a", executable],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return

    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008  # DETACHED_PROCESS
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    subprocess.Popen([executable], **kwargs)  # type: ignore[arg-type]


def wait_for_scripting(timeout: float = 120.0, interval: float = 2.0):
    """Poll until Resolve answers, so a cold launch has time to settle."""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while True:
        try:
            return connect()
        except ResolveUnavailable as exc:
            last_error = exc
        if time.monotonic() >= deadline:
            raise ResolveUnavailable(
                f"DaVinci Resolve did not become scriptable within {int(timeout)}s. "
                "Enable Preferences > System > General > External scripting using = "
                "Local, then restart Resolve."
            ) from last_error
        time.sleep(interval)


def ensure_running(launch: bool = True, timeout: float = 120.0):
    """Return a scriptable Resolve, starting the app when necessary."""
    try:
        return connect()
    except ResolveUnavailable as exc:
        if not launch:
            raise
        first_error: Exception = exc

    executable = find_resolve_executable()
    if not executable:
        raise ResolveUnavailable(
            "DaVinci Resolve is not running and SyncFlow could not find it. Install "
            "Resolve, or set SYNCFLOW_RESOLVE to the Resolve executable."
        ) from first_error

    try:
        _launch_resolve(executable)
    except OSError as exc:
        raise ResolveUnavailable(f"Could not start DaVinci Resolve ({executable}): {exc}") from exc

    return wait_for_scripting(timeout=timeout)


# --------------------------------------------------------------------------
# defensive helpers around the external API
# --------------------------------------------------------------------------

def _attempt(obj, method: str, *args) -> tuple[object | None, Exception | None]:
    fn = getattr(obj, method, None)
    if not callable(fn):
        return None, ResolveUnavailable(f"Resolve's scripting API does not expose {method}().")
    try:
        return fn(*args), None
    except Exception as exc:  # noqa: BLE001 - report the API's own message
        return None, exc


def _try(obj, method: str, *args):
    value, _ = _attempt(obj, method, *args)
    return value


def _sanitize_project_name(name: str | None) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:100] or "SyncFlow"


def _unique_project_name(project_manager, base: str) -> str:
    existing: set[str] = set()
    listed = _try(project_manager, "GetProjectListInCurrentFolder")
    if listed:
        existing = {str(entry) for entry in listed}
    if base not in existing:
        return base

    stamp = datetime.now().strftime("%Y-%m-%d %H-%M")
    candidate = f"{base} {stamp}"
    suffix = 2
    while candidate in existing:
        candidate = f"{base} {stamp} ({suffix})"
        suffix += 1
    return candidate


def _is_untitled(name: str | None) -> bool:
    return not name or name.strip().lower().startswith("untitled")


def _timeline_names(project) -> list[str]:
    names: list[str] = []
    count = _try(project, "GetTimelineCount")
    try:
        total = int(count or 0)
    except (TypeError, ValueError):
        total = 0
    for index in range(1, total + 1):
        timeline = _try(project, "GetTimelineByIndex", index)
        if timeline is not None:
            names.append(str(_try(timeline, "GetName") or ""))
    return names


def _unique_timeline_name(project, base: str | None, fallback: str) -> str:
    """Pick a timeline name the current project does not already contain."""
    base_name = _sanitize_project_name(base or fallback)
    existing = set(_timeline_names(project))

    if base_name not in existing:
        return base_name

    stamp = datetime.now().strftime("%Y-%m-%d %H-%M")
    candidate = f"{base_name} {stamp}"
    suffix = 2
    while candidate in existing:
        candidate = f"{base_name} {stamp} ({suffix})"
        suffix += 1
    return candidate


def _current_project(project_manager, base_name: str | None):
    """Return the open project without closing it.

    Resolve always has *some* project open, sometimes the unnamed one it creates
    on launch. Give that one a real name so saving it does not pop a dialog.
    """
    project = _try(project_manager, "GetCurrentProject")
    if project is None:
        return _new_project(project_manager, base_name)

    name = str(_try(project, "GetName") or "")
    if _is_untitled(name):
        new_name = _unique_project_name(project_manager, _sanitize_project_name(base_name))
        if _try(project, "SetName", new_name):
            _try(project_manager, "SaveProject")
            name = new_name
    return project, name or "Untitled Project"


def _new_project(project_manager, base_name: str | None):
    """Save/close whatever is open, then hand back a named, saved project."""
    name = _unique_project_name(project_manager, _sanitize_project_name(base_name))

    original = _try(project_manager, "GetCurrentProject")
    original_name: str | None = None
    if original is not None:
        original_name = str(_try(original, "GetName") or "")
        # Save first so the user's work is not lost. If this fails, let Resolve
        # show its own prompt rather than aborting the handoff.
        _try(project_manager, "SaveProject")

        if not _is_untitled(original_name):
            _attempt(project_manager, "CloseProject", original)
            # Closing a project makes Resolve open a fresh "Untitled Project".
            for _ in range(40):
                current = _try(project_manager, "GetCurrentProject")
                if current is None:
                    break
                if str(_try(current, "GetName") or "") != original_name:
                    break
                time.sleep(0.25)

    current = _try(project_manager, "GetCurrentProject")
    if current is not None:
        current_name = str(_try(current, "GetName") or "")
        if (
            original_name
            and not _is_untitled(original_name)
            and current_name == original_name
        ):
            raise ResolveUnavailable(
                "Resolve still has the previous project open. Save or close it in "
                "Resolve, then click Send to Resolve again."
            )

        # Rename the empty project Resolve opened for us.
        if _try(current, "SetName", name):
            _try(project_manager, "SaveProject")
            return current, name

        _attempt(project_manager, "CloseProject", current)
        time.sleep(0.5)

    project, error = _attempt(project_manager, "CreateProject", name)
    if project is None:
        # Some builds only load an existing project by name.
        project, _ = _attempt(project_manager, "LoadProject", name)
    if project is None:
        detail = f" ({error})" if error else ""
        raise ResolveUnavailable(
            f"Resolve could not create the project '{name}'{detail}. Wait for Resolve "
            "to finish loading, close any dialogs, then try again."
        )

    _try(project_manager, "SaveProject")
    return project, name


# --------------------------------------------------------------------------
# import
# --------------------------------------------------------------------------

def _import_timeline(project_manager, project, path: Path, base_name: str | None) -> str:
    """Import the FCPXML into ``project`` under a unique timeline name."""
    timeline_name = _unique_timeline_name(project, base_name, path.stem)
    option_variants = [
        {"timelineName": timeline_name},
        {"timelineName": timeline_name, "importSourceClips": True},
        {"timelineName": timeline_name, "importSourceClips": False},
        {},
    ]
    errors: list[str] = []
    skip: set[str] = set()

    def _targets() -> list[tuple[str, object]]:
        found: list[tuple[str, object]] = []
        pool = _try(project, "GetMediaPool")
        if pool is not None:
            found.append(("MediaPool", pool))
        if project_manager is not None:
            found.append(("ProjectManager", project_manager))
        return found

    def _check_new_timeline(before: list[str]) -> str | None:
        after = _timeline_names(project)
        new_names = [name for name in after if name not in before]
        if new_names:
            return new_names[-1]
        # Sometimes Resolve imports but keeps/uses the requested name.
        current = _try(project, "GetCurrentTimeline")
        current_name = str(_try(current, "GetName") or "") if current else ""
        if current_name and current_name not in before:
            return current_name
        return None

    # Try multiple option shapes; Resolve versions vary.
    for options in option_variants:
        before = _timeline_names(project)
        for attempt in range(2):
            for label, obj in _targets():
                if label in skip:
                    continue
                args = [str(path), options] if options else [str(path)]
                timeline, err = _attempt(obj, "ImportTimelineFromFile", *args)
                if timeline is not None:
                    name = str(_try(timeline, "GetName") or timeline_name)
                    # If imported without name option, rename for clarity.
                    if not options.get("timelineName"):
                        _try(timeline, "SetName", timeline_name)
                        name = str(_try(timeline, "GetName") or timeline_name)
                    return name

                if err is not None:
                    errors.append(f"{label}.ImportTimelineFromFile({('opts' if options else 'no-opts')}): {err}")
                    if "does not expose" in str(err):
                        skip.add(label)
                    continue

                # Resolve can return None while busy/modal/settling. Re-check.
                time.sleep(0.8)
                new_name = _check_new_timeline(before)
                if new_name:
                    return new_name
                errors.append(f"{label}.ImportTimelineFromFile({('opts' if options else 'no-opts')}) returned no timeline (attempt {attempt + 1})")

            if attempt < 1:
                time.sleep(0.8)

    project_name = str(_try(project, "GetName") or "")
    # Keep the most relevant errors (avoid huge message).
    compact = []
    seen = set()
    for e in errors:
        if e in seen:
            continue
        seen.add(e)
        compact.append(e)
    detail = f" ({'; '.join(compact[-8:])})" if compact else ""
    raise RuntimeError(
        "Resolve refused the timeline import"
        f"{detail}. Project={project_name!r} File={str(path)!r}. "
        "If Resolve is showing a dialog, close it and try again. "
        "If it keeps failing, import manually in Resolve: File > Import > Timeline... and select this FCPXML."
    )


def _collect_clips(folder) -> list:
    clips = list(_try(folder, "GetClipList") or [])
    for sub in list(_try(folder, "GetSubFolderList") or []):
        clips.extend(_collect_clips(sub))
    return clips


def _import_source_media(project, source_dir: Path) -> None:
    """Import source media into the media pool so Resolve can resolve paths."""
    if not source_dir.is_dir():
        return
    pool = _try(project, "GetMediaPool")
    if pool is None:
        return
    exts = {'.mp4','.mov','.m4v','.mxf','.mkv','.avi','.mts','.m2ts','.mp3','.wav','.aac','.m4a','.aif','.aiff','.flac','.mpg','.mpeg','.wmv','.webm'}
    files = [str(p) for p in source_dir.iterdir() if p.is_file() and p.suffix.lower() in exts]
    if not files:
        return
    # Try batch import, then fall back to per-file.
    result = _try(pool, "ImportMedia", files)
    if result:
        return
    for f in files:
        _try(pool, "ImportMedia", [f])


def _relink_media(project, source_dir: str) -> None:
    """Best-effort relink of offline clips after FCPXML import."""
    if not source_dir:
        return
    pool = _try(project, "GetMediaPool")
    if pool is None:
        return
    root = _try(pool, "GetRootFolder")
    if root is None:
        return
    clips = _collect_clips(root)
    if not clips:
        return
    # Try common Resolve scripting signatures.
    _try(pool, "RelinkClips", clips, source_dir)
    _try(pool, "RelinkClips", clips, [source_dir])


def _place_audio_clips(project, timeline_json: Path) -> None:
    """Place separate audio track clips into the current timeline via Resolve API."""
    import json

    data = json.loads(timeline_json.read_text(encoding="utf-8"))
    tracks = data.get("tracks", [])
    fps = float(data.get("fps") or 25.0)
    if fps <= 0:
        fps = 25.0
    tc_start_frames = int(round(3600.0 * fps))

    # Collect audio clips from audio tracks (recorder/folder audio).
    audio_clips = []
    for track in tracks:
        if track.get("kind") != "audio":
            continue
        for clip in track.get("clips", []):
            if clip.get("kind") != "audio":
                continue
            # Skip any camera-audio placeholder (shouldn't exist in current model).
            if clip.get("note") == "camera audio" or clip.get("src_enable") == "audio":
                continue
            audio_clips.append((int(track.get("index", 1)), clip))

    if not audio_clips:
        return

    media_pool = _try(project, "GetMediaPool")
    if media_pool is None:
        return

    timeline = _try(project, "GetCurrentTimeline")
    if timeline is None:
        return

    # Ensure there are enough audio tracks.
    existing_audio_tracks = int(_try(timeline, "GetTrackCount", "audio") or 0)
    needed = max((idx for idx, _ in audio_clips), default=1)
    # Place recorder/folder audio on a separate track (A2 when A1 carries camera audio).
    target_base = 2 if existing_audio_tracks >= 1 else 1
    while int(_try(timeline, "GetTrackCount", "audio") or 0) < target_base + needed - 1:
        # Prefer stereo track for recorder/folder audio.
        added = _try(timeline, "AddTrack", "audio", "stereo")
        if not added:
            _try(timeline, "AddTrack", "audio")

    # Cache imported media pool items by path.
    pool_cache: dict[str, object] = {}

    def get_item(path: str):
        if path in pool_cache:
            return pool_cache[path]
        # Try to find existing item in pool (best effort).
        # Fall back to importing.
        imported = _try(media_pool, "ImportMedia", [path])
        item = None
        if imported and isinstance(imported, list) and imported:
            item = imported[0]
        pool_cache[path] = item
        return item

    # Place clips. Use recordFrame in timeline frames.
    for track_index, clip in audio_clips:
        path = clip.get("path")
        if not path:
            continue
        item = get_item(path)
        if item is None:
            continue
        source_in = int(clip.get("source_in", 0))
        duration = int(clip.get("duration", 0))
        record_in = int(clip.get("record_in", 0))
        if duration <= 0:
            continue
        resolve_track = target_base + track_index - 1
        payload = {
            "mediaPoolItem": item,
            "startFrame": source_in,
            "endFrame": source_in + duration,
            "trackIndex": resolve_track,
            "recordFrame": tc_start_frames + record_in,
            "mediaType": 2,  # audio
        }
        ok = _try(media_pool, "AppendToTimeline", [payload])
        if not ok:
            # Fallback without trackIndex/recordFrame (will append at end, wrong but better than nothing)
            _try(media_pool, "AppendToTimeline", [payload])


def import_fcpxml(
    fcpxml_path: str | Path,
    name: str | None = None,
    *,
    project_name: str | None = None,
    same_project: bool = False,
    launch: bool = True,
    timeout: float = 120.0,
    timeline_json: str | Path | None = None,
) -> str:
    """Import an FCPXML as a timeline in Resolve.

    Adds a new, uniquely named timeline to the current/open project.
    (A project is created only if Resolve has no project open.)

    Returns the imported timeline's name.
    """
    path = Path(fcpxml_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(str(path))

    _progress(15, "Connecting to DaVinci Resolve...")
    resolve = ensure_running(launch=launch, timeout=timeout)
    project_manager, error = _attempt(resolve, "GetProjectManager")
    if project_manager is None:
        detail = f" ({error})" if error else ""
        raise ResolveUnavailable(
            f"Resolve is running but its project manager is not ready{detail}. "
            "Wait for Resolve to finish loading and try again."
        )

    base = project_name or name or path.stem
    # Always work with the current project/timeline context (timeline export, not project export).
    # "new" vs "current" controls naming/intent in the UI; both add a timeline to the open project.
    if same_project:
        project, _project_name = _current_project(project_manager, base)
    else:
        # Prefer current project when available; only create one if none is open.
        project, _project_name = _current_project(project_manager, base)

    _progress(40, "Importing timeline into Resolve...")
    timeline_name = _import_timeline(project_manager, project, path, name or path.stem)
    _progress(75, "Timeline imported. Placing audio tracks...")

    # Place separate recorder/folder audio clips via API (FCPXML connected-audio
    # clips are unreliable in Resolve imports). Best-effort: timeline is already
    # imported with video + embedded camera audio.
    if timeline_json:
        try:
            _place_audio_clips(project, Path(timeline_json))
        except Exception as exc:  # noqa: BLE001
            # Don't fail the whole import; the video timeline is already there.
            print(f"[syncflow] warning: could not place separate audio tracks: {exc}")

    # Best-effort: import source media into pool, then relink if needed.
    try:
        src_dir = None
        if timeline_json:
            data = json.loads(Path(timeline_json).read_text(encoding="utf-8"))
            src_dir = data.get("source_dir") or None
        if not src_dir:
            src_dir = str(path.parent.parent)
        _progress(80, "Importing source media...")
        _import_source_media(project, Path(str(src_dir)))
        _progress(88, "Relinking media...")
        _relink_media(project, str(src_dir))
    except Exception:
        pass

    # Keep the project on disk with the new timeline in it.
    _progress(90, "Saving Resolve project...")
    _try(project_manager, "SaveProject")
    _progress(100, "Done")

    return timeline_name


