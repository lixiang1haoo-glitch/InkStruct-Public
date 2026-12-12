import copy

import numpy as np
import pytest

from inkstruct.v638.interpolation import Stroke, interpolated_candidates


def glyph(*strokes, char="云"):
    return {"character": char, "strokes": [
        {"order": i, "points": [{"x": x, "y": y} for x, y in stroke]}
        for i, stroke in enumerate(strokes, start=1)
    ]}


def across(y):
    return [(.2, y), (.8, y)]


def results(originals, count):
    return list(interpolated_candidates(originals, count))


def test_eligibility_and_distinct_parents():
    a, b = glyph(across(.2)), glyph(across(.3))
    for parents, count in (([], 4), ([a], 4), ([a, b], 2), ([a, b], 1)):
        assert not results(parents, count)
    assert not results([a, glyph(across(.3), char="二")], 4)
    assert not results([a, glyph(across(.3), across(.6))], 4)


@pytest.mark.parametrize(("difference", "expected"), [(.02, 1), (.01999, 0), (.0, 0)])
def test_one_percent_is_inclusive(difference, expected):
    rows = results([glyph(across(.2)), glyph(across(.2 + difference))], 3)
    assert len(rows) == expected
    if rows:
        assert rows[0][:3] == (0, 1, .5)
        assert all(p["y"] == pytest.approx(.21) for p in rows[0][3][0]["points"])


def test_equal_stroke_weight_and_33_arc_length_stations():
    # Only the short stroke moves. Differences due solely to its duration
    # and sampling density must not affect the equally weighted RMS.
    long_line = [(x, .2) for x in np.linspace(.02, .99, 101)]
    short = [(.3, .7), (.35, .7)]
    a = glyph(long_line, short)
    dy = .03
    b = glyph([long_line[0], long_line[-1]], [(x, y + dy) for x, y in short])
    _, _, _, strokes = results([a, b], 3)[0]
    sa = np.asarray([Stroke.read(s).samples for s in a["strokes"]])
    child = np.asarray([Stroke.read(s).samples for s in strokes])
    assert child.shape == (2, 33, 2)
    assert np.sqrt(np.square(child - sa).sum(axis=2).mean()) == pytest.approx(.5 * dy / np.sqrt(2))


def test_determinism_parent_priority_and_dedup_against_new_candidates():
    originals = [glyph(across(.2)), glyph(across(.24))]
    backup = copy.deepcopy(originals)
    found = results(originals, 9)
    assert originals == backup
    assert found == results(originals, 9)
    assert len(found) == 3
    assert all((i, j) == (0, 1) for i, j, *_ in found)
    ys = sorted([.2, .24] + [s[0]["points"][0]["y"] for _, _, _, s in found])
    assert np.diff(ys) == pytest.approx([.01] * 4)
    assert len(results(originals, 3)) == 1


def test_reordered_parallel_strokes_keep_gap_and_left_pen_order():
    a = glyph(across(.20), across(.36))
    b = glyph(across(.40), across(.24))
    _, _, _, strokes = results([a, b], 3)[0]
    assert [s["order"] for s in strokes] == [1, 2]
    assert [s["right_stroke_order"] for s in strokes] == [2, 1]
    assert [s["points"][0]["y"] for s in strokes] == pytest.approx([.22, .38])


def test_ambiguous_parallel_strokes_reverse_or_missing_corner_are_rejected():
    a = glyph(across(.21), across(.21))
    b = glyph(across(.23), across(.24))
    assert not results([a, b], 4)
    assert not results([glyph(across(.21)), glyph(across(.25)[::-1])], 4)
    turned = glyph([(.2, .2), (.7, .2), (.7, .6)])
    assert not results([turned, glyph([(.2, .24), (.7, .6)])], 4)


def test_different_turn_positions_match_before_blending():
    a = glyph([(.2, .2), (.75, .2), (.75, .6)])
    b = glyph([(.21, .13), (.65, .13), (.65, .89)])
    _, _, _, [stroke] = results([a, b], 3)[0]
    xy = np.array([[p["x"], p["y"]] for p in stroke["points"]])
    elbow = np.array([.7, .165])
    pivot = int(np.linalg.norm(xy - elbow, axis=1).argmin())
    assert xy[pivot] == pytest.approx(elbow)
    assert np.allclose(xy[:pivot + 1, 1], elbow[1])
    assert np.allclose(xy[pivot:, 0], elbow[0])


def test_recorded_crossing_and_taps_may_be_interpolated():
    a = glyph(across(.3), [(.4, .15), (.4, .65)], [(.7, .7)])
    b = glyph(across(.35), [(.45, .13), (.45, .67)], [(.73, .72)])
    *_, strokes = results([a, b], 3)[0]
    assert len(strokes) == 3
    assert len(strokes[-1]["points"]) == 1
    assert strokes[-1]["points"][0] == pytest.approx({"x": .715, "y": .71})


def test_terminal_hook_is_kept_or_the_pair_is_skipped():
    a = glyph([(.4, .1), (.4, .8), (.34, .8)])
    b = glyph([(.44, .1), (.44, .83), (.38, .83)])
    assert results([a, b], 3)
    assert not results([a, glyph([(.44, .1), (.44, .83)])], 3)
