from pathlib import Path

from PIL import Image

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import load_package, save_package
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.document.table_style import TableStyle
from inkstruct.layout.blocks import layout_markdown
from inkstruct.mcp_server import Workspace, call_tool
from verify_public_windows import synthetic_font


def run(root, tool_name, **options):
    return call_tool(Workspace(root), tool_name, options)


def payload(root, tool_name, **options):
    return run(root, tool_name, **options)["structuredContent"]


def make_project(path):
    source = "123\n\n| 1 | 2 |\n|---|---|\n| 41 | 52 |\n\n567"
    session = SourceSession(source)
    resolver = AssetResolver(builtin_numbers=True)
    flow = FlowStyle(table=TableStyle(width_mm=195))
    layout_markdown(parse_markdown(session), resolver, flow=flow)
    save_package(path, session, resolver, PageProfile(), StyleProfile(), flow=flow)


def test_preview_and_fit_an_existing_overflow(tmp_path):
    original = tmp_path / "before.inkdoc"
    make_project(original)
    before = original.read_bytes()
    inspected = payload(tmp_path, "inspect_project", project=original.name, include_structure=True)
    table = next(block for block in inspected["blocks"] if block["kind"] == "table")
    assert "table-page-width-overflow" in table["related_issues"]
    draft = run(tmp_path, "preview_project", project=original.name, pages=[1])
    assert draft["structuredContent"]["has_blocking_issues"]
    assert draft["content"][1]["type"] == "image"
    args = dict(project=original.name, output="after.inkdoc",
                tables=[dict(node_id=table["node_id"], fit_to_frame=True)])
    assert payload(tmp_path, "edit_project", **args, expected_sha256="0" * 64)["status"] == "error"
    fixed = payload(tmp_path, "edit_project", **args, expected_sha256=inspected["project_sha256"])
    assert fixed["status"] == "project_edited"
    after = load_package(Path(fixed["project"]))
    old = load_package(original)
    assert after.session.source == old.session.source
    assert after.resolver.selections == old.resolver.selections
    assert after.flow.table_for(table["node_id"]).total_width_mode == "content"
    assert original.read_bytes() == before
    compare = run(tmp_path, "preview_project", project="after.inkdoc", compare_to=original.name,
                  pages=[1], crop_mm=[15, 15, 185, 100])
    assert compare["structuredContent"]["pages"][0]["changed_pixels"]
    assert len(compare["content"]) == 3
    assert not compare["structuredContent"]["has_blocking_issues"]


def test_targeted_cell_edit_keeps_other_content_and_style(tmp_path):
    make_project(tmp_path / "first.inkdoc")
    inspected = payload(tmp_path, "inspect_project", project="first.inkdoc", include_structure=True)
    table = next(block for block in inspected["blocks"] if block["kind"] == "table")
    args = dict(project="first.inkdoc", output="changed.inkdoc", expected_sha256=inspected["project_sha256"],
                tables=[dict(node_id=table["node_id"], fit_to_frame=True)])
    rejected = payload(tmp_path, "edit_project", **args, replacements=[
        dict(node_id=table["node_id"], expected_text="41", replacement="42", row=2, column=2)])
    assert rejected["status"] == "error"
    edited = payload(tmp_path, "edit_project", **args, replacements=[
        dict(node_id=table["node_id"], expected_text="41", replacement="42", row=2, column=1)])
    assert edited["status"] == "project_edited"
    old, new = map(load_package, (tmp_path / "first.inkdoc", tmp_path / "changed.inkdoc"))
    assert new.session.source == old.session.source.replace("41", "42")
    assert new.session.document_id == old.session.document_id and new.style == old.style
    assert new.session.atom_ids[:old.session.source.index("41")] == old.session.atom_ids[:old.session.source.index("41")]


def test_csv_batch_preview_and_row_failures(tmp_path):
    Image.new("RGB", (400, 600), "white").save(tmp_path / "paper.png")
    page = dict(id="p", label="记录", image="paper.png", full_sheet=True, frames=[
        dict(id="reading", label="读数", box_pct=[20, 20, 75, 40]),
    ])
    template = payload(tmp_path, "create_template", name="记录", pages=[page],
                       start_pages=[], loop_pages=["p"], output_name="paper", sheet_size_mm=[200, 300])
    font = synthetic_font(tmp_path)
    (tmp_path / "rows.csv").write_text("ID,Data\n1,001\n2,\n3,003\n", encoding="utf-8")
    options = dict(template=template["template"], data_file="rows.csv")
    examined = payload(tmp_path, "batch_fill_projects", **options)
    assert examined["sample"][0]["values"] == ["1", "001"]
    args = dict(**options, font=font.name, mapping=[dict(field_id="reading", column="Data")])
    preview = run(tmp_path, "batch_fill_projects", **args, action="preview")
    assert preview["structuredContent"]["status"] == "previewed"
    assert preview["content"][1]["type"] == "image"
    result = payload(tmp_path, "batch_fill_projects", **args, action="create", output="filled")
    assert result["status"] == "batch_incomplete" and result["blocked_rows"] == 1
    assert [row["status"] for row in result["rows"]] == ["project_created", "blocked", "project_created"]
    assert "001" in load_package(tmp_path / "filled/row-002.inkdoc").session.source
    assert not (tmp_path / "filled/row-003.inkdoc").exists()
