"""Desktop theme selection, native palette changes, and the compatibility fallback."""

import os
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest


def test_capture_canvas_palette_changes_without_changing_the_strokes(tmp_path):
    program = r"""
from dataclasses import asdict
from pathlib import Path
import sys
from PySide6 import QtCore, QtWidgets
from inkstruct.collector import main
from inkstruct.theme import use_platform_theme

app = QtWidgets.QApplication([])
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, sys.argv[1])
use_platform_theme(app, mode="light")
window = main(["InkStruct"], create_only=True, workspace=Path(sys.argv[1]))
from handwriting_collector.models import TrajectoryPoint
from handwriting_collector.tasks import CollectionTask, TaskRepository

window.show()
for index, tab in enumerate((window.single_widget, window.symbol_widget)):
    window.tabs.setCurrentIndex(index)
    app.processEvents()
    position = lambda widget: widget.mapTo(tab, QtCore.QPoint())
    assert not tab.canvas.isVisible() and tab.capture_workspace.stack.currentIndex() == 0
    writer = tab._capture_catalog.create_writer("Theme check")
    task = CollectionTask.create("Theme check", "synthetic", writer, [("一" if index == 0 else ".",1,0)])
    TaskRepository(tab._capture_catalog.task_root(tab._capture_kind)).save(task)
    tab.set_task(task)
    app.processEvents()
    assert tab.progress_bar.isVisible() and tab.canvas.isVisible()
    assert position(tab.canvas_size_slider).y() < position(tab.stroke_width_slider).y()
    assert position(tab.progress_bar).y() < position(tab.canvas_size_slider).y()
    if index == 0:
        assert position(tab.progress_bar).y() < position(tab.stroke_count_label).y() < position(tab.canvas).y()
canvases = (window.single_widget.canvas, window.symbol_widget.canvas)
saved = []
for canvas in canvases:
    canvas.trajectory.start_stroke(TrajectoryPoint(30, 45, .5, 10))
    canvas.trajectory.append_point(TrajectoryPoint(75, 45, .5, 30))
    canvas.trajectory.start_stroke(TrajectoryPoint(45, 65, .5, 40))
    saved.append(asdict(canvas.trajectory))
for dark in (False, True, False):
    use_platform_theme(app, mode="dark" if dark else "light")
    for index, (canvas, original) in enumerate(zip(canvases, saved, strict=True)):
        window.tabs.setCurrentIndex(index)
        app.processEvents()
        image = canvas.grab().toImage()
        assert (image.pixelColor(12, 12).lightness() < 128) == dark
        assert (image.pixelColor(50, 45).lightness() > 128) == dark
        assert (image.pixelColor(45, 65).lightness() > 128) == dark
        assert asdict(canvas.trajectory) == original
    window.tabs.setCurrentIndex(0)
    app.processEvents()
    reference = window.single_widget.stroke_reference
    assert (reference.grab().toImage().pixelColor(reference.width()//2-25, 55).lightness() < 128) == dark
for canvas in canvases:
    canvas.clear()
window.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("scale", ["1", "1.5"])
def test_capture_actions_stay_at_the_left_edge_of_both_canvases(scale):
    program = r"""
from pathlib import Path
import sys
from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
import time
from handwriting_collector.models import TrajectoryPoint
from handwriting_collector.tasks import CollectionTask, TaskRepository
from inkstruct.collector import main

app = QtWidgets.QApplication([])
def warning(_owner, title, message):
    raise AssertionError(f"{title}: {message}")
QtWidgets.QMessageBox.warning = warning
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, sys.argv[1])
window = main(["InkStruct"], create_only=True, workspace=Path(sys.argv[1]))
window.resize(980, 710)
window.show()
app.processEvents()
han, symbol = window.single_widget, window.symbol_widget
writer = han._capture_catalog.create_writer("布局验收书写者")

def position(tab, control):
    return QtCore.QRect(control.mapTo(tab, QtCore.QPoint()), control.size())

def geometry(tab):
    canvas = position(tab, tab.canvas)
    tolerance = 1
    if tab is symbol:
        viewport = position(tab, symbol.canvas_scroll.viewport())
        tolerance += (symbol.canvas_scroll.height() - viewport.height() + 1) // 2
        canvas = canvas.intersected(viewport)
    column = position(tab, tab.undo_button).united(position(tab, tab.save_button))
    return canvas, column, tolerance

def check_layout(tab, step):
    tab.canvas_size_slider.setValue(step)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        app.processEvents()
        canvas, column, tolerance = geometry(tab)
        needs_no_horizontal_scroll = tab is symbol and window.width() >= 1280
        scrolls_horizontally = needs_no_horizontal_scroll and tab.canvas_scroll.horizontalScrollBar().isVisible()
        if (canvas.left() - column.right() - 1 == 12
                and abs(column.center().y() - canvas.center().y()) <= tolerance and not scrolls_horizontally):
            break
        QTest.qWait(10)
    assert canvas.left() - column.right() - 1 == 12 and not canvas.isEmpty(), (step, column, canvas)
    assert abs(column.center().y() - canvas.center().y()) <= tolerance, (step, column, canvas)
    if tab is han:
        reference = position(tab, tab.stroke_reference)
        assert column.left() - reference.right() >= 24
        assert tab.canvas.width() >= tab.canvas.height() and tab.canvas.width() <= 390
    else:
        assert not scrolls_horizontally, (step, tab.canvas.size(), tab.canvas_scroll.size(), canvas)
    buttons = (tab.undo_button, tab.clear_button, tab.skip_button, tab.save_button)
    for i, button in enumerate(buttons):
        box = position(tab, button)
        assert button.isVisible() and box.width() >= 112 and box.height() >= 48
        assert button.text().splitlines()[1] == ("Ctrl+Z", "Delete", "Shift+Enter", "Enter")[i]
        if i:
            assert position(tab, buttons[i - 1]).bottom() < box.top()
        assert button.isEnabled() == (button is tab.skip_button)

def add_ink(tab):
    x, y = tab.canvas.width() * .42, tab.canvas.height() * .45
    tab.canvas.trajectory.start_stroke(TrajectoryPoint(x, y, .5, 10))
    tab.canvas.trajectory.append_point(TrajectoryPoint(x + 15, y, .5, 20))
    tab.canvas.trajectory_changed.emit()

for tab, chars, steps in ((han, "一中人", (15, 20, 27, 30)), (symbol, ".+=", (10, 17, 20, 30))):
    window.tabs.setCurrentWidget(tab)
    app.processEvents()
    assert not tab.canvas.isVisible()
    task = CollectionTask.create("布局和快捷键验收", "synthetic", writer,
                                 [(char, 1, i) for i, char in enumerate(chars)])
    TaskRepository(tab._capture_catalog.task_root(tab._capture_kind)).save(task)
    tab.set_task(task)
    if tab is symbol:
        assert Path(tab.canvas_settings.fileName()).is_relative_to(Path(sys.argv[1]))
    for width in (980, 1280):
        window.resize(width, 710)
        app.processEvents()
        for step in steps:
            check_layout(tab, step)
    if tab is symbol:
        window.resize(980, 710)
        app.processEvents()
        scrollbar = tab.canvas_scroll.horizontalScrollBar()
        if scrollbar.maximum():
            scrollbar.setValue(scrollbar.maximum())
        check_layout(tab, 30)
        scrollbar.setValue(0)
    tab.canvas.setFocus()
    app.processEvents()
    add_ink(tab)
    assert tab.undo_button.isEnabled() and tab.clear_button.isEnabled() and tab.save_button.isEnabled()
    QTest.keyClick(tab.canvas, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert tab.canvas.trajectory.point_count == 0
    add_ink(tab)
    if tab is symbol:
        tab.variant_note.setText("写法备注")
        tab.variant_note.selectAll()
        tab.variant_note.setFocus()
        app.processEvents()
        QTest.keyClick(tab.variant_note, QtCore.Qt.Key.Key_Delete)
        assert not tab.variant_note.text() and tab.canvas.trajectory.point_count == 2
        tab.canvas.setFocus()
    QTest.keyClick(tab.canvas, QtCore.Qt.Key.Key_Delete)
    assert tab.canvas.trajectory.point_count == 0
    assert not tab.save_button.isEnabled() and tab.skip_button.isEnabled()
    add_ink(tab)
    QTest.keyClick(tab.canvas, QtCore.Qt.Key.Key_Return)
    assert task.completed_count == 1 and task.current_item().character == chars[1]
    QTest.keyClick(tab.canvas, QtCore.Qt.Key.Key_Return, QtCore.Qt.KeyboardModifier.ShiftModifier)
    assert task.current_item().character == chars[2] and task.items[1].status == "skipped"
assert han.task.completed_count == 1 and han.task.current_item().character == "人"
window.close()
"""
    with TemporaryDirectory(prefix="ink-actions-") as work:
        result = subprocess.run(
            [sys.executable, "-c", program, work],
            env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("INKSTRUCT_TEST_QT_PLATFORM", "offscreen"),
                 "QT_SCALE_FACTOR": scale},
            capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
    assert result.returncode == 0, result.stdout + result.stderr


def test_font_library_display_recolors_loaded_svg_when_theme_changes(tmp_path):
    program = r"""
import sys
from pathlib import Path
from PySide6 import QtGui, QtWidgets
from inkstruct.fonts.ui import FontLibrary
from inkstruct.theme import use_platform_theme

app = QtWidgets.QApplication([])
use_platform_theme(app, windows11_accents=True, mode="light")
library = FontLibrary(Path(sys.argv[1]) / "fonts")
svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 30">'
       b'<rect width="90" height="30" fill="white"/>'
       b'<path d="M 10,10 H 30" stroke="#24354b" stroke-width="4"/>'
       b'<path d="M 40,10 H 60" stroke="#111827" stroke-width="4"/>'
       b'<path d="M 70,10 H 80" stroke="#dc2626" stroke-width="4"/></svg>')
pane = library.ink_preview
pane.set_preview(svg)
sample = library.characters.preview
sample.resize(200, 200)
stroke = ((30, 80, 225, 80),)
sample.set_ink(stroke)
for mode in ("light", "dark", "light"):
    use_platform_theme(app, windows11_accents=True, mode=mode)
    app.processEvents()
    assert pane.preview_svg == svg
    image = QtGui.QImage(90, 30, QtGui.QImage.Format_RGB32)
    painter = QtGui.QPainter(image)
    pane.renderer().render(painter)
    painter.end()
    paper, ink, formula, missing = [image.pixelColor(x, y) for x, y in ((2, 2), (20, 10), (50, 10), (75, 10))]
    assert (paper.lightness() < 128) == (mode == "dark")
    assert (ink.lightness() > 128) == (formula.lightness() > 128) == (mode == "dark")
    assert missing.red() > missing.green()
    assert sample.ink == stroke
    image = sample.grab().toImage()
    dpr = image.devicePixelRatio()
    size = min(sample.width(), sample.height()) - 2
    x = sample.width() / 2 - size * .18
    y = sample.height() / 2 + size * (80 / 255 - .5)
    paper, line = (image.pixelColor(round(x*dpr), round((y+dy)*dpr)) for dy in (-15, 0))
    assert (line.lightness() > paper.lightness()) == (mode == "dark")
    assert abs(line.lightness() - paper.lightness()) > 80, (mode, image.size(), paper.name(), line.name())
library.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != "win32" or sys.getwindowsversion().build < 22000,
                    reason="requires the Windows 11 Qt platform")
def test_windows11_style_accepts_both_appearance_profiles(tmp_path):
    program = r"""
from unittest.mock import patch
from PySide6 import QtCore, QtGui, QtWidgets
from inkstruct.app_shell import PaletteIcon, _on_accent
from inkstruct.theme import use_platform_theme

app = QtWidgets.QApplication([])
with patch.object(QtWidgets.QStyleFactory, 'create', return_value=None):
    assert use_platform_theme(app) == 'fusion'
if 'windows11' not in [key.lower() for key in QtWidgets.QStyleFactory.keys()]:
    raise SystemExit(77)
for accents in (False, True, False):
    assert use_platform_theme(app, windows11_accents=accents) == 'windows11'
    assert bool(app.styleSheet()) == accents
    button = QtWidgets.QToolButton()
    button.setProperty('inkRole', 'navigation')
    button.setCheckable(True)
    icon = PaletteIcon(button, 'generate')
    button.show()
    for scheme in (QtCore.Qt.ColorScheme.Light, QtCore.Qt.ColorScheme.Dark):
        app.styleHints().setColorScheme(scheme)
        app.processEvents()
        assert use_platform_theme(app, windows11_accents=accents) == 'windows11'
        assert app.styleHints().colorScheme() == scheme
        assert (app.palette().color(QtGui.QPalette.Window).lightness() < 128) == (scheme == QtCore.Qt.ColorScheme.Dark)
        assert icon.color == button.palette().color(QtGui.QPalette.Active, QtGui.QPalette.ButtonText).name()
        button.setChecked(True)
        assert icon.color == _on_accent(button.palette().color(QtGui.QPalette.Active, QtGui.QPalette.Accent))
        button.setChecked(False)
    button.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", program],
        env={**os.environ, "QT_QPA_PLATFORM": "windows"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if result.returncode == 77:
        pytest.skip("Qt windows11 style plugin unavailable")
    assert result.returncode == 0, result.stdout + result.stderr


def test_theme_preference_is_local_to_application_settings(tmp_path):
    program = r"""
import sys
from pathlib import Path
from PySide6 import QtCore, QtGui, QtWidgets
from inkstruct.application import InkStructWindow
from inkstruct.global_defaults import GlobalDefaultsStore
from inkstruct.settings_dialog import SettingsDialog
from inkstruct.theme import THEME_KEY, theme_preference

app = QtWidgets.QApplication([])
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, sys.argv[1])
settings = GlobalDefaultsStore.make_settings()
settings.setValue(THEME_KEY, "invalid")
settings.setValue("appearance_layout_v1", "classic")
assert theme_preference(settings) == "system"
window = InkStructWindow(workspace=Path(sys.argv[1]) / "workspace")
editor = window.editor
editor.document_started = True
before = (editor.flow, editor.style, editor.page, editor.source_session.atom_ids, editor.dirty)
dialog = SettingsDialog(editor, window.collector, window, category="appearance")
page = dialog.pages["appearance"]
assert page.theme.currentData() == "system"
assert dialog.scope == 'app' and dialog.copy_button.isHidden()
assert not dialog.findChild(QtWidgets.QComboBox, "workspace_layout")
assert dialog.property("studioSurface")
light_style = dialog.styleSheet()
page.theme.setCurrentIndex(page.theme.findData("dark"))
dialog.confirm_discard=lambda:True
dialog.reject()
assert theme_preference(settings) == "system"
assert app.palette().color(QtGui.QPalette.Base).lightness() > 128

dialog = SettingsDialog(editor, window.collector, window, category="appearance")
page = dialog.pages["appearance"]
page.theme.setCurrentIndex(page.theme.findData("dark"))
dialog.accept()
assert dialog.result() == QtWidgets.QDialog.Accepted, dialog.error.text()
assert theme_preference(settings) == "dark"
assert app.palette().color(QtGui.QPalette.Base).lightness() < 128
assert app.palette().color(QtGui.QPalette.Text).lightness() > 128
assert not settings.contains(GlobalDefaultsStore.KEY)

dialog = SettingsDialog(editor, window.collector, window, category="appearance")
page = dialog.pages["appearance"]
assert page.theme.currentData() == "dark"
assert dialog.styleSheet() != light_style
assert settings.value("appearance_layout_v1") == "classic"
dialog.reset_current()
assert page.theme.currentData() == "system"
dialog.accept()
assert dialog.result() == QtWidgets.QDialog.Accepted, dialog.error.text()
assert theme_preference(settings) == "system"
assert app.palette().color(QtGui.QPalette.Base).lightness() > 128
assert not settings.contains(GlobalDefaultsStore.KEY)
assert before == (editor.flow, editor.style, editor.page, editor.source_session.atom_ids, editor.dirty)
editor.timer.stop()
if editor.cancelled:
    editor.cancelled.set()
editor.pool.waitForDone()
window.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("dpi", ["1", "1.5", "2"])
def test_dark_host_uses_light_controls_without_document_changes(tmp_path, dpi):
    program = r"""
import sys,time
from pathlib import Path
from PySide6 import QtCore,QtGui,QtTest,QtWidgets
from inkstruct.application import InkStructWindow
from inkstruct.settings_dialog import SettingsDialog
from inkstruct.theme import native_style_key, use_light_theme
app=QtWidgets.QApplication([])
assert native_style_key('windows', 19045) is None
assert native_style_key('windows', 22000) == 'windows11'
assert native_style_key('offscreen', 26300) is None
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat,QtCore.QSettings.Scope.UserScope,sys.argv[1])
app.styleHints().setColorScheme(QtCore.Qt.ColorScheme.Dark)
palette=QtGui.QPalette()
for group in (QtGui.QPalette.Active,QtGui.QPalette.Inactive,QtGui.QPalette.Disabled):
    for role in (QtGui.QPalette.Window,QtGui.QPalette.Base,QtGui.QPalette.Button):
        palette.setColor(group,role,QtGui.QColor('#202020'))
    for role in (QtGui.QPalette.Text,QtGui.QPalette.WindowText,QtGui.QPalette.ButtonText):
        palette.setColor(group,role,QtGui.QColor('#eeeeee'))
app.setPalette(palette)
w=InkStructWindow(workspace=Path(sys.argv[1])/'workspace');w.show();app.processEvents()
export = w.editor.export_button
assert export.text() == '导出…' and not export.icon().isNull()
assert export.toolButtonStyle() == QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
assert app.property('inkstructDesktopStyle') == 'fusion'
assert app.styleHints().colorScheme()!=QtCore.Qt.ColorScheme.Dark
for group in (QtGui.QPalette.Active,QtGui.QPalette.Inactive,QtGui.QPalette.Disabled):
    p=app.palette()
    assert p.color(group,QtGui.QPalette.Window).lightness()>230
    assert p.color(group,QtGui.QPalette.Base).lightness()>230
    assert p.color(group,QtGui.QPalette.Text).lightness()<180
for widget in (w,w.collector,w.generator,w.library,w.editor,w.editor.editor):
    assert widget.palette().color(QtGui.QPalette.Window).lightness()>230
before=(w.editor.flow,w.editor.style,w.editor.page,w.editor.source_session.atom_ids,
        w.collector.ui_settings)
w.tabs.setCurrentIndex(1);app.processEvents()
spin=w.generator.centralWidget().candidate_limit
option=QtWidgets.QStyleOptionSpinBox()
spin.initStyleOption(option)
step_rect=spin.style().subControlRect(QtWidgets.QStyle.CC_SpinBox,option,QtWidgets.QStyle.SC_SpinBoxUp,spin)
assert step_rect.width() >= 20, step_rect
unstepped=QtWidgets.QSpinBox()
unstepped.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
unstepped.setValue(3)
unstepped.show();app.processEvents()
QtTest.QTest.mouseClick(unstepped,QtCore.Qt.LeftButton,pos=QtCore.QPoint(unstepped.width()-8,6))
assert unstepped.value()==3
unstepped.close()
d=SettingsDialog(w.editor,w.collector,w,category='capture');d.show()
for key in d.items:
    d.select(key);app.processEvents()
    page=d.pages[key]
    assert page.palette().color(QtGui.QPalette.Base).lightness()>230
    for field in page.findChildren(QtWidgets.QAbstractSpinBox):
        assert field.palette().color(QtGui.QPalette.Base).lightness()>230
    assert len(d.findChildren(QtWidgets.QPushButton))>0
assert d.apply(),d.error.text()
assert before==(w.editor.flow,w.editor.style,w.editor.page,w.editor.source_session.atom_ids,w.collector.ui_settings)
menu=QtWidgets.QMenu(w);menu.addAction('menu item')
assert menu.palette().color(QtGui.QPalette.Window).lightness()>230
box=QtWidgets.QMessageBox(w);box.setText('message')
assert box.palette().color(QtGui.QPalette.Window).lightness()>230
file=QtWidgets.QFileDialog(w);file.setOption(QtWidgets.QFileDialog.DontUseNativeDialog)
assert file.palette().color(QtGui.QPalette.Base).lightness()>230
# Repeating initialization is stable and does not mutate document preferences.
use_light_theme(app)
assert before==(w.editor.flow,w.editor.style,w.editor.page,w.editor.source_session.atom_ids,w.collector.ui_settings)
d.reject();d.deleteLater();menu.deleteLater();box.deleteLater();file.deleteLater()
w.editor.timer.stop()
if w.editor.cancelled:w.editor.cancelled.set()
w.editor.pool.waitForDone();w.editor.dirty=False;w.close()
QtCore.QCoreApplication.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": dpi},
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
