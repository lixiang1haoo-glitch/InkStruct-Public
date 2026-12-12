"""Regression checks for the Studio settings and export dialogs, using disposable preferences."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


def exercise(root, mode):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    from inkstruct.assistant_settings import WORKSPACE_KEY
    from inkstruct.editor.document_export_dialog import DocumentExportDialog
    from inkstruct.editor.mixed import MixedWindow
    from inkstruct.global_defaults import GlobalDefaultsStore
    from inkstruct.settings_dialog import SettingsDialog
    from inkstruct.theme import use_platform_theme

    app = QtWidgets.QApplication([])
    # Qt's Windows offscreen plugin starts without system fonts. Load the
    # application's UI font so that labels and guide widths are measurable.
    QtGui.QFontDatabase.addApplicationFont(str(Path(os.environ["SystemRoot"]) / "Fonts" / "msyh.ttc"))
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(root))
    settings = GlobalDefaultsStore.make_settings()
    settings.setValue(WORKSPACE_KEY, str(root))
    settings.sync()
    use_platform_theme(app, windows11_accents=True, mode=mode)
    editor = MixedWindow(source="12")
    editor.timer.stop()
    left = QtCore.Qt.MouseButton.LeftButton
    keys = QtCore.Qt.Key

    def settle():
        for _ in range(6):
            app.processEvents()

    def modal(button, check):
        errors = []

        def inspect():
            dialog = app.activeModalWidget()
            try:
                check(dialog)
            except BaseException as error:
                errors.append(error)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QtCore.QTimer.singleShot(0, inspect)
        button.click()
        if errors:
            raise errors[0]

    live = editor.live_document
    live.server = Mock()

    def consent(dialog):
        assert dialog.defaultButton().text() == "取消"
        assert dialog.escapeButton() == dialog.defaultButton()
        QtTest.QTest.keyClick(dialog, key)
        assert dialog.clickedButton().text() == "取消"

    for key in (keys.Key_Return, keys.Key_Enter, keys.Key_Escape):
        modal(live.button, consent)
        live.server.start.assert_not_called()

    def allow(dialog):
        button = next(button for button in dialog.buttons() if button.text() == "允许协作")
        button.setFocus()
        QtTest.QTest.keyClick(button, keys.Key_Space)

    modal(live.button, allow)
    live.server.start.assert_called_once_with(root.resolve())
    live.button.click()
    live.server.stop.assert_called_once()

    dialog = SettingsDialog(editor, category="body")
    dialog.resize(760, 550)
    dialog.show()
    body = dialog.pages["body"]
    body.han_enabled.setChecked(True)
    before = body.variation_configuration()

    def adjust(curve):
        curve.parameters.setFocus()
        QtTest.QTest.keyClick(curve.parameters, keys.Key_Space)
        assert curve.details.isVisible()
        curve.amp.setValue(12)
        curve.span.setValue(6)
        curve.tilt.setValue(32)
        expected = curve.curve
        curve.preset.setCurrentIndex(curve.preset.findData("wave"))
        curve.span.setValue(8)
        curve.preset.setCurrentIndex(curve.preset.findData("natural"))
        settle()
        assert curve.curve == expected
        assert (curve.amp.value(), curve.span.value(), curve.tilt.value()) == (12, 6, 32)
        curve.edit.click()
        curve.amp.setValue(5)
        curve.preset.setCurrentIndex(curve.preset.findData("natural"))
        assert curve.curve == expected
        curve.preset.setCurrentIndex(curve.preset.findData("wave"))
        assert curve.span.value() == 8
        curve.reject()

    modal(body.curve_button, adjust)
    assert body.variation_configuration() == before

    def custom(curve):
        curve.edit.click()
        curve.accept()

    for preset in ("自然起伏", "自定义"):
        if preset == "自定义":
            modal(body.curve_button, custom)
        for width in (1100, 760):
            dialog.resize(width, 550)
            settle()
            button = body.curve_button
            assert preset in button.text() and button.width() == button.sizeHint().width()
            assert button.x() == body.han_strength.x()

    dialog.select("math")
    settle()
    math = dialog.pages["math"]
    assert math.print_preview.zoom_percent == math.preview.zoom_percent < 200
    assert all(area.horizontalScrollBar().maximum() == 0 for area in math.preview_areas)
    math.preview_zoom.setCurrentIndex(math.preview_zoom.findData(300))
    math.controls["em_mm"].setValue(7)
    QtTest.QTest.qWait(160)
    assert math.print_preview.zoom_percent == math.preview.zoom_percent == 300
    dialog.select("assistant")
    assistant = dialog.pages["assistant"]
    area = dialog.application.panels["assistant"]
    for index in (*range(assistant.format.count()), 0):
        assistant.format.setCurrentIndex(index)
        assistant.manual.setChecked(True)
        settle()
        assert area.horizontalScrollBar().maximum() == 0
        assert assistant.copy.isVisible() and assistant.save.isVisible()
        assert "云端模型" in assistant.privacy.text()
        viewport = area.viewport()
        bottom = assistant.privacy.mapTo(viewport, assistant.privacy.rect().bottomLeft()).y()
        assert 0 < bottom < viewport.height()
        for action in (assistant.copy, assistant.save, assistant.add_harness):
            if action.isVisible():
                assert action.mapTo(viewport, QtCore.QPoint()).y() > bottom
    dialog.hide()

    export = DocumentExportDialog(SimpleNamespace(pages=[None] * 3), None, None, 1, True)
    export.show()
    export.range.setCurrentIndex(export.range.findData("selection"))
    for invalid in ("", "8", "3-2", "1,"):
        export.pages.setText(invalid)
        settle()
        QtTest.QTest.mouseClick(export.save, left)
        settle()
        assert export.focusWidget() is export.pages and export.pages.selectedText() == invalid
        assert export.page_error.isVisible() and "1–3" in export.page_error.text()
        assert not export.save.isEnabled() and export.report.isHidden()
        QtTest.QTest.keyClicks(export.pages, "2")
        assert export.pages.text() == "2" and export.save.isEnabled() and export.page_error.isHidden()
    export.pages.setText("9")
    export.save.click()
    export.range.setCurrentIndex(export.range.findData("all"))
    assert export.save.isEnabled() and export.page_error.isHidden()
    export.reject()
    editor.dirty = False
    editor.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows assistant settings entry")
@pytest.mark.parametrize("mode", ("light", "dark"))
def test_studio_settings(tmp_path, mode):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path), mode],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "INKSTRUCT_WORKSPACE": str(tmp_path / "workspace"),
             "INKSTRUCT_LAYOUT_PREVIEW_HOME": str(tmp_path / "layout")},
        capture_output=True, text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), sys.argv[2])
