"""Drive the resource manager through Settings with disposable library data."""
import os
from pathlib import Path
import subprocess
import sys


def test_resource_overview_workflow(tmp_path):
    run = subprocess.run([sys.executable, __file__, str(tmp_path)], capture_output=True,
                         text=True, timeout=50, env={**os.environ, "QT_QPA_PLATFORM":"offscreen"})
    assert run.returncode == 0, run.stdout + run.stderr


def exercise(root):
    from time import monotonic, sleep
    from unittest.mock import patch
    from PySide6 import QtCore as C, QtWidgets as W
    from inkstruct.application import InkStructWindow
    from inkstruct.settings_dialog import SettingsDialog
    from inkstruct.drawing.models import FILES
    from inkstruct.theme import use_platform_theme

    app = W.QApplication([])
    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, str(root))
    win = InkStructWindow(workspace=root)
    use_platform_theme(app, windows11_accents=True, mode="dark")
    capture = root / "capture-test"
    win.collector.output_root = capture
    for kind in ("samples", "symbol_collection/samples"):
        folder = capture / kind / "示例作者" / "任务"
        folder.mkdir(parents=True)
        (folder / "sample.json").write_bytes(b"{}")
        (folder / "sample.raw").write_bytes(bytes(32_000))
    output = root / "drawing-results" / "a14ef35d"
    output.mkdir(parents=True)
    svg = output / "line.svg"
    svg.write_text('<svg viewBox="0 0 20 20"><path fill="none" stroke="black" d="M2 3L15 16"/></svg>')
    model = win.drawing.store.root
    model.mkdir(parents=True)
    (model / (FILES[0].name+".part")).write_bytes(b"0"*200_000)
    dialog = SettingsDialog(win.editor, win.collector, win, category="resources")
    dialog.setAttribute(C.Qt.WA_DontShowOnScreen)
    dialog.resize(1020,670)
    dialog.show()
    page = dialog.pages["resources"]
    def wait(fn):
        start = monotonic()
        while monotonic()-start < 10:
            app.processEvents()
            if fn():
                return
            sleep(.01)
        raise AssertionError("Timed out")
    def shot(name):
        app.processEvents()
        if folder := os.environ.get("INKSTRUCT_REVIEW_SHOTS"):
            dialog.grab().save(str(Path(folder) / (name+".png")))
    try:
        wait(lambda: len(page.sizes)==5)
        assert page.sizes["模型"]==200_000 and page.sizes["样本"]==64_004
        assert page.tiles["模型"].amount.text()=="200 KB" and not dialog.heading.isVisible()
        assert not dialog.scope_info.isVisible()
        shot("资源总览")
        page.tiles["模型"].click()
        assert page.state.text()=="已暂停" and page.progress.isVisible()
        assert page.controls["下载模型"].text()=="继续下载"
        assert page.disclosure.isVisible() and not page.files.isVisible()
        page.disclosure.click()
        assert page.files.isVisible()
        page.disclosure.click()
        shot("模型详情")
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.No):
            page.controls["下载模型"].click()
            page.controls["移除模型…"].click()
        assert not win.drawing.tasks.worker and (model / (FILES[0].name+".part")).is_file()
        page.back.click()
        for key in ("模板","字体","样本","生成结果"):
            page.tiles[key].click()
            assert page.heading.text()==key and page.library.isVisible()
            if key=="样本":
                assert "1 份" in page.listing.topLevelItem(0).text(0)
                page.kind_filter.setCurrentText("符号")
                assert sum(not page.listing.topLevelItem(i).isHidden()
                           for i in range(page.listing.topLevelItemCount()))==1
                page.filter.setText("unmatched")
                assert page.empty.isVisible()
            if key=="生成结果":
                assert page.listing.topLevelItemCount()==1 and page.listing.isVisible()
                shot("生成结果")
            page.back.click()
        page.tiles["生成结果"].click()
        item=page.listing.topLevelItem(0)
        manage=page.listing.itemWidget(item,2).findChild(W.QPushButton)
        def jump():
            entry=app.activeModalWidget()
            next(b for b in entry.findChildren(W.QPushButton) if b.text()=="前往绘图").click()
        C.QTimer.singleShot(50,jump)
        manage.click()
        assert not dialog.isVisible() and win.tabs.currentWidget() is win.drawing
        assert len(win.drawing.doc.layers)==1
    finally:
        dialog.reject()
        win.drawing.saved=win.drawing.doc
        win.editor.dirty=False
        win.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
