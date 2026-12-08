"""Drive the resource manager through Settings with disposable library data."""
import os
from pathlib import Path
import subprocess
import sys


def test_resource_overview_workflow(tmp_path):
    run = subprocess.run([sys.executable, __file__, str(tmp_path)], capture_output=True,
                         text=True, timeout=50, env={**os.environ, "QT_QPA_PLATFORM":"offscreen"})
    assert run.returncode == 0, run.stdout + run.stderr


def exercise_resource_commands(app, dialog, page, win, root):
    from PySide6 import QtCore as C, QtTest as T, QtWidgets as W
    from handwriting_collector.tasks import CollectionTask, TaskRepository
    from inkstruct.capture_workflow_ui import TaskListDialog
    from inkstruct.document.flow_template import FlowTemplate, PageLayout, TextFrame
    from inkstruct.document.template import Region
    from inkstruct.document.template_authoring import template_json
    from inkstruct.fonts.importer import build_font
    from test_font_packages import recorded

    capture = win.collector.single_widget
    win.tabs.setCurrentIndex(0)
    win.collector.tabs.setCurrentWidget(capture)
    repo = TaskRepository(capture._capture_catalog.task_root("han"))
    task = CollectionTask.create("采集原名", "fixture.csv", "user_001", [("一", 1, 0)])
    repo.save(task)
    task_path = repo.path_for(task.task_id)
    removable = CollectionTask.create("待删任务", "fixture.csv", "user_001", [("二", 1, 0)])
    removable_path = repo.save(removable)
    sample = repo.output_root / "samples" / "user_001" / "retained.json"
    sample.parent.mkdir(parents=True, exist_ok=True)
    sample.write_bytes(b"{}")

    def click(button):
        T.QTest.mouseClick(button, C.Qt.MouseButton.LeftButton)

    def control(widget, action):
        return widget.findChild(W.QToolButton, "resource_" + action)

    def with_modal(parent, run, handle):
        errors = []

        def interact():
            child = app.activeModalWidget()
            try:
                assert child is not None and child.parent() is parent
                assert parent.isVisible()
                handle(child)
            except BaseException as error:
                errors.append(error)
                if child is not None:
                    child.reject()

        C.QTimer.singleShot(40, interact)
        run()
        if errors:
            raise errors[0]

    def enter_name(child, name):
        assert isinstance(child, W.QInputDialog)
        child.setTextValue(name)
        child.accept()

    def confirm_delete(child):
        assert isinstance(child, W.QMessageBox)
        click(next(button for button in child.buttons() if button.text() == "永久删除"))

    def task_list_actions(manager):
        assert isinstance(manager, TaskListDialog)
        manager.search.setText("user_001")
        items = [manager.tree.topLevelItem(i) for i in range(manager.tree.topLevelItemCount())]
        manager.tree.setCurrentItem(next(item for item in items if item.text(0) == "采集原名"))
        with_modal(manager, lambda: click(control(manager, "rename")), lambda child: child.reject())
        assert manager.selected_entry()["task"].name == "采集原名"
        with_modal(manager, lambda: click(control(manager, "rename")),
                   lambda child: enter_name(child, "采集新名"))
        assert manager.isVisible() and manager.search.text() == "user_001"
        assert manager.tree.currentItem().text(0) == "采集新名"
        expected = task.to_dict()
        expected["name"] = "采集新名"
        assert repo.load(task_path).to_dict() == expected
        with_modal(manager, lambda: click(control(manager, "remove")),
                   lambda child: click(child.button(W.QMessageBox.Cancel)))
        assert manager.isVisible() and manager.tree.topLevelItemCount() == 2 and task_path.is_file()
        manager.tree.setCurrentItem(next(item for item in items if item.text(0) == "待删任务"))
        with_modal(manager, lambda: click(control(manager, "remove")), confirm_delete)
        assert manager.isVisible() and manager.tree.topLevelItemCount() == 1
        assert not removable_path.exists()
        manager.reject()

    with_modal(capture, capture.task_list, task_list_actions)

    font = win.library.root / "fixture.inkfont"
    build_font(font, writer="fixture", name="字体原名", symbols=recorded(root))
    font_bytes = font.read_bytes()
    source = root / "template.json"
    template = FlowTemplate(name="模板原名", kind="custom", layouts=(
        PageLayout("layout", "正文", (TextFrame("body", "正文", Region("body", 10, 10, 190, 277)),)),),
        loop_pages=("layout",))
    source.write_text(template_json(template), encoding="utf-8")
    store = win.template_library.store
    template_entry = store.add(source)
    template_path = store.path(template_entry["id"])
    template_bytes = template_path.read_bytes()

    def select(key, path):
        page.tiles[key].click()
        item = next(page.listing.topLevelItem(i) for i in range(page.listing.topLevelItemCount())
                    if page.listing.topLevelItem(i).data(0, C.Qt.UserRole).path == path)
        page.listing.setCurrentItem(item)
        assert page.entry_rename.isEnabled()

    for key, path, new_name in (("字体", font, "字体新名"), ("模板", template_path, "模板新名")):
        select(key, path)
        with_modal(page, lambda: click(control(page, "rename")),
                   lambda child: enter_name(child, new_name))
        assert dialog.isVisible() and page.selected_entry().name == new_name
        assert page.selected_entry().path == path
        page.back.click()
    assert font.read_bytes() == font_bytes
    assert win.library.management.read()[font.name]["alias"] == "字体新名"
    assert template_path.read_bytes() == template_bytes
    assert store.entries()[0]["id"] == template_entry["id"] and store.entries()[0]["name"] == "模板新名"

    select("采集任务", task_path.parent)
    page.filter.setText("采集")

    def details_actions(details):
        def button(label):
            return next(b for b in details.findChildren(W.QPushButton) if b.text() == label)

        with_modal(details, lambda: click(button("重命名…")),
                   lambda child: enter_name(child, "采集设置新名"))
        assert details.isVisible() and details.windowTitle() == "采集设置新名"
        assert page.selected_entry().name == "采集设置新名"
        with_modal(details, lambda: click(button("删除…")),
                   lambda child: click(child.button(W.QMessageBox.Cancel)))
        assert details.isVisible() and dialog.isVisible() and task_path.is_file()
        with_modal(details, lambda: click(button("删除…")), confirm_delete)
        assert details.isVisible() and dialog.isVisible()
        assert not button("删除…").isEnabled() and not button("重命名…").isEnabled()
        assert any(label.text() == "已删除" for label in details.findChildren(W.QLabel))
        click(button("返回"))

    with_modal(page, page.entry_details.click, details_actions)
    assert page.filter.text() == "采集" and page.listing.topLevelItemCount() == 0
    assert not task_path.exists() and sample.read_bytes() == b"{}"
    page.back.click()

    writer = "sample_group_writer"
    catalog = capture._capture_catalog
    paths = {}
    for kind in ("han", "symbol"):
        kind_root = catalog.task_root(kind)
        paths[kind] = kind_root / "samples" / writer
        (paths[kind] / "batch").mkdir(parents=True)
        (paths[kind] / "batch" / "captured.json").write_bytes(b"{}")
        (paths[kind] / "batch" / "captured.raw").write_bytes(b"raw fixture")
        legacy = kind_root / "legacy" / writer
        legacy.mkdir(parents=True)
        (legacy / "compatibility.npy").write_bytes(b"compatibility fixture")
    retained_task = CollectionTask.create("旧采集任务", "fixture.csv", writer, [("三", 1, 0)])
    retained_path = repo.save(retained_task)
    retained_bytes = retained_path.read_bytes()
    page.tiles["样本"].click()
    page.filter.setText(writer)
    app.processEvents()
    item = next(page.listing.topLevelItem(i) for i in range(page.listing.topLevelItemCount())
                if "汉字样本" in page.listing.topLevelItem(i).text(0)
                and writer in page.listing.topLevelItem(i).text(0))
    page.listing.setCurrentItem(item)
    page.listing.clearSelection()
    assert not page.entry_details.isEnabled()
    T.QTest.mouseClick(page.listing.viewport(), C.Qt.MouseButton.LeftButton,
                       pos=page.listing.visualItemRect(item).center())
    assert page.entry_details.isEnabled() and page.entry_rename.isEnabled() and page.entry_delete.isEnabled()
    assert page.selected_entry().path == paths["han"]
    with_modal(page, lambda: click(control(page.library, "rename")),
               lambda child: enter_name(child, "纸面样本"))
    assert dialog.isVisible() and page.selected_entry().name == "纸面样本 · 汉字样本"
    assert catalog.writers()[writer]["name"] == "纸面样本"
    assert any("纸面样本 · 符号样本" in page.listing.topLevelItem(i).text(0)
               for i in range(page.listing.topLevelItemCount()))
    assert all(path.is_dir() for path in paths.values())
    with_modal(page, lambda: click(control(page.library, "remove")),
               lambda child: click(child.button(W.QMessageBox.Cancel)))
    assert dialog.isVisible() and paths["han"].is_dir()

    def confirm_sample_group(child):
        assert "纸面样本 · 汉字样本" in child.text()
        confirm_delete(child)

    with_modal(page, lambda: click(control(page.library, "remove")), confirm_sample_group)
    assert dialog.isVisible() and page.filter.text() == writer
    assert not paths["han"].exists() and not (catalog.root / "legacy" / writer).exists()
    assert (paths["symbol"] / "batch" / "captured.raw").read_bytes() == b"raw fixture"
    assert (catalog.task_root("symbol") / "legacy" / writer / "compatibility.npy").is_file()
    assert retained_path.read_bytes() == retained_bytes
    assert catalog.writers()[writer]["name"] == "纸面样本"
    assert sample.read_bytes() == b"{}"
    page.back.click()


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
    win.show()
    capture = Path(win.collector.output_root)
    assert capture.resolve().is_relative_to(root.resolve())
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
        wait(lambda: len(page.sizes)==len(page.roots))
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
        from inkstruct import resource_delete
        prompted = []
        def keep(parent, name, impact):
            prompted.append(name)
            return None
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.No):
            page.controls["下载模型"].click()
        with patch.object(resource_delete, "delete_choice", keep):
            page.controls["移除模型…"].trigger()
        assert prompted==["本地提线模型"]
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
        exercise_resource_commands(app, dialog, page, win, root)
        page.tiles["生成结果"].click()
        item=page.listing.topLevelItem(0)
        assert not page.entry_details.isEnabled()
        page.listing.setCurrentItem(item)
        assert page.entry_details.isEnabled() and page.entry_delete.isEnabled()
        def jump():
            entry=app.activeModalWidget()
            next(b for b in entry.findChildren(W.QPushButton) if b.text()=="前往绘图").click()
        C.QTimer.singleShot(50,jump)
        page.entry_details.click()
        assert not dialog.isVisible() and win.tabs.currentWidget() is win.drawing
        assert len(win.drawing.doc.layers)==1
    finally:
        dialog.reject()
        win.drawing.saved=win.drawing.doc
        win.editor.dirty=False
        if win.drawing.tasks.worker:
            win.drawing.tasks.stop()
            wait(lambda: not win.drawing.tasks.worker)
        win.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
