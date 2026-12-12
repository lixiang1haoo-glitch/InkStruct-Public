"""Problem browsing, source jumps and stale guards through the actual Qt workspace."""
import os
import subprocess
import sys

PROGRAM = r"""
import os,sys,time
from unittest.mock import patch
from dataclasses import replace
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'packaging'))
os.environ['INKSTRUCT_LAYOUT_PREVIEW_HOME']=str(Path(sys.argv[1])/'private')
from inkstruct_layout_launcher import configure_preview
configure_preview()
os.environ.pop('INKSTRUCT_LAYOUT_PREVIEW',None)
from PySide6 import QtCore,QtWidgets,QtTest
from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.styles import FlowStyle
from inkstruct.document.han_variation import LEGACY,HanVariation
from inkstruct.editor.mixed import MixedWindow
from inkstruct.settings_dialog import SettingsDialog
from inkstruct.global_defaults import GlobalDefaultsStore,LayoutDefaults
app=QtWidgets.QApplication([])
root=Path(__import__('sys').argv[1])
QtCore.QSettings.setPath(QtCore.QSettings.IniFormat,QtCore.QSettings.UserScope,str(root/'settings'))
assert Path(GlobalDefaultsStore.make_settings().fileName()).resolve().is_relative_to(root)
w=MixedWindow(source=r'汉汉文 1 $\unknown{2}$ 3')
w.flow=FlowStyle();w.resolver=AssetResolver(builtin_numbers=True);w.show();w.schedule_layout()
def ready():
    end=time.monotonic()+30
    while time.monotonic()<end:
        app.processEvents()
        if w.snapshot and not w.timer.isActive() and not w.worker and w.canvas.isEnabled():
            w.recovery_timer.stop();return
        time.sleep(.01)
    raise AssertionError(w.status.text())
ready()
p=w.problems_panel
assert w.diagnostic_picker.parent() is w.settings_storage
assert len(p.groups)==len(p.filtered)==3,[(g.key,g.title) for g in p.groups]
assert p.list.item(0,0).data(QtCore.Qt.UserRole+1)=='2 字 · 3 处'
assert p.current_group().title=='缺少字形「汉」'
assert len(p.current_group().diagnostics)==2 and p.next.isEnabled()
assert not p.technical.isVisible()
w.problems_button.click();w.activateWindow();app.processEvents()
def state():
    return (w.editor.toPlainText(), w.dirty, w.revision,
            tuple(w.source_session._undo), tuple(w.source_session._redo))
initial=state()
p.next.setFocus()
for target in (1,0,1):
    QtTest.QTest.keyClick(app.focusWidget(),QtCore.Qt.Key_Space)
    app.processEvents()
    assert p.position==target and w.editor.textCursor().selectionStart()==target
    assert app.focusWidget() is p.next and state()==initial
p.locate.click();assert w.editor.textCursor().selectedText()=='汉' and app.focusWidget() is w.editor
p.search.setText('公式');assert len(p.filtered)==1
assert p.current_group().key[1]=='math-command-unsupported'
assert p.previous.isHidden() and p.next.isHidden()
def copied(action):
    with patch.object(QtWidgets.QApplication,'clipboard') as clipboard:
        action.trigger()
        return clipboard.return_value.setText.call_args[0][0]
report=copied(p.copy_all)
assert '缺少字形' in report and '第 1 行' in report
assert 'asset-missing' not in report and 'math-command-unsupported' not in report
assert '缺少字形' not in copied(p.copy_filtered) and '1 项' in p.feedback.text()
selection=p.list.currentItem()
p.technical_toggle.click()
assert p.technical.isVisible() and not p.list.isVisible() and p.locate.isVisible()
assert copied(p.copy_all)==report
technical=copied(p.copy_technical)
assert 'asset-missing' in technical and 'math-command-unsupported' in technical
p.technical_toggle.click()
assert p.list.isVisible() and p.list.currentItem() is selection and p.search.text()=='公式'
p.search.setText('没有这个问题')
assert not p.copy_filtered.isEnabled() and copied(p.copy_all)==report
p.clear_filters.click()
assert len(p.filtered)==3 and p.copy_filtered.isEnabled() and copied(p.copy_all)==report
source=w.source_session.identity_record()
w.schedule_layout();assert not p.locate.isEnabled() and not p.next.isEnabled()
ready();assert source==w.source_session.identity_record()
w.editor.setPlainText('123');w.schedule_layout();ready()
assert not p.groups and not p.copy.isEnabled() and not p.locate.isEnabled()
assert '检查通过' in p.summary.text() and '按用途和页码检查' in p.export_state.text()
p.filter.setCurrentIndex(p.filter.findData('warning'))
p.search.setText('不存在')
w.set_ready(False)
p.set_failure('fixture rendering failure',w.buffer.raw)
assert p.current_group().key[1]=='preview-failed'
assert 'fixture rendering failure' in p.technical.toPlainText() and p.technical.isVisible()
assert 'fixture rendering failure' in copied(p.copy_all)
assert not p.locate.isEnabled() and p.retry.isVisible() and '（1）' in w.problems_button.text()
p.retry.click();ready()
assert p.filter.currentData()=='warning' and p.search.text()=='不存在'
assert p.retry.isHidden() and p.technical.isHidden() and w.problems_button.text()=='查看问题'
d=SettingsDialog(w,category='body');body=d.pages['body']
body.han_enabled.setChecked(True)
for key,value in [('strength',99),('size_strength',75),('spacing_strength',80),('baseline_strength',65)]:
    body.variation_controls[key].setValue(value)
assert d.apply(),d.error.text();ready()
assert w.flow.han_variation.schema_version=='inkstruct_han_variation_v2'
assert w.flow.han_variation.spacing_strength==.8 and w.flow.han_variation.baseline_strength==.65
d.reject()
legacy=HanVariation(enabled=True,strength=.99,schema_version=LEGACY)
GlobalDefaultsStore().save(LayoutDefaults(flow=replace(w.flow,han_variation=legacy)))
d=SettingsDialog(w,category='body',scope='defaults');body=d.pages['body']
assert body.variation_configuration()==legacy
body.style.controls['em_mm'].setValue(7)
assert body.variation_configuration()==legacy
body.upgrade_natural.click()
assert body.variation_configuration().schema_version=='inkstruct_han_variation_v2'
d.confirm_discard=lambda:True;d.reject();w.dirty=False;w.close();app.processEvents()
"""


def test_problem_panel_and_new_natural_controls_are_actionable_and_guard_stale_source(tmp_path):
    result=subprocess.run([sys.executable,'-B','-X','utf8','-c',PROGRAM,str(tmp_path)],
                          capture_output=True,text=True,encoding='utf-8',timeout=90,check=False,
                          env={**os.environ,'QT_QPA_PLATFORM':'offscreen'})
    assert result.returncode==0,result.stdout+result.stderr
