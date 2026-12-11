"""Verify a Windows bundle using only programmatically generated glyph samples."""
from __future__ import annotations

import argparse
from base64 import b64decode
from hashlib import file_digest
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from inkstruct.document.schema import PageProfile
from inkstruct.editor.preview_wire import VERSION, write_page
from inkstruct.fonts import APP_VERSION
from inkstruct.fonts.core import FontPackage
from inkstruct.fonts.importer import build_font
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from windows_bundle import excluded_binary


def verify_mcp(executable, output):
    from openpyxl import Workbook

    workspace = output / "mcp"
    workspace.mkdir()
    Image.new("RGB", (200, 300), "white").save(workspace / "test-page.png")
    Image.new("RGB", (200, 300), "white").save(workspace / "scan.pdf")
    rows = Workbook()
    rows.active.append(["Reading"])
    rows.active.append(["001"])
    rows.save(workspace / "rows.xlsx")
    calls = (
        ("initialize", {"protocolVersion": "2025-11-25"}),
        ("tools/list", {}),
        ("tools/call", {"name": "create_template", "arguments": {
            "name": "预印纸", "pages": [{"id": "cover", "label": "起始页", "image": "test-page.png"}],
            "start_pages": ["cover"], "loop_pages": [], "output_name": "draft",
        }}),
        ("tools/call", {"name": "create_template", "arguments": {
            "name": "已标定预印纸", "pages": [{
                "id": "cover", "label": "起始页", "image": "test-page.png", "full_sheet": True,
                "reference": {"label": "参照", "size_mm": [100, 150], "box_pct": [25, 25, 75, 75]},
                "frames": [{"id": "reading", "label": "Reading", "box_pct": [20, 20, 80, 45]}],
            }],
            "start_pages": ["cover"], "loop_pages": [], "output_name": "calibrated",
        }}),
        ("tools/call", {"name": "inspect_project_source", "arguments": {"file": "scan.pdf"}}),
        ("tools/call", {"name": "create_project", "arguments": {"source": "123", "output": "new.inkdoc"}}),
        ("tools/call", {"name": "inspect_project", "arguments": {"project": "new.inkdoc"}}),
        ("tools/call", {"name": "preview_project", "arguments": {"project": "new.inkdoc", "pages": [1]}}),
        ("tools/call", {"name": "batch_fill_projects", "arguments": {
            "template": "calibrated/template.json", "data_file": "rows.xlsx",
            "action": "preview", "mapping": [{"field_id": "reading", "column": "Reading"}],
        }}),
        ("tools/call", {"name": "inspect_open_document", "arguments": {}}),
    )
    wire = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"
                   for i, (method, params) in enumerate(calls)).encode("utf-8")
    runner = subprocess.run(
        [str(executable), "--inkstruct-mcp", "--workspace", str(workspace)],
        input=wire, capture_output=True, cwd=workspace, timeout=45, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    replies = [json.loads(line)["result"] for line in runner.stdout.splitlines()]
    version = replies[0]["serverInfo"]["version"]
    found = {tool["name"] for tool in replies[1]["tools"]}
    draft = replies[2]["structuredContent"]
    preview = Path(draft["layouts"][0]["preview"])
    calibrated = replies[3]["structuredContent"]
    scan, project, reopened, pages, batch, live = (reply["structuredContent"] for reply in replies[4:])
    skill = executable.parent / "_internal/skills/inkstruct-template/SKILL.md"
    if (version != APP_VERSION or "create_template" not in found
            or draft["status"] != "needs_input" or not preview.is_file()
            or (workspace / "draft/template.json").exists()
            or calibrated["status"] != "template_created" or calibrated["sheet_size_mm"] != [200, 300]
            or not Path(calibrated["template"]).is_file() or not skill.is_file()
            or scan["status"] != "needs_input" or scan["pdf_pages_without_text"] != [1]
            or project["status"] != "project_created" or reopened["status"] != "ok"
            or reopened["project_sha256"] != project["project_sha256"] or reopened["pages"] != 1
            or not {"edit_project", "preview_project", "batch_fill_projects", "edit_open_document"} <= found
            or live["status"] != "not_shared"
            or pages["status"] != "previewed" or replies[7]["content"][1]["type"] != "image"
            or batch["status"] != "previewed" or replies[8]["content"][1]["type"] != "image"):
        raise ValueError("Packaged MCP server failed template or project authoring checks")
    return {"app_version": version, "tools": sorted(found), "draft_needs_input": True,
            "inferred_sheet_mm": calibrated["sheet_size_mm"], "template_skill": True,
            "scan_requests_text": True, "project_reopened": True, "page_preview": True,
            "excel_batch_preview": True, "unshared_open_document_inaccessible": True}


def synthetic_font(output):
    samples = output / "synthetic-symbols"
    samples.mkdir()
    for index, char in enumerate("0123456789+-=()[]"):
        record = {
            "schema_version": "inkstruct_symbol_sample_v1",
            "character": char,
            "sample_id": f"synthetic-{ord(char):04x}",
            "writer_id": "fixture",
            "capture": {"coordinate_space": "logical_px"},
            "guides": {"em_px": 100, "origin_x_px": 10, "baseline_y_px": 80},
            "strokes": [{"points": [
                {"x": 20, "y": 20 + index, "t_ms": 0, "pressure": 0.5},
                {"x": 40 + index, "y": 55, "t_ms": 40, "pressure": 0.5},
                {"x": 35, "y": 78, "t_ms": 80, "pressure": 0.5},
            ]}],
        }
        (samples / f"{ord(char):04x}.json").write_text(json.dumps(record), encoding="utf-8")
    target = output / "synthetic-font.inkfont"
    build_font(target, writer="fixture", name="Synthetic verification font", symbols=samples)
    build_font(output / "synthetic-local.inkfont", writer="fixture", name="Local verification font",
               symbols=samples, local_capacity=True)
    FontPackage(target).verify()
    return target


def system_environment():
    env = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
    windows = Path(os.environ["SystemRoot"])
    env["PATH"] = os.pathsep.join((str(windows / "System32"), str(windows)))
    return env


def verify(executable, name, flag, font, output):
    directory = output / name
    env = system_environment()
    env["QT_QPA_PLATFORM"] = "windows" if flag == "--windows-style-check" else "offscreen"
    with (output / f"{name}.log").open("wb") as log:
        arguments = [str(executable), "--inkstruct-check", flag, "--output", str(directory)]
        if font is not None:
            arguments.extend(("--font", str(font)))
        subprocess.run(arguments, cwd=executable.parent, env=env,
                       stdout=log, stderr=subprocess.STDOUT, timeout=120,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    report = json.loads((directory / "verification.json").read_bytes())
    if report.get("app_version") != APP_VERSION or not report.get("frozen"):
        raise ValueError(f"Version or packaged runtime mismatch: {name}")
    return {key: value for key, value in report.items() if key != "executable"}


def verify_pdf_worker(executable, output):
    pdf = output / "synthetic-reference.pdf"
    broken = output / "invalid-reference.pdf"
    broken.write_bytes(b"Not a PDF\n")
    first = Image.new("RGB", (600, 800), (210, 20, 30))
    second = Image.new("RGB", (800, 600), (10, 30, 210))
    first.save(pdf, save_all=True, append_images=[second], resolution=144)
    requests = [
        {"action": "open", "path": str(broken)},
        {"action": "open", "path": str(pdf)},
        {"action": "render", "index": 1},
        {"action": "render", "index": 2},
    ]
    completed = subprocess.run(
        [str(executable), "--inkstruct-pdf-worker"],
        input=b"".join(json.dumps(row).encode("utf-8") + b"\n" for row in requests),
        capture_output=True, cwd=executable.parent, env=system_environment(),
        timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    (output / "pdf-worker.log").write_bytes(completed.stderr)
    completed.check_returncode()
    invalid, opened, rendered, out_of_bounds = map(json.loads, completed.stdout.splitlines())
    assert not invalid["ok"] and not out_of_bounds["ok"]
    assert opened["ok"] and opened["result"]["page_count"] == 2
    assert rendered["ok"], rendered
    page = rendered["result"]
    assert all(abs(a - b) < .01 for a, b in zip(page["size_mm"], (800 * 25.4 / 144, 600 * 25.4 / 144)))
    png = b64decode(page["background"]["png_base64"], validate=True)
    (output / "pdf-rendered.png").write_bytes(png)
    with Image.open(BytesIO(png)) as image:
        assert image.size == (1600, 1200)
        pixel = image.convert("RGB").getpixel((800, 600))
        assert pixel[2] > 150 and pixel[0] < 60
    return {"pages": 2, "rendered_page": 2, "size_mm": page["size_mm"],
            "pixels": [1600, 1200], "invalid_pdf_and_page_rejected": True}


def verify_cpu_preview(executable, output):
    directory = output / "raster"
    directory.mkdir()
    # The full page fits the CPU budget but exceeds the GPU buffer budget.
    width, height = 6144, 1024
    page = Page(0, (), (PaintOp("fixture", ((0.0, 0.0),), 4.0, "red"),))
    snapshot = LayoutSnapshot("fixture", "fixture", "fixture", 0, PageProfile(width, height, 0),
                              (page,), (), "fixture", "markdown-fixture")
    write_page(directory / "page-1.bin", snapshot, 0, None)
    env = system_environment()
    env["INKSTRUCT_PREVIEW_BACKEND"] = "gpu"
    request = {"version": VERSION, "token": 1, "page": 1, "accelerate": True,
               "spec": [width, height, 1], "tiles": [[-1, -1]]}
    completed = subprocess.run(
        [str(executable), "--inkstruct-preview-worker", str(directory)],
        input=json.dumps(request).encode("ascii") + b"\n",
        capture_output=True, cwd=executable.parent, env=env,
        timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    (output / "raster-worker.log").write_bytes(completed.stderr)
    completed.check_returncode()
    result = json.loads(completed.stdout)
    assert result["backend"] == "cpu" and result["gpu_fallback"], result
    pixels = (directory / "1--1--1.argb").read_bytes()
    assert len(pixels) == width * height * 4 and pixels[:4] == b"\x00\x00\xff\xff"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    archive_path = output / f"InkStruct-{APP_VERSION}-Windows-x64.zip"
    with ZipFile(archive_path, "x", ZIP_DEFLATED, compresslevel=4) as archive:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                archive.write(path, f"InkStruct/{path.relative_to(bundle).as_posix()}")
    extracted = output / "extracted"
    with ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
        retired = {"line_tasks.py", "exporter.py", "builtin_diffink_220.json"}
        if any(Path(member).name in retired for member in archive.namelist()):
            raise ValueError("ZIP contains a retired line-capture component")
        for member in archive.namelist():
            name = member.lower()
            if "virtualkeyboard" in name or "/matplotlib/mpl-data/sample_data/" in name:
                raise ValueError(f"ZIP contains an unused dependency resource: {member}")
            if excluded_binary(name):
                raise ValueError(f"ZIP contains an excluded Windows dependency: {member}")
        archive.extractall(extracted)
    font = synthetic_font(output)
    reports = {}
    for app in ("InkStruct", "InkStructTool"):
        executable = extracted / "InkStruct" / f"{app}.exe"
        math = verify(executable, f"{app}-math", "--math-settings-check", font, output)
        native = verify(executable, f"{app}-native", "--windows-style-check", font, output)
        if (math["formula_categories"], math["measured_dimensions"]) != (11, 26):
            raise ValueError(f"Formula smoke did not cover all dimensions: {app}")
        if native["style"] != "windows11" or not native["formula_geometry_unchanged"] or not native["handwritten_glyphs"]:
            raise ValueError(f"Native smoke did not cover both themed previews: {app}")
        if not native["sample_library_handoff"]:
            raise ValueError(f"Native smoke did not verify sample library handoff: {app}")
        if not native["sample_library_capture_viewport"]:
            raise ValueError(f"Native smoke did not verify sample library capture proportion and zoom: {app}")
        if not native["paper_corner_recovery"]:
            raise ValueError(f"Native smoke did not verify paper corner recovery: {app}")
        if not native["plotter_motion_settings"]:
            raise ValueError(f"Native smoke did not verify plotter motion settings: {app}")
        exchange = native["inkfont_v1"]
        if not (exchange["migrated"] and exchange["native_reimport"] and exchange["candidates"] > 0 and exchange["local_import"]):
            raise ValueError(f"Native smoke did not verify legacy conversion and v1 import: {app}")
        reports[app] = {"math": math, "native": native}
    tool = extracted / "InkStruct/InkStructTool.exe"
    generation = verify(tool, "v638-generation", "--v638-check", None, output)
    pdf = verify_pdf_worker(tool, output)
    raster = verify_cpu_preview(tool, output)
    mcp = verify_mcp(tool, output)
    with archive_path.open("rb") as stream:
        sha256 = file_digest(stream, "sha256").hexdigest()
    report = {"app_version": APP_VERSION, "archive": archive_path.name,
              "archive_sha256": sha256, "archive_bytes": archive_path.stat().st_size,
              "checks": reports, "pdf": pdf, "gpu_fallback": raster, "v638_generation": generation, "mcp": mcp}
    (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
