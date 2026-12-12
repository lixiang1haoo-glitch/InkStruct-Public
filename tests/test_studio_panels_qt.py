"""Studio side panels, single-commit handwriting edits and reversible view changes."""

import os
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows writing panel")
def test_workspace_panels_and_curve_transactions(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", __file__, str(tmp_path)],
        capture_output=True, text=True, timeout=55,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(folder):
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.editor.mixed import MixedWindow

    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, folder)
    app = QtWidgets.QApplication([])
    w = MixedWindow(source="123\n\n456")
    w.resize(1360, 800)
    w.show()
    app.processEvents()
    try:
        panel = w.document_panel
        assert panel.isVisible()
        before = w.flow.han_variation
        assert not before.enabled and not before.baseline_curve and not w.dirty
        source = w.source_session.source
        panel.enabled.click()
        app.processEvents()
        active = w.flow.han_variation
        assert active.enabled and active.baseline_curve and not active.baseline_curve.points
        n = len(w.source_session._undo)
        handle = panel.graph.handles[1]
        left = QtCore.Qt.LeftButton
        QtTest.QTest.mousePress(handle, left)
        for i in (4, 6, -7):
            QtTest.QTest.mouseMove(handle, handle.rect().center() + QtCore.QPoint(0, i))
            app.processEvents()
            assert len(w.source_session._undo) == n and w.flow.han_variation == active
        QtTest.QTest.mouseRelease(handle, left)
        changed = w.flow.han_variation
        assert changed.baseline_curve.points and len(w.source_session._undo) == n + 1
        assert w.source_session.source == source
        w.editor.undo()
        assert w.flow.han_variation == active
        w.editor.undo()
        assert w.flow.han_variation == before
        w.editor.redo()
        w.editor.redo()
        assert w.flow.han_variation == changed
        panel.refresh()
        for key, values in (("tilt", (650, 300, 490)), ("amplitude", (40, 120, 70))):
            slider = panel.sliders[key]
            previous = w.flow.han_variation
            n = len(w.source_session._undo)
            slider.setSliderDown(True)
            for value in values:
                slider.setValue(value)
                app.processEvents()
                assert w.flow.han_variation == previous
                assert len(w.source_session._undo) == n
                assert getattr(panel.curve, key) == value / 1000
            slider.setSliderDown(False)
            assert getattr(w.flow.han_variation.baseline_curve, key) == values[-1] / 1000
            assert len(w.source_session._undo) == n + 1
            w.editor.undo()
            assert w.flow.han_variation == previous
            panel.refresh()
        views = w.workspace_views
        views.set_mode("split", persist=False)
        w.zoom.setCurrentIndex(2)
        assert not hasattr(w, "prepare_writing_button")
        w.machine_dock.raise_()
        app.processEvents()
        assert views.mode == "split" and not w.machine_panel.worker.isRunning()
        w.studio_workspace.panel.click()
        w.studio_workspace.panel_action.trigger()
        app.processEvents()
        assert w.machine_panel.isVisible()
        w.element_properties_dock.raise_()
        app.processEvents()
        assert views.mode == "split" and w.zoom.currentText() == "150%"
        assert panel.isVisible()
        w.studio_workspace.panel.click()
        app.processEvents()
        assert w.element_properties_dock.isHidden()
        w.problems_button.click()
        app.processEvents()
        assert w.problems_panel.isVisible()
        assert w.studio_workspace.panel.isChecked()
        assert all(not dock.isHidden() for dock in w.studio_workspace.docks)
        assert w.source_session.source == source
        # A saved wide inspector must not crowd out the preview when a compact
        # window is reopened from a problem or glyph selection.
        w.resize(1000, 700)
        app.processEvents()
        w.studio_workspace.width = 442
        w.studio_workspace.toggle_panel(True)
        app.processEvents()
        assert w.scroll.viewport().width() >= 300
        assert w.studio_workspace.width == 442
        from inkstruct.theme import use_platform_theme
        w.machine_dock.raise_()
        studio = w.machine_panel.studio_panel
        for mode in ("dark", "light", "dark"):
            use_platform_theme(app, windows11_accents=True, mode=mode)
            QtTest.QTest.qWait(30)
            expected = app.palette().alternateBase().color().name() if mode == "dark" else "#ffffff"
            actual = studio.surface.grab().toImage().pixelColor(2, 2).name()
            assert actual == expected, (mode, actual, expected)
        assert not w.machine_panel.worker.isRunning()
    finally:
        w.dirty = False
        w.close()
        app.processEvents()
        QtCore.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    exercise(*sys.argv[1:])
