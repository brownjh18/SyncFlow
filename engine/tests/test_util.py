from datetime import datetime, timezone
from fractions import Fraction

import pytest

from syncflow.util import (
    frames_to_timecode,
    parse_timestamp,
    pathurl,
    seconds_to_frames,
    snap_fps,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2024-05-12T18:33:02.000000Z", datetime(2024, 5, 12, 18, 33, 2, tzinfo=timezone.utc)),
        ("2024-05-12T18:33:02Z", datetime(2024, 5, 12, 18, 33, 2, tzinfo=timezone.utc)),
        ("2024-05-12T18:33:02+0000", datetime(2024, 5, 12, 18, 33, 2, tzinfo=timezone.utc)),
        ("2024-05-12T18:33:02-0400", datetime(2024, 5, 12, 22, 33, 2, tzinfo=timezone.utc)),
        ("2024:05:12 18:33:02", None),  # naive -> local tz, compare separately
    ],
)
def test_parse_timestamp(raw, expected):
    got = parse_timestamp(raw)
    if expected is None:
        assert got is not None
        assert (got.year, got.month, got.day) == (2024, 5, 12)
    else:
        assert got == expected


def test_parse_timestamp_epoch_and_garbage():
    assert parse_timestamp("1715538782").year == 2024
    assert parse_timestamp("1715538782000").year == 2024
    assert parse_timestamp("") is None
    assert parse_timestamp(None) is None
    assert parse_timestamp("not a date") is None


def test_snap_fps():
    assert snap_fps(23.976) == Fraction(24000, 1001)
    assert snap_fps(29.97) == Fraction(30000, 1001)
    assert snap_fps(59.94) == Fraction(60000, 1001)
    assert snap_fps(25.0) == 25
    assert snap_fps(None) == 25


def test_drop_frame_timecode():
    # Reference points from SMPTE 12M: at 29.97 the first minute is 1800 frames
    # long on the clock but labeled 00:01:00;02.
    fps = Fraction(30000, 1001)
    assert frames_to_timecode(0, fps, drop_frame=True) == "00:00:00;00"
    assert frames_to_timecode(1798, fps, drop_frame=True) == "00:00:59;28"
    assert frames_to_timecode(1800, fps, drop_frame=True) == "00:01:00;02"
    assert frames_to_timecode(17982, fps, drop_frame=True) == "00:10:00;00"
    assert frames_to_timecode(107892, fps, drop_frame=True) == "01:00:00;00"


def test_non_drop_timecode():
    assert frames_to_timecode(0, 25) == "00:00:00:00"
    assert frames_to_timecode(25 * 61 + 12, 25) == "00:01:01:12"
    assert frames_to_timecode(24, Fraction(24000, 1001)) == "00:00:01:00"


def test_seconds_to_frames():
    assert seconds_to_frames(1.0, 25) == 25
    assert seconds_to_frames(1.0, Fraction(30000, 1001)) == 30
    assert seconds_to_frames(0.019, 25) == 0
    assert seconds_to_frames(0.021, 25) == 1


def test_pathurl_windows_style(tmp_path):
    p = tmp_path / "my clip.mov"
    p.write_bytes(b"x")
    url = pathurl(p)
    assert url.startswith("file://localhost/")
    assert " " not in url
    assert "my%20clip.mov" in url
