"""Exercise modal editing, real pen geometry and the two saved settings scopes in Qt."""
import os
from pathlib import Path
import subprocess
import sys


def exercise(root):
    import time
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.document.package import load_package
    from inkstruct.global_defaults import GlobalDefaultsStore
    from inkstruct.natural_curve_dialog import CurveDialog
    from test_justification_han import resources

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(root / "settings"))
    shell = InkStructWindow(workspace=root / "workspace")
    shell.show()
    window = shell.editor
    shell.tabs.setCurrentWidget(window)
    window.resolver = resources()
    window.replace_text("中文测试汉字\n\n汉字测试中文")
    seen = []

    def ready():
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            app.processEvents()
            if window.snapshot and not window.timer.isActive() and not window.worker:
                return
            time.sleep(.01)
        raise AssertionError(window.status.text())

    def modal(trigger, callback):
        results = []

        def inspect():
            dialog = app.activeModalWidget()
            try:
                callback(dialog)
                results.append(True)
            except BaseException as exc:
                results.append(exc)
            finally:
                if dialog.isVisible():
                    dialog.done(QtWidgets.QDialog.DialogCode.Rejected)

        QtCore.QTimer.singleShot(0, inspect)
        trigger.click()
        assert results
        if isinstance(results[0], BaseException):
            raise results[0]

    def edit(curves):
        assert isinstance(curves, CurveDialog)
        assert curves.ink.snapshot.pages[0].paint_ops and not curves.ink.error
        curves.preset.setCurrentIndex(curves.preset.findData("bold"))
        curves.paper.setCurrentIndex(1)
        curves.parameters.click()
        curves.direction.setCurrentIndex(curves.direction.findData("down"))
        curves.tilt.setValue(100)
        curves.amp.setValue(16)
        app.processEvents()
        assert curves.ink.limited and curves.limit_note.isVisible()
        before = curves.ink.snapshot
        curves.protect.click()
        app.processEvents()
        assert curves.ink.snapshot.pages != before.pages and not curves.limit_note.isVisible()
        before = curves.ink.snapshot
        curves.edit.click()
        app.processEvents()
        assert curves.ink.snapshot.pages == before.pages
        handle = curves.graph.handles[1]
        QtTest.QTest.keyClick(handle, QtCore.Qt.Key.Key_Up)
        app.processEvents()
        assert curves.ink.snapshot.pages != before.pages
        oldpoints = curves.curve.points
        center = handle.rect().center()
        QtTest.QTest.mousePress(handle, QtCore.Qt.MouseButton.LeftButton, pos=center)
        QtTest.QTest.mouseMove(handle, center + QtCore.QPoint(3, 10))
        QtTest.QTest.mouseRelease(handle, QtCore.Qt.MouseButton.LeftButton)
        app.processEvents()
        assert curves.curve.points != oldpoints
        assert curves.curve.tilt == .38 and curves.curve.ruled_tilt == 1
        assert not curves.curve.protect
        seen.append(curves.curve)

    def edit_and_accept(curves):
        edit(curves)
        box = curves.findChild(QtWidgets.QDialogButtonBox)
        box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

    ready()
    frozen = window.resolver.selection_records()
    defaults = GlobalDefaultsStore().load()[0].flow.han_variation

    def settings(dialog):
        page = dialog.pages["body"]
        page.han_enabled.click()
        before = page.variation_configuration()
        modal(page.curve_button, edit)
        assert page.variation_configuration() == before
        modal(page.curve_button, edit_and_accept)
        assert page.variation_configuration().baseline_curve == seen[-1]
        assert window.resolver.selection_records() == frozen
        assert not window.flow.han_variation.enabled
        dialog.save_button.click()
        assert GlobalDefaultsStore().load()[0].flow.han_variation == defaults

    modal(shell.settings_button, settings)
    ready()
    assert window.flow.han_variation.baseline_curve == seen[-1]
    before = window.snapshot.pages
    window.session_path = root / "curve.inkdoc"
    assert window.save_project()
    assert load_package(window.session_path).flow.han_variation.baseline_curve == seen[-1]
    window.load_project_path(window.session_path)
    ready()
    assert window.snapshot.pages == before

    def change_defaults(dialog):
        dialog.select("body", scope="defaults")
        page = dialog.pages["body"]
        page.han_enabled.click()

        def choose(curves):
            curves.preset.setCurrentIndex(curves.preset.findData("wave"))
            curves.accept()

        modal(page.curve_button, choose)
        dialog.save_button.click()
        assert GlobalDefaultsStore().load()[0].flow.han_variation.baseline_curve.preset == "wave"
        assert window.flow.han_variation.baseline_curve == seen[-1]

    modal(shell.settings_button, change_defaults)
    window.new_document()
    ready()
    assert window.flow.han_variation.baseline_curve.preset == "wave"
    shell.close()
    app.processEvents()


def test_editor_dialog_curves_and_scopes(tmp_path):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path)],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
