"""Saved project operations using the application's layout and export checks."""

from .document.markdown import parse_markdown
from .document.package import load_package
from .document.template_authoring import read_template
from .editor.export_check import check_export
from .editor.problem_details import font_differences, group_issues, issue_count_text, issue_line
from .layout.blocks import layout_markdown
from .plotter.export import export_plan
from .plotter.options import ExportOptions
from .plotter.parallel import ExportControl
from .renderers.visual_export import export_visual


def inspect_template(path):
    template = read_template(path)
    return {
        "status": "valid", "name": template.name, "sheet_size_mm": [template.width_mm, template.height_mm],
        "calibration": template.calibration,
        "start_pages": list(getattr(template, "start_pages", ())),
        "loop_pages": list(getattr(template, "loop_pages", ())),
        "layouts": [{"id": page.layout_id, "fields": [frame.field_id for frame in page.frames if frame.field_id]}
                    for page in getattr(template, "effective_layouts", ())],
        "physical_registration_checked": False,
    }


def resolve_missing_glyph_tip(message):
    return message.replace("仅导出可用笔迹时，缺字处会留空。", "")


def project_tool(workspace, name, project, output=None, format=None, pages=None,
                 accept_image_omission=False, accept_glyph_differences=False):
    loaded = load_package(workspace.input(project, {".inkdoc"}))
    flow = loaded.flow
    document = parse_markdown(loaded.session, dialect=flow.source_dialect, field_blocks=flow.named_fields)
    page = flow.template.page if flow.template else loaded.page
    snapshot = layout_markdown(document, loaded.resolver, page=page, style=loaded.style, flow=flow)
    differences = font_differences(snapshot, loaded.resolver)
    if name == "inspect_project":
        groups = group_issues((*snapshot.diagnostics, *differences), document.source)
        issues = [{
            "code": group.key[1], "message": resolve_missing_glyph_tip(issue_line(group)), "severity": group.severity,
            "locations": [{"offset": item.span.start, "line": document.source.count("\n", 0, item.span.start) + 1}
                          for item in group.diagnostics[:15]], "count": len(group.diagnostics),
        } for group in groups[:32]]
        return {"status": "ok", "pages": len(snapshot.pages), "size_mm": [page.width_mm, page.height_mm],
                "summary": issue_count_text(groups), "issues": issues, "issue_group_count": len(groups),
                "project_sha256": loaded.file_hash}

    machine = format == "plotter_svg"
    if machine and not pages:
        raise ValueError("写字机 SVG 请明确提供要导出的页码。")
    if not machine and pages:
        raise ValueError("整篇 PDF 请省略 pages。")
    if pages and (len(pages) != len(set(pages)) or max(pages) > len(snapshot.pages)):
        raise ValueError(f"页码须互不重复，且位于 1–{len(snapshot.pages)}。")
    indices = tuple(n - 1 for n in sorted(pages)) if pages else tuple(range(len(snapshot.pages)))
    check = check_export(snapshot, document, flow, ExportOptions(indices), machine=machine,
                         differences=differences)
    report = {"pages": [i + 1 for i in check.pages], "warnings": list(check.warnings),
              "physical_registration_checked": False}
    if check.errors:
        return {**report, "status": "blocked",
                "errors": [resolve_missing_glyph_tip(error) for error in check.errors],
                "next_step": "请在 InkStruct 中修正阻塞项并保存项目，再重新检查或导出。"}
    confirmation = []
    if machine and check.images and not accept_image_omission:
        confirmation.append({"requires": "accept_image_omission", "images": list(check.images)})
    if not accept_glyph_differences and any(not item.accepted for item in check.differences):
        confirmation.append({"requires": "accept_glyph_differences", "warnings": list(check.warnings)})
    if confirmation:
        return {**report, "status": "needs_input", "confirmation": confirmation}
    target = workspace.output(output)
    if machine:
        export_plan(check.machine.plan, target, optimize=loaded.optimize,
                    export_scope=check.machine.scope, page_indices=check.machine.pages)
        report["actual_pages"] = [i + 1 for i in check.machine.pages]
    else:
        if target.suffix.lower() != ".pdf":
            raise ValueError("PDF 输出文件须以 .pdf 结尾。")
        export_visual(check.snapshot, target, indices, "pdf", control=ExportControl(),
                      progress=lambda *_: None)
    return {**report, "status": "exported", "output": str(target)}
