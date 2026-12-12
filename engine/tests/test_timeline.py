from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from syncflow.probe import MediaInfo
from syncflow.timeline import (
    build_sorted,
    build_synced,
    pair_by_time,
    resolve_pairs,
    Pair,
)
from syncflow.sync import SyncResult

FPS = Fraction(25)


def media(name, kind="video", start=0.0, duration=5.0, fps=25.0, channels=2):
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
        channels=channels,
        creation_time=stamp,
        timestamp_source="metadata",
        timestamp_raw=None,
        size_bytes=1024,
        mtime=stamp,
        container="mov",
    )


def clip_frames(track):
    return [(c.record_in, c.source_in, c.duration) for c in sorted(track.clips, key=lambda c: c.record_in)]


def test_sequential_butt_joins():
    videos = [media("b.mov", start=10), media("a.mov", start=0), media("c.mov", start=25)]
    tl = build_sorted(videos, [], FPS, mode="sequential")
    assert clip_frames(tl.track("video")) == [(0, 0, 125), (125, 0, 125), (250, 0, 125)]
    assert tl.duration_frames == 375


def test_absolute_keeps_gaps_but_caps_them():
    videos = [media("a.mov", start=0), media("b.mov", start=10), media("c.mov", start=25)]
    tl = build_sorted(videos, [], FPS, mode="absolute", gap_cap=3.0)
    # 0s, 10s (gap 5s clamped to 3s), 25s (12s gap clamped to 3s)
    assert clip_frames(tl.track("video")) == [(0, 0, 125), (200, 0, 125), (400, 0, 125)]
    assert tl.duration_frames == 525


def test_absolute_without_cap():
    videos = [media("a.mov", start=0), media("b.mov", start=10)]
    tl = build_sorted(videos, [], FPS, mode="absolute", gap_cap=None)
    assert clip_frames(tl.track("video")) == [(0, 0, 125), (250, 0, 125)]


def test_video_and_audio_get_separate_tracks():
    videos = [media("a.mov", start=0)]
    audios = [media("rec.wav", kind="audio", start=2, duration=30)]
    tl = build_sorted(videos, audios, FPS)
    assert tl.track("video", 1) is not None
    assert tl.track("audio", 1) is not None
    assert len(tl.track("audio", 1).clips) == 1


def test_start_offset_shifts_everything():
    videos = [media("a.mov", start=0)]
    tl = build_sorted(videos, [], FPS, start=2.0)
    assert clip_frames(tl.track("video"))[0][0] == 50


def test_pair_by_time_prefers_closest_clock():
    videos = [media("vid1.mov", start=100), media("vid2.mov", start=500)]
    audios = [
        media("audioA.wav", kind="audio", start=505, duration=60),
        media("audioB.wav", kind="audio", start=98, duration=60),
    ]
    pairs = pair_by_time(videos, audios, window=3600)
    assert [p.audio.name for p in pairs] == ["audioB.wav", "audioA.wav"]


def test_pair_by_time_leaves_unmatched_video_alone():
    videos = [media("vid1.mov", start=100)]
    audios = [media("far.wav", kind="audio", start=100_000, duration=60)]
    pairs = pair_by_time(videos, audios, window=60)
    assert pairs[0].audio is None


def _sync(offset):
    return SyncResult(
        offset=offset, confidence=0.9, peak_ratio=8.0,
        window_start=1.0, sample_rate=8000,
        ref_path="v", tgt_path="a",
    )


def test_sync_positive_offset_trims_audio_head():
    video = media("cam.mov", start=0, duration=10)
    audio = media("rec.wav", kind="audio", start=-2, duration=30)
    pair = Pair(video=video, audio=audio, sync=_sync(2.0), group="g001")
    tl = build_synced([pair], FPS)
    v = tl.track("video", 1).clips[0]
    cam = tl.track("audio", 1).clips[0]
    rec = tl.track("audio", 2).clips[0]
    assert (v.record_in, v.source_in) == (0, 0)
    assert (cam.record_in, cam.source_in) == (0, 0)
    assert cam.src_enable == "audio"
    assert (rec.record_in, rec.source_in) == (0, 50)  # 2s trimmed from audio head
    assert rec.duration == 250
    assert rec.residual_ms == 0.0


def test_sync_negative_offset_trims_video_head():
    video = media("cam.mov", start=0, duration=10)
    audio = media("rec.wav", kind="audio", start=-2, duration=30)
    pair = Pair(video=video, audio=audio, sync=_sync(-1.2), group="g001")
    tl = build_synced([pair], FPS)
    v = tl.track("video", 1).clips[0]
    cam = tl.track("audio", 1).clips[0]
    rec = tl.track("audio", 2).clips[0]
    assert v.source_in == 30  # 1.2s * 25
    assert cam.source_in == 30
    assert rec.source_in == 0
    assert rec.duration == v.duration


def test_sync_reports_subframe_residual():
    video = media("cam.mov", start=0, duration=10)
    audio = media("rec.wav", kind="audio", start=-2, duration=30)
    pair = Pair(video=video, audio=audio, sync=_sync(2.013), group="g001")
    tl = build_synced([pair], FPS)
    assert abs(tl.track("audio", 2).clips[0].residual_ms) > 0.1


def test_sync_weak_match_adds_warning():
    video = media("cam.mov", start=0, duration=10)
    audio = media("rec.wav", kind="audio", start=-2, duration=30)
    weak = _sync(1.0)
    weak.confidence = 0.05
    pair = Pair(video=video, audio=audio, sync=weak, group="g001")
    tl = build_synced([pair], FPS)
    assert any("weak waveform match" in w for w in tl.warnings)


def test_timeline_roundtrip(tmp_path):
    tl = build_sorted([media("a.mov")], [], FPS, name="Round Trip")
    path = tl.save(tmp_path / "timeline.json")
    again = type(tl).load(path)
    assert again.name == "Round Trip"
    assert again.fps == FPS
    assert len(list(again.all_clips())) == 1
    assert again.duration_frames == tl.duration_frames


def _fake_align(offset=1.0, confidence=0.9):
    def fake(ref, tgt, **kwargs):
        return SyncResult(
            offset=offset, confidence=confidence, peak_ratio=8.0,
            window_start=0.0, sample_rate=8000, ref_path=str(ref), tgt_path=str(tgt),
        )

    return fake


def test_resolve_pairs_reuses_one_long_recorder(monkeypatch):
    import syncflow.sync as syncmod

    calls = []

    def fake(ref, tgt, **kwargs):
        calls.append(str(ref))
        return _fake_align()(ref, tgt)

    monkeypatch.setattr(syncmod, "align", fake)

    videos = [media("a.mov", start=0), media("b.mov", start=10), media("c.mov", start=20)]
    audios = [media("rec.wav", kind="audio", start=0, duration=120)]
    pairs = resolve_pairs(videos, audios)

    assert all(pair.audio is not None for pair in pairs)
    assert len(calls) == 3


def test_resolve_pairs_consumes_audio_when_counts_match(monkeypatch):
    import syncflow.sync as syncmod

    monkeypatch.setattr(syncmod, "align", _fake_align())

    videos = [media("a.mov", start=0), media("b.mov", start=100)]
    audios = [
        media("a.wav", kind="audio", start=0, duration=30),
        media("b.wav", kind="audio", start=100, duration=30),
    ]
    pairs = resolve_pairs(videos, audios)
    assigned = [pair.audio.path for pair in pairs]
    assert len(set(assigned)) == 2


def test_resolve_pairs_falls_through_to_a_confident_match(monkeypatch):
    import syncflow.sync as syncmod

    def fake(ref, tgt, **kwargs):
        confident = "good" in str(tgt)
        return SyncResult(
            offset=3.0, confidence=0.95 if confident else 0.02,
            peak_ratio=8.0 if confident else 1.1, window_start=0.0,
            sample_rate=8000, ref_path=str(ref), tgt_path=str(tgt),
        )

    monkeypatch.setattr(syncmod, "align", fake)

    video = media("cam.mov", start=0)
    audios = [
        media("bad.wav", kind="audio", start=0, duration=30),
        media("good.wav", kind="audio", start=0, duration=30),
    ]
    pairs = resolve_pairs([video], audios)
    assert pairs[0].audio.name == "good.wav"
    assert pairs[0].sync.confidence > 0.9
