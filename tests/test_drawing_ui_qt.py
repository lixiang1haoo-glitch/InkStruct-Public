"""Exercise the public navigation and live layer controls with isolated preferences."""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "retired-preference"])
def test_drawing_controls(tmp_path, legacy):
    script = r"""
import sys
from pathlib import Path
from PySide6 import QtCore as C,QtTest,QtWidgets as W
from inkstruct.application import InkStructWindow
from inkstruct.drawing.resources import ResourcesPage
from inkstruct.editor.position_markers import Marker
app = W.QApplication([])
root = Path(sys.argv[1])
C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
C.QSettings.setPath(C.QSettings.IniFormat,C.QSettings.UserScope,str(root))
if sys.argv[2] == "legacy":
    from inkstruct.global_defaults import GlobalDefaultsStore
    settings = GlobalDefaultsStore.make_settings()
    settings.setValue("appearance_layout_v1", "classic")
    settings.sync()
    app.setProperty("inkstructLayout", "classic")
window=InkStructWindow(workspace=root)
window.show()
window.navigation_buttons[6].click()
page=window.drawing
assert "纸面…" not in page.buttons
combo = page.paper_preset
create = page.paper_dialog.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok)
assert page.paper_dialog.isVisible()
page.paper_dialog.reject()
assert window.tabs.currentWidget() is window.editor
window.navigation_buttons[6].click()
assert page.paper_dialog.isVisible()
combo.setCurrentIndex(combo.findText("方形", C.Qt.MatchStartsWith))
create.click()
assert page.doc.paper.name == "方形" and not page.paper_dialog.isVisible()
asset=root/'fragment.svg'
asset.write_text('<svg width="20mm" height="20mm" viewBox="0 0 20 20"><path d="M1 2L10 12" fill="none" stroke="black"/></svg>')
W.QFileDialog.getOpenFileNames=lambda *a:([str(asset),str(asset)],'')
page.buttons["导入素材…"].click()
assert len(page.selected)==len(page.doc.layers)==2
original = page.doc
assert (original.width,original.height)==(190,190)
W.QMessageBox.question=lambda *_: W.QMessageBox.Discard
new_action=next(a for a in page.file_menu.actions() if a.text()=="新建绘图")
new_action.trigger()
combo.setCurrentIndex(combo.findText("A4 横向", C.Qt.MatchStartsWith))
assert page.fields["width"].isReadOnly() and page.doc is original
page.paper_dialog.reject()
assert page.doc is original and window.tabs.currentWidget() is page
new_action.trigger()
combo.setCurrentIndex(combo.findText("A4 横向", C.Qt.MatchStartsWith))
create.click()
assert not page.doc.layers and (page.doc.width,page.doc.height)==(297,210) and not page.undo_stack
new_action.trigger()
combo.setCurrentIndex(combo.count()-1)
page.paper_name.setText("实验本")
page.fields["width"].setValue(211)
page.fields["height"].setValue(298)
create.click()
file=root/"custom.inkdraw"
custom=page.doc
custom.save(file)
page.reset(type(custom).load(file),file)
assert page.doc.paper == custom.paper
new_action.trigger()
assert combo.currentData()==custom.paper and page.fields["width"].value()==211
create.click()
assert page.doc.id!=custom.id and page.doc.paper==custom.paper
page.reset(original,None)
page.select({i.id for i in original.layers})
page.buttons["编组"].click()
assert page.doc.layers[0].group and page.doc.layers[0].group==page.doc.layers[1].group
canvas=page.canvas
app.processEvents()
start=canvas.mapFromScene(C.QPointF(95,95))
end=start+C.QPoint(22,9)
before=page.doc.layers[0].x
QtTest.QTest.mousePress(canvas.viewport(),C.Qt.LeftButton,pos=start)
QtTest.QTest.mouseMove(canvas.viewport(),end)
app.processEvents()
assert page.doc.layers[0].x==before and page.fields["x"].value()>before
item = canvas.items_by_id[page.doc.layers[0].id]
count = len(page.undo_stack)
QtTest.QTest.mouseRelease(canvas.viewport(),C.Qt.LeftButton,pos=end)
assert len(page.undo_stack)==count+1 and canvas.items_by_id[page.doc.layers[0].id] is item
assert page.doc.layers[0].x>before and page.doc.layers[0].x==page.doc.layers[1].x
page.commands["撤销"].trigger()
assert page.doc.layers[0].x==before
page.fields['w'].setValue(15)
page.fields['w'].editingFinished.emit()
assert all(i.w==15 and i.h==15 for i in page.doc.layers)
page.commands["解组"].trigger()
assert not any(i.group for i in page.doc.layers)
page.select({page.doc.layers[0].id})
page.layer_angle.setValue(90)
page.layer_angle.editingFinished.emit()
assert page.doc.layers[0].angle==90
before_size = page.doc.layers[0].h
page.keep_aspect.click()
page.fields["w"].setValue(25)
page.fields["w"].editingFinished.emit()
assert page.doc.layers[0].w==25 and page.doc.layers[0].h==before_size
page.keep_aspect.click()
page.commands["撤销"].trigger()
row = page.list.topLevelItem(0)
lock = page.list.visualRect(page.list.indexFromItem(row, 2)).center()
QtTest.QTest.mouseClick(page.list.viewport(), C.Qt.LeftButton, pos=lock)
assert page.doc.layers[0].locked
locked=page.doc
page.remove()
assert page.doc is locked and not page.layer_angle.isEnabled()
page.select({page.doc.layers[1].id})
row = page.list.topLevelItem(1)
write = page.list.visualRect(page.list.indexFromItem(row, 3)).center()
QtTest.QTest.mouseClick(page.list.viewport(), C.Qt.LeftButton, pos=write)
assert not page.doc.layers[1].writable
vis = page.list.visualRect(page.list.indexFromItem(page.list.topLevelItem(0), 1)).center()
QtTest.QTest.mouseClick(page.list.viewport(), C.Qt.LeftButton, pos=vis)
assert not page.doc.layers[0].visible
assert set(canvas.items_by_id)=={page.doc.layers[1].id}
page.buttons["只看书写内容"].click()
assert page.layer_panel.isVisible() and page.right_tabs.tabText(0)=="图层与属性"
assert not canvas.items_by_id and not page.export_action.isEnabled()
assert not canvas.snapshot.pages[0].paint_ops
assert window.editor.machine_panel.candidate[0] is canvas.snapshot
assert "隐藏" in page.status.text()
page.buttons["只看书写内容"].click()
QtTest.QTest.mouseClick(page.list.viewport(), C.Qt.LeftButton, pos=vis)
assert page.doc.layers[0].visible and page.doc.layers[0].writable
page.buttons["只看书写内容"].click()
assert set(canvas.items_by_id)=={page.doc.layers[0].id}
panel=window.editor.machine_panel
assert panel.candidate[0] is canvas.snapshot
before=page.doc.snapshot()
page.buttons["逆时针 90°"].click()
assert canvas.angle==270
page.buttons["顺时针 90°"].click()
assert canvas.angle==0
for _ in range(5):
    page.buttons["顺时针 90°"].click()
assert canvas.angle==90
app.processEvents()
tx=canvas.viewportTransform()
assert tx.m12()>0 and abs(tx.m11())<1e-8
assert page.doc.snapshot()==before and panel.snapshot==before
markers=canvas.position_markers
marker=Marker((18,35),"纸面原点")
pos=markers.geometry(canvas.page_rect(0),"origin",marker)[0]
assert (pos-tx.map(C.QPointF(18,35))).manhattanLength()<1e-6
assert markers.actions["tip"] is window.editor.canvas.position_markers.actions["tip"]
assert canvas.viewport().grab().width()>0
page.prepare.click()
assert page.right_tabs.currentIndex()==1 and canvas.preview
assert not canvas.box.isVisible() and not canvas.grip.isVisible()
page.prepare.click()
assert page.right_tabs.currentIndex()==0 and canvas.preview
page.right_tabs.setCurrentIndex(1)
app.processEvents()
assert panel.parentWidget() is page.machine_tab and panel.isVisible()
assert len(panel.raw_page.strokes)==1
W.QFileDialog.getSaveFileName=lambda *a:(str(root/'scene.svg'),'')
page.buttons["导出单线 SVG…"].click()
from inkstruct.plotter.adapters import plan_from_snapshot
from inkstruct.plotter.svg import page_svg
assert (root/'scene.svg').read_text(encoding='utf-8') == page_svg(plan_from_snapshot(before).pages[0])
old_state=panel.busy
panel.busy="connect"
window.navigation_buttons[3].click()
assert window.tabs.currentWidget() is page and page.owns_panel
panel.busy=old_state
window.navigation_buttons[3].click()
assert window.editor.machine_dock.widget() is panel and not page.owns_panel
window.navigation_buttons[6].click()
assert panel.parentWidget() is page.machine_tab and panel.snapshot==before
# Use the production controller and a simulated port to verify all three drawing overlays.
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
sys.path.insert(0, str(Path("tests").resolve()))
from test_plotter_machine import SimulatedGrbl
def wait(predicate):
    limit=monotonic()+10
    while monotonic()<limit:
        app.processEvents()
        if predicate():
            return
        sleep(.005)
    raise AssertionError(panel.report.text())
wait(lambda: panel.paper_page is not None)
sim=SimulatedGrbl()
panel.worker.serial_factory=lambda _:sim
panel.ports=lambda:[SimpleNamespace(portName=lambda:"test")]
panel.refresh_ports()
panel.confirm=lambda *_:True
profile=sim.verified_profile(DeviceProfile("draw-id","N1","test"))
panel.save_profile(replace(profile, datum=replace(DeviceDatum.create(profile,"停靠点"),boot_mode="zero")))
panel.link_button.click()
wait(lambda:panel.device and not panel.busy)
panel.confirm_physical_dock()
wait(lambda:panel.datum_located and not panel.busy)
key=panel.sheet_context()[0]
panel.measure_sheet(key,PageAlignment((20.,30.)),panel.device)
assert {k:m.point for k,m in markers.items.items()}==dict.fromkeys(("dock","origin","tip"),(20.,30.))
def colors(area):
    im=canvas.viewport().grab(area.toAlignedRect()).toImage()
    return {im.pixelColor(x,y).name() for x in range(im.width()) for y in range(im.height())}
styles=dict(markers.styles, origin=("cross","#884488"))
window.editor.canvas.position_markers.set_styles(styles)
screen,bbox,_=markers.geometry(canvas.page_rect(0),"origin",markers.items["origin"])
assert {v[1] for v in styles.values()} <= colors(bbox)
axis_area=C.QRectF(canvas.viewport().width()-96,5,91,91)
assert "#884488" in colors(axis_area)
origin=C.QPoint(60,50)
pinned=canvas.mapToScene(origin)
from PySide6 import QtGui as G
before_zoom=canvas.scale_mm
wheel=G.QWheelEvent(C.QPointF(origin),C.QPointF(canvas.viewport().mapToGlobal(origin)),C.QPoint(),
                    C.QPoint(0,120),C.Qt.NoButton,C.Qt.NoModifier,C.Qt.NoScrollPhase,False)
W.QApplication.sendEvent(canvas.viewport(),wheel)
assert canvas.scale_mm>before_zoom and (canvas.mapFromScene(pinned)-origin).manhattanLength()<=3
for mode in ("中键","空格","平移"):
    if mode=="平移": page.buttons["平移"].click()
    if mode=="空格": QtTest.QTest.keyPress(canvas,C.Qt.Key_Space)
    button=C.Qt.MiddleButton if mode=="中键" else C.Qt.LeftButton
    prev=canvas.mapFromScene(pinned)
    QtTest.QTest.mousePress(canvas.viewport(),button,pos=origin)
    QtTest.QTest.mouseMove(canvas.viewport(),origin+C.QPoint(260,140))
    QtTest.QTest.mouseRelease(canvas.viewport(),button,pos=origin+C.QPoint(260,140))
    if mode=="空格": QtTest.QTest.keyRelease(canvas,C.Qt.Key_Space)
    assert (canvas.mapFromScene(pinned)-prev-C.QPoint(260,140)).manhattanLength()<=2
    assert "#884488" in colors(axis_area)
assert before==page.doc.snapshot()
page.zoom.setCurrentIndex(0)
page.zoom.activated.emit(0)
assert canvas.angle==90 and canvas.fitted
page.buttons["选择"].click()
assert (screen-canvas.viewportTransform().map(C.QPointF(20,30))).manhattanLength()<1e-6
assert panel.select_page_orientation(180)
assert panel.job is None and set(markers.items) == {"origin"}
panel.measure_sheet(key, PageAlignment((page.doc.width, page.doc.height)), panel.device, orientation=180)
wait(lambda: panel.job is not None)
assert panel.job.registration.cosine == -1 and panel.orientation_trial_needed()
for placed, stroke in zip(panel.job.strokes, panel.paper_page.strokes, strict=True):
    assert placed.points == tuple(panel.job.registration.place(point) for point in stroke.points)
assert before == page.doc.snapshot()
panel.jog(4, 6)
wait(lambda: not panel.busy)
marker_pose=panel.registration
assert markers.items["origin"].point==marker_pose.anchor
assert markers.items["dock"].point==marker_pose.unplace(panel.frame)
assert markers.items["tip"].point==marker_pose.unplace(panel.device.position[:2])
assert markers.items["tip"].point!=markers.items["dock"].point
panel.link_button.click()
wait(lambda:panel.device is None and not panel.busy)
assert set(markers.items)=={"origin"}
observed=[True]
def close_resources():
    d=app.activeModalWidget()
    res=d.findChild(ResourcesPage)
    observed.append(res is not None and res.home.isVisible())
    res.tiles["生成结果"].click()
    observed.append(res.stack.isVisible() and res.heading.text()=="生成结果")
    res.back.click()
    res.tiles["模型"].click()
    observed.append(res.controls["下载模型"].isEnabled())
    d.reject()
C.QTimer.singleShot(50,close_resources)
window.open_settings(category="resources")
assert observed==[True]*4
page.saved=page.doc
window.editor.dirty=False
window.close()
"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    env.pop("INKSTRUCT_LAYOUT", None)
    if legacy:
        env["INKSTRUCT_LAYOUT"] = "classic"
    run = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path), "legacy" if legacy else "fresh"],
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert run.returncode == 0, run.stdout + run.stderr
