import json
import sys

import pytest

from inkstruct.plotter import timing_trial
from inkstruct.plotter.grbl import GrblLink, MotionControl
from inkstruct.plotter.openink import write_page
from inkstruct.plotter.physical import PaperRegistration, position_page
from inkstruct.plotter.schema import PlotPage, PlotStroke
from inkstruct.plotter.write_session import ProgressFile
from test_plotter_machine import SimulatedGrbl


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OpenInk DLL")
@pytest.mark.parametrize(("resume", "paused"), [(0, False), (1, False), (0, True)])
def test_trial_measures_a_native_job_without_changing_its_motion_commands(tmp_path, resume, paused):
    page = PlotPage(0, 50, 50, tuple(
        PlotStroke(str(i), ((10. + i * 3, 10.), (12. + i * 3, 11.))) for i in range(5)
    ))
    job = position_page(page, PaperRegistration((0., 0.)))
    traces = []
    for capture in (False, True):
        wire = SimulatedGrbl()
        wire.xy_settings = ("$11=0.010", "$110=10000", "$111=10000", "$112=10000",
                            "$120=3000", "$121=3000", "$122=3000")
        wire.report = lambda state, coords: f"<{state}|WPos:{coords}|WCO:0,0,0|FS:900,0|Ov:100,100,100>"
        link = GrblLink(wire)
        link.connect()
        journal = ProgressFile(tmp_path / f"{capture}.json", len(job.strokes))
        motion_starts = []
        record = (timing_trial.JobTiming(tmp_path / "timing", job, resume, journal, timing_trial.monotonic(),
                                         device_id="n1", motion_started=motion_starts.append)
                  if capture else None)
        if record is not None and paused:
            record.phase("paused")
            record.phase("running")
        result = write_page(link, job, None, MotionControl(), start=resume, feed=900, journal=journal, timing=record)
        assert result.state == "Idle" and journal.read() == (5, False)
        traces.append([line for line in wire.commands if line.endswith(b"\n")])
        if record:
            assert motion_starts == [record.first_motion_sent]
            assert not record.directory.exists()
            record.end("completed")
            record.save()
    assert traces[0] == traces[1]
    timing_trial._WRITER.submit(lambda: None).result(timeout=5)
    log = json.loads((record.directory / f"{record.id}.json").read_bytes())
    assert log["outcome"] == "completed" and log["completed_strokes"] == 5
    assert log["started_at_stroke"] == resume
    assert log["settings"]["limits"]["accelerations"] == [3000., 3000., 3000.]
    assert {row["percent"] for row in log["checkpoints"]} == {0, 25, 50, 75, 100}
    assert log["checkpoints"][0]["pace_elapsed_s"] is None
    assert log["first_motion_sent_s"] > 0
    assert all(0 <= row["pace_elapsed_s"] < row["actual_elapsed_s"] for row in log["checkpoints"][1:])
    assert log["checkpoints"][-1]["model_remaining_s"] == 0
    assert sum(row["seconds"] for row in log["model_motion"].values()) == pytest.approx(log["model_total_s"])
    assert log["model_motion"]["pen_down"]["segments"] == 5 - resume
    measures = log["host_measurements"]
    assert measures["journal_write_before_stroke"]["count"] == measures["journal_write_confirmed_stroke"]["count"] == 5 - resume
    assert measures["ack_wait_xy"]["count"] > 0 and measures["serial_read_callback"]["count"] > 0
    assert log["feed_override_reports"] == {"100": sum(log["controller_status_count"].values())}
    assert log["estimated_motion_commands"] == sum(log["sent_command_count"][k] for k in ("xy", "z"))
    assert log["checkpoints"][-1]["displayed_estimate_remaining_s"] == 0.
    history = list((tmp_path / "plotter-eta-history").rglob("*.json"))
    if resume or paused:
        assert not history
    else:
        logged, = history
        sample = json.loads(logged.read_bytes())
        assert sample == {"route": log["job_key"], "base_seconds": log["model_cold_unscaled_s"],
                          "actual_seconds": log["last_completion_report_s"]}


def test_trial_io_failure_stays_on_the_background_writer(tmp_path, monkeypatch, caplog):
    def blocked(*_):
        raise OSError("simulated diagnostics folder failure")

    monkeypatch.setattr(timing_trial, "atomic_json", blocked)
    timing_trial.save_return(tmp_path, "fixture", 1.5, "completed")
    timing_trial._WRITER.submit(lambda: None).result(timeout=5)
    assert "Could not write plotter timing record" in caplog.text
    assert not tuple(tmp_path.iterdir())
