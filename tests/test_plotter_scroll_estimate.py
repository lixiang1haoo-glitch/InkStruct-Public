"""Exercise page-follow, stale estimates and cache invalidation through the Qt sidebar."""
import os
from pathlib import Path
import subprocess
import sys


def test_scroll_estimates(tmp_path):
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], capture_output=True,
                            text=True, timeout=45, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    assert result.returncode == 0, result.stdout + result.stderr


def test_elapsed_time_across_sessions(tmp_path, monkeypatch):
    import json
    from dataclasses import replace
    from inkstruct.plotter import write_session

    journal = write_session.ProgressFile(tmp_path / "page.json", 3)
    # A legacy checkpoint knows the stroke index but has no historical clock.
    legacy = journal.restore_time({"completed": 1, "check_stroke": False})
    assert legacy.partial_time and legacy.elapsed() == 0
    monkeypatch.setattr(write_session, "monotonic", lambda: 132.5)
    replace(legacy, clock_start=120.).save(2, False)
    reopened = journal.restore_time(json.loads(journal.path.read_bytes()))
    assert reopened.elapsed() == 12.5 and reopened.partial_time
    # Include a pause within a run, but exclude the hours between two sessions.
    monkeypatch.setattr(write_session, "monotonic", lambda: 20007.)
    replace(reopened, clock_start=20000.).save(3, False)
    finished = journal.restore_time(json.loads(journal.path.read_bytes()))
    assert finished.elapsed() == 19.5 and finished.partial_time


def exercise(folder):
    from dataclasses import replace
    from threading import Event, get_ident
    from time import monotonic, sleep
    from unittest.mock import patch

    from PySide6 import QtWidgets
    from inkstruct.document.schema import PageProfile
    from inkstruct.editor import machine_panel
    from inkstruct.plotter.physical import PaperRegistration, position_page
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
    from inkstruct.plotter.motion_timing import MotionLimits, path_seconds
    from inkstruct.plotter.write_session import lengths
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

    app = QtWidgets.QApplication([])
    panel = machine_panel.MachinePanel(None, ports=lambda: [])
    panel.set_workspace(folder)
    panel.save_profile(DeviceProfile("perf", "test", "test"))
    panel.show()
    gui = get_ident()
    started, release = Event(), Event()
    calls = []
    original = machine_panel.measure_page

    def measure(raw, *args):
        assert get_ident() != gui
        calls.append(raw.index)
        if raw.index == 0 and not started.is_set():
            started.set()
            assert release.wait(5)
        return original(raw, *args)

    def wait(check):
        end = monotonic() + 5
        while not check() and monotonic() < end:
            app.processEvents()
            sleep(.002)
        assert check(), panel.estimate_label.text()

    def displayed():
        return "分" in panel.estimate_label.text()

    def check_time():
        assert panel.remaining_seconds is None
        assert panel.estimate_label.text().endswith("待连接设备")

    pages = tuple(Page(j, (), tuple(PaintOp(str(i), ((2., 2.), (4. + j, 3.)), .25)
                                    for i in range(30 + j))) for j in range(4))
    snapshot = LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5), pages, (), "r", "t")
    try:
        with patch.object(machine_panel, "measure_page", measure):
            panel.set_document(snapshot, 0, True)
            wait(started.is_set)
            panel.follow_page(1)
            panel.follow_page(2)
            panel.follow_page(3)
            assert panel.page_list.currentRow() == 3 and not displayed()
            wait(lambda: panel.current_page_ready() and panel.paper_page.index == 3)
            assert len(panel.paper_page.strokes) == 33
            assert not release.is_set() and not displayed()
            assert not panel.write_button.isEnabled()
            release.set()
            wait(displayed)
            check_time()
            assert calls == [0, 3]
            panel.change_feed(500)
            check_time()
            assert not panel.preview.paper
            panel.follow_page(1)
            wait(displayed)
            panel.follow_page(3)
            assert displayed() and calls == [0, 3, 1]
            check_time()
            # Same document and page number, new immutable snapshot and different strokes.
            changed = replace(snapshot, pages=(*pages[:3], replace(pages[3], paint_ops=pages[3].paint_ops[:2])))
            panel.set_document(changed, 3, True)
            wait(displayed)
            check_time()
            assert calls == [0, 3, 1, 3]
            assert panel.route_stats.text() == f"已书写距离 0.0 mm · 剩余书写距离 {lengths(panel.paper_page.strokes)[1]:.1f} mm"

        # Ordinary handwriting now uses the very same source indices and directions as SVG.
        import json
        from inkstruct.plotter.export import ROUTING_VERSION, route_page
        ops = tuple(PaintOp(str(i), ((x, 3.), (x-1, 3.)), .25)
                    for i, x in enumerate((26., 4., 24., 6.)))
        snap = replace(snapshot, pages=(replace(pages[0], paint_ops=ops),))
        panel.set_document(snap, 0, True)
        expected = route_page(panel.raw_page, optimize=True).page
        assert panel.paper_page.strokes == expected.strokes != panel.raw_page.strokes
        from test_plotter_machine import SimulatedGrbl
        from inkstruct.plotter.grbl import GrblLink, MotionControl, Status
        from inkstruct.plotter.physical import WorkArea

        def dispatched_xy():
            serial = SimulatedGrbl()
            link = GrblLink(serial)
            link.connect()
            placed = position_page(panel.paper_page, PaperRegistration((0, 0)))
            link.run_page(placed, WorkArea(0, 0, 100, 100), MotionControl(), dry_run=False, feed=900)
            strokes = []
            down = False
            tip = (0., 0.)
            for line in serial.commands:
                if line.startswith(b"G1 Z"):
                    down = float(line.split()[1][1:]) < 0
                    if down:
                        strokes.append([tip])
                elif line.startswith(b"G1 X"):
                    tip = tuple(float(word[1:]) for word in line.split()[1:3])
                    if down:
                        strokes[-1].append(tip)
            return list(map(tuple, strokes))

        assert not panel.original_order.isChecked()
        actual = dispatched_xy()
        assert actual == [stroke.points for stroke in expected.strokes]
        panel.original_order.setChecked(True)
        assert panel.paper_page is panel.raw_page
        assert dispatched_xy() == [stroke.points for stroke in panel.raw_page.strokes]
        source = [stroke.points for stroke in panel.raw_page.strokes]
        assert any(stroke.points[::-1] in source for stroke in expected.strokes)
        assert [frozenset(s.points) for s in expected.strokes] != list(map(frozenset, source))
        panel.original_order.setChecked(False)
        journal = panel.journal
        journal.save(2, True)
        record = json.loads(journal.path.read_bytes())
        assert record["route_version"] == ROUTING_VERSION
        panel.change_page()
        assert panel.paper_page.strokes == expected.strokes and not panel.original_order.isEnabled()
        assert panel.done == 2 and panel.uncertain

        for version in ("routing_v2", "independent-runs-v1", None):
            stale = dict(record, route_version=version)
            if version is None:
                stale.pop("route_version")
            journal.path.write_text(json.dumps(stale), encoding="utf-8")
            panel.change_page()
            assert panel.paper_page.strokes == expected.strokes
            assert panel.outdated_progress and (panel.done, panel.uncertain) == (0, False)
            assert "旧版笔序的作业无法续写" in panel.resume_hint.text()
            assert panel.write_button.text() == "换纸后重写本页…"
            assert json.loads(journal.path.read_bytes()) == stale

        profile = panel.profile
        panel.profile = replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero"))
        panel.device = Status("Idle", (0., 0., 0.), (0., 0., 0.), "")
        panel.connection_id, panel.frame = "rewrite-test", (0., 0.)
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
        wait(lambda: panel.job is not None and panel.write_button.isEnabled())
        with (patch.object(panel, "submit", return_value=True) as submit,
              patch.object(panel, "confirm", return_value=False) as confirm):
            panel.write_button.click()
            assert "空白纸" in confirm.call_args.args[1]
            assert json.loads(journal.path.read_bytes()) == stale
            submit.assert_not_called()
            confirm.return_value = True
            panel.write_button.click()
            submit.assert_called_once()
            assert submit.call_args.args[-1]["start"] == 0
            assert json.loads(journal.path.read_bytes())["route_version"] == ROUTING_VERSION
            assert journal.read() == (0, False) and not panel.outdated_progress
        panel.elapsed_timer.stop()
        panel.elapsed_start = None
        panel.profile = profile
        panel.device = panel.connection_id = panel.frame = None
        panel.invalidate_registration()
        journal.path.unlink()
        panel.change_page()
        assert panel.paper_page.strokes == expected.strokes and panel.original_order.isEnabled()

        # A progress signal can arrive before the worker finishes measuring a dense page.
        many = tuple(PaintOp(f"ink-{i}", ((2., 2.), (3. + i % 12, 4.)), .25) for i in range(1539))
        dense = replace(snapshot, pages=(replace(pages[0], paint_ops=many),))
        release.clear()
        started.clear()
        with patch.object(machine_panel, "measure_page", measure):
            panel.set_document(dense, 0, True)
            wait(lambda: panel.paper_page is not None)
            panel.profile = replace(panel.profile, datum=replace(DeviceDatum.create(panel.profile, "停靠点"),
                                                                boot_mode="zero"))
            panel.device = Status("Idle", (4., 3., 0.), (0., 0., 0.), "")
            limits = panel.worker.timing_limits = MotionLimits((5000.,)*3, (3000.,)*3, .01)
            panel.connection_id, panel.frame = "estimate-test", (0., 0.)
            panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
            release.set()
            wait(lambda: panel.job is not None)
            wait(started.is_set)
            panel.busy = "write"
            panel.run_start = 0
            panel.run_position = panel.device.position
            panel.worker.progress.emit(1486, 1539)
            release.set()
            wait(displayed)
            wait(lambda: panel.remaining_seconds is not None)
            expected_seconds = path_seconds(panel.job.strokes, panel.device.position, panel.profile.pen_drive.up,
                                           panel.profile.writing_height, panel.motion_feed, panel.profile.job_z_feed,
                                           limits)[1486]
            assert abs(panel.remaining_seconds - expected_seconds) < 1e-8
            seconds = round(expected_seconds)
            assert panel.estimate_label.text() == f"已耗费时间 0 分 0 秒 · 预计剩余时间 {seconds // 60} 分 {seconds % 60} 秒"
            done_mm = lengths(panel.paper_page.strokes[:1486])[1]
            left_mm = lengths(panel.paper_page.strokes[1486:])[1]
            assert panel.route_stats.text() == f"已书写距离 {done_mm:.1f} mm · 剩余书写距离 {left_mm:.1f} mm"
            assert not panel.route_stats.isHidden()
            calls_before = len(calls)
            with patch.object(panel.estimate_work, "request", side_effect=AssertionError("progress recomputed ETA")):
                held = panel.estimate_label.text()
                panel.on_phase("paused")
                app.processEvents()
                assert panel.estimate_label.text() == held
                panel.on_phase("running")
                for done in range(1487, 1540):
                    panel.worker.progress.emit(done, 1539)
                assert panel.estimate_label.text().endswith("预计剩余时间 0 分 0 秒")
                assert panel.route_stats.text().endswith("剩余书写距离 0.0 mm")
                assert len(calls) == calls_before
            panel.busy = None
    finally:
        release.set()
        panel.shutdown()
        panel.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
