"""Studio glyph browsing is independent of publishing or applying a font."""

import os
import time

import pytest
from PySide6 import QtCore, QtWidgets
from test_font_packages import recorded

from inkstruct.fonts.atomic_publish import publish_staged
from inkstruct.fonts.importer import build_font
from inkstruct.fonts.ui import FontLibrary


def wait_for(app, ready):
    end = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < end
        app.processEvents()
        time.sleep(.01)


def test_glyph_compare_preserves_search_and_never_applies(tmp_path, monkeypatch):
    monkeypatch.setenv("INKSTRUCT_LAYOUT", "studio")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = tmp_path / "fonts"
    root.mkdir()
    path = root / "fixture.inkfont"
    build_font(path, writer="fixture", name="fixture", symbols=recorded(tmp_path))
    original = path.read_bytes()
    library = FontLibrary(root)
    requests = []
    library.use_requested.connect(requests.append)
    library.resize(1240, 780)
    library.show()
    view = library.characters
    try:
        wait_for(app, lambda: view.strip.count() == 2 and library.use_button.isEnabled())
        assert library.details_tabs.currentWidget() is view
        view.search.setText("U+0041")
        library.coverage_buttons["pressure"].click()
        wait_for(app, lambda: view.strip.count() == 2)
        assert view.search.text() == "U+0041" and view.grid.currentIndex().data() == "A"
        assert view.extension_group.button(1).isChecked()
        view.strip.setCurrentRow(1)
        assert view.sample_select.currentIndex() == 1 and view.preview.ink == view.samples[1]["ink"]
        assert "同字原录" in view.source.text()
        # A wide study area must never stretch the real stroke geometry.
        from inkstruct.fonts.studio_glyphs import StrokeStudy

        study = StrokeStudy()
        study.resize(800, 150)
        study.set_ink(view.preview.ink)
        image = study.grab().toImage()
        center = image.width() // 2
        radius = image.height() // 2
        # The margins outside the square should consist entirely of the background.
        background = image.pixelColor(0, 0)
        assert all(image.pixelColor(x, y) == background
                   for x in range(0, image.width(), 4) if abs(x - center) > radius + 1
                   for y in range(0, image.height(), 4))
        assert any(image.pixelColor(x, y) != background
                   for x in range(center - radius, center + radius, 2)
                   for y in range(0, image.height(), 2))
        view.preview.play.click()
        assert view.preview.timer.isActive()
        view.sample_select.setCurrentIndex(0)
        assert not view.preview.timer.isActive() and view.strip.currentRow() == 0
        view.search.setText("U+9999")
        assert not view.strip.count() and not view.preview.ink
        assert not requests and path.read_bytes() == original
        library.use_button.click()
        assert requests == [str(path)]
    finally:
        library.close()
        QtCore.QThreadPool.globalInstance().waitForDone()
        app.processEvents()


@pytest.mark.skipif(os.name != "nt", reason="Windows non-replacing rename semantics")
@pytest.mark.parametrize("same_directory", [True, False])
def test_link_denied_does_not_replace_existing_font(tmp_path, monkeypatch, same_directory):
    def deny(*args):
        error = PermissionError("link denied")
        error.winerror = 5
        raise error

    monkeypatch.setattr(os, "link", deny)
    target = tmp_path / "published.inkfont"
    staged = tmp_path / "file.tmp" if same_directory else tmp_path / "private" / "staged.inkfont"
    staged.parent.mkdir(exist_ok=True)
    staged.write_bytes(b"staged")
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        publish_staged(staged, target)
    assert target.read_bytes() == b"existing" and staged.read_bytes() == b"staged"
    publish_staged(staged, tmp_path / "other.inkfont")
    assert (tmp_path / "other.inkfont").read_bytes() == b"staged"
    assert not list(tmp_path.glob("*.tmp"))


def test_link_failure_other_than_access_denied_is_propagated(tmp_path, monkeypatch):
    def fail(*args):
        raise PermissionError("not a Windows access-denied error")

    monkeypatch.setattr(os, "link", fail)
    staged = tmp_path / "file.tmp"
    staged.write_bytes(b"staged")
    target = tmp_path / "target.inkfont"
    with pytest.raises(PermissionError):
        publish_staged(staged, target)
    assert not target.exists() and staged.read_bytes() == b"staged"


def test_library_requests_impact_review_for_nonempty_document(tmp_path, monkeypatch):
    from inkstruct.editor.mixed import MixedWindow
    from inkstruct.editor.resource_apply import apply_document_resource, document_token

    monkeypatch.setenv("INKSTRUCT_LAYOUT", "studio")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path = tmp_path / "fixture.inkfont"
    build_font(path, writer="fixture", name="fixture", symbols=recorded(tmp_path))
    w = MixedWindow(source="A B")
    w.workspace = tmp_path
    host = QtWidgets.QWidget()
    try:
        wait_for(app, lambda: w.snapshot is not None and not w.worker and not w.timer.isActive())
        initial = document_token(w)
        apply_document_resource(w, font=path, parent=host)
        review = w.pending_resource_change
        assert review.isVisible() and not review.automatic
        wait_for(app, lambda: review.result is not None)
        assert "新增缺字" in review.summary.text() and review.issues.topLevelItemCount()
        assert document_token(w) == initial
        review.reject()
        assert not w.pending_resource_change and document_token(w) == initial
    finally:
        w.timer.stop()
        w.recovery_timer.stop()
        if w.cancelled:
            w.cancelled.set()
        QtCore.QThreadPool.globalInstance().waitForDone()
        w.dirty = False
        w.close()
        host.close()
        app.processEvents()
