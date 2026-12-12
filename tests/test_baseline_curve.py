import json
import math
from dataclasses import replace
from statistics import fmean

import pytest
from test_justification_han import resources

from inkstruct.document.editing import SourceSession
from inkstruct.document.flow_template import FlowTemplate, PageLayout, PaperGrid, TextFrame
from inkstruct.document.han_variation import BaselineCurve, HanVariation, variation_record
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import load_package, save_package
from inkstruct.document.schema import StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.document.template import Region
from inkstruct.layout.baseline_curve import requested_profile
from inkstruct.layout.blocks import layout_markdown
from inkstruct.plotter.adapters import plan_from_snapshot
from inkstruct.plotter.svg import page_svg


def _flow(ruled, mode, curve):
    paper = PaperGrid(7, 43, 5) if ruled else None
    frame = TextFrame("body", "正文", Region("正文", 7, 7, 86, 53), paper_grid=paper)
    template = FlowTemplate(name="实验纸", kind="custom", width_mm=100, height_mm=70,
                            layouts=(PageLayout("page", "实验纸", (frame,)),), loop_pages=("page",))
    var = HanVariation(enabled=True, seed=642, strength=0, size_strength=0,
                       spacing_strength=0, baseline_strength=0, baseline_curve=curve)
    return FlowStyle(template=template, content_mode=mode, han_variation=var)


@pytest.mark.parametrize("preset", ["natural", "wave", "bold"])
def test_independent_drift_and_local_ink_height_units(preset):
    positions = [i / 22 for i in range(23)]
    curve = BaselineCurve(preset=preset, direction="down", tilt=.63, ruled_tilt=.04)
    drift, local = requested_profile(positions, curve, 341, ruled=False)
    ruled_drift, ruled_local = requested_profile(positions, curve, 341, ruled=True)
    assert drift[-1] - drift[0] == pytest.approx(.63)
    assert ruled_drift[-1] - ruled_drift[0] == pytest.approx(.04)
    assert ruled_local == local
    assert fmean(local) == pytest.approx(0, abs=1e-9)
    assert sum((x - .5) * v for x, v in zip(positions, local)) == pytest.approx(0, abs=1e-9)
    assert math.sqrt(fmean(y*y for y in local)) == pytest.approx(curve.amplitude)
    assert sum(a*b >= 0 for a, b in zip(local, local[1:])) > len(local)//2
    custom = replace(curve, points=((0, 0), (.5, -.12), (1, 0)))
    custom_drift, edited = requested_profile(positions, custom, 341, ruled=False)
    assert custom_drift == drift
    assert edited[0] == local[0] and edited[-1] == local[-1]
    assert edited[11] == pytest.approx(local[11] - .12)


@pytest.mark.parametrize("ruled", [False, True])
@pytest.mark.parametrize("mode", ["markdown", "plain-text"])
def test_protection_changes_ink_not_pagination_or_paths_and_roundtrips(tmp_path, ruled, mode):
    text = "中文测试a汉字测试文" * 3
    session = SourceSession((text + "\n\n") * 3)
    identity = session.identity_record()
    identity["atom_ids"] = [f"{i+1:032x}" for i in range(len(session.source))]
    session = SourceSession.restore(session.source, identity)
    curve = BaselineCurve(preset="wave", tilt=1, ruled_tilt=1, direction="down",
                          amplitude=.16, protect=True, points=((0, -.4), (.5, .3), (1, .45)))
    resolver = resources()
    style = StyleProfile(em_mm=5.4, line_height_mm=5.6)
    flow = _flow(ruled, mode, curve)

    def layout(settings, src=session, pool=resolver):
        document = parse_markdown(src, dialect=settings.source_dialect)
        return layout_markdown(document, pool, flow=settings, page=settings.template.page, style=style)

    neutral = layout(replace(flow, han_variation=replace(flow.han_variation, baseline_curve=None)))
    protected = layout(flow)
    raw_flow = replace(flow, han_variation=replace(flow.han_variation, baseline_curve=replace(curve, protect=False)))
    raw = layout(raw_flow)
    assert raw.snapshot_id != protected.snapshot_id
    assert raw.pages != protected.pages and len(raw.pages) == len(protected.pages) == len(neutral.pages)
    assert layout(flow).pages == protected.pages
    latin_moves = False
    for before, after in zip(neutral.fragments, raw.fragments, strict=True):
        delta = after.baseline_mm - before.baseline_mm
        if before.text == "a" and abs(delta) > 1e-5:
            latin_moves = True
        if before.ink_bounds:
            assert after.ink_bounds == pytest.approx(tuple(v + (delta if n % 2 else 0)
                                                           for n, v in enumerate(before.ink_bounds)))
        assert replace(after, baseline_mm=before.baseline_mm, ink_bounds=before.ink_bounds) == before
    assert latin_moves
    for page in protected.pages:
        glyphs = [f for f in page.fragments if f.ink_bounds]
        for f in glyphs:
            before = next(g for g in neutral.pages[page.index].fragments if g.fragment_id == f.fragment_id)
            assert f.ink_bounds[1] >= min(before.ink_bounds[1], 7) - 1e-8
            assert f.ink_bounds[3] <= max(before.ink_bounds[3], 60) + 1e-8
            if ruled:
                assert f.ink_bounds[3] <= max(before.ink_bounds[3], before.baseline_mm + .46) + 1e-8
    plan = plan_from_snapshot(protected)
    for page, plotted in zip(protected.pages, plan.pages, strict=True):
        assert [s.points for s in plotted.strokes] == [op.points for op in page.paint_ops]
    path = tmp_path / "curve.inkdoc"
    save_package(path, session, resolver, flow.template.page, style, flow=flow)
    loaded = load_package(path)
    restored = layout(loaded.flow, loaded.session, loaded.resolver)
    assert restored.pages == protected.pages and loaded.flow.han_variation.baseline_curve == curve
    assert page_svg(plan.pages[0]) == page_svg(plan_from_snapshot(restored).pages[0])


def test_old_records_and_invalid_curves():
    assert "baseline_curve" not in variation_record(HanVariation(enabled=True))
    cfg = HanVariation(enabled=True, baseline_curve=BaselineCurve(points=((0, -.12), (1, .12))))
    assert HanVariation(**json.loads(json.dumps(variation_record(cfg)))) == cfg
    for options in ({"points": ((0, 0), (0, .2), (1, 0))}, {"amplitude": float("nan")}, {"protect": 1}):
        with pytest.raises(ValueError):
            BaselineCurve(**options)


def test_cell_paper_keeps_each_protected_glyph_in_its_own_row():
    curve = BaselineCurve(points=((0, .45), (1, .45)), direction="down", ruled_tilt=1)
    flow = _flow(True, "plain-text", curve)
    face = flow.template.layouts[0]
    frame = replace(face.frames[0], paper_grid=PaperGrid(4, 40, 5, columns=8))
    flow = replace(flow, template=replace(flow.template, layouts=(replace(face, frames=(frame,)),)))
    document = parse_markdown("汉中文" * 9, dialect="plain-text")
    pool = resources()
    base = layout_markdown(document, pool, flow=replace(flow, han_variation=HanVariation()))
    result = layout_markdown(document, pool, flow=flow)
    assert result.pages != base.pages and result.plotter_exportable
    for f, before in zip(result.fragments, base.fragments, strict=True):
        center = frame.region.y_mm + 4 + 9 * f.line_index
        assert f.ink_bounds[1] >= min(before.ink_bounds[1], center-4) - 1e-8
        assert f.ink_bounds[3] <= max(before.ink_bounds[3], center+4) + 1e-8


def test_turning_off_avoidance_keeps_physical_paper_overflow_preflight():
    from inkstruct.document.schema import PageProfile

    curve = BaselineCurve(amplitude=0, tilt=0, points=((0, -1.5), (1, -1.5)), protect=False)
    flow = FlowStyle(han_variation=HanVariation(enabled=True, strength=0, size_strength=0,
                                                 spacing_strength=0, baseline_curve=curve))
    source = parse_markdown("汉中文")
    page = PageProfile(65, 50, 0)
    pool = resources()
    outside = layout_markdown(source, pool, flow=flow, page=page)
    assert any(d.code == "ink-overflow" for d in outside.diagnostics)
    with pytest.raises(ValueError):
        plan_from_snapshot(outside)
    inside = layout_markdown(source, pool, page=page, flow=replace(
        flow, han_variation=replace(flow.han_variation, baseline_curve=replace(curve, protect=True))))
    assert inside.plotter_exportable


def test_repeated_layout_reuses_correct_curve_and_leaves_composite_ink_fixed():
    from inkstruct.layout.continuation import ContinuationCache, continuation_scope
    from inkstruct.layout.measurement_cache import MeasurementCache, measurement_scope

    document = parse_markdown("实验中文 $x+2$ 后文\n\n| 甲 | 乙 |\n|---|---|\n| 中文 | 测试 |\n\n`abc`")
    pool = resources()
    baseline = layout_markdown(document, pool, flow=FlowStyle())
    cache, continuation = MeasurementCache(), ContinuationCache()
    ordinary = {o.occurrence_id for root in document.nodes if root.kind == "paragraph"
                for n in root.walk() if n.kind == "text" for o in n.occurrences}
    for protect in (True, False, True):
        curve = BaselineCurve(protect=protect)
        flow = FlowStyle(han_variation=HanVariation(enabled=True,strength=0,size_strength=0,
                                                   spacing_strength=0,baseline_curve=curve))
        expected = layout_markdown(document, pool, flow=flow)
        with measurement_scope(cache), continuation_scope(continuation):
            assert layout_markdown(document,pool,flow=flow) == expected
        page, base = expected.pages[0], baseline.pages[0]
        assert [op for op in page.paint_ops if op.occurrence_id not in ordinary] == [
            op for op in base.paint_ops if op.occurrence_id not in ordinary]
        assert page.paint_ops != base.paint_ops
