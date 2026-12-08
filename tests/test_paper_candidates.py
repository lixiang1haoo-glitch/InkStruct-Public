from dataclasses import replace

import pytest
from PIL import Image, ImageDraw

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.flow_template import PageLayout
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.paper_candidates import body_candidates
from inkstruct.document.styles import FlowStyle
from inkstruct.document.template_authoring import (
    pack_reference_image,
    parse_template,
    template_json,
)
from inkstruct.layout.blocks import layout_markdown
from test_flow_templates import template


def printed_grid():
    im = Image.new("RGB", (800, 900), "white")
    pen = ImageDraw.Draw(im)
    for i in range(20):
        y = 35 + i * 40
        pen.rectangle((70, y, 670, y + 29), outline="#508482")
        for j in range(1, 20):
            pen.line((70 + j * 30, y, 70 + j * 30, y + 29), fill="#508482")
    return pack_reference_image(im.convert("RGBA"))


@pytest.mark.parametrize("mode", ["markdown", "plain-text"])
def test_printed_centers_wrap_and_continue(mode):
    bg = printed_grid()
    (box,) = body_candidates(bg, 120, 120)
    grid = box.paper_grid
    assert (grid.rows, grid.columns) == (20, 20)
    t = template(layouts=(PageLayout("p1", "p1", (box,), background=bg),))
    flow = FlowStyle(template=parse_template(template_json(t)), content_mode=mode)
    resolver = AssetResolver(builtin_numbers=True)
    snap = layout_markdown(parse_markdown("1" * 401, dialect=mode), resolver, flow=flow)
    assert snap.plotter_exportable and [len(p.fragments) for p in snap.pages] == [400, 1]
    for i in (0, 19, 20, 399, 400):
        f = snap.fragments[i]
        row, col = divmod(i % 400, 20)
        l, t, r, b = f.ink_bounds
        assert ((l + r) / 2, (t + b) / 2) == pytest.approx(
            ((85 + 30 * col) * 120 / 800, (49.5 + 40 * row) * 120 / 900), abs=0.16
        )
    assert all(op.execution_domain == "template-body" for p in snap.pages for op in p.paint_ops)
    if mode == "plain-text":
        snap = layout_markdown(parse_markdown("    1\n\n　1", dialect=mode), resolver, flow=flow)
        a, b = [f for f in snap.fragments if f.text == "1"]
        assert b.baseline_mm - a.baseline_mm == pytest.approx(2 * grid.pitch)
        assert a.x_mm - b.x_mm == pytest.approx(3 * box.region.width_mm / grid.columns)
        assert all(f.ink_bounds is None for f in snap.fragments if f.text.isspace())


def test_next_body_frame_uses_its_own_columns():
    bg = printed_grid()
    (first,) = body_candidates(bg, 120, 120)
    first = replace(
        first, paper_grid=replace(first.paper_grid, rows=1, last_mm=first.paper_grid.first_mm)
    )
    second = replace(
        first,
        frame_id="next",
        order=2,
        paper_grid=replace(first.paper_grid, columns=10),
        region=replace(first.region, y_mm=20, height_mm=12),
    )
    first = replace(first, region=replace(first.region, height_mm=10))
    flow = FlowStyle(template=template(layouts=(PageLayout("p1", "p1", (first, second)),)))
    snap = layout_markdown(parse_markdown("1" * 31), AssetResolver(builtin_numbers=True), flow=flow)
    assert [len(p.fragments) for p in snap.pages] == [30, 1]
    assert snap.fragments[20].advance_mm == pytest.approx(2 * snap.fragments[0].advance_mm)


def test_photo_form_cells_support_merged_labels_and_text_free_fallback():
    from inkstruct.document.form_recognition import recognize

    image = Image.new("RGB", (900, 1200), "white")
    pen = ImageDraw.Draw(image)
    pen.rectangle((50, 75, 850, 1130), outline="#262425", width=3)
    pen.line((50, 150, 850, 150), fill="#262425", width=3)
    pen.line((50, 270, 850, 270), fill="#262425", width=3)
    pen.line((50, 360, 850, 360), fill="#262425", width=3)
    pen.line((155, 75, 155, 360), fill="#262425", width=3)
    pen.line((90, 360, 90, 1130), fill="#262425", width=3)
    for y in (97, 183, 296):
        pen.text((79, y), "LABEL", fill="black")
    for y in (470, 635, 802, 1034):
        pen.text((60, y), "A", fill="black")
    background = pack_reference_image(image.convert("RGBA"))
    frames, fields = recognize(background, 210, 297, lambda _image: [])
    assert len(fields) == 3 and len([f for f in frames if f.role == "body"]) == 1
    body = next(f.region for f in frames if f.role == "body")
    assert body.x_mm == pytest.approx(22, abs=2)
    assert body.y_mm == pytest.approx(90, abs=2)
    assert body.height_mm > 175
    PageLayout("form", "form", frames)



@pytest.mark.parametrize("degrees", [-2, 1.6, 0, 8])
def test_deskew_suggests_only_small_rotation_supported_by_rules(degrees):
    from inkstruct.document.paper_deskew import rotated_background, suggested_rotation

    page = Image.new("RGB", (600, 840), "white")
    pen = ImageDraw.Draw(page)
    for y in range(80, 800, 48):
        pen.line((55, y, 545, y), fill="#616a79", width=2)
    background = pack_reference_image(page.rotate(degrees, fillcolor="white").convert("RGBA"))
    rotation = suggested_rotation(background)
    if degrees in (0, 8):
        assert rotation is None
    else:
        assert rotation == pytest.approx(-degrees, abs=.20)
        assert suggested_rotation(rotated_background(background, rotation)) is None


def test_deskew_does_not_offer_correction_for_single_slanted_rule():
    from inkstruct.document.paper_deskew import suggested_rotation

    page = Image.new("RGB", (600, 840), "white")
    ImageDraw.Draw(page).line((60, 350, 540, 350), fill="black", width=3)
    background = pack_reference_image(page.rotate(2, fillcolor="white").convert("RGBA"))
    assert suggested_rotation(background) is None


def test_boxed_fields_without_large_body_and_field_limit():
    from inkstruct.document.form_recognition import recognize

    image = Image.new("RGB", (800, 1120), "white")
    pen = ImageDraw.Draw(image)
    pen.rectangle((60, 270, 740, 490), outline="black", width=3)
    for x in (130, 280, 360):
        pen.line((x, 270, x, 490), fill="black", width=3)
    for y in (320, 370, 420, 455):
        pen.line((60, y, 740, y), fill="black", width=3)
    for y in (280, 330, 380, 430, 468):
        pen.text((70, y), "ID" * 4, fill="black")
        pen.text((289, y), "NAME" * 2, fill="black")
    background = pack_reference_image(image.convert("RGBA"))
    frames, fields = recognize(background, 210, 297, lambda _image: [])
    assert len(fields) == 10
    assert all(f.role == "field" for f in frames)
    PageLayout("form", "form", frames)
    limited, declared = recognize(background, 210, 297, lambda _image: [], field_limit=3)
    assert len(limited) == len(declared) == 3


def test_grade_headers_name_cells_with_separate_row_labels_and_merged_score_header():
    from inkstruct.document.form_recognition import scoring_labels, table_groups

    # The wide printed-description column separates these three row-label
    # boxes structurally from the adjacent A/B/C-and-score grid.
    row_labels = [(50, y, 30, 56) for y in (110, 170, 230)]
    headings = [(x, 50, 46, 28) for x in (200, 250, 300)]
    score = (350, 35, 46, 71)
    blanks = [(x, y, 46, 56) for y in (110, 170, 230) for x in (200, 250, 300, 350)]
    cells = row_labels + headings + [score] + blanks
    words = [("A", 218, 60, 10, 10), ("B", 268, 60, 10, 10), ("C", 318, 60, 10, 10),
             ("得分", 363, 59, 20, 12), ("目标", 54, 128, 20, 12),
             ("目标2", 54, 188, 20, 12), ("目标3", 54, 248, 20, 12)]
    names = scoring_labels(table_groups(cells, 8), cells, blanks, words, 8)
    assert len(names) == len(blanks)
    assert names[(250, 110, 46, 56)] == "目标 1 · B 档"
    assert names[(350, 230, 46, 56)] == "目标 3 · 得分"


def test_large_report_sections_with_own_captions_are_independent_fields():
    from inkstruct.document.form_recognition import recognize

    image = Image.new("RGB", (800, 1120), "white")
    pen = ImageDraw.Draw(image)
    pen.rectangle((80, 120, 710, 1010), outline="black", width=3)
    pen.line((205, 120, 205, 1010), fill="black", width=3)
    pen.line((80, 450, 710, 450), fill="black", width=3)
    pen.line((80, 800, 710, 800), fill="black", width=3)
    for y in (250, 620, 890):
        pen.rectangle((115, y, 175, y+20), fill="black")

    background = pack_reference_image(image.convert("RGBA"))
    words = [("实验方案", 115, 250, 60, 20), ("实验步骤", 115, 620, 60, 20),
             ("实验结论", 115, 890, 60, 20)]
    frames, fields = recognize(background, 210, 297, lambda _: words)
    assert [field.label for field in fields] == ["实验方案", "实验步骤", "实验结论"]
    assert all(frame.role == "field" for frame in frames)
    assert [frame.field_id for frame in frames] == [field.field_id for field in fields]
    PageLayout("report", "report", frames)


def test_rule_with_near_edge_margin_guide_is_lined_paper():
    image = Image.new("RGB", (800, 1120), "white")
    pen = ImageDraw.Draw(image)
    for y in range(60, 1070, 26):
        pen.line((55, y, 740, y), fill="#c0c6ce", width=2)
    pen.line((110, 60, 110, 1050), fill="#b56e75", width=2)
    (frame,) = body_candidates(pack_reference_image(image.convert("RGBA")), 210, 297)
    assert frame.paper_grid and frame.paper_grid.columns == 0
    assert frame.paper_grid.rows == len(range(60, 1070, 26))
    assert frame.region.x_mm > 110*210/800
