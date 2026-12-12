"""User candidate counts persist privately and are captured before worker dispatch."""
import os
import subprocess
import sys

PROGRAM = r'''
import os, sys
from pathlib import Path
root = Path(sys.argv[1])
os.environ['INKSTRUCT_LAYOUT_PREVIEW_HOME'] = str(root / 'private')
sys.path.insert(0, str(Path.cwd() / 'packaging'))
from inkstruct_layout_launcher import configure_preview
configure_preview()
os.environ.pop('INKSTRUCT_LAYOUT_PREVIEW', None)
from PySide6 import QtCore, QtTest, QtWidgets
from inkstruct.desktop import main
from inkstruct.generation_variants import DEFAULT_CANDIDATES, MAX_CANDIDATES
from inkstruct.generation_workflow import GenerationWorkflow

GenerationWorkflow.readiness = lambda *args: {
    'start': True, 'message': 'private fixture ready'}
calls = []
def generate(*args, **kwargs):
    calls.append((args, kwargs))
    return {'completed_count': 0, 'failed_count': 0}
GenerationWorkflow.generate = generate
app = QtWidgets.QApplication([])
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(root / 'settings'))
if sys.argv[2] == 'invalid':
    settings = QtCore.QSettings('InkStruct', 'Generation')
    settings.setValue('candidate_limit', 'invalid')
    settings.sync()
w = main(['check'], create_only=True, workspace=root / 'workspace', database=root / 'no-db')
w.resize(1220, 820)
w.show()
app.processEvents()
f = w.centralWidget()
count = f.candidate_limit
assert f.options_panel.isHidden() and f.source_panel.isHidden()
assert f.options_toggle.text() == '生成选项' and f.options_summary.isVisible()
assert not f.options_toggle.isChecked() and not f.options_toggle.icon().isNull()
f.options_toggle.click()
assert f.options_summary.isHidden() and f.options_toggle.isChecked() and f.options_panel.isVisible()
f.sample_details.click()
app.processEvents()
assert count.minimum() == 1 and count.maximum() == MAX_CANDIDATES == 64
assert count.objectName() == 'generation_candidate_limit'
assert count.accessibleName() == '期望生成写法数量'
assert any(label.text() == '期望生成写法数量' and label.isVisible()
           for label in f.findChildren(QtWidgets.QLabel))
assert count.sizeHint().width() <= count.width() < 150
assert not f.method.isHidden() and f.parallelism.width() < 300
assert f.writer.width() <= 340 and f.samples.width() > f.writer.width()
w.resize(620, 820)
app.processEvents()
targets = (f.target_builtin_button, f.target_other, f.target_current_button)
details_top = f.target_summary.mapTo(f, QtCore.QPoint()).y()
assert [action.text() for action in f.target_other.menu().actions()] == [
    '从当前排版提取', '内置字表…', '导入字表…', '从文档提取汉字…']

assert all(button.mapTo(f, QtCore.QPoint(0, button.height())).y() <= details_top for button in targets if button.isVisible())
assert all(field.mapTo(f, QtCore.QPoint(0, field.height())).y() <= f.parallelism.mapTo(f, QtCore.QPoint()).y()
           for field in (f.target_summary,))
w.resize(1220, 820)
app.processEvents()
if sys.argv[2] == 'restore':
    assert count.value() == 8 and '每字期望 8 种写法' in f.options_summary.text()
    count.setFocus()
    count.lineEdit().selectAll()
    QtTest.QTest.keyClicks(count.lineEdit(), '4')
    QtTest.QTest.keyClick(count, QtCore.Qt.Key_Tab)
    QtTest.QTest.mouseClick(f.options_toggle, QtCore.Qt.LeftButton)
    app.processEvents()
    assert f.options_panel.isHidden() and f.options_summary.isVisible()
    assert '每字期望 4 种写法' in f.options_summary.text()
    f.candidate_preferences.sync()
elif sys.argv[2] == 'restore_four':
    assert count.value() == 4 and '每字期望 4 种写法' in f.options_summary.text()
elif sys.argv[2] == 'invalid':
    assert count.value() == DEFAULT_CANDIDATES == 4
else:
    assert count.value() == DEFAULT_CANDIDATES == 4
    # A free integer is editable, including a value outside the example choices.
    count.setValue(23)
    assert count.value() == 23
    count.setFocus()
    count.lineEdit().selectAll()
    QtTest.QTest.keyClicks(count.lineEdit(), '8')
    QtTest.QTest.keyClick(count, QtCore.Qt.Key_Tab)
    app.processEvents()
    assert count.value() == 8 and '每字期望 8 种写法' in f.options_summary.text()
    f.busy = True
    f.refresh()
    assert not count.isEnabled() and count.value() == 8
    f.busy = False
    f.refresh()
    assert count.isEnabled()
    assert f.method.count() == 2 and f.method.currentData() == 'v638'
    assert count.isEnabled() and count.value() == 8
    from inkstruct.generation_targets import target_manifest
    f.completed({'message':'已选字表','target_manifest':target_manifest('孔正','孔正')})
    pending = []
    f.submit = lambda function, **kwargs: pending.append(function)
    f.do_generate()
    count.setValue(12)
    pending.pop()()
    assert calls[-1][1]['candidate_limit'] == 8 and calls[-1][1]['same_character'] is True
    f.method.setCurrentIndex(1)
    assert '严格判定' in f.options_summary.text() and f.options_summary.isHidden()
    f.do_generate()
    pending.pop()()
    assert calls[-1][0][3] == 'v638-strict' and calls[-1][1]['same_character'] is True
    f.method.setCurrentIndex(0)
    assert f.method.count() == 2 and f.method.currentData() == 'v638'
    count.setValue(1)
    assert count.value()==1
    count.setValue(MAX_CANDIDATES)
    assert count.value()==64
    count.setValue(8)
    f.candidate_preferences.sync()
w.close()
app.processEvents()
QtCore.QThreadPool.globalInstance().waitForDone()
'''


def test_candidate_count_input_preferences_method_lock_and_dispatch(tmp_path):
    for stage in ("write", "restore", "restore_four", "invalid"):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", PROGRAM, str(tmp_path), stage],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
        assert result.returncode == 0, stage + "\n" + result.stdout + result.stderr
