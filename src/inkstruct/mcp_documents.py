"""Saved project operations using the application's layout and export checks."""

from dataclasses import replace
from pathlib import Path
import sys

from .assets.resolver import AssetResolver
from .document.editing import SourceSession
from .document.images import import_local_images
from .document.markdown import parse_markdown
from .document.package import load_package, save_package
from .document.schema import PageProfile, StyleProfile
from .document.styles import FlowStyle
from .document.template_authoring import read_template
from .editor.export_check import check_export
from .editor.problem_details import font_differences, group_issues, issue_count_text, issue_line
from .layout.blocks import layout_markdown
from .mcp_project_sources import SOURCE_TYPES, literal_markdown, read_source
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
        "field_definitions": [{"id": field.field_id, "label": field.label,
                               "required": field.required, "value_type": field.value_type}
                              for field in getattr(template, "fields", ())],
        "physical_registration_checked": False,
    }


def resolve_missing_glyph_tip(message):
    return message.replace("仅导出可用笔迹时，缺字处会留空。", "")


def layout_report(document, snapshot, resolver, extra=()):
    groups = group_issues((*extra, *snapshot.diagnostics, *font_differences(snapshot, resolver)), document.source)
    issues = [{
        "code": group.key[1], "message": resolve_missing_glyph_tip(issue_line(group)), "severity": group.severity,
        "locations": [{"offset": item.span.start, "line": document.source.count("\n", 0, item.span.start) + 1}
                      for item in group.diagnostics[:15]], "count": len(group.diagnostics),
    } for group in groups[:32]]
    page = snapshot.page_profile
    return {"pages": len(snapshot.pages), "size_mm": [page.width_mm, page.height_mm],
            "summary": issue_count_text(groups), "issues": issues, "issue_group_count": len(groups)}


def project_font(workspace, font):
    from .fonts.core import cached_font
    from .fonts.reference import REFERENCE_FILE

    path = workspace.input(font, {".inkfont"}) if font else Path(sys.executable).with_name(REFERENCE_FILE)
    if not path.is_file():
        return None
    return cached_font(path)


def source_and_fields(source, fields, template, mode):
    if not fields:
        return source
    if mode == "plain-text":
        raise ValueError("使用 fields 时请采用 Markdown 模式。")
    declarations = {f.field_id: f.label for f in getattr(template, "fields", ())}
    if not declarations:
        raise ValueError("fields 需要一份声明命名字段的模板。")
    blocks = {}
    for field in fields:
        key, value = field["id"], field["markdown"]
        if key in blocks or key not in declarations:
            raise ValueError(f"字段 {key} 无效或重复。请用 inspect_template 返回的字段 ID。")
        blocks[key] = f":::field {key}\n{value}\n:::\n"
    return "\n".join(blocks.values()) + ("\n" + source if source else "")


def compose_project(raw, flow, page, style, root, loaded_font):
    from .fonts.identity import release_identity
    from .symbol_capture import CHARACTERS

    session = SourceSession(raw)
    document = parse_markdown(session, dialect=flow.source_dialect, field_blocks=flow.named_fields)
    flow, import_issues = import_local_images(document, flow, root)
    characters = {occurrence.text for occurrence in document.occurrences} | set(CHARACTERS)
    resolver = AssetResolver(embedded=loaded_font.glyphs(characters), builtin_numbers=True,
                             font_identity=release_identity(loaded_font.identity))
    snapshot = layout_markdown(document, resolver, page=page, style=style, flow=flow)
    return session, flow, document, resolver, snapshot, import_issues


def create_project(workspace, output, source=None, source_file=None, template=None, fields=(),
                   font=None, content_mode=None, sheet_size_mm=None, accept_text_only=False, layout=None):
    if source is not None and source_file is not None:
        raise ValueError("source 和 source_file 只需提供一个，字段可另外用 fields 传入。")
    target = workspace.output(output)
    if target.suffix.lower() != ".inkdoc":
        raise ValueError("输出文件须以 .inkdoc 结尾。")
    material = read_source(workspace.input(source_file, SOURCE_TYPES)) if source_file else None
    if material and material["status"] == "needs_input":
        can_use_partial = accept_text_only and material["source"].strip()
        if not can_use_partial:
            return {key: value for key, value in material.items() if key != "source"}
    base = read_template(workspace.input(template, {".json"})) if template else None
    if base and sheet_size_mm and [base.width_mm, base.height_mm] != sheet_size_mm:
        raise ValueError("纸张尺寸与已标定的模板不一致，请使用模板尺寸或更正模板。")
    input_mode = material["content_mode"] if material else "markdown"
    mode = content_mode or ("markdown" if fields else input_mode)
    body = material["source"] if material else source or ""
    if input_mode == "plain-text" and mode == "markdown":
        body = "\n".join(literal_markdown(line) + "  " if line.strip() else ""
                         for line in body.splitlines()).rstrip()
    raw = source_and_fields(body, fields, base, mode)
    if not raw.strip():
        return {"status": "needs_input", "next_question": "能提供正文，或说明希望我起草的主题和要求吗？"}
    loaded_font = project_font(workspace, font)
    if loaded_font is None:
        return {"status": "needs_input", "next_question": "能提供希望用于书写的 .inkfont 字体文件吗？"}
    page = base.page if base else PageProfile(*sheet_size_mm) if sheet_size_mm else PageProfile()
    options = dict(layout or {})
    image_height = options.pop("image_height_mm", None)
    paragraph_gap = options.pop("paragraph_gap_mm", None)
    style = StyleProfile(**options)
    flow = FlowStyle(template=base, content_mode=mode)
    if image_height is not None:
        flow = replace(flow, image=replace(flow.image, height_mm=image_height))
    if paragraph_gap is not None:
        flow = replace(flow, paragraph_gap_mm=paragraph_gap)
    session, flow, document, resolver, snapshot, import_issues = compose_project(
        raw, flow, page, style, workspace.root, loaded_font)
    report = layout_report(document, snapshot, resolver, import_issues)
    if material:
        report["source_import"] = {key: value for key, value in material.items() if key != "source"}
    if not snapshot.exportable or import_issues:
        return {**report, "status": "blocked", "next_step": "修正列出的排版、字段、图片或缺字问题后再生成项目。"}
    if not snapshot.fragments and not any(p.images or p.paint_ops for p in snapshot.pages):
        return {**report, "status": "blocked", "next_step": "没有实际可见的正文或图形，请补充有效内容。"}
    digest = save_package(target, session, resolver, page, style, flow=flow)
    return {**report, "status": "project_created", "project": str(target), "project_sha256": digest,
            "content_mode": mode, "template": base.name if base else None,
            "bitmap_count": sum(len(p.images) for p in snapshot.pages)}


def project_tool(workspace, name, project, output=None, format=None, pages=None,
                 accept_image_omission=False, accept_glyph_differences=False,
                 include_structure=False, start_line=1):
    loaded = load_package(workspace.input(project, {".inkdoc"}))
    flow = loaded.flow
    document = parse_markdown(loaded.session, dialect=flow.source_dialect, field_blocks=flow.named_fields)
    page = flow.template.page if flow.template else loaded.page
    snapshot = layout_markdown(document, loaded.resolver, page=page, style=loaded.style, flow=flow)
    if name == "inspect_project":
        result = {**layout_report(document, snapshot, loaded.resolver), "status": "ok",
                  "project_sha256": loaded.file_hash}
        if include_structure:
            from .mcp_project_review import project_structure

            result.update(project_structure(document, flow, snapshot, start_line))
        return result

    differences = font_differences(snapshot, loaded.resolver)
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
