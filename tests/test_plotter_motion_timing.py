from types import SimpleNamespace

import pytest

from inkstruct.plotter.motion_timing import MotionLimits, path_seconds


LIMITS = MotionLimits((6000., 6000., 6000.), (100., 100., 100.), .01)


def stroke(*points):
    return SimpleNamespace(points=points)


def test_setting_read_requires_unambiguous_rates_and_acceleration():
    lines = ["$11=0.010 (junction)", "$110=6000", "$111=6000", "$112=6000",
             "$120=100", "$121=100", "$122=100"]
    assert MotionLimits.from_grbl(lines) == LIMITS
    assert MotionLimits.from_grbl(lines[1:]).junction_deviation is None
    assert MotionLimits.from_grbl(lines[:-1]) is None
    assert MotionLimits.from_grbl(lines + ["$122=101"]) is None


def test_long_straight_retains_velocity_across_collinear_vertices():
    one = [stroke((0, 0), (200, 0))]
    split = [stroke((0, 0), (50, 0), (55, 0), (150, 0), (200, 0))]
    corner = [stroke((0, 0), (100, 0), (100, 100))]
    estimate = lambda s: path_seconds(s, (0, 0, 0), 0, 0, 6000, 6000, LIMITS)[0]
    assert estimate(one) == pytest.approx(3.)
    assert estimate(split) == pytest.approx(3.)
    assert estimate(corner) > estimate(split)


def test_short_moves_and_z_limits_contribute_to_suffix():
    strokes = [stroke((2, 0), (3, 0)), stroke((3, 0), (4, 0))]
    values = path_seconds(strokes, (0, 0, 0), 0, -1, 6000, 600, LIMITS)
    lower_z_accel = MotionLimits(LIMITS.rates, (100., 100., 25.), 0.)
    slow = path_seconds(strokes, (0, 0, 0), 0, -1, 6000, 600, lower_z_accel)
    assert values[0] > values[1] > values[2] == 0
    assert slow[0] > values[0]
    assert slow[1] == pytest.approx(1.)
