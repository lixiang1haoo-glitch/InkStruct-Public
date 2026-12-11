"""Validate extension results at the host boundary before they reach the application."""

from base64 import b64decode
from dataclasses import asdict
import json
import re
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..assets.glyph_provider import GlyphMetrics
from ..document.plugin_effect import PluginEffect, point_list, strokes_fit
from ..fonts import core


def checked(value, required=(), optional=()):
    if (not isinstance(value, dict) or not set(required) <= value.keys()
            or value.keys() - set(required) - set(optional)):
        raise ValueError("插件返回的字段不符合接口。")
    return value


def plain(value, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("插件返回的文字为空或超出长度限制。")
    value.encode("utf-8")
    return value


def layout_effect(plugin, hook, payload, output, evidence):
    provenance = json.dumps(evidence, ensure_ascii=False, allow_nan=False)
    if hook == "layout.paginate":
        checked(output, optional=("page_break_before", "keep_with_next"))
        fields = {key: output.get(key, []) for key in ("page_break_before", "keep_with_next")}
        valid = {block["id"] for block in payload["blocks"]}
        if any(not isinstance(ids, list) or any(not isinstance(key, str) or key not in valid for key in ids)
               for ids in fields.values()):
            raise ValueError("插件指定了本次排版中不存在的内容块。")
        return PluginEffect(plugin.plugin_id, provenance, **fields)
    checked(output, ("strokes",), ("width_mm",))
    result = PluginEffect(plugin.plugin_id, provenance, page=payload["page"], strokes=output["strokes"],
                          width_mm=output.get("width_mm", .3))
    if not strokes_fit(result.strokes, payload["regions_mm"], result.width_mm):
        raise ValueError("插件的装饰笔迹超出本页可写范围。")
    return result


def generated_font(plugin, payload, output, evidence):
    checked(output, ("candidates",))
    candidates = output["candidates"]
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 512:
        raise ValueError("插件须返回 1–512 份字形候选。")
    requested = set(payload["characters"])
    font_id = uuid5(NAMESPACE_URL, "inkstruct-plugin:" + plugin.plugin_id)
    records, all_metrics, all_sources, members = [], {}, {}, {}
    for value in candidates:
        checked(value, ("character", "strokes"), ("advance", "letter_style"))
        char, strokes = value["character"], value["strokes"]
        if not isinstance(char, str) or char not in requested or not isinstance(strokes, list) or not 1 <= len(strokes) <= 128:
            raise ValueError("插件返回了未请求的字符或无效笔画。")
        letter = value.get("letter_style", "unspecified" if core.latin(char) else "not_applicable")
        valid_styles = {"unspecified", "upright", "italic"} if core.latin(char) else {"not_applicable"}
        if letter not in valid_styles:
            raise ValueError("插件返回的拉丁字形分类无效。")
        metrics = asdict(GlyphMetrics(advance=value.get("advance", 1.0)))
        trajectory = {"schema_version": "inkfont_trajectory_v1", "character": char,
                      "coordinate_space": "em-y-down-baseline-0.88", "strokes": [
            {"order": i, "stroke_ref": f"stroke-{i}",
             "points": [{"x": x, "y": y} for x, y in point_list(line, extent=10)],
             "dynamic_origin": dict.fromkeys(("pressure", "time", "pen_state"), "absent")}
            for i, line in enumerate(strokes, 1)]}
        hashes = core.trajectory_hashes(trajectory)
        cid = str(uuid5(font_id, core.semantic_hash([hashes, metrics, letter, evidence])))
        if cid in all_metrics:
            continue
        filename = f"glyphs/{hashes['trajectory_hash']}.json"
        summary = {"source_kind": "generated", "author_source_status": "unknown", "protocol_status": "valid",
                   "review_status": "unreviewed", "author_strokes": [], "reference_strokes": [],
                   "unknown_strokes": list(range(1, len(strokes) + 1)), "gaps": [],
                   "generator": {"plugin_id": evidence["plugin_id"], "version": evidence["version"]},
                   "plugin_invocation": evidence}
        record = {"candidate_id": cid, "character": char, "file": filename, **hashes,
                  "metrics_id": core.semantic_hash(metrics), "source_summary_hash": core.semantic_hash(summary),
                  "letter_style": letter, "style_evidence": "unknown",
                  "enabled": True, "priority": 0}
        core.validate_candidate(record, trajectory, metrics, summary)
        records.append(record)
        all_metrics[cid], all_sources[cid], members[filename] = metrics, summary, core.encoded(trajectory)
    records.sort(key=lambda record: (record["character"], record["letter_style"], record["candidate_id"]))
    members.update({
        "index.json": core.encoded({"selection_policy": "style-priority-uniform-v1", "candidates": records}),
        "metrics.json": core.encoded(all_metrics), "provenance.json": core.encoded(all_sources),
        "license.txt": "使用和分享字体前，请核对插件及输入样本的授权范围。\n".encode(),
    })
    manifest = {
        "format": core.FORMAT, "format_version": core.VERSION, "package_kind": "user", "font_id": str(font_id),
        "release_id": str(uuid5(font_id, core.semantic_hash(records))), "package_id": str(uuid4()),
        "font_version": plugin.version, "name": f"{plugin.name} · 字形候选", "writer_alias": plugin.plugin_id,
        "required_features": core.FEATURES, "derived_from_package": None, "adapter": "inkstruct-plugin-v1",
    }
    return records, members, manifest


def output_file(output):
    checked(output, ("extension", "base64"))
    extension = output["extension"]
    if not isinstance(extension, str) or not re.fullmatch(r"[a-z0-9]{1,12}", extension):
        raise ValueError("插件返回的文件扩展名无效。")
    if extension not in {"txt", "md", "json", "csv", "svg", "pdf", "png", "bin"}:
        raise ValueError("此接口只支持预览中列出的数据格式。")
    raw = b64decode(plain(output["base64"], 900_000), validate=True)
    return extension, raw


def panel_content(output):
    checked(output, ("title", "sections"), ("drawing",))
    title = plain(output["title"], 100)
    sections = output["sections"]
    if not isinstance(sections, list) or len(sections) > 32 or not (sections or "drawing" in output):
        raise ValueError("插件面板需要显示文字或图形。")
    lines = []
    for item in sections:
        checked(item, ("label", "text"))
        lines.append(plain(item["label"], 120) + "\n" + plain(item["text"], 3000))
    drawing = None
    if "drawing" in output:
        raw = checked(output["drawing"], ("size", "paths"))
        size = point_list([raw["size"]], limit=1)[0]
        paths = raw["paths"]
        if not all(1 <= coordinate <= 2000 for coordinate in size) or not isinstance(paths, list) or not 1 <= len(paths) <= 256:
            raise ValueError("插件面板的画布尺寸或笔迹数量无效。")
        paths = tuple(point_list(line, limit=256) for line in paths)
        if any(not (0 <= x <= size[0] and 0 <= y <= size[1]) for line in paths for x, y in line):
            raise ValueError("插件面板的笔迹超出画布。")
        drawing = size, paths
    return title, "\n\n".join(lines), drawing
