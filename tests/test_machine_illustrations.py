"""Read-only plotter pictures must agree with the selected sheet, never the preview scroll."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from time import monotonic
from types import SimpleNamespace

import pytest


@pytest.fixture()
def picture_source():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from inkstruct.document.schema import PageProfile
    from inkstruct.plotter.profiles import PageAlignment
    from inkstruct.plotter.schema import PlotPage
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Source(QtCore.QObject):
        shutting_down = QtCore.Signal()

    panel = Source()
    panel.closing = False
    panel.template = None
    panel.profile = SimpleNamespace(id="fake")
    panel.store = SimpleNamespace(sheet=lambda profile, key: {"mark": (8., 11.)})
    panel.raw_page = None
    panel.angle = 180
    panel.orientation_for = lambda snapshot, index, template: panel.angle if index else 0
    panel.turning_paper_mark = lambda: PageAlignment((10., 22.))
    panel.paper_page = PlotPage(1, 100., 140., ())
    pages = tuple(Page(i, (), (PaintOp("a", ((6., 10.), (44., 10.)), 8.),)) for i in range(2))
    panel.snapshot = LayoutSnapshot("snapshot", "job", "doc", 0, PageProfile(100, 140),
                                    pages, (), "resources", "v1")
    with ThreadPoolExecutor(max_workers=1) as pool:
        panel.page_executor = pool
        yield panel, app
        panel.shutting_down.emit()


def _wait(app, sheet):
    from PySide6.QtTest import QTest
    end = monotonic() + 4
    while sheet.image.isNull() and monotonic() < end:
        app.processEvents()
        QTest.qWait(5)
    assert not sheet.image.isNull()


def test_thumbnail_turns_visible_ink_without_repeating_page_work(picture_source):
    from inkstruct.editor.machine_illustrations import PageThumbnail

    panel, app = picture_source
    thumbnail = PageThumbnail()
    thumbnail.set_page(panel)
    _wait(app, thumbnail.sheet)
    raster = thumbnail.sheet.image

    def ink_at(x, y):
        image = thumbnail.grab().toImage()
        return image.pixelColor(round(image.width() * x), round(image.height() * y)).lightness() < 90

    assert ink_at(.75, 130 / 140) and not ink_at(.25, 10 / 140)
    panel.angle = 0
    thumbnail.set_page(panel)
    assert thumbnail.sheet.image is raster
    assert ink_at(.25, 10 / 140) and not ink_at(.75, 130 / 140)
    thumbnail.set_page(panel, None)
    assert thumbnail.sheet.image.isNull()
    thumbnail.set_page(panel)
    assert thumbnail.sheet.image is raster
    panel.snapshot = replace(panel.snapshot, snapshot_id="changed", pages=panel.snapshot.pages[:1])
    thumbnail.set_page(panel)
    assert thumbnail.sheet.image.isNull()
    thumbnail.set_page(panel, 0)
    panel.snapshot = None
    thumbnail.set_page(panel)
    assert not thumbnail.sheet.work.timer.isActive()
    assert thumbnail.sheet.image.isNull()


def test_mechanical_frame_does_not_rotate_with_the_paper(picture_source):
    from inkstruct.editor.machine_illustrations import TaskIllustration

    panel, app = picture_source
    diagram = TaskIllustration()
    diagram.resize(300, 168)
    for kind in ("connect", "recover", "trial", "return"):
        panel.angle = 0
        diagram.set_task(kind, panel)
        original = diagram.grab().toImage()
        panel.angle = 180
        diagram.set_task(kind, panel)
        assert diagram.grab().toImage() == original
        if kind == "trial":
            assert "范围待核对" in diagram.accessibleDescription()
        else:
            assert "示例" in diagram.accessibleDescription() or kind == "connect"
    diagram.set_task("change", panel, 0, 1)
    _wait(app, diagram.current)
    _wait(app, diagram.previous)
    assert diagram.previous.angle == 0
    assert diagram.current.angle == 180
    assert diagram.previous.pose.place(diagram.previous_mark) == (8., 11.)
    assert diagram.current.pose.place(diagram.mark) == (90., 118.)
    diagram.set_task("complete", panel, 1, 0)
    assert diagram.current.key[1] == 1
    panel.turning_paper_mark = lambda: None
    diagram.set_task("align", panel)
    assert diagram.mark is None
    assert not diagram.grab().isNull()
    panel.snapshot = None
    diagram.set_task("align", panel)
    assert diagram.current.key is None
    assert not diagram.grab().isNull()


def test_trial_uses_only_real_plot_strokes_and_rotates_their_bounds(picture_source):
    from PySide6.QtTest import QTest
    from inkstruct.editor.machine_illustrations import TaskIllustration
    from inkstruct.plotter.schema import PlotPage, PlotStroke

    panel, app = picture_source
    diagram = TaskIllustration()
    diagram.resize(300, 168)
    panel.paper_page = PlotPage(1, 100., 140., (
        PlotStroke("a", ((13., 10.), (39., 50.), (27., 31.))),
        PlotStroke("b", ((8., 20.), (35., 68.))),
    ))

    def trial():
        diagram.set_task("trial", panel)
        end = monotonic() + 3
        while diagram.trial_area is None and monotonic() < end:
            app.processEvents()
            QTest.qWait(5)
        assert diagram.trial_area is not None
        assert not diagram.grab().isNull()
        return diagram.trial_area.getRect()

    assert trial() == (61., 72., 31., 58.)
    bounds = diagram._bounds
    panel.angle = 0
    assert trial() == (8., 10., 31., 58.)
    assert diagram._bounds is bounds
    panel.paper_page = PlotPage(1, 200., 120., (PlotStroke("c", ((22., 33.),)),))
    assert trial() == (22., 33., 0., 0.)
    assert diagram.trial_paper.width() == 200.
    panel.paper_page = None
    diagram.set_task("trial", panel)
    assert diagram.trial_area is None
    assert "范围待核对" in diagram.accessibleDescription()
