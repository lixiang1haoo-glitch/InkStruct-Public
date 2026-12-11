import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import save_package
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.document.template_authoring import read_template
from inkstruct.layout.blocks import layout_markdown
from inkstruct.mcp_server import Workspace, call_tool
from inkstruct.mcp_templates import detect_table


def result(root, tool_name, **arguments):
    return call_tool(Workspace(root), tool_name, arguments)["structuredContent"]


def sample_images(root):
    cover = Image.new("RGB", (400, 600), "white")
    cover.save(root / "intro.png")
    table = cover.copy()
    draw = ImageDraw.Draw(table)
    for y in (60, 84, 450):
        draw.line((40, y, 360, y), fill="black", width=2)
    for x in (40, 70, 115, 164, 252, 315, 360):
        draw.line((x, 60, x, 450), fill="black", width=2)
    assert len(detect_table(table)["column_edges_x_pct"]) == 7
    table.save(root / "a.png")
    table.save(root / "b.png")


def template_arguments():
    return dict(name="测试预印纸", start_pages=["intro"], loop_pages=["a", "b"], output_name="draft",
                pages=[
                    dict(id="intro", label="起始页", image="intro.png",
                         frames=[dict(id="goal", label="目标", box_pct=[10, 30, 85, 45])]),
                    dict(id="a", label="表 1", image="a.png", table_mm=[160, 195],
                         table_columns=[dict(column=4, id="record_a", label="记录 1")]),
                    dict(id="b", label="表 2", image="b.png", table_mm=[160, 195],
                         table_columns=[dict(column=4, id="record_b", label="记录 2")]),
                ])


def test_stdio_discovery_and_image_thumbnail(tmp_path):
    sample_images(tmp_path)
    requests = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": "image", "method": "tools/call",
         "params": {"name": "inspect_template_image", "arguments": {"image": "a.png"}}},
    ]
    child = subprocess.run(
        [sys.executable, "-B", "-m", "inkstruct.mcp_server", "--workspace", str(tmp_path)],
        input=b"".join(json.dumps({"jsonrpc": "2.0", **item}).encode() + b"\n" for item in requests),
        check=True, capture_output=True, env={**os.environ, "PYTHONPATH": str(Path("src").resolve())},
    )
    handshake, tools, inspected = map(json.loads, child.stdout.splitlines())
    assert handshake["result"]["protocolVersion"] == "2025-11-25"
    assert {"inspect_project_source", "create_project"} <= {
        tool["name"] for tool in tools["result"]["tools"]
    }
    inspected = inspected["result"]
    assert len(inspected["structuredContent"]["table"]["column_edges_x_pct"]) == 7
    assert inspected["content"][1]["mimeType"] == "image/jpeg"


def test_missing_measurements_get_preview_then_user_calibrates(tmp_path):
    sample_images(tmp_path)
    args = template_arguments()
    draft = result(tmp_path, "create_template", **args)
    assert draft["status"] == "needs_input" and draft["preview_only"]
    assert {item["field"] for item in draft["missing"]} == {"paper_box_pct"}
    assert "实体纸边" in draft["next_question"] and "标尺" not in draft["next_question"]
    assert draft["layouts"][1]["measured_table_mm"] == [160, 195]
    assert draft["layouts"][1]["image_extent_if_full_mm"] == pytest.approx([200, 300], abs=1)
    assert draft["layouts"][1]["frames"][0]["box_mm_relative_to_reference"][1] > 0
    assert len(list((tmp_path / "draft").glob("*-preview.png"))) == 3
    assert not (tmp_path / "draft/template.json").exists()
    for page in args["pages"]:
        page["paper_box_pct"] = [0, 0, 100, 100]
    conflict = result(tmp_path, "create_template", **{**args, "output_name": "bad", "sheet_size_mm": [210, 320]})
    assert conflict["status"] == "needs_input"
    assert conflict["missing"][0]["field"] == "calibration_conflict"
    assert not (tmp_path / "bad/template.json").exists()
    final = result(tmp_path, "create_template", **{**args, "output_name": "complete", "sheet_size_mm": [200, 300]})
    assert final["status"] == "template_created" and not final["missing"]
    native = read_template(Path(final["template"]))
    assert native.calibration == "user-measured"
    assert [native.layout(i).layout_id for i in range(7)] == ["intro", "a", "b", "a", "b", "a", "b"]
    assert all(page.background for page in native.layouts)
    assert all(not page.rules for page in native.layouts)
    assert len(native.fields) == 3
    assert result(tmp_path, "inspect_template", template=final["template"])["loop_pages"] == ["a", "b"]
    assert result(tmp_path, "create_template", **args)["status"] == "error"


def test_one_reference_infers_the_sheet_for_all_full_pages(tmp_path):
    sample_images(tmp_path)
    args = template_arguments()
    for page in args["pages"]:
        page["full_sheet"] = True
    args["pages"][2].pop("table_mm")
    output = result(tmp_path, "create_template", **args)
    assert output["status"] == "template_created"
    assert output["sheet_size_mm"] == pytest.approx([200, 300], abs=1)
    assert output["sheet_size_source"] == "measured_reference"
    assert "next_question" not in output
    assert len(read_template(Path(output["template"])).layouts) == 3


def test_measured_paper_uses_automatically_detected_edges(tmp_path):
    image = Image.new("RGB", (400, 600), "#555555")
    image.paste("white", (40, 60, 360, 540))
    image.save(tmp_path / "paper.png")
    seen = result(tmp_path, "inspect_template_image", image="paper.png")
    assert seen["detected_paper_box_pct"] == (10, 10, 90, 90)
    page = dict(id="p", label="记录", image="paper.png",
                frames=[dict(id="date", label="日期", box_pct=[20, 20, 30, 30])])
    output = result(tmp_path, "create_template", name="记录", pages=[page], start_pages=["p"],
                    loop_pages=[], output_name="result", sheet_size_mm=[200, 300])
    assert output["status"] == "template_created"
    assert output["sheet_size_source"] == "measured_paper"
    native = read_template(Path(output["template"]))
    region = native.layouts[0].frames[0].region
    assert (region.x_mm, region.y_mm, region.width_mm, region.height_mm) == (25, 37.5, 25, 37.5)
    page["full_sheet"] = False
    cropped = result(tmp_path, "create_template", name="记录", pages=[page], start_pages=["p"],
                     loop_pages=[], output_name="cropped", sheet_size_mm=[200, 300])
    assert cropped["status"] == "needs_input"
    assert cropped["layouts"][0]["paper_edges_source"] == "known_cropped"
    assert "确认" not in cropped["next_question"]


def test_generic_rectangle_and_independent_missing_inputs(tmp_path):
    sample_images(tmp_path)
    page = dict(id="p", label="记录", image="intro.png", full_sheet=True)
    common = dict(name="记录", pages=[page], start_pages=["p"], loop_pages=[])
    scale = result(tmp_path, "create_template", **common, output_name="no_scale")
    assert [item["field"] for item in scale["missing"]] == ["physical_scale"]
    assert "矩形" in scale["next_question"]
    page["reference"] = dict(label="空白标题栏", size_mm=[120, 30], box_pct=[20, 10, 80, 20])
    reference = result(tmp_path, "create_template", **common, output_name="reference")
    assert reference["status"] == "template_created"
    assert reference["sheet_size_mm"] == [200, 300]
    page["full_sheet"] = False
    edges = result(tmp_path, "create_template", **common, output_name="cropped")
    assert [item["field"] for item in edges["missing"]] == ["paper_box_pct"]
    assert "实体纸边" in edges["next_question"] and "宽高" not in edges["next_question"]
    assert edges["sheet_size_mm"] is None


def test_disagreeing_full_page_estimates_stay_drafts(tmp_path):
    sample_images(tmp_path)
    args = template_arguments()
    for page in args["pages"]:
        page["full_sheet"] = True
    args["pages"][2]["table_mm"] = [160, 205]
    output = result(tmp_path, "create_template", **args)
    assert output["status"] == "needs_input"
    assert output["missing"][0]["field"] == "calibration_conflict"
    assert output["missing"][0]["layouts"] == ["a", "b"]
    assert output["sheet_size_mm"] is None
    assert output["layouts"][2]["inferred_sheet_mm"] == pytest.approx([200, 315.38], abs=1)


def test_printed_reference_edges_refine_a_visual_estimate(tmp_path):
    image = Image.new("RGB", (700, 1000), "white")
    ImageDraw.Draw(image).rectangle((70, 650, 630, 730), outline="black")
    image.save(tmp_path / "reference.png")
    page = dict(id="p", label="记录", image="reference.png", full_sheet=True, reference={
        "label": "填写框", "size_mm": [140, 20], "box_pct": [10.5, 65.6, 89.5, 73.6],
    })
    output = result(tmp_path, "create_template", name="记录", pages=[page], start_pages=[],
                    loop_pages=["p"], output_name="reference")
    assert output["status"] == "template_created"
    assert output["layouts"][0]["reference"]["box_pct"] == (10, 65, 90, 73)
    assert output["sheet_size_mm"] == [175, 250]


def test_explicit_scope_and_errors(tmp_path):
    assert result(tmp_path, "inspect_template_image", image="../outside.jpg")["status"] == "error"
    args = template_arguments()
    args["pages"][0]["id"] = "../output"
    assert result(tmp_path, "create_template", **args)["status"] == "error"


def saved_fixture(path, source):
    session = SourceSession(source)
    resolver = AssetResolver(builtin_numbers=True)
    layout_markdown(parse_markdown(session), resolver)
    save_package(path, session, resolver, PageProfile(), StyleProfile())


def test_selected_page_export_and_missing_glyph(tmp_path):
    source = tmp_path / "project.inkdoc"
    saved_fixture(source, "123\n\n\\newpage\n\n456")
    before = source.read_bytes()
    inspected = result(tmp_path, "inspect_project", project=source.name)
    assert inspected["pages"] == 2
    svg = result(tmp_path, "export_project", project=source.name, format="plotter_svg",
                 pages=[2], output="svg")
    assert svg["status"] == "exported" and svg["actual_pages"] == [2]
    assert sorted(p.name for p in (tmp_path / "svg").glob("*.svg")) == ["page-002.svg"]
    pdf = result(tmp_path, "export_project", project=source.name, format="pdf", output="output.pdf")
    assert pdf["status"] == "exported" and (tmp_path / "output.pdf").read_bytes().startswith(b"%PDF")
    assert source.read_bytes() == before
    saved_fixture(tmp_path / "missing.inkdoc", "123 字")
    issues = result(tmp_path, "inspect_project", project="missing.inkdoc")
    assert issues["issues"][0]["code"] == "asset-missing"
    blocked = result(tmp_path, "export_project", project="missing.inkdoc", format="plotter_svg",
                     pages=[1], output="blocked")
    assert blocked["status"] == "blocked" and not (tmp_path / "blocked").exists()
    assert "留空" not in blocked["errors"][0] and "修正" in blocked["next_step"]



def test_printed_ink_review_preserves_preview_and_blocks_final_template(tmp_path):
    sample_images(tmp_path)
    with Image.open(tmp_path / "intro.png") as source:
        image = source.copy()
    ImageDraw.Draw(image).rectangle((65, 190, 270, 225), fill="black")
    image.save(tmp_path / "intro.png")
    args = template_arguments()
    for page in args["pages"]:
        page["paper_box_pct"] = [0, 0, 100, 100]
    inspected = result(tmp_path, "inspect_template_image", image="intro.png")
    assert inspected["printed_ink_bands"]
    review = result(tmp_path, "create_template", **args, sheet_size_mm=[200, 300])
    assert review["status"] == "needs_review" and review["frame_review_count"] == 1
    assert review["layouts"][0]["review_printed_ink"][0]["field"] == "goal"
    assert not (tmp_path / "draft/template.json").exists()
    args["pages"][0]["frames"][0]["box_pct"] = [10, 45, 85, 55]
    final = result(tmp_path, "create_template", **{**args, "output_name": "reviewed"}, sheet_size_mm=[200, 300])
    assert final["status"] == "template_created"
