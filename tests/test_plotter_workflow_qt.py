"""Use the normal Qt dialogs, worker and device queue with a simulated USB transport."""
import os
from pathlib import Path
from subprocess import run
import sys


def test_check_point_pen_and_reopened_page(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = run([sys.executable, __file__, str(tmp_path)], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(folder):
    from time import monotonic, sleep
    from dataclasses import replace
    from types import SimpleNamespace
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.editor.machine_alignment import AlignmentDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.qt_connection import N1Worker
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
    from inkstruct.document.schema import PageProfile
    from test_plotter_machine import SimulatedGrbl

    app = QtWidgets.QApplication([])
    mock = SimulatedGrbl()
    mock.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000",
                        "$120=3000", "$121=3000", "$122=3000")
    snap = LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5),
        (Page(index=0, fragments=(), paint_ops=tuple(
         PaintOp(f"table:border:{i}", ((x,10.),(x+1,11.)), .25)
         for i,x in enumerate((8., 21., 11., 22., 13., 23., 14., 24.)))),), (), "r", "t")
    def opened():
        p = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=lambda _: mock),
                         ports=lambda: [SimpleNamespace(portName=lambda:"test")])
        p.set_workspace(folder)
        if not p.profile:
            profile = DeviceProfile("id","N1","test", pen_heights=(("试验笔", -.8),), active_pen="试验笔")
            p.save_profile(replace(mock.verified_profile(profile), datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
        p.confirm = lambda *_: True
        p.set_document(snap,0,True)
        p.show()
        p.refresh_ports()
        p.link_button.click()
        wait(p)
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
        assert mock.position[2] == 0 and align.pen.text() == p.pen_button.text() == "落笔"
        align.record.click()
        wait(p)
        assert p.job and p.registration.anchor == (5., 5.)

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
            if command.startswith(b"G1 G90 Z-"):
                lowerings.append(command)
                if len(lowerings) == 3:
                    QtCore.QMetaObject.invokeMethod(p.finish_stroke, "click", QtCore.Qt.ConnectionType.QueuedConnection)
                    sleep(.02)
        mock.on_write = stop_mid
        p.preview_button.click()
        assert p.preview_enabled
        p.write_button.click()
        wait(p)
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

    mock = SimulatedGrbl()
    mock.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000",
                        "$120=3000", "$121=3000", "$122=3000")
    p = opened()
    try:
        assert p.datum_located
        assert p.profile.active_pen == "试验笔" and p.profile.writing_height == -.8
        assert p.done == done and "续写" in p.write_button.text()
        assert p.write_button.isEnabled() and p.job.registration.origin == (0., 0.)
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
        previous_seconds = p.journal.elapsed()
        assert previous_seconds > 0
        seen = []
        p.worker.progress.connect(lambda current, total: seen.append((current, p.remaining_seconds)))
        p.write_button.click()
        wait(p)
        assert [current for current, _ in seen] == list(range(done+1, 9))
        values = [seconds for _, seconds in seen]
        assert all(a > b for a,b in zip(values, values[1:])) and values[-1] == 0
        assert p.estimate_label.text().endswith("预计剩余时间 0 分 0 秒")
        assert p.route_stats.text().endswith("剩余书写距离 0.0 mm")
        import json
        assert json.loads(p.journal.path.read_bytes())["elapsed_seconds"] >= previous_seconds
        assert mock.commands.count(b"G1 G90 Z-0.800 F5000\n") == 8-done
        assert p.journal.read() == (8, False)
        assert not (folder / "plotter-times").exists()
        assert mock.position == [0., 0., 0.] and "可以取纸" in p.report.text()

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
    exercise(Path(sys.argv[1]))
