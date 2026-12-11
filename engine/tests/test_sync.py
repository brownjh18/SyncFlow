import numpy as np
import pytest

from syncflow.sync import SyncError, align_arrays, _correlate, _pearson

SR = 8000


def _signal(seconds=60, seed=7):
    rng = np.random.default_rng(seed)
    return rng.standard_normal(int(seconds * SR)).astype(np.float32)


def test_recovers_positive_lag_exactly():
    ref = _signal(30)
    lag = 12_345
    tgt = np.zeros(SR * 60, dtype=np.float32)
    tgt[lag : lag + len(ref)] = ref

    found, confidence, ratio = align_arrays(ref, tgt, sr=SR, window=10, max_offset=40)
    assert found == lag, f"expected {lag}, got {found}"
    assert confidence > 0.99
    assert ratio > 3


def test_recovers_negative_lag():
    ref = _signal(30)
    lag = -2_500
    tgt = np.zeros(SR * 40, dtype=np.float32)
    start = -lag
    tgt[: len(ref) - start] = ref[start:]

    found, confidence, _ = align_arrays(ref, tgt, sr=SR, window=10, max_offset=40)
    assert found == lag, f"expected {lag}, got {found}"
    assert confidence > 0.9


def test_lag_beyond_search_range_is_low_confidence():
    ref = _signal(10)
    tgt = np.zeros(SR * 40, dtype=np.float32)
    tgt[SR * 30 : SR * 30 + len(ref)] = ref

    found, confidence, _ = align_arrays(ref, tgt, sr=SR, window=5, max_offset=5)
    assert abs(found) <= 5 * SR  # stayed inside the search window
    assert confidence < 0.9  # and reported that it is not trustworthy


def test_correlation_rejects_silence():
    silent = np.zeros(SR * 5, dtype=np.float32)
    with pytest.raises(SyncError):
        align_arrays(silent[: SR // 4], silent, sr=SR, window=2, max_offset=5)


def test_correlate_index_mapping():
    a = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    b = np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    vals, max_lag = _correlate(a, b, 4)
    assert max_lag == 4
    # b[2] aligns with a[0] -> index max_lag + 2
    assert vals[max_lag + 2] == pytest.approx(vals.max(), rel=1e-6)


def test_pearson_range():
    x = np.arange(100, dtype=np.float32)
    assert _pearson(x, x) == pytest.approx(1.0)
    assert _pearson(x, -x) == pytest.approx(-1.0)
    assert abs(_pearson(x, np.random.default_rng(1).standard_normal(100).astype(np.float32))) < 0.4
