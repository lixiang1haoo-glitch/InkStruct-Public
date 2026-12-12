from dataclasses import asdict
import json

import pytest

from inkstruct.plotter.eta_history import EtaHistory, EtaSample, history_scale
from inkstruct.plotter.motion_timing import MotionLimits, openink_transport_timing


def seed(bucket, factors, routes=None):
    bucket.mkdir(parents=True, exist_ok=True)
    for index, factor in enumerate(factors):
        route = routes[index] if routes is not None else f"page-{index}"
        sample = EtaSample(route, 100., 100. * factor)
        (bucket / f"{index:02d}.json").write_text(json.dumps(asdict(sample)), "utf-8")


def test_history_uses_future_runs_only_to_validate_the_previous_correction(tmp_path):
    seed(tmp_path, [1.1] * 6)
    assert history_scale(tmp_path, before="05") == 1.
    assert history_scale(tmp_path) == pytest.approx(1.1)
    (tmp_path / "06.json").write_text('{"route":"damaged","base_seconds":0}', "utf-8")
    assert history_scale(tmp_path) == pytest.approx(1.1)
    # A later reversal removes the correction when it stops helping.
    for index in (7, 8, 9):
        (tmp_path / f"{index:02d}.json").write_text(json.dumps(asdict(EtaSample("new", 100., 98.))), "utf-8")
    assert history_scale(tmp_path) == 1.


def test_history_does_not_generalize_repeats_of_one_page(tmp_path):
    seed(tmp_path, [.9] * 6, ["same"] * 6)
    assert history_scale(tmp_path) == 1.


def test_history_buckets_separate_device_firmware_settings_and_path_density(tmp_path):
    transport = openink_transport_timing("CX-Elite v1")
    limits = MotionLimits((10000.,) * 3, (3000.,) * 3, .01)
    motion = ((0., 0., 0.), 0., -1.89, 10000, 5000, limits)
    history = EtaHistory(tmp_path, "A")
    bucket = history.bucket(motion, transport, 20., 100.)
    seed(bucket, [1.15] * 6)
    assert history_scale(history.bucket(motion, transport, 25., 100.)) == pytest.approx(1.15)
    assert history_scale(history.bucket(((10., 20., 0.), *motion[1:]), transport, 20., 100.)) == pytest.approx(1.15)
    assert history_scale(EtaHistory(tmp_path, "B").bucket(motion, transport, 20., 100.)) == 1.
    assert history_scale(history.bucket(motion, openink_transport_timing("CX-Elite v2"), 20., 100.)) == 1.
    assert history_scale(history.bucket((*motion[:3], 5000, *motion[4:]), transport, 20., 100.)) == 1.
    assert history_scale(history.bucket(motion, transport, 90., 100.)) == 1.
