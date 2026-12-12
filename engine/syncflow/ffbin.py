"""Locate an ffmpeg binary without requiring the user to install one.

Resolution order: explicit override, app-bundled binary, the ``imageio-ffmpeg``
wheel, then whatever is on PATH.
"""

from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

_CANDIDATE_NAMES = ("ffmpeg.exe", "ffmpeg") if sys.platform == "win32" else ("ffmpeg",)


@lru_cache(maxsize=1)
def find_ffmpeg() -> str | None:
    env = os.environ.get("SYNCFLOW_FFMPEG")
    if env and Path(env).is_file():
        return env

    # Bundled next to the frozen app, or in the repo's vendor folder.
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    for base in (here.parent, here.parent.parent, Path(__file__).resolve().parent):
        for sub in ("ffmpeg", "bin", "vendor/ffmpeg", "vendor", "resources/ffmpeg"):
            for name in _CANDIDATE_NAMES:
                candidate = base / sub / name
                if candidate.is_file():
                    return str(candidate)

    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass

    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found

    # Common Windows install locations (CapCut, etc.)
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        candidates = []
        capcut = local / "CapCut" / "Apps"
        if capcut.is_dir():
            for p in sorted(capcut.glob("*/ffmpeg.exe"), reverse=True):
                candidates.append(p)
        candidates += [
            local / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
    return None
