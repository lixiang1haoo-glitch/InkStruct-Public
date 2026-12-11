"""Use the normal Qt dialogs, worker and device queue with a simulated USB transport."""
import os
from pathlib import Path
from subprocess import run
import sys

import pytest


@pytest.mark.parametrize("coordinate_space", ["work", "machine", "kenjoy"])
def test_check_point_pen_and_reopened_page(tmp_path, coordinate_space):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = run([sys.executable, __file__, str(tmp_path), coordinate_space], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(folder, coordinate_space):
    from time import monotonic, sleep
    from threading import Event
    from dataclasses import replace
    from types import SimpleNamespace
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.editor.machine_alignment import AlignmentDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.qt_connection import N1Worker
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
    from inkstruct.document.schema import PageProfile
    from inkstruct.plotter.grbl import ControlEvidence, PenDrive
    from test_plotter_machine import MachinePositionGrbl, SimulatedGrbl

    kenjoy = coordinate_space == "kenjoy"
    machine_only = coordinate_space != "work"
    coordinate_space = "machine" if machine_only else "work"
    if kenjoy:
        from inkstruct.plotter import grbl
        from test_plotter_handshake_recovery import KenjoyConnectionReplay
        grbl.KENJOY_STABLE_SECONDS = .05
    native_writer = sys.platform == "win32" and not machine_only
    park = (12., 18., 7.25) if machine_only else (0., 0., 0.)
    def controller():
        if kenjoy:
            device = KenjoyConnectionReplay()
        else:
            device = MachinePositionGrbl() if machine_only else SimulatedGrbl()
        device.position[:] = park
        device.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000",
                              "$120=3000", "$121=3000", "$122=3000")
        return device

    app = QtWidgets.QApplication([])
    mock = controller()
    snap = LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5),
        (Page(index=0, fragments=(), paint_ops=tuple(
         PaintOp(f"table:border:{i}", ((x,10.),(x+1,11.)), .25)
         for i,x in enumerate((8., 21., 11., 22., 13., 23., 14., 24.)))),), (), "r", "t")
    def opened():
        p = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=lambda _: mock),
                         ports=lambda: [SimpleNamespace(portName=lambda:"test")])
        p.set_workspace(folder)
        if not p.profile:
            drive = PenDrive(up=park[2], down=park[2] - .8) if machine_only else PenDrive()
            profile = DeviceProfile("id", "N1", "test", pen_drive=drive,
                                    pen_heights=(("试验笔", park[2] - .8),), active_pen="试验笔")
            evidence = ControlEvidence(mock.firmware, 1., 1., drive, coordinate_space)
            mode = "manual" if machine_only else "zero"
            datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode=mode)
            p.save_profile(replace(profile, control_evidence=evidence, datum=datum))
        p.confirm = lambda *_: True
        p.set_document(snap,0,True)
        p.show()
        p.refresh_ports()
        p.link_button.click()
        wait(p)
        assert not p.needs_control_probe and p.device.coordinate_space == coordinate_space
        if kenjoy:
            assert mock.line_changes == 1 and mock.resets == 0
        p.confirm_physical_dock()
        wait(p)
        return p
    def wait(p):
        end = monotonic()+20
        while monotonic()<end:
            app.processEvents()
            if not p.busy:
                app.processEvents()
                if not p.busy:
                    break
            sleep(.003)
        assert p.device and not p.busy, p.report.text()

    p = opened()
    try:
        align = AlignmentDialog(p, p.sheet_context()[0], (70.,60.), PageAlignment((5.,5.)), "PDF 第 1 页")
        align.show()
        assert align.pen.text() == p.pen_button.text() == "落笔"
        align.pen.click()
        assert not p.pen_button.isEnabled() and not align.pen.isEnabled()
        wait(p)
        assert mock.position[2] == p.profile.writing_height
        assert align.pen.text() == p.pen_button.text() == "抬笔"
        p.pen_button.click()
        wait(p)
        assert mock.position[2] == park[2] and align.pen.text() == p.pen_button.text() == "落笔"
        align.record.click()
        wait(p)
        assert p.job and p.registration.anchor == (5., 5.)
        if machine_only:
            motion_count = len(mock.motion)
            p.dry_button.click()
            wait(p)
            assert "试走完成" in p.report.text()
            assert all(start[2] == end[2] == park[2] for _, start, end in mock.motion[motion_count:])
            assert p.park_at_datum()
            wait(p)
            assert tuple(mock.position) == park

        def accept_checked_region():
            box = app.activeModalWidget()
            assert isinstance(box, QtWidgets.QMessageBox)
            check = box.checkBox()
            assert check is not None and not check.isChecked()
            assert "相对当前笔尖" in box.text()
            check.setChecked(True)
            box.button(QtWidgets.QMessageBox.StandardButton.Yes).click()
        assert not hasattr(p, "auto_return")
        returns = []
        sent_areas = []
        submit = p.worker.submit
        def capture_area(kind, *args):
            if kind == "page-return":
                returns.append(args)
            if kind == "write":
                sent_areas.append(args[1])
            return submit(kind, *args)
        p.worker.submit = capture_area
        del p.confirm
        QtCore.QTimer.singleShot(0, accept_checked_region)
        # A controller can buffer this entire tiny page before its first status poll.
        # Click while stroke three is being submitted, independently of confirmed progress.
        lowerings = []
        def stop_mid(command):
            if command.startswith(b"G1 G21 G91 G94 Z-" if machine_only else b"G1 G90 Z-"):
                lowerings.append(command)
                if len(lowerings) == 3:
                    QtCore.QMetaObject.invokeMethod(p.finish_stroke, "click", QtCore.Qt.ConnectionType.QueuedConnection)
                    sleep(.02)
        mock.on_write = stop_mid
        p.preview_button.click()
        assert p.preview_enabled
        estimating, unblock_eta = Event(), Event()

        def blocked_estimate():
            estimating.set()
            assert unblock_eta.wait(12)

        p.estimate_executor.submit(blocked_estimate)
        try:
            assert estimating.wait(2)
            p.write_button.click()
            wait(p)
            assert not unblock_eta.is_set()
        finally:
            unblock_eta.set()
        done, pending = p.journal.read()
        assert 3 <= done <= 4 and not pending and returns
        assert p.done == done and p.progress.value() == done
        assert not p.preview_enabled and p.preview.isHidden()
        assert f"已确认完成 {done} 笔" in p.resume_hint.text()
        assert len(sent_areas) == 1 and sent_areas[0] is not None
        assert p.confirmed_area is None and not p.store.devices()[0].limit_area_enabled
    finally:
        p.shutdown()
        p.close()

    mock = controller()
    p = opened()
    try:
        assert p.datum_located
        assert p.profile.active_pen == "试验笔" and p.profile.writing_height == park[2] - .8
        assert p.done == done and "续写" in p.write_button.text()
        assert p.write_button.isEnabled() and p.job.registration.origin == park[:2]
        p.confirm=lambda *_:True
        def estimated():
            return p.remaining_seconds is not None
        end = monotonic() + 5
        while not estimated() and monotonic() < end:
            app.processEvents()
            sleep(.003)
        from inkstruct.plotter.write_session import lengths
        assert estimated() and p.route_stats.text().endswith(
            f"剩余书写距离 {lengths(p.paper_page.strokes[done:])[1]:.1f} mm")
        if native_writer:
            from dataclasses import asdict
            import json
            from inkstruct.plotter.eta_history import EtaHistory, EtaSample
            from inkstruct.plotter.motion_timing import openink_motion_command_suffix, path_seconds

            motion = (p.device.position, p.profile.pen_drive.up, p.profile.writing_height,
                      p.motion_feed, p.profile.job_z_feed, p.worker.timing_limits)
            remaining_strokes = p.job.strokes[done:]
            transport = p.worker.timing_transport
            commands = openink_motion_command_suffix(remaining_strokes)
            history = EtaHistory(folder / "plotter-eta-history", p.profile.id)
            bucket = history.bucket(motion, transport, transport.suffix(commands)[0],
                                    path_seconds(remaining_strokes, *motion)[0])
            bucket.mkdir(parents=True)
            for index in range(6):
                sample = EtaSample(f"prior-page-{index}", 100., 110.)
                (bucket / f"history-{index}.json").write_text(json.dumps(asdict(sample)), "utf-8")
            initial = p.remaining_seconds
            p.worker.eta_history_changed.emit()
            deadline = monotonic() + 5
            while not (estimated() and p.page_timing.writing.scale > 1.) and monotonic() < deadline:
                app.processEvents()
                sleep(.003)
            assert p.page_timing.writing.scale == 1.1
            assert p.remaining_seconds > initial
        previous_seconds = p.journal.elapsed()
        assert previous_seconds > 0
        seen = []
        p.worker.progress.connect(lambda current, total: seen.append((current, p.remaining_seconds)))
        cold_time = p.remaining_seconds
        cold_timing = p.page_timing
        p.write_button.click()
        assert p.page_timing is cold_timing and p.remaining_seconds == cold_time
        assert p.run_clock is None
        wait(p)
        assert [current for current, _ in seen] == list(range(done+1, 9))
        values = [seconds for _, seconds in seen]
        assert all(a > b for a,b in zip(values, values[1:])) and values[-1] == 0
        assert p.estimate_label.text().endswith("预计剩余时间 0 分 0 秒")
        assert p.route_stats.text().endswith("剩余书写距离 0.0 mm")
        import json
        assert json.loads(p.journal.path.read_bytes())["elapsed_seconds"] >= previous_seconds
        lower = b"G1 G21 G91 G94 Z-0.8000 F5000\n" if machine_only else b"G1 G90 Z-0.800 F5000\n"
        assert mock.commands.count(lower) == 8-done
        if machine_only:
            expected = {point for stroke in p.job.strokes[done:] for point in stroke.points}
            observed = {end[:2] for cmd, _start, end in mock.motion if b" X" in cmd and end[2] == park[2] - .8}
            ink_ends = {stroke.points[-1] for stroke in p.job.strokes[done:]}
            assert ink_ends <= observed <= expected
        assert p.journal.read() == (8, False)
        assert not (folder / "plotter-times").exists()
        assert tuple(mock.position) == park and "可以取纸" in p.report.text()
        if native_writer:
            from inkstruct.plotter.timing_trial import _WRITER
            _WRITER.submit(lambda: None).result(timeout=5)
            traces = [json.loads(path.read_bytes()) for path in (folder / "plotter-timing").glob("*.json")]
            job, = (trace for trace in traces if trace["kind"] == "write" and trace["outcome"] == "completed")
            dock, = (trace for trace in traces if trace["kind"] == "return" and trace["run_id"] == job["run_id"])
            assert job["started_at_stroke"] == done and job["completed_strokes"] == 8
            assert dock["outcome"] == "completed" and dock["wall_return_s"] > 0

        if machine_only:
            return
        submit = p.worker.submit
        def fail_return(kind, *args):
            if kind == "page-return":
                mock.fail_next_motion = True
            return submit(kind, *args)
        p.worker.submit = fail_return
        p.write_button.click()
        end = monotonic() + 20
        while p.busy and monotonic() < end:
            app.processEvents()
            sleep(.003)
        assert p.busy is None and p.device is None
        assert p.completed_pages == {0} and p.journal.read() == (8, False)
        assert "回停靠点未完成" in p.report.text()
    finally:
        p.shutdown()
        p.close()


if __name__=="__main__":
    exercise(Path(sys.argv[1]), sys.argv[2])
