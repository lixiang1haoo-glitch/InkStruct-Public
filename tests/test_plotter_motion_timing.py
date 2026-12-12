from types import SimpleNamespace

import pytest

from inkstruct.plotter.motion_timing import (
    ActiveWritingTime, MotionLimits, WritingEstimate, estimate_writing, openink_motion_command_suffix, openink_transport_timing, path_seconds,
)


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


def test_openink_count_keeps_approach_and_lifts_and_resets_at_each_stroke():
    strokes = [stroke((1, 1), (2, 1), (2.0001, 1), (3, 1), (2, 1)), stroke((2, 1))]
    assert openink_motion_command_suffix(strokes) == [11, 3, 0]
    assert openink_motion_command_suffix(strokes[1:]) == [5, 0]
    n1 = openink_transport_timing("[VER:1.1f / CX-Elite V2.1.003:]")
    assert n1.suffix([11, 3, 0]) == pytest.approx([.051935, .018555, 0.])
    assert openink_transport_timing("unknown") is None

def test_writing_estimate_combines_each_bottleneck_then_updates_only_the_tail():
    transport = openink_transport_timing("CX-Elite")
    job = estimate_writing([3.02, 3., 0.], [1002, 2, 0], transport)
    expected = transport.estimate(1000, 1) + 3.
    assert job.seconds == pytest.approx([expected, 3., 0.])
    assert job.remaining(0, 100.) == pytest.approx(expected + .020)
    assert job.remaining(1, 6.) == job.remaining(1)
    assert job.remaining(1, 1.) == job.remaining(1)
    assert job.remaining(2, 60.) == 0.


def test_writing_estimate_ramps_between_20_and_60_calibrated_seconds():
    job = WritingEstimate((200., 190., 180., 170., 0.), scale=2.)
    assert job.remaining(0, 61.) == job.remaining(0)
    assert job.remaining(1, 80.) == job.remaining(1)
    assert job.remaining(2, 100.) == pytest.approx(180 * 2 * 1.5 + .020)
    assert job.remaining(3, 20.) == pytest.approx(170 * 2 * .5 + .020)


def test_active_time_excludes_only_confirmed_pause_and_only_once():
    clock = ActiveWritingTime(10.)
    clock.phase("pausing", 12.)
    assert clock.elapsed(13.) == 3.
    clock.phase("paused", 14.)
    clock.phase("paused", 15.)
    assert clock.elapsed(120.) == 4.
    clock.phase("running", 124.)
    assert clock.elapsed(125.) == 5.
    clock.phase("running", 126.)
    assert clock.elapsed(127.) == 7.
    assert clock.had_pause
