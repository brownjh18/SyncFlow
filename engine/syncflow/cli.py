"""Command line interface for the SyncFlow engine.

Everything the GUI will eventually call lives here first, so the engine can be
driven and verified headlessly.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

from . import __version__
from .export import available_formats, export_all
from .probe import probe
from .scan import scan, sort_by_time, split_kinds
from .sync import SyncError, align, measure_drift
from .timeline import build_sorted, build_synced, pair_by_time, resolve_pairs
from .util import AUDIO_EXT, MEDIA_EXT, VIDEO_EXT, frames_to_timecode, snap_fps


# --------------------------------------------------------------------------
# output helpers
# --------------------------------------------------------------------------

def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _table(rows: list[list[str]], headers: list[str]) -> str:
    if not rows:
        return "(empty)"
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    rule = "  ".join("-" * w for w in widths)
    body = "\n".join(
        "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(row)) for row in rows
    )
    return f"{line}\n{rule}\n{body}"


def _fmt_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    return f"{s // 3600:d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def _choose_fps(videos, override: str | None) -> Fraction:
    if override and override.lower() not in ("auto", ""):
        return snap_fps(float(override))
    rates = [round(v.fps, 3) for v in videos if v.fps]
    if not rates:
        return Fraction(25)
    return snap_fps(Counter(rates).most_common(1)[0][0])


def _progress(percent: int, stage: str) -> None:
    msg = json.dumps({"percent": int(percent), "stage": stage}, ensure_ascii=False)
    print(f"SYNCFLOW_PROGRESS {msg}", file=sys.stderr, flush=True)

def _print_warnings(warnings: list[str]) -> None:
    if not warnings:
        return
    print("\nWarnings:", file=sys.stderr)
    for w in warnings:
        print(f"  - {w}", file=sys.stderr)


def _write_report(timeline, path: Path) -> Path:
    fps = timeline.fps
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "track", "record_in", "name", "source_in", "duration",
                "confidence", "residual_ms", "group", "path",
            ]
        )
        for track in timeline.tracks:
            for clip in sorted(track.clips, key=lambda c: c.record_in):
                writer.writerow(
                    [
                        track.name,
                        frames_to_timecode(clip.record_in, fps),
                        clip.name,
                        frames_to_timecode(clip.source_in, fps),
                        frames_to_timecode(clip.duration, fps),
                        "" if clip.confidence is None else f"{clip.confidence:.2f}",
                        f"{clip.residual_ms:+.1f}" if clip.residual_ms else "",
                        clip.group or "",
                        clip.path,
                    ]
                )
    return path


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_scan(args: argparse.Namespace) -> int:
    _progress(5, "Scanning media...")
    infos = scan(
        args.directory,
        recursive=not args.non_recursive,
        extensions=args.ext,
        workers=args.workers,
    )
    if not infos:
        print(f"No media found in {args.directory}", file=sys.stderr)
        return 2

    ordered = sort_by_time(infos)
    _progress(100, "Done")
    if args.json:
        print(json.dumps([i.to_dict() for i in ordered], indent=2, ensure_ascii=False))
        return 0

    rows = []
    for info in ordered:
        flag = "!" if info.error else ""
        stamp = info.creation_time.replace("T", " ")[:19] if info.creation_time else "-"
        rows.append(
            [
                flag,
                stamp,
                "meta" if info.timestamp_source == "metadata" else "mtime",
                _fmt_duration(info.duration),
                f"{info.fps:g}" if info.fps else "-",
                info.kind,
                info.name,
            ]
        )
    print(_table(rows, ["", "captured", "src", "duration", "fps", "kind", "file"]))

    videos, audios = split_kinds(infos)
    print(f"\n{len(videos)} video, {len(audios)} audio, {len(infos) - len(videos) - len(audios)} unreadable")
    by_meta = sum(1 for i in infos if i.timestamp_source == "metadata")
    print(f"timestamps: {by_meta} from metadata, {len(infos) - by_meta} from file mtime")
    broken = [i for i in infos if i.error]
    if broken:
        print("\nUnreadable:", file=sys.stderr)
        for i in broken:
            print(f"  {i.name}: {i.error}", file=sys.stderr)
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    results = [probe(p) for p in args.files]
    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
        return 0
    for info in results:
        print(f"{info.name}")
        print(f"  kind        {info.kind} ({info.container})")
        print(f"  duration    {_fmt_duration(info.duration)}  ({info.duration:.3f}s)")
        print(f"  video       {info.vcodec or '-'} {info.width}x{info.height} @ {info.fps or '-'}")
        print(f"  audio       {info.acodec or '-'} {info.channels or '-'}ch {info.sample_rate or '-'}Hz")
        print(f"  captured    {info.creation_time}  [{info.timestamp_source}]")
        if info.error:
            print(f"  error       {info.error}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    try:
        result = align(
            args.reference,
            args.target,
            window=args.window,
            max_offset=args.max_offset,
        )
    except SyncError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    ppm = None
    if args.drift:
        ppm = measure_drift(args.reference, args.target, result)

    payload = result.to_dict()
    if ppm is not None:
        payload["drift_ppm"] = round(ppm, 1)

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"offset      {result.offset:+.6f} s  ({result.offset * 1000:+.1f} ms)")
    print(f"confidence  {result.confidence:.3f} (r)")
    print(f"peak ratio  {result.peak_ratio:.1f}")
    if ppm is not None:
        print(f"drift       {ppm:+.1f} ppm")
    if not result.ok:
        print("\nLow confidence: check that the two files overlap and contain the same audio.", file=sys.stderr)
        return 1
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.WARNING)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    _progress(5, "Scanning media...")

    infos = scan(args.directory, recursive=not args.non_recursive, workers=args.workers)

    # The desktop app passes unchecked clips here so a scan only has to happen
    # once, while the timeline still respects the user's selection.
    excluded = {os.path.normcase(str(Path(p).resolve())) for p in (args.exclude or [])}
    if excluded:
        infos = [i for i in infos if os.path.normcase(i.path) not in excluded]

    if not infos:
        print(f"No media found in {args.directory}", file=sys.stderr)
        return 2

    broken = [i for i in infos if i.error]
    if broken:
        print(f"Skipping {len(broken)} unreadable file(s):", file=sys.stderr)
        for i in broken[:10]:
            print(f"  {i.name}: {i.error}", file=sys.stderr)

    videos, audios = split_kinds(infos)
    fps = _choose_fps(videos, args.fps)
    name = args.name or f"{Path(args.directory).name or 'timeline'} {args.mode}"

    print(f"scan: {len(videos)} video, {len(audios)} audio  |  fps {float(fps):g}", file=sys.stderr)
    _progress(35, "Analyzing clips...")

    _progress(45, "Building timeline...")
    if args.mode == "sort":
        timeline = build_sorted(
            videos,
            audios,
            fps,
            name=name,
            mode=args.layout,
            gap_cap=args.gap_cap,
            start=args.start,
            source_dir=str(Path(args.directory).resolve()),
        )
    else:
        def report(pair, index: int, total: int) -> None:
            if pair.audio is None:
                print(f"[{index}/{total}] {pair.video.name}: no audio matched", file=sys.stderr)
                return
            assert pair.sync is not None
            status = "ok" if pair.sync.ok else "weak"
            print(
                f"[{index}/{total}] {pair.video.name} <-> {pair.audio.name}"
                f"   offset {pair.sync.offset:+.3f}s  r={pair.sync.confidence:.2f}  [{status}]",
                file=sys.stderr,
            )

        pairs = resolve_pairs(
            videos,
            audios,
            window=args.pair_window,
            name_weight=args.name_weight,
            max_offset=args.max_offset,
            reuse_audio=args.reuse_audio,
            on_result=report,
        )
        drift = {}
        if args.drift:
            for pair in pairs:
                if pair.audio is not None and pair.sync is not None and pair.sync.ok:
                    drift[pair.audio.path] = measure_drift(pair.video.path, pair.audio.path, pair.sync)
        timeline = build_synced(
            pairs, fps, name=name, start=args.start,
            source_dir=str(Path(args.directory).resolve()),
            drift=drift,
        )

    _progress(75, "Writing timeline files...")
    json_path = out_dir / "timeline.json"
    timeline.save(json_path)

    formats = args.format or ["fcpxml", "premiere", "edl"]
    written = export_all(timeline, out_dir, formats)
    _progress(95, "Finalizing...")
    report = _write_report(timeline, out_dir / "report.csv")

    _progress(100, "Done")
    if args.json:
        print(
            json.dumps(
                {
                    "timeline": timeline.to_dict(),
                    "timeline_json": str(json_path),
                    "files": {fmt: str(path) for fmt, path in written.items()},
                    "report": str(report),
                    "warnings": timeline.warnings,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    _print_timeline(timeline)

    print("\nWrote:")
    print(f"  {json_path}")
    for fmt, path in written.items():
        print(f"  {path}  ({fmt})")
    print(f"  {report}")

    _print_warnings(timeline.warnings)
    return 0


def _print_timeline(timeline) -> None:
    fps = timeline.fps
    print()
    for track in timeline.tracks:
        rows = []
        for clip in sorted(track.clips, key=lambda c: c.record_in):
            rows.append(
                [
                    frames_to_timecode(clip.record_in, fps),
                    frames_to_timecode(clip.duration, fps),
                    f"{clip.duration / float(fps):.2f}s",
                    clip.name,
                    "" if clip.confidence is None else f"{clip.confidence:.2f}",
                ]
            )
        print(f"{track.name}  ({len(track.clips)} clip{'s' if len(track.clips) != 1 else ''})")
        print(_table(rows, ["record", "len", "seconds", "file", "r"]))
        print()
    print(f"timeline duration: {_fmt_duration(timeline.duration_seconds)} "
          f"({timeline.duration_frames} frames @ {float(fps):g})")


def cmd_export(args: argparse.Namespace) -> int:
    from .timeline import Timeline

    timeline = Timeline.load(args.timeline)
    if args.format:
        paths = export_all(timeline, Path(args.out), args.format)
        for fmt, path in paths.items():
            print(f"{fmt}: {path}")
    else:
        target = Path(args.out)
        if target.suffix:
            from .export import export

            print(export(timeline, args.format_single or "fcpxml", target))
    return 0


def cmd_import_resolve(args: argparse.Namespace) -> int:
    from .export import resolve_api

    _progress(10, "Opening DaVinci Resolve...")
    try:
        _progress(35, "Importing timeline...")
        name = resolve_api.import_fcpxml(
            args.file,
            args.name,
            project_name=args.project,
            same_project=args.same_project,
            launch=not args.no_launch,
            timeline_json=args.timeline_json,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _progress(100, "Done")
    print(f"imported timeline: {name}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    from .preview import build_preview

    try:
        payload = build_preview(args.file, buckets=args.buckets, width=args.width)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        kind = payload.get("kind")
        if kind == "audio":
            peaks = payload.get("waveform") or []
            print(f"{payload.get('path')}\n  kind      audio\n  waveform  {len(peaks)} buckets")
        else:
            thumb = payload.get("thumbnail")
            print(
                f"{payload.get('path')}\n  kind      video\n  thumbnail {'yes' if thumb else 'no'}"
            )
            if payload.get("thumbnail_error"):
                print(f"  error     {payload['thumbnail_error']}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .ffbin import find_ffmpeg

    ok = True
    ffmpeg = find_ffmpeg()
    print(f"ffmpeg        {ffmpeg or 'MISSING - audio sync will fall back to slow decoding'}")
    if not ffmpeg:
        ok = False
    try:
        import av

        print(f"pyav          {av.__version__}")
    except Exception as exc:  # noqa: BLE001
        print(f"pyav          MISSING ({exc})")
        ok = False
    try:
        import numpy

        print(f"numpy         {numpy.__version__}")
    except Exception as exc:  # noqa: BLE001
        print(f"numpy         MISSING ({exc})")
        ok = False
    print(f"python        {sys.version.split()[0]} ({sys.executable})")
    print(f"syncflow     {__version__}")

    try:
        from .export import resolve_api

        print(f"resolve app   {resolve_api.find_resolve_executable() or 'not found'}")
        print(f"resolve       {'connected' if resolve_api.is_available() else 'not running / scripting off'}")
    except Exception as exc:  # noqa: BLE001
        print(f"resolve       unavailable ({exc})")
    return 0 if ok else 1


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="syncflow",
        description="Sort media by capture time and build NLE timelines.",
    )
    parser.add_argument("--version", action="version", version=f"syncflow {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scan", help="list media and their capture timestamps")
    p.add_argument("directory")
    p.add_argument("--json", action="store_true")
    p.add_argument("-r", "--non-recursive", action="store_true", help="only the top folder")
    p.add_argument("--ext", nargs="+", help="extensions to include, e.g. mp4 wav")
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("probe", help="inspect specific files")
    p.add_argument("files", nargs="+")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("sync", help="find the offset between a reference and a target recording")
    p.add_argument("reference", help="camera clip (scratch audio)")
    p.add_argument("target", help="recorder / mixer audio")
    p.add_argument("--window", type=float, default=20.0, help="seconds of audio to match on")
    p.add_argument("--max-offset", type=float, default=300.0, help="search range in seconds")
    p.add_argument("--drift", action="store_true", help="estimate clock drift between devices")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("build", help="scan a folder, build a timeline, export it")
    p.add_argument("directory")
    p.add_argument("--out", "-o", required=True, help="output folder")
    p.add_argument("--mode", choices=["sort", "sync"], default="sort",
                   help="sort = capture order, sync = waveform-aligned pairs")
    p.add_argument("--layout", choices=["sequential", "absolute"], default="sequential",
                   help="sort mode: butt-join clips or keep real gaps")
    p.add_argument("--fps", default="auto", help="timeline frame rate, or auto")
    p.add_argument("--gap-cap", type=float, default=5.0,
                   help="absolute layout: longest gap to preserve, in seconds (0 = no cap)")
    p.add_argument("--start", type=float, default=0.0, help="start offset in seconds")
    p.add_argument("--pair-window", type=float, default=3600.0,
                   help="sync mode: max seconds between video and audio start times")
    p.add_argument("--name-weight", type=float, default=0.35,
                   help="sync mode: how much filename similarity influences pairing")
    p.add_argument("--reuse-audio", action=argparse.BooleanOptionalAction, default=None,
                   help="let one recorder file serve several cameras (default: auto)")
    p.add_argument("--max-offset", type=float, default=300.0, help="sync search range in seconds")
    p.add_argument("--drift", action="store_true", help="estimate clock drift (slower)")
    p.add_argument("--format", nargs="+", default=None,
                   help=f"output formats: {', '.join(available_formats())}")
    p.add_argument("--exclude", nargs="+", default=None, metavar="PATH",
                   help="media files to leave out of the timeline")
    p.add_argument("--name", default=None, help="timeline name")
    p.add_argument("--json", action="store_true", help="print a machine-readable summary")
    p.add_argument("-r", "--non-recursive", action="store_true")
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("export", help="re-export a saved timeline.json")
    p.add_argument("timeline")
    p.add_argument("--out", "-o", required=True)
    p.add_argument("--format", nargs="+")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import-resolve", help="send an FCPXML timeline to a running Resolve")
    p.add_argument("file")
    p.add_argument("--name", default=None, help="timeline name inside Resolve")
    p.add_argument("--project", default=None,
                   help="Resolve project name to create (default: timeline name)")
    p.add_argument("--same-project", action="store_true",
                   help="add a new timeline to the open project instead of creating one")
    p.add_argument("--timeline-json", default=None,
                   help="timeline JSON to place separate recorder/folder audio tracks via Resolve API")
    p.add_argument("--no-launch", action="store_true",
                   help="do not start Resolve if it is closed")
    p.set_defaults(func=cmd_import_resolve)

    p = sub.add_parser("preview", help="generate a thumbnail or waveform preview for one file")
    p.add_argument("file")
    p.add_argument("--json", action="store_true")
    p.add_argument("--buckets", type=int, default=160, help="waveform bucket count")
    p.add_argument("--width", type=int, default=480, help="thumbnail width in pixels")
    p.set_defaults(func=cmd_preview)

    p = sub.add_parser("doctor", help="check the environment")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())




