"""Exercise the three menu actions, actual overlay pixels, and live status on a simulated N1."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows machine workspace")
def test_preview_position_markers(tmp_path):
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], capture_output=True, text=True,
                            timeout=60, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    assert result.returncode == 0, result.stdout + result.stderr


def test_unknown_and_untrusted_reports_are_hidden():
    from time import monotonic
    from types import SimpleNamespace
    from inkstruct.editor.position_markers import current_tip
    from inkstruct.plotter.grbl import MotionControl, Status
    from inkstruct.plotter.profiles import DeviceProfile, DeviceDatum

    profile = DeviceProfile("id", "name", "port")
    idle = Status("Idle", (1., 2., 0.), (0., 0., 0.), "")
    control = MotionControl()
    panel = SimpleNamespace(datum_located=True, needs_control_probe=False, startup_pending=False,
                            dock_trial=None, closing=False, worker=SimpleNamespace(control=control),
                            device=idle, frame=(1., 2.), busy="write",
                            profile=SimpleNamespace(datum=DeviceDatum.create(profile, "停靠点")))
    assert current_tip(panel) is None
    control.observe_for_preview(idle)
    assert current_tip(panel) == (0., 0.)
    control.preview_report = monotonic()-5., idle
    assert current_tip(panel) is None
    for status in (Status("Alarm", idle.position, idle.offset, ""),
                   Status("Run", None, idle.offset, ""),
                   Status("Run", idle.position, (1., 0., 0.), "")):
        control.observe_for_preview(status)
        assert current_tip(panel) is None
    control.observe_for_preview(idle)
    panel.worker.retained_port = "port"
    assert current_tip(panel) is None
    panel.worker.retained_port = None
    panel.datum_located = False
    assert current_tip(panel) is None


def exercise(folder):
    from dataclasses import replace
    from time import monotonic, sleep
    from types import SimpleNamespace

    from PySide6 import QtCore, QtGui, QtWidgets
    from inkstruct.editor.mixed import MixedWindow
    from inkstruct.editor.marker_preferences import DEFAULT_STYLES, read_styles
    from inkstruct.global_defaults import GlobalDefaultsStore
    from inkstruct.settings_dialog import SettingsDialog
    from unittest.mock import patch
    from inkstruct.plotter.adapters import plan_from_snapshot
    from inkstruct.plotter.profiles import DeviceAxes, DeviceDatum, DeviceProfile, PageAlignment
    from inkstruct.plotter.svg import page_svg
    from test_plotter_machine import SimulatedGrbl

    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(folder))
    app = QtWidgets.QApplication([])
    w = MixedWindow(source="123")
    w.show()
    p, canvas = w.machine_panel, w.canvas
    layer = canvas.position_markers

    def wait(condition):
        end = monotonic() + 8
        while monotonic() < end:
            app.processEvents()
            if condition():
                return
            sleep(.004)
        raise AssertionError(p.report.text())

    try:
        wait(lambda: w.snapshot and not w.worker and not w.timer.isActive())
        menu = layer.menu
        assert menu.menuAction() in w.menuBar().actions() and menu.title() == "位置标记"
        assert [a.text() for a in menu.actions() if a.isCheckable()] == ["停靠点", "纸面原点", "当前笔尖"]
        settings_action = menu.actions()[-1]
        assert settings_action.text() == "位置标记设置…" and not settings_action.isCheckable()

        def preferences(check):
            errors = []

            def inspect():
                dlg = app.activeModalWidget()
                try:
                    assert isinstance(dlg, SettingsDialog)
                    assert (dlg.scope, dlg.current) == ("app", "position_markers")
                    check(dlg, dlg.pages[dlg.current])
                except BaseException as error:
                    errors.append(error)
                finally:
                    if dlg is not None:
                        dlg.done(0)

            QtCore.QTimer.singleShot(0, inspect)
            settings_action.trigger()
            if errors:
                raise errors[0]

        def initial(dlg, page):
            assert page.values() == DEFAULT_STYLES == {
                "dock": ("cross", "#2456ad"), "origin": ("cross", "#198348"), "tip": ("dot", "#cf253c")}
            for combo in page.shapes.values():
                assert [combo.itemText(i) for i in range(combo.count())] == ["十字", "圆点"]
            with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor()):
                page.buttons["dock"].click()
            assert not dlg.save_button.isEnabled()

        preferences(initial)
        for dock in (w.machine_dock, w.problems_dock, w.element_properties_dock):
            assert not dock.isHidden() and not dock.toggleViewAction().isEnabled()
            assert dock.features() == QtWidgets.QDockWidget.NoDockWidgetFeatures
        assert layer.items == {}
        w.machine_dock.raise_()
        p.set_workspace(folder / "workspace")
        sim = SimulatedGrbl()
        p.worker.serial_factory = lambda _: sim
        p.ports = lambda: [SimpleNamespace(portName=lambda: "test")]
        p.refresh_ports()
        p.confirm = lambda *_: True
        profile = sim.verified_profile(DeviceProfile("test-id", "N1", "test", axes=DeviceAxes(2., 1., swap=True)))
        p.save_profile(replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
        first = replace(w.snapshot.pages[0], source_layout="A")
        snapshot = replace(w.snapshot, pages=(first, replace(first, index=1, source_layout="B")))
        def show(index):
            canvas.load_page(snapshot, index)
            p.set_document(snapshot, index, True)
            p.follow_page(index)
        show(0)
        wait(lambda: p.paper_page is not None and p.snapshot is snapshot)
        key = p.sheet_context()[0]
        p.store.save_sheet(p.profile, key, (20., 30.), None, 1)
        p.reload_sheet()
        assert list(layer.items) == ["origin"] and "待实测" in layer.items["origin"].hint
        p.link_button.click()
        wait(lambda: p.device and not p.busy)
        p.confirm_physical_dock()
        wait(lambda: p.datum_located and not p.busy)
        p.measure_sheet(key, PageAlignment((20., 30.)), p.device)
        assert [m.point for m in layer.items.values()] == [(20., 30.)]*3
        pt, bounds, _ = layer.geometry(canvas.page_rect(0), "dock", layer.items["dock"])
        assert len(layer.tooltip(pt).splitlines()) == 3
        # The marks must actually be painted, including when all three share a centre.
        image = canvas.grab(bounds.toAlignedRect()).toImage()
        rgb = {image.pixelColor(x,y).name() for x in range(image.width()) for y in range(image.height())}
        assert {color for _, color in DEFAULT_STYLES.values()} <= rgb, rgb
        custom = {"dock": ("dot", "#76318f"), "origin": ("dot", "#008896"), "tip": ("cross", "#d9551d")}

        def customize(dlg, page):
            for key, (shape, color) in custom.items():
                combo = page.shapes[key]
                combo.setCurrentIndex(combo.findData(shape))
                with patch.object(QtWidgets.QColorDialog, "getColor", return_value=QtGui.QColor(color)):
                    page.buttons[key].click()
            assert dlg.save_button.isEnabled() and layer.styles == DEFAULT_STYLES
            dlg.save_button.click()
            assert not dlg.save_button.isEnabled() and layer.styles == custom

        preferences(customize)
        img = canvas.grab(bounds.toAlignedRect()).toImage()
        colors = {img.pixelColor(x,y).name() for x in range(img.width()) for y in range(img.height())}
        assert {color for _, color in custom.values()} <= colors
        # The dock now fills diagonal pixels that were outside its cross.
        cx, cy = img.width() // 2, img.height() // 2
        scale = img.devicePixelRatio()
        dx, dy = round(7 * scale), round(5 * scale)
        assert img.pixelColor(cx+dx, cy+dy).name() == custom["dock"][1]
        assert image.pixelColor(cx+dx, cy+dy).name() != DEFAULT_STYLES["dock"][1]

        def reset_draft(dlg, page):
            assert page.values() == custom
            dlg.reset.click()
            assert dlg.save_button.isEnabled() and page.values() == DEFAULT_STYLES

        preferences(reset_draft)
        assert read_styles(GlobalDefaultsStore.make_settings()) == layer.styles == custom

        def restore(dlg, page):
            reset_draft(dlg, page)
            dlg.save_button.click()
            assert layer.styles == DEFAULT_STYLES

        preferences(restore)
        svg = page_svg(plan_from_snapshot(snapshot).pages[0])
        original_jobs = canvas.render_jobs
        layer.actions["tip"].trigger()
        assert "tip" not in layer.items and canvas.render_jobs == original_jobs
        assert not GlobalDefaultsStore.make_settings().value("preview_markers/tip", True, bool)
        layer.actions["tip"].trigger()

        # Observe real serial responses during a job; scrolling must leave the tip on the job page.
        observed = []
        def delay(data):
            if data == b"?":
                sleep(.06)
        sim.on_write = delay
        assert p.run_job("dry")
        end = monotonic()+12
        while p.busy and monotonic() < end:
            app.processEvents()
            p.follow_page(1)
            if p.busy and "tip" in layer.items:
                assert layer.index == 0
                observed.append(layer.items["tip"].point)
            sleep(.005)
        assert not p.busy and any(x != (20.,30.) for x in observed), observed
        assert page_svg(plan_from_snapshot(snapshot).pages[0]) == svg
        show(0)
        p.measure_sheet(key, PageAlignment((1., 1.)), p.device, temporary=True)
        dock = layer.items["dock"]
        assert layer.geometry(canvas.page_rect(0), "dock", dock)[2] is not None
        assert layer.items["tip"].point == (1., 1.)
        p.toggle_temporary()
        assert layer.items["dock"].point == (20., 30.)
        show(1)
        assert layer.index == 1 and not layer.items
        show(0)
        p.link_button.click()
        wait(lambda: p.device is None and not p.busy)
        assert set(layer.items) == {"origin", "dock"}
        p.set_document(None, 0, False)
        assert not layer.items
    finally:
        w.dirty = False
        w.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
