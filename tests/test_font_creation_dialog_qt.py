"""Exercise the publication checklist from the font library through actual packaging."""
import json
import string
from time import monotonic, sleep

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.fonts.core import FontPackage
from inkstruct.fonts.ui import FontLibrary
from test_document_layout import glyph
from test_symbol_selection import app, captured


def wait_for(check):
    deadline = monotonic() + 15
    while not check():
        assert monotonic() < deadline, "Font publication did not reach the expected state"
        QtWidgets.QApplication.processEvents()
        sleep(.01)


def test_checklist_sources_and_published_selection(app, tmp_path, monkeypatch):
    root = tmp_path / "fonts"
    symbols = tmp_path / "capture" / "symbol_collection" / "samples" / "fixture"
    for char in string.ascii_letters + string.digits + "θ":
        if char not in "Qq":
            captured(symbols, char, "upright" if char.isascii() and char.isalpha() else "unspecified", f"s-{ord(char)}")
    captured(symbols, '∑', 'unspecified', 'summation')
    run = tmp_path / "external"
    trajectories = run / "trajectories"
    trajectories.mkdir(parents=True)
    original = glyph()
    original["writer_id"] = "fixture"
    (trajectories / "U+4EBA.json").write_text(json.dumps(original), "utf8")

    library = FontLibrary(root)
    library.capture_root_provider = lambda: tmp_path / "capture"
    library.show()
    library.create_button.click()
    assert library.publication.isVisible() and not library.options.isVisible()
    library.author.setEditText("fixture")

    def choose_external():
        action = next(a for a in library.batch_menu.actions() if "外部" in a.text())
        library.batch_menu.close()
        action.trigger()

    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *args: str(run))
    QtCore.QTimer.singleShot(30, choose_external)
    library.change_batch.click()
    assert library.inventory.currentIndex() == 0 and "检查" in library.coverage_summary.text()
    assert not library.build_button.isEnabled()

    wait_for(library.build_button.isEnabled)
    button = library.build_button
    button.setFocus()
    for width in (620, 800, 1000):
        library.publication.resize(width, 600)
        app.processEvents()
        option = QtWidgets.QStyleOptionButton()
        button.initStyleOption(option)
        content = button.style().subElementRect(QtWidgets.QStyle.SE_PushButtonContents, option, button)
        assert content.width() >= button.fontMetrics().horizontalAdvance(button.text())
    assert "生成 · 1 字" in library.batch_summary.text() and str(tmp_path) not in library.batch_summary.text()
    assert library.samples_summary.text() == "fixture 的采集样本"
    rows = library.group_rows
    assert rows["han"].text(1) == "1 字已生成"
    assert "50 / 52 个可用\n缺少 Q、q" == rows["latin_upright"].text(1)
    assert rows["digits"].text(1) == "10 / 10 个可用"
    more = library.more_categories
    assert more.text(0) == "更多字符类别" and not more.isExpanded()
    assert "greek" in library.selected_publication_groups()
    tree = library.contents
    tree.setCurrentItem(more)
    QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Right)
    assert more.isExpanded()
    tree.setCurrentItem(rows["greek"])
    QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Space)
    wait_for(library.build_button.isEnabled)
    tree.setCurrentItem(more)
    QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Left)
    assert not more.isExpanded() and "greek" not in library.selected_publication_groups()
    assert "可使用现有字符制作" == library.publication_progress.text()
    library.options_toggle.click()
    assert library.kind.isVisible() and library.local_capacity.isVisible() and library.rules_button.isEnabled()
    library.kind.setCurrentIndex(library.kind.findData("developer"))
    QtCore.QTimer.singleShot(50, lambda: app.activeModalWidget().reject())
    library.rules_button.click()
    library.options_toggle.click()
    assert not library.options.isVisible()
    library.build_button.click()
    wait_for(lambda: not library.publication.isVisible())
    font = FontPackage(library.selected())
    characters = {g.character for g in font.glyphs()}
    assert "人" in characters and all(c in characters for c in "aA019∑")
    assert not set("Qqθ") & set(characters)
    assert not library.last_result["difference"]

    # Choose a local batch and no extension source. Only generated Han remains.
    import shutil
    local = tmp_path / "generation" / "outputs" / "fixture" / "local-batch"
    shutil.copytree(run, local)
    library.create_button.click()
    library.batch_menu.aboutToShow.emit()
    library.batch_menu.actions()[0].trigger()
    assert library.run.text() == str(local)
    def remove_samples():
        dialog = app.activeModalWidget()
        next(b for b in dialog.buttons() if b.text() == "移除此来源").click()
    QtCore.QTimer.singleShot(30, remove_samples)
    library.add_samples.click()
    wait_for(library.build_button.isEnabled)
    assert library.publication_progress.text() == "所选类别已就绪"
    assert library.selected_publication_groups() == {"han"}
    library.run.setText(str(tmp_path / "missing-batch"))
    assert not library.build_button.isEnabled() and "更换批次" in library.coverage_summary.text()
    library.publication.reject()
    wait_for(lambda: not library.metadata_job and not library.inspection_job)
    library.close()
