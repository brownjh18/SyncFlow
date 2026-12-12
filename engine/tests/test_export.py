import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from syncflow.export import edl, export_all, fcpxml
from syncflow.probe import MediaInfo
from syncflow.timeline import build_sorted, build_synced, Pair
from syncflow.sync import SyncResult


def media(name, kind="video", start=0.0, duration=5.0, fps=25.0):
    stamp = datetime.fromtimestamp(start, timezone.utc).isoformat()
    return MediaInfo(
        path=str(Path("C:/media") / name),
        name=name,
        kind=kind,
        duration=duration,
        fps=fps if kind == "video" else None,
        width=1920 if kind == "video" else 0,
        height=1080 if kind == "video" else 0,
        vcodec="h264" if kind == "video" else None,
        acodec="aac" if kind == "video" else "pcm_s16le",
        sample_rate=48000,
        channels=2,
        creation_time=stamp,
        timestamp_source="metadata",
        timestamp_raw=None,
        size_bytes=10,
        mtime=stamp,
        container="mov",
    )


def _timeline():
    videos = [media("cam-a.mov", start=0), media("cam b.mov", start=30)]
    audios = [media("rec.wav", kind="audio", start=1, duration=60)]
    return build_sorted(videos, audios, Fraction(25))


def test_fcpxml_structure():
    tl = _timeline()
    root = ET.fromstring(fcpxml.build(tl))

    assert root.tag == "fcpxml"
    assert root.get("version") == "1.9"

    resources = root.find("resources")
    formats = resources.findall("format")
    assets = resources.findall("asset")
    assert len(formats) >= 1
    assert len(assets) == 3  # two videos + one recorder file

    sequence = root.find("library/event/project/sequence")
    assert sequence is not None
    assert sequence.get("tcStart") == "3600s"
    spine = sequence.find("spine")
    clips = spine.findall("asset-clip")
    assert len(clips) == 3
    # Primary storyline starts at the 1-hour origin and is frame-quantized.
    assert clips[0].get("offset") == "3600s"
    assert clips[0].get("duration") == "5s"

    # Audio lives on lane -1 and is a connected clip.
    audio_clip = [c for c in clips if c.get("lane") == "-1"]
    assert len(audio_clip) == 1

    # Every asset points at a real file URL.
    for asset in assets:
        rep = asset.find("media-rep")
        assert rep is not None
        assert rep.get("src").startswith("file://localhost/")


def test_fcpxml_uses_frame_rationals_for_2997():
    tl = build_sorted([media("a.mov", fps=29.97)], [], Fraction(30000, 1001))
    root = ET.fromstring(fcpxml.build(tl))
    fmt = root.find("resources/format")
    assert fmt.get("frameDuration") == "1001/30000s"


def test_fcpxml_escapes_names():
    tl = build_sorted([media('bad & <name> "x".mov')], [], Fraction(25))
    xml_text = fcpxml.build(tl)
    assert "&amp;" in xml_text and "&lt;name&gt;" in xml_text
    ET.fromstring(xml_text)  # must still parse


def test_fcpxml_sync_lanes_and_offsets():
    video = media("cam.mov", start=0, duration=10)
    audio = media("rec.wav", kind="audio", start=0, duration=30)
    sync = SyncResult(
        offset=2.0, confidence=0.93, peak_ratio=9.0, window_start=1.0,
        sample_rate=8000, ref_path=video.path, tgt_path=audio.path,
    )
    tl = build_synced([Pair(video=video, audio=audio, sync=sync, group="g001")], Fraction(25))
    root = ET.fromstring(fcpxml.build(tl))
    spine = root.find("library/event/project/sequence/spine")
    cam_audio = root.find("library/event/project/sequence/spine/asset-clip[@lane='-1']")
    rec_audio = root.find("library/event/project/sequence/spine/asset-clip[@lane='-2']")
    assert cam_audio is not None
    assert cam_audio.get("srcEnable") == "audio"
    assert rec_audio is not None
    assert rec_audio.get("start") == "3602s"  # 1-hour origin + 2 s trimmed off the recorder head
    video_clip = [c for c in spine.findall("asset-clip") if c.get("lane") is None][0]
    assert video_clip.get("srcEnable") == "video"  # camera audio is on its own track


def test_edl_structure():
    tl = _timeline()
    text = edl.build(tl)
    assert text.startswith("TITLE: SyncFlow Sort")
    assert "FCM: NON-DROP FRAME" in text
    assert "001  AX" in text
    assert "* FROM CLIP NAME: cam-a.mov" in text
    assert "00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00" in text


def test_edl_drop_frame_for_2997():
    tl = build_sorted([media("a.mov", fps=29.97)], [], Fraction(30000, 1001))
    text = edl.build(tl)
    assert "FCM: DROP FRAME" in text
    assert ";" in text.splitlines()[3]


def test_export_all_writes_three_files(tmp_path):
    tl = _timeline()
    written = export_all(tl, tmp_path, ["fcpxml", "premiere", "edl"])
    assert set(written) == {"fcpxml", "premiere", "edl"}
    assert written["fcpxml"].suffix == ".fcpxml"
    assert written["premiere"].suffix == ".xml"
    assert written["edl"].suffix == ".edl"
    for path in written.values():
        assert path.is_file() and path.stat().st_size > 100
