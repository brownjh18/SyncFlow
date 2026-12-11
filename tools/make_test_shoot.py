"""Generate a synthetic multi-camera shoot for testing the engine.

Creates a recorder WAV plus several camera clips whose scratch audio is a slice
of that same recording, with capture timestamps spaced the way a real shoot
would be. The true offsets are printed so you can compare against what
``syncflow sync`` reports.

    python tools/make_test_shoot.py %TEMP%\\shoot
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from syncflow.ffbin import find_ffmpeg

# (camera clip name, source start in the master recording, clip length, start offset)
CLIPS = [
    ("C0001.MP4", 10.0, 25.0, 0.0),
    ("C0002.MP4", 45.0, 25.0, 40.0),
    ("C0003.MP4", 80.0, 20.0, 130.0),
]

TONE = "sin(2*PI*(180+7*t)*t)+0.4*sin(2*PI*(1200+40*sin(0.5*t))*t)+0.06*random(0)"


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg failed:\n{' '.join(cmd)}\n{proc.stderr[-2000:]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--fps", default="25")
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--master-seconds", type=float, default=110.0)
    ap.add_argument("--start-time", default="2024-05-12T18:00:00Z")
    args = ap.parse_args()

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise SystemExit("ffmpeg not found; install imageio-ffmpeg or put ffmpeg on PATH")

    out = Path(args.out_dir)
    if out.exists():
        shutil.rmtree(out)
    (out / "recorder").mkdir(parents=True)
    (out / "cam").mkdir(parents=True)

    master = out / "recorder" / "TAKE01.wav"
    print(f"master recording -> {master}")
    run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"aevalsrc='{TONE}':s=48000:d={args.master_seconds}",
        "-c:a", "pcm_s24le", str(master),
    ])

    start = datetime.fromisoformat(args.start_time.replace("Z", "+00:00"))
    for name, src_start, length, offset in CLIPS:
        target = out / "cam" / name
        stamp = (start + timedelta(seconds=offset)).astimezone(timezone.utc)
        print(f"{name:<12} true offset {src_start:6.2f}s  captured {stamp.isoformat()}")
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={args.size}:rate={args.fps}:duration={length}",
            "-ss", f"{src_start}", "-t", f"{length}", "-i", str(master),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            "-metadata", f"creation_time={stamp.strftime('%Y-%m-%dT%H:%M:%S.000000Z')}",
            str(target),
        ])

    print(f"\nshoot written to {out}")
    print("expected offsets:", ", ".join(f"{c[0]}={c[1]:.1f}s" for c in CLIPS))


if __name__ == "__main__":
    main()
