"""Targeted edits and page evidence for native InkStruct projects."""

from dataclasses import asdict, replace
from itertools import pairwise

from PIL import ImageChops

from .assets.resolver import AssetResolver
from .document.images import import_local_images
from .document.markdown import parse_markdown
from .document.package import load_package, save_package
from .document.tables import table_model
from .fonts.identity import release_identity
from .layout.blocks import layout_markdown
from .mcp_documents import layout_report, project_font
from .mcp_templates import image_result
from .renderers.pages import page_png


def parse_project(loaded, flow=None):
    flow = flow or loaded.flow
    return parse_markdown(loaded.session, dialect=flow.source_dialect, field_blocks=flow.named_fields)


def layout_project(loaded, document, flow=None, resolver=None):
    flow = flow or loaded.flow
    page = flow.template.page if flow.template else loaded.page
    return layout_markdown(document, resolver or loaded.resolver, page=page, style=loaded.style, flow=flow)


def document_nodes(document):
    return {node.node_id: node for block in document.nodes for node in block.walk()}


def field_frames(template, index, values):
    if not hasattr(template, "layout"):
        return []
    labels = {field.field_id: field.label for field in template.fields}
    return [{"id": frame.field_id, "label": labels[frame.field_id], "bounds_mm": frame.region.bounds,
             "source": values.get(frame.field_id, "")}
            for frame in template.layout(index).frames if frame.field_id]


def project_structure(document, flow, snapshot, start_line):
    kinds = {"paragraph", "heading", "table", "image", "named_field", "math_inline", "math_block",
             "fence", "code_block"}
    nodes = [n for n in document_nodes(document).values() if n.kind in kinds]
    minimum = sum(map(len, document.source.splitlines(keepends=True)[:start_line - 1]))
    nodes = [n for n in nodes if n.span.start >= minimum]
    result = []
    for node in nodes[:80]:
        text = document.source[node.span.start:node.span.end]
        info = {"node_id": node.node_id, "kind": node.kind,
                "line": document.source.count("\n", 0, node.span.start) + 1, "source": text[:800],
                "source_truncated": len(text) > 800}
        if node.kind == "table":
            model = table_model(node)
            style = flow.table_for(node.node_id)
            info["table"] = {"rows": model.rows, "columns": model.columns, "width_mm": style.width_mm,
                             "width_mode": style.width_mode, "total_width_mode": style.total_width_mode,
                             "cells": [{"row": cell.row + 1, "column": cell.column + 1,
                                        "source": document.source[cell.node.span.start:cell.node.span.end][:200]}
                                       for cell in model.cells[:60]]}
        info["related_issues"] = sorted({d.code for d in snapshot.diagnostics
                                         if node.span.start <= d.span.start < node.span.end})
        if node.kind == "named_field":
            info["field_id"] = dict(node.attributes)["field_id"]
        result.append(info)
    return {"blocks": result, "remaining_blocks": max(0, len(nodes) - len(result))}


def find_node(nodes, node_id, kind=None):
    node = nodes.get(node_id)
    if node is None or (kind and node.kind != kind):
        raise ValueError("找不到指定对象。请用 inspect_project 返回的节点 ID，并核对对象类型。")
    return node


def replacement_ranges(document, nodes, replacements):
    changes = []
    for item in replacements:
        scope = find_node(nodes, item["node_id"])
        if "row" in item or "column" in item:
            model = table_model(scope)
            position = (item.get("row"), item.get("column"))
            cell = next((c for c in model.cells if (c.row + 1, c.column + 1) == position), None)
            if cell is None:
                raise ValueError("该行列没有独立单元格，请核对表头和合并格起始坐标。")
            scope = cell.node
        original = item["expected_text"]
        text = document.source[scope.span.start:scope.span.end]
        offset = text.find(original)
        if offset == -1 or text.find(original, offset + 1) != -1:
            raise ValueError("旧文字必须在指定对象内恰好出现一次。请核对当前源文或指定表格行列。")
        start = scope.span.start + offset
        changes.append((start, start + len(original), item["replacement"]))
    changes.sort()
    if any(left[1] > right[0] for left, right in pairwise(changes)):
        raise ValueError("同一次编辑中的文字范围不能重叠。")
    return changes


def remap_overrides(overrides, old, new, changes):
    if not changes:
        return overrides
    by_span = {(n.kind, n.span.start, n.span.end): n.node_id for n in new.values()}
    result = {}
    for key, value in overrides:
        node = old.get(key)
        if node and key not in new:
            start, end = node.span.start, node.span.end
            move_start = sum(len(text) - (b - a) for a, b, text in changes if b <= start)
            move_end = sum(len(text) - (b - a) for a, b, text in changes if b <= end)
            key = by_span.get((node.kind, start + move_start, end + move_end), key)
        result[key] = value
    return tuple(result.items())


def table_override(style, options):
    updates = {key: options[key] for key in ("width_mm", "text_em_mm", "line_height_mm") if key in options}
    if options.get("fit_to_frame"):
        if "width_mm" in options:
            raise ValueError("适应正文框和指定表宽，请选择其中一种。")
        updates["total_width_mode"] = "content"
        if style.width_mode == "fixed":
            updates["width_mode"] = "ratio"
    elif "width_mm" in options:
        updates["total_width_mode"] = "fixed"
        if style.width_mode == "fixed":
            updates["columns"] = tuple(width * updates["width_mm"] / sum(style.columns) for width in style.columns)
    if not updates:
        raise ValueError("请指定要调整的表格参数。")
    return replace(style, **updates)


def preserve_text_choices(resolver, before, after, old_atoms, new_atoms):
    previous = {}
    for occurrence in before.occurrences:
        choice = resolver.selections.get(occurrence.occurrence_id)
        if choice:
            span = occurrence.span
            previous[(tuple(old_atoms[span.start:span.end]), occurrence.text)] = choice
    for occurrence in after.occurrences:
        if occurrence.occurrence_id not in resolver.selections:
            span = occurrence.span
            match = previous.get((tuple(new_atoms[span.start:span.end]), occurrence.text))
            if match:
                resolver.selections[occurrence.occurrence_id] = replace(match, occurrence_id=occurrence.occurrence_id)


def edit_project(workspace, project, output, expected_sha256, replacements=(), tables=(), images=(), font=None):
    path = workspace.input(project, {".inkdoc"})
    target = workspace.output(output)
    if target.suffix.lower() != ".inkdoc":
        raise ValueError("输出文件须以 .inkdoc 结尾。")
    loaded = load_package(path)
    if loaded.file_hash != expected_sha256.lower():
        raise ValueError("项目已变化。请重新检查项目和节点 ID。")
    if not (replacements or tables or images):
        raise ValueError("请指定至少一项修改。")
    flow = loaded.flow
    document = parse_project(loaded)
    nodes = document_nodes(document)
    if any(len({item["node_id"] for item in group}) != len(group) for group in (tables, images)):
        raise ValueError("同一表格或插图只能提交一组布局参数。")
    changes = replacement_ranges(document, nodes, replacements)
    table_styles, image_styles = dict(flow.table_overrides), dict(flow.image_overrides)
    details = []
    for options in tables:
        key = find_node(nodes, options["node_id"], "table").node_id
        before = table_styles.get(key, flow.table)
        after = table_override(before, options)
        table_styles[key] = after
        details.append({"node_id": key, "before": asdict(before), "after": asdict(after), "kind": "table"})
    for options in images:
        key = find_node(nodes, options["node_id"], "image").node_id
        before = image_styles.get(key, flow.image)
        after = replace(before, height_mm=options["height_mm"])
        image_styles[key] = after
        details.append({"node_id": key, "before": asdict(before), "after": asdict(after), "kind": "image"})
    old_atoms = loaded.session.atom_ids
    for start, end, text in reversed(changes):
        if loaded.session.source[start:end] != text:
            loaded.session.apply(start, end, text)
    edited = parse_project(loaded) if changes else document
    new_nodes = document_nodes(edited) if changes else nodes
    flow = replace(flow, table_overrides=remap_overrides(table_styles.items(), nodes, new_nodes, changes),
                   image_overrides=remap_overrides(image_styles.items(), nodes, new_nodes, changes))
    if changes:
        flow, import_issues = import_local_images(edited, flow, workspace.root)
    else:
        import_issues = ()
    resolver = loaded.resolver
    if changes:
        preserve_text_choices(resolver, document, edited, old_atoms, loaded.session.atom_ids)
    if font:
        selected = project_font(workspace, font)
        identity = release_identity(selected.identity)
        if identity is None or identity != resolver.font_identity:
            raise ValueError("补入新字时需提供与原项目冻结身份一致的字体包。")
        needed = {o.text for o in edited.occurrences if o.text not in resolver.pools}
        resolver = AssetResolver(embedded=(*[g for pool in resolver.pools.values() for g in pool],
                                          *selected.glyphs(needed)), builtin_numbers=True, seed=resolver.seed,
                                 selections=resolver.selections.values(), font_identity=identity)
    snapshot = layout_project(loaded, edited, flow, resolver)
    result = {**layout_report(edited, snapshot, resolver, import_issues), "original_sha256": loaded.file_hash,
              "source_edits": len(changes), "layout_edits": details}
    if not snapshot.exportable or import_issues:
        return {**result, "status": "blocked", "next_step": "查看阻塞项，再针对该对象重试。"}
    digest = save_package(target, loaded.session, resolver, loaded.page, loaded.style,
                          optimize=loaded.optimize, flow=flow, reviews=loaded.reviews)
    return {**result, "status": "project_edited", "project": str(target), "project_sha256": digest}


def preview_page(snapshot, index, crop=None):
    profile = snapshot.page_profile
    dpi = min(124, 1600 * 25.4 / max(profile.width_mm, profile.height_mm))
    image = page_png(snapshot, index, dpi=dpi, debug=not snapshot.exportable, reference_notice=False)
    if not crop:
        return image
    left, top, right, bottom = crop
    if not (0 <= left < right <= profile.width_mm and 0 <= top < bottom <= profile.height_mm):
        image.close()
        raise ValueError("局部预览范围须位于页面内。")
    sx, sy = image.width / profile.width_mm, image.height / profile.height_mm
    cropped = image.crop((int(left * sx), int(top * sy), min(image.width, int(right * sx + .999)),
                          min(image.height, int(bottom * sy + .999))))
    image.close()
    return cropped


def preview_project(workspace, project, pages, crop_mm=None, compare_to=None):
    loaded = load_package(workspace.input(project, {".inkdoc"}))
    document = parse_project(loaded)
    snapshot = layout_project(loaded, document)
    values = {}
    for node in document.nodes:
        if node.kind == "named_field":
            key = dict(node.attributes)["field_id"]
            values[key] = "\n".join(document.source[node.span.start:node.span.end].splitlines()[1:-1])[:300]
    if len(set(pages)) != len(pages) or max(pages) > len(snapshot.pages):
        raise ValueError("请指定页面范围内互不重复的页码。")
    reference = None
    if compare_to:
        older = load_package(workspace.input(compare_to, {".inkdoc"}))
        reference = layout_project(older, parse_project(older))
    results, attachments = [], []
    for number in pages:
        page = snapshot.pages[number - 1]
        details = {"page": number, "layout": page.source_layout,
                   "fields": field_frames(loaded.flow.template, number - 1, values),
                   "preview_attachment": len(attachments) + 1}
        with preview_page(snapshot, number - 1, crop_mm) as current:
            attachments.append(image_result(current))
            if reference and number <= len(reference.pages):
                with preview_page(reference, number - 1, crop_mm) as baseline:
                    details["comparison_attachment"] = len(attachments) + 1
                    details["changed_pixels"] = (baseline.size != current.size or
                                                 bool(ImageChops.difference(current, baseline).getbbox()))
                    attachments.append(image_result(baseline))
        results.append(details)
    return ({"status": "previewed", "project_sha256": loaded.file_hash, "pages": results,
             "crop_mm": crop_mm, "has_blocking_issues": not snapshot.exportable,
             "layout_report": layout_report(document, snapshot, loaded.resolver)}, attachments)
