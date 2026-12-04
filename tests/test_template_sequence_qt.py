"""Exercise the organizer through Qt drag, drop, keyboard, and physical-pixel rendering."""

import time
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtTest import QTest

from inkstruct.document.template_authoring import parse_template, template_json
from inkstruct.editor import template_creation as creation
from inkstruct.editor.template_sequence import MIME
from inkstruct.editor.template_sheet_preview import render_original, source_key

Qt = QtCore.Qt


def wait(app, predicate):
    end = time.monotonic() + 30
    while not predicate():
        app.processEvents()
        time.sleep(0.01)
        assert time.monotonic() < end
    app.processEvents()


def drop(source, row, target, pos):
    # Send drag events through the list viewport. Qt supplies source() itself only during a native drag.
    class Enter(QtGui.QDragEnterEvent):
        def source(self):
            return source

    class Drop(QtGui.QDropEvent):
        def source(self):
            return source

    source.setCurrentRow(row)
    mime = QtCore.QMimeData()
    mime.setData(MIME, str(row).encode())
    params = (Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    enter = Enter(pos, *params)
    W.QApplication.sendEvent(target.viewport(), enter)
    assert enter.isAccepted()
    if target.group is None:
        assert "移除" in target.organizer.bank_label.text()
    event = Drop(QtCore.QPointF(pos), *params)
    W.QApplication.sendEvent(target.viewport(), event)
    assert event.isAccepted()
    assert event.dropAction() == (Qt.CopyAction if source.group is None else Qt.MoveAction)


def test_multiple_files_repeated_drag_and_reopen(tmp_path, monkeypatch):
    app = W.QApplication.instance() or W.QApplication([])
    monkeypatch.setattr(creation, "remember_sources", lambda _: None)
    wizard = creation.PaperWizard()
    wizard.show()
    first = tmp_path / "试卷.pdf"
    second = tmp_path / "答题纸.png"
    Image.new("RGB", (200, 270), "white").save(
        first, save_all=True, append_images=[Image.new("RGB", (200, 270), "white")]
    )
    Image.new("RGB", (233, 275), "white").save(second)
    filenames = iter((first, second))
    monkeypatch.setattr(W.QFileDialog, "getOpenFileNames", lambda *a: ([str(next(filenames))], ""))
    wizard.import_button.click()
    wait(app, lambda: not wizard.future)
    a, b = [key for key, group in wizard.rows()]
    wizard.pick()
    wait(app, lambda: not wizard.future)
    bank = wizard.bank
    start, loop = wizard.groups
    c = bank.item(2).data(Qt.UserRole)
    assert bank.count() == 3 and wizard.rows() == [(a, 0), (b, 0)]
    assert first.name in bank.item(0).text() and second.name in bank.item(2).text()
    end = lambda w: QtCore.QPoint(12, w.viewport().height() - 5)
    drop(bank, 2, loop, end(loop))
    drop(bank, 2, loop, end(loop))
    drop(bank, 2, start, QtCore.QPoint(5, 1))
    assert wizard.rows() == [(c, 0), (a, 0), (b, 0), (c, 1), (c, 1)]
    drop(start, 0, start, end(start))
    drop(start, 1, loop, QtCore.QPoint(5, 1))
    assert wizard.rows() == [(a, 0), (c, 0), (b, 1), (c, 1), (c, 1)]
    drop(loop, 1, bank, QtCore.QPoint(6, 1))
    assert wizard.rows() == [(a, 0), (c, 0), (b, 1), (c, 1)] and bank.count() == 3
    loop.setCurrentRow(0)
    QTest.keyClick(loop, Qt.Key_Delete)
    assert wizard.rows() == [(a, 0), (c, 0), (c, 1)]
    counts = []
    fill = creation.fill_layout

    def counted(page, *args):
        counts.append(page.layout_id)
        return fill(page, *args)

    monkeypatch.setattr(creation, "fill_layout", counted)
    wizard.next.click()
    wait(app, lambda: not wizard.future)
    saved = parse_template(template_json(wizard.result_template))
    assert saved.start_pages == (a, c) and saved.loop_pages == (c,)
    assert counts.count(c) == 1 and len(saved.layouts) == 3
    reopened = creation.PaperWizard(template=saved)
    assert reopened.rows() == wizard.rows() and reopened.bank.count() == 3
    for listing in reopened.groups:
        while listing.count():
            reopened.transfer(listing, 0, reopened.bank, 0)
    assert reopened.bank.count() == 3 and not reopened.next.isEnabled()
    reopened.reject()


def test_native_resolution_and_verified_fallback(tmp_path):
    from threading import Event

    app = W.QApplication.instance() or W.QApplication([])
    path = tmp_path / "lines.png"
    img = Image.new("RGB", (2400, 3200), "white")
    draw = ImageDraw.Draw(img)
    for x in range(100, 2300, 5):
        draw.line((x, 100, x, 3100), fill="black")
    img.save(path)
    sources = {}
    page = creation.load_pages([path], Event(), sources)[0]
    preview = creation.SheetPreview()
    preview.resize(900, 1280)
    preview.set_page(page, (210, 297), (210, 297), sources[source_key(page)])
    preview.show()
    app.processEvents()
    rect = preview.paper_rect()
    assert rect.height() > 1200 and rect.width() > 800
    assert abs(preview.grab().width() - preview.width() * preview.devicePixelRatioF()) < 1
    # Force a viewport large enough to require source pixels at either DPI.
    preview.resize(1400, 2000)
    wait(app, lambda: not preview.detail.isNull())
    size = preview.target()[1]
    assert preview.detail.width() > preview.image.width()
    assert preview.detail.height() <= size[1]
    pdf = tmp_path / "lines.pdf"
    img.save(pdf)
    src = [str(pdf), sha256(pdf.read_bytes()).hexdigest()]
    assert render_original(src, 1, (1344, 1900)).size() == QtCore.QSize(1344, 1900)
    with pytest.raises(ValueError, match="更改"):
        render_original([str(pdf), "0" * 64], 1, (800, 1200))
    path.unlink()
    preview.set_page(None, (210, 297), (210, 297), None)
    preview.set_page(page, (210, 297), (210, 297), sources[source_key(page)])
    wait(app, lambda: preview.tried and preview.job is None)
    assert not preview.image.isNull() and preview.detail.isNull()
    preview.shutdown()
    preview.close()


def test_context_menus_and_empty_groups():
    app = W.QApplication.instance() or W.QApplication([])
    w = creation.PaperWizard()
    w.show()
    w.blank_button.click()
    key = w.selected().layout_id
    start, loop = w.groups
    chosen = []

    def click_menu(listing, title):
        listing.setCurrentRow(0)

        def select():
            menu = app.activePopupWidget()
            if not isinstance(menu, W.QMenu):
                return
            try:
                action = next(a for a in menu.actions() if a.text() == title)
                QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                chosen.append(title)
            finally:
                menu.close()

        QtCore.QTimer.singleShot(20, select)
        listing.customContextMenuRequested.emit(
            listing.visualItemRect(listing.currentItem()).center()
        )

    click_menu(w.bank, "添加到起始页")
    click_menu(loop, "移至起始页")
    assert w.rows() == [(key, 0), (key, 0)]
    click_menu(start, "从页序移除")
    assert w.rows() == [(key, 0)] and w.bank.count() == 1
    assert len(chosen) == 3
    w.reject()
