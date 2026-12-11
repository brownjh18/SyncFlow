"""Talk to a running DaVinci Resolve instance through its scripting API.

Importing the FCPXML we generate is the most reliable path: Resolve's own
importer handles gaps, lanes, and rate conforms, so we get a real timeline with
correct offsets instead of hand-appending clips frame by frame.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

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


class ResolveUnavailable(RuntimeError):
    pass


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
    resolve = dvr.scriptapp("Resolve")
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


def import_fcpxml(fcpxml_path: str | Path, name: str | None = None) -> str:
    """Import an FCPXML file as a new timeline. Returns the timeline name."""
    path = Path(fcpxml_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(str(path))

    resolve = connect()
    project_manager = resolve.GetProjectManager()
    project = project_manager.GetCurrentProject()
    if project is None:
        raise ResolveUnavailable("No project is open in Resolve.")

    options = {"timelineName": name} if name else {}
    timeline = project_manager.ImportTimelineFromFile(str(path), options)
    if timeline is None:
        # Older builds expose the call on MediaPool instead.
        media_pool = project.GetMediaPool()
        timeline = media_pool.ImportTimelineFromFile(str(path), options) if hasattr(
            media_pool, "ImportTimelineFromFile"
        ) else None

    if timeline is None:
        raise RuntimeError("Resolve refused the timeline import. Try File > Import > Timeline manually.")

    try:
        return timeline.GetName()
    except Exception:
        return name or path.stem
