"""Host progress, task boundaries and controls, using only simulated transports."""

from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_motion_view import clock_text, motion_view
from inkstruct.editor.machine_page_work import PageTiming
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.editor.machine_widgets import MotionMetrics
from inkstruct.plotter.grbl import MotionControl
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


@pytest.mark.parametrize("done,total,pct,elapsed,eta,written,left", [
    (2432, 3800, 64, 512, 288, "5,632 mm", "3,168 mm"),
    (3862, 5943, 65, 822, 490, "8,964 mm", "4,878.4 mm"),
])
def test_confirmed_metrics_and_partial_ranges(done, total, pct, elapsed, eta, written, left):
    ink = [0.] * (total + 1)
    ink[0], ink[done] = (8800., 3168.) if total == 3800 else (13842.4, 4878.4)
    panel = SimpleNamespace(
        worker=SimpleNamespace(control=MotionControl()), motion_phase="running",
        busy="write", is_moving=True, closing=False, job=SimpleNamespace(strokes=range(total)),
        done=done, journal=SimpleNamespace(skipped_prefix=0, elapsed=lambda: elapsed, partial_time=False),
        remaining_seconds=eta, page_timing=PageTiming(tuple(ink), 0, None), active_write_feed=(10000, 6000),
        original_order=SimpleNamespace(isChecked=lambda: True), pen_height_uncertain=False,
        pen_raised=True, device=object(),
    )
    view = motion_view(panel)
    assert (view.done, view.total, view.remaining, view.percent) == (done, total, total - done, pct)
    assert (view.written, view.distance_left, view.feed) == (written, left, "10,000 mm/min")
    assert (view.elapsed, view.eta) == (("08:32", "04:48") if pct == 64 else ("13:42", "08:10"))
    assert "原笔序" in view.description
    assert clock_text(3665.4) == "1:01:05" and clock_text(None) == "—"
    panel.done = total - 1
    assert motion_view(panel).percent == 99
    panel.done = total
    assert motion_view(panel).percent == 100
    assert not motion_view(panel).complete_page and "等待" in motion_view(panel).description
    panel.busy, panel.interrupted_return = "page-return", False
    assert motion_view(panel).complete_page
    panel.busy, panel.done = "write", done
    panel.journal.skipped_prefix = done - 6
    ink[done - 6] = ink[done] + 5.1
    panel.page_timing = PageTiming(tuple(ink), done - 6, None)
    resumed = motion_view(panel)
    assert resumed.progress_label == "本次续写" and resumed.written == "5.1 mm"
    assert resumed.done == 6 and resumed.total == total - done + 6
    panel.busy, panel.done = "page-return", total
    assert not motion_view(panel).complete_page
    panel.busy, panel.is_moving = None, False
    assert motion_view(panel) is None


def test_clock_and_progress_keep_anchors_on_hour_rollover():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    metrics = MotionMetrics()
    metrics.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    metrics.resize(294, 335)
    metrics.show()
    positions = []
    for value in [3599, 3600, 3601]:
        metrics.update_values(SimpleNamespace(
            percent=round(100 * value / 3800), stage="write", paused=False,
            progress_label="本页进度", total=3800, done=value, remaining=3800 - value,
            written=f"{value:,} mm", distance_left=f"{3800 - value} mm", feed="10,000 mm/min",
            elapsed=clock_text(value), eta=clock_text(3800 - value),
        ))
        app.processEvents()
        for _, _, label in metrics.distances.items:
            assert not label.wordWrap()
            assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
        positions.append((metrics.elapsed.pos(), metrics.eta.pos(), metrics.bar.geometry(),
                          metrics.completed.pos(), metrics.left.geometry().right()))
    assert metrics.elapsed.text() == "1:00:01"
    assert positions[0] == positions[1] == positions[2]
    metrics.close()


@pytest.mark.parametrize("operation", ["write", "dry", "return", "failed-pause", "stop-dry",
                                       "disconnect-dry", "stop-return", "finish", "stop-pending"])
def test_motion_buttons_wait_for_controller(tmp_path, monkeypatch, operation):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    wire = SimulatedGrbl()
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: wire),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    panel.resize(336, 692)
    panel.show()
    panel.confirm = lambda *_: True  # accept the simulator port during setup
    gate, release = Event(), Event()
    requests = []
    submit = panel.worker.submit

    def capture(kind, *args):
        requests.append((kind, args))
        return submit(kind, *args)

    def suspend(cmd):
        if gate.is_set() or not cmd.startswith(b"G1 X"):
            return
        if operation in {"return", "stop-return"} and requests[-1][0] != "page-return":
            return
        gate.set()
        assert release.wait(10)
        if operation in {"failed-pause", "disconnect-dry"}:
            wire.unavailable = True
            raise OSError("USB disconnected while pausing")

    def wait(condition):
        deadline = monotonic() + 10
        while not condition():
            assert monotonic() < deadline, (panel.busy, panel.motion_phase, panel.report.text())
            app.processEvents()
            sleep(.003)
        app.processEvents()

    def check_fixed_controls():
        metrics = panel.studio_panel.metrics
        for width in (300, 336):
            panel.resize(width, 500)
            app.processEvents()
            assert panel.width() == width
            assert metrics.short_times.isVisible() and metrics.disclosure.isVisible()
            assert not metrics.details.isVisible()
            for expanded in (True, False):
                QtTest.QTest.mouseClick(metrics.disclosure, QtCore.Qt.LeftButton)
                app.processEvents()
                assert metrics.details.isVisible() == expanded
                scroll = panel.scroll.verticalScrollBar()
                for position in (0, scroll.maximum()):
                    scroll.setValue(position)
                    for button in (panel.write_button, panel.stop_button, panel.finish_stroke):
                        assert not panel.scroll.isAncestorOf(button)
                        assert button.visibleRegion().boundingRect() == button.rect()
                        assert button.isEnabled()
                    assert panel.task_summary.status.text().startswith(motion_view(panel).title)

    try:
        profile = DeviceProfile("fixture", "模拟 N1", "test")
        datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="manual")
        panel.save_profile(replace(wire.verified_profile(profile), datum=datum))
        panel.refresh_ports()
        ops = tuple(PaintOp(str(i), ((5. + i, 2.), (8. + i, 4.)), .25) for i in range(12))
        snapshot = LayoutSnapshot("snapshot", "key", "doc", 0, PageProfile(70, 60, 5),
                                  (Page(0, (), ops),), (), "r", "t")
        panel.set_document(snapshot, 0, True)
        panel.link_button.click()
        wait(lambda: panel.device and not panel.busy)
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and not panel.busy)
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
        wait(panel.write_button.isEnabled)
        panel.confirm = lambda *_: pytest.fail("unexpected confirmation during motion")
        panel.worker.submit = capture
        wire.on_write = suspend
        trial = operation in {"dry", "stop-dry", "disconnect-dry"}
        kind = "dry" if trial else "write"
        panel.hide()
        panel.show()
        app.processEvents()
        assert not requests
        button = panel.dry_button if trial else panel.write_button
        assert button.isEnabled() and button.isVisible()
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        wait(gate.is_set)
        view = motion_view(panel)
        assert view.stage == ("return" if operation.endswith("return") else kind)
        assert view.primary_enabled and view.stop_enabled
        assert not panel.page_list.isEnabled() and not panel.nudge.isVisible()
        assert panel.orientation_trial_job is None
        assert panel.studio_panel.title.text() == view.title
        assert panel.studio_panel.metrics.isVisible() == (view.stage != "return")
        assert panel.write_button.text() == view.primary_text
        if operation.endswith("return"):
            assert view.complete_page and "可以取纸" not in panel.report.text()
        if operation == "write":
            check_fixed_controls()
            QtTest.QTest.mouseDClick(panel.write_button, QtCore.Qt.LeftButton)
            repeat = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier, "", True)
            app.sendEvent(panel.write_button, repeat)
            panel.start_writing()
            assert not panel.worker.control.pause_at_idle.is_set()
            assert len(requests) == 1 and requests[0][1][0] is panel.job
        if operation in {"stop-dry", "stop-return"}:
            panel.stop_button.click()
            pending = motion_view(panel)
            assert pending.pending and not pending.primary_enabled and not pending.stop_enabled
            assert panel.busy == ("dry" if trial else "page-return") and "等待" in pending.description
            release.set()
            wait(lambda: panel.busy is None)
            assert panel.orientation_trial_job is None and panel.done == (0 if trial else len(ops))
            assert "可以取纸" not in panel.report.text()
            assert not panel.elapsed_timer.isActive()
            return
        if operation == "finish":
            panel.finish_stroke.click()
            assert motion_view(panel).pending and panel.stop_button.isEnabled()
            assert not panel.write_button.isEnabled() and not panel.pen_button.isEnabled()
            panel.request_moving_pen(True)
            assert not panel.worker.control.pause_at_idle.is_set()
            release.set()
            wait(lambda: not panel.busy)
            assert 0 <= panel.done < len(ops) and not panel.completed_pages
            assert "可以取纸" not in panel.report.text()
            return
        panel.write_button.click()
        pending = motion_view(panel)
        assert pending.pending and not pending.primary_enabled and not pending.paused
        assert panel.stop_button.isEnabled() and not panel.write_button.isEnabled()
        panel.toggle_pause()
        assert panel.worker.control.pause_at_idle.is_set()
        if operation == "stop-pending":
            panel.stop_button.click()
            assert motion_view(panel).title == "正在停止"
            assert not panel.write_button.isEnabled()
            release.set()
            wait(lambda: not panel.busy)
            assert panel.journal.read()[0] == panel.done < len(ops)
            assert "可以取纸" not in panel.report.text()
            return
        release.set()
        if operation in {"failed-pause", "disconnect-dry"}:
            wait(lambda: not panel.busy)
            assert not panel.device and "已暂停" not in panel.report.text()
            assert "可以取纸" not in panel.report.text()
            assert panel.orientation_trial_job is None and not panel.elapsed_timer.isActive()
            return
        wait(lambda: panel.motion_phase == "paused" and panel.write_button.isEnabled())
        paused = motion_view(panel)
        assert paused.paused and paused.eta == "—" and paused.primary_text.startswith("继续")
        assert paused.stage == view.stage and paused.stop_enabled
        assert panel.studio_panel.title.text() == paused.title
        assert panel.write_button.text() == paused.primary_text
        assert panel.stop_button.isVisible() and panel.stop_button.isEnabled()
        if operation == "write":
            check_fixed_controls()
        if trial:
            assert paused.pen_text == "已抬笔"
        assert panel.orientation_trial_job is None
        panel.write_button.click()
        assert not motion_view(panel).paused
        wait(lambda: not panel.busy)
        assert [name for name, _ in requests] == (["dry"] if trial else ["write", "page-return"])
        if trial:
            assert panel.orientation_trial_job is panel.job and panel.done == 0
            assert not panel.elapsed_timer.isActive()
            panel.hide()
            panel.show()
            app.processEvents()
            assert len(requests) == 1 and panel.orientation_trial_job is panel.job
        else:
            assert panel.done == len(ops) and "可以取纸" in panel.report.text()
    finally:
        release.set()
        panel.shutdown()
        panel.close()
