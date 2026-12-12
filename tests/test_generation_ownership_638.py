import numpy as np
import pytest

from inkstruct.v634.archive import Region
from inkstruct.v638.ownership import check_zha, outside, points


def glyph(*strokes):
    sample = {"character": "乍", "strokes": strokes}
    return Region(sample, "root", list(range(len(strokes))))


HEAD = [(35, 10), (30, 28), (19, 41), (32, 30), (54, 30), (78, 24)]
STEM = [(47, 32), (47, 68), (46, 100)]
UPPER = [(47, 45), (62, 44), (76, 42)]
LOWER = [(47, 66), (63, 67), (73, 65)]


def test_transfer_removes_taps_without_mutating_the_replay_sample():
    original = glyph(HEAD, STEM, UPPER, LOWER, [(0, 105), (0, 106)], [(90, 0), (90, 1)])
    kept, reason = check_zha(original)
    assert kept == [0, 1, 2, 3]
    assert reason == "剔除误触点"
    assert len(original.sample["strokes"]) == 6


def test_transfer_accepts_retraced_rails_as_a_single_pen_path():
    original = glyph(HEAD, STEM, [*UPPER, (78, 60), *reversed(LOWER)])
    assert check_zha(original)[0] == [0, 1, 2]


@pytest.mark.parametrize("fault", ["missing_rail", "neighbor_ink"])
def test_transfer_rejects_malformed_component(fault):
    if fault == "missing_rail":
        original = glyph(HEAD, STEM, UPPER)
    else:
        original = glyph(HEAD, STEM, UPPER, [*LOWER, (4, 90), (0, 100)])
    assert check_zha(original)[0] is None


def test_ownership_distinguishes_short_exit_from_neighbor_stroke():
    left = np.array([[0.2, 0.1], [0.2, 0.9]])
    right = np.array([[0.7, 0.28], [0.61, 0.71]])
    guides = points([left, right])
    assert not outside(points([left, right]), [0], guides, [0])
    assert outside(points([left, right]), [0, 1], guides, [0])
