import math

import pytest
import stats


def test_identical_blocks_give_unit_ratio():
    r = stats.bootstrap_ucb([100.0] * 10, [100.0] * 10, 2000, 541, 0.95)
    assert r["ratio_ucb"] == pytest.approx(1.0)
    assert r["ratio_median"] == pytest.approx(1.0)


def test_constant_halving():
    r = stats.bootstrap_ucb([100, 120, 90, 110], [50, 60, 45, 55], 2000, 541, 0.95)
    assert r["ratio_ucb"] == pytest.approx(0.5)
    assert r["ratio_geomean"] == pytest.approx(0.5)


def test_ucb_above_point_estimate_and_deterministic():
    base = [100, 104, 98, 101, 97, 103, 99, 102, 100, 96]
    cand = [80, 95, 70, 82, 88, 75, 90, 79, 85, 77]
    a = stats.bootstrap_ucb(base, cand, 10000, 541, 0.95)
    b = stats.bootstrap_ucb(base, cand, 10000, 541, 0.95)
    assert a == b
    assert a["ratio_ucb"] > a["ratio_geomean"]
    geo = math.exp(sum(math.log(c / x) for x, c in zip(base, cand)) / len(base))
    assert a["ratio_geomean"] == pytest.approx(geo)
    assert stats.bootstrap_ucb(base, cand, 10000, 7, 0.95)["ratio_ucb"] != a["ratio_ucb"]


def test_rejects_mismatched_blocks():
    with pytest.raises(ValueError):
        stats.bootstrap_ucb([1, 2], [1], 100, 1, 0.95)
