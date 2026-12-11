"""Folder scanning: find media files and probe them concurrently."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable

from .probe import MediaInfo, probe
from .util import AUDIO_EXT, MEDIA_EXT, VIDEO_EXT

SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def iter_media(
    root: str | Path,
    recursive: bool = True,
    extensions: Iterable[str] | None = None,
    skip_hidden: bool = True,
) -> Iterable[Path]:
    root_path = Path(root)
    if not root_path.is_dir():
        raise NotADirectoryError(str(root_path))

    wanted = {e.lower() if e.startswith(".") else "." + e.lower() for e in extensions} if extensions else MEDIA_EXT

    if recursive:
        walker = os.walk(root_path)
    else:
        walker = [(str(root_path), [], [p.name for p in root_path.iterdir() if p.is_file()])]

    for dirpath, dirnames, filenames in walker:
        if skip_hidden:
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for filename in sorted(filenames, key=str.lower):
            if filename in SKIP_NAMES or (skip_hidden and filename.startswith(".")):
                continue
            suffix = Path(filename).suffix.lower()
            if suffix not in wanted:
                continue
            path = Path(dirpath) / filename
            try:
                if path.stat().st_size == 0:
                    continue
            except OSError:
                continue
            yield path


def scan(
    root: str | Path,
    recursive: bool = True,
    extensions: Iterable[str] | None = None,
    workers: int = 8,
) -> list[MediaInfo]:
    """Probe every media file under ``root``. Results are sorted by path."""
    paths = list(iter_media(root, recursive=recursive, extensions=extensions))
    if not paths:
        return []

    workers = max(1, min(workers, (os.cpu_count() or 4), len(paths)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        infos = list(pool.map(probe, paths))

    for info in infos:
        if info.error:
            # Keep unreadable files out of timelines but visible to the caller.
            pass
    return sorted(infos, key=lambda i: i.path.lower())


def split_kinds(infos: list[MediaInfo]) -> tuple[list[MediaInfo], list[MediaInfo]]:
    videos = [i for i in infos if i.kind == "video" and not i.error]
    audios = [i for i in infos if i.kind == "audio" and not i.error]
    return videos, audios


def sort_by_time(infos: list[MediaInfo]) -> list[MediaInfo]:
    """Order by capture instant, then by path for stable ties."""
    return sorted(
        infos,
        key=lambda i: (i.start_epoch if i.start_epoch is not None else float("inf"), i.path.lower()),
    )
