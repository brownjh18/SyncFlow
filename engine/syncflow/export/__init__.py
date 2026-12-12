"""Export dispatch: one timeline in, NLE-ready files out."""

from __future__ import annotations

from pathlib import Path

from ..timeline import Timeline
from . import edl, fcpxml

# Format aliases map to (module, extension).
FORMATS = {
    "fcpxml": ("fcpxml", ".fcpxml"),
    "resolve": ("fcpxml", ".fcpxml"),
    "premiere": ("fcpxml", ".xml"),
    "xml": ("fcpxml", ".xml"),
    "edl": ("edl", ".edl"),
}


def available_formats() -> list[str]:
    return sorted(FORMATS)


def export(timeline: Timeline, fmt: str, out_path: str | Path) -> Path:
    key = fmt.lower().lstrip(".")
    if key not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; choose from {', '.join(available_formats())}")
    module_name, default_ext = FORMATS[key]
    out = Path(out_path)
    if not out.suffix:
        out = out.with_suffix(default_ext)
    if module_name == "edl":
        return edl.write(timeline, out)
    # Premiere XML gets connected audio clips; Resolve/FCPXML stays clean because
    # Resolve handoff places separate audio via the scripting API.
    include_connected_audio = key in ("premiere", "xml")
    return fcpxml.write(timeline, out, include_connected_audio=include_connected_audio)


def export_all(
    timeline: Timeline,
    out_dir: str | Path,
    formats: list[str] | None = None,
) -> dict[str, Path]:
    """Write every requested format, sharing one basename."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "timeline" if not timeline.name else _slug(timeline.name)
    written: dict[str, Path] = {}
    for fmt in formats or ["fcpxml", "premiere", "edl"]:
        module_name, ext = FORMATS[fmt.lower().lstrip(".")]
        target = out_dir / f"{stem}{ext}"
        written[fmt] = export(timeline, fmt, target)
    return written


def _slug(text: str) -> str:
    keep = [c if (c.isalnum() or c in "-_") else "-" for c in text.strip()]
    slug = "".join(keep).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "timeline"
