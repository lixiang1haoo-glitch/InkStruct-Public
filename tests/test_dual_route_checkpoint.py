"""The default route is free to improve; a stored stroke number is not."""

from collections import Counter
from pathlib import Path

from inkstruct.document.line_svg import compile_svg
from inkstruct.editor.machine_page_work import prepare_page
from inkstruct.plotter.export import route_page
from inkstruct.plotter.schema import PlotPage, PlotStroke
from inkstruct.plotter.write_session import ProgressFile


def test_write_and_export_share_the_same_route_and_keep_every_stroke(tmp_path):
    svg = Path(__file__).with_name("fixtures") / "table_output" / "numeric.svg"
    points = compile_svg(svg.read_bytes(), 210, 297)
    page = PlotPage(0, 210, 297, tuple(PlotStroke(str(i), p) for i, p in enumerate(points)))
    current = route_page(page, optimize=True)
    assert current.after_mm <= current.before_mm
    assert Counter(min(s.points, s.points[::-1]) for s in current.page.strokes) == Counter(
        min(p, p[::-1]) for p in points
    )
    journal = ProgressFile.for_page(tmp_path, "doc", page, "", "device")
    journal.save(9, True)
    reopened, routed = prepare_page(tmp_path, "doc", page, "", "device")
    assert routed == current.page and reopened.read() == (9, True)
