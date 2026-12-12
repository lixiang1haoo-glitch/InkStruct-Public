"""Measured image geometry for the local template authoring tools."""

from __future__ import annotations

import base64
from hashlib import sha256
import io
import json
import math
import re

import numpy as np
from PIL import ImageDraw

from .document.flow_template import FlowTemplate, NamedField, PageLayout, TextFrame
from .document.template import Region
from .document.template_authoring import (
    decode_reference_image,
    geometry_preview,
    pack_reference_image,
    read_image_bytes,
    template_json,
)
from .mcp_template_calibration import FULL_IMAGE, detect_paper_box, resolve_calibration
from .mcp_template_fields import field_candidates, field_detail, label_key, match_fields


def box_percent(box):
    if (len(box) != 4 or any(not math.isfinite(v) or not 0 <= v <= 100 for v in box)
            or box[0] >= box[2] or box[1] >= box[3]):
        raise ValueError("框坐标须为图像百分比 [左, 上, 右, 下]，且右、下大于左、上。")
    return tuple(box)


def pixels_for(box, size):
    width, height = size
    return tuple(round(value * scale / 100) for value, scale in zip(box, (width, height, width, height)))


def peaks(counts, minimum):
    rows = np.flatnonzero(counts >= minimum)
    groups = np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1)
    return [round(float(np.median(group[counts[group] == counts[group].max()]))) for group in groups if len(group)]


def detect_table(image):
    """Suggest a large ruled table on a flat page; coordinates remain editable."""
    gray = image.convert("L")
    gray.thumbnail((1200, 1200))
    dark = np.asarray(gray) < 160
    h, w = dark.shape
    # Include adjacent pixels to tolerate small scan skew without joining cells.
    horizontal = dark[1:-1] | dark[:-2] | dark[2:]
    rows = [i + 1 for i in peaks(horizontal.sum(axis=1), w * .55)]
    if len(rows) < 3 or rows[-1] - rows[0] < .25 * h:
        return None
    top, bottom = rows[0], rows[-1]
    band = dark[top:bottom, :]
    vertical = np.logical_or.reduce([band[:, offset:offset + w - 4] for offset in range(5)])
    columns = [i + 2 for i in peaks(vertical.sum(axis=0), (bottom - top) * .60)]
    if len(columns) < 4 or columns[-1] - columns[0] < .50 * w:
        return None
    return {
        "outer_box_pct": [round(100 * value / n, 2)
                          for value, n in zip((columns[0], top, columns[-1], bottom), (w, h, w, h))],
        "column_edges_x_pct": [round(100 * value / w, 2) for value in columns],
        "row_edges_y_pct": [round(100 * value / h, 2) for value in rows],
        "requires_visual_check": True,
    }


def refine_reference_box(image, estimate):
    """Match a suggested measured rectangle to four nearby printed lines."""
    gray = image.convert("L")
    gray.thumbnail((1800, 1800))
    dark = np.asarray(gray) < 185
    left, top, right, bottom = pixels_for(estimate, gray.size)
    width, height = gray.size

    def match(mask, low, high, first, last):
        span = high - low
        if span < 12 or last - first < 12:
            return None
        radius = max(1, min(round(mask.shape[0] * .012), span // 4))
        inset = max(1, (last - first) // 10)
        positions = []
        for edge in (low, high):
            start = max(0, edge - radius)
            stop = min(mask.shape[0], edge + radius + 1)
            band = mask[start:stop, first + inset:last - inset]
            candidates = peaks(band.sum(axis=1), band.shape[1] * .84)
            if len(candidates) != 1:
                return None
            positions.append(start + candidates[0])
        return positions

    horizontal = match(dark, top, bottom, left, right)
    vertical = match(dark.T, left, right, top, bottom)
    if horizontal and vertical:
        return tuple(round(100 * value / extent, 3) for value, extent in
                     zip((vertical[0], horizontal[0], vertical[1], horizontal[1]), (width, height, width, height)))
    return estimate


def ink_bands(image, minimum_row_fraction=.026):
    """Locate occupied horizontal bands and gaps on a flat printed form."""
    gray = image.convert("L")
    gray.thumbnail((1000, 1000))
    ink = np.asarray(gray) < 155
    h, w = ink.shape
    rows = np.flatnonzero(ink.sum(axis=1) >= max(3, w * minimum_row_fraction))
    bands = []
    for group in np.split(rows, np.flatnonzero(np.diff(rows) > 3) + 1):
        if not len(group):
            continue
        y, b = int(group[0]), int(group[-1]) + 1
        if b - y < 2:
            continue
        columns = np.flatnonzero(ink[y:b].any(axis=0))
        segments = [[round(100 * span[0] / w, 1), round(100 * (span[-1] + 1) / w, 1)]
                    for span in np.split(columns, np.flatnonzero(np.diff(columns) > max(3, w * .014)) + 1)
                    if len(span) >= 3]
        if segments:
            bands.append({"y_pct": [round(100 * y / h, 1), round(100 * b / h, 1)],
                          "x_segments_pct": segments})
    return bands[:40]


def image_result(image):
    image = image.convert("RGB")
    image.thumbnail((640, 900))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=79)
    return {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(out.getvalue()).decode("ascii")}


def cached_fields(workspace, image, table, raw):
    digest = sha256(raw).hexdigest()
    cache = workspace.template_field_cache
    if digest not in cache:
        if len(cache) >= 8:
            del cache[next(iter(cache))]
        cache[digest] = field_candidates(image, table, digest)
    return cache[digest]


def inspect_image(workspace, path, requested_labels=()):
    raw = read_image_bytes(path)
    image = decode_reference_image(raw)
    table = detect_table(image)
    fields = [dict(field, index=i) for i, field in enumerate(cached_fields(workspace, image, table, raw), 1)]
    matches = match_fields(fields, requested_labels)
    focus = list(dict.fromkeys(i for match in matches for i in match["field_indices"]))
    attachments = [image_result(image)]
    for i in (focus or list(range(1, len(fields)+1)))[:12]:
        field = fields[i-1]
        field["detail_content_index"] = len(attachments)+1
        attachments.append(image_result(field_detail(image, field, i)))
    data = {
        "status": "ok", "image": path.name, "pixel_size": list(image.size), "table": table,
        "printed_fields": fields, "requested_label_matches": matches,
        "field_evidence_note": ("印刷标签为本机 OCR 结果。局部图以橙框标标签，蓝框标填写区或其顶部；"
                                "detail_content_index 是 MCP content 数组下标，整页图在下标 1。"
                                "请先核对标签、填写区及作用范围，再传用该图的 candidate_id。"
                                "无框的标签只有印刷证据或 parts 分区。没有可靠候选时可查整页图。"),
        "detected_paper_box_pct": detect_paper_box(image),
        "paper_edge_note": "未找到有对比的四边时，图像的白边不代表实体纸边。整页电子导出或已确认的无裁边扫描可用 full_sheet。",
        "printed_ink_bands": ink_bands(image),
        "printed_ink_bands_note": "y_pct 为印刷行带的上下界，x_segments_pct 是该行的印刷片段。优先用它们将填写区放在空白处。",
        "coordinates": "百分比坐标从整张图片左上角起算，范围 0–100。",
        "physical_size": "原始图片的像素尺寸和自动识别的表框不等于实物纸张尺寸。",
    }
    return data, attachments


def layout_frames(page, detected, candidates=()):
    known = {field["candidate_id"]: field for item in candidates
             for field in (item, *item.get("parts", ())) if "candidate_id" in field}
    frames = [dict(frame) for frame in page.get("frames", ())]
    used_candidates = set()
    for frame in frames:
        candidate_id = frame.get("candidate_id")
        if candidate_id is None:
            if "label" not in frame or "box_pct" not in frame:
                raise ValueError("手工填写区须提供 label 和 box_pct。")
            continue
        candidate = known.get(candidate_id)
        if not candidate:
            raise ValueError("找不到这个图像的填写区候选，请重新检查图片。")
        if candidate_id in used_candidates or "box_pct" in frame:
            raise ValueError("每个候选只可使用一次，并由候选提供填写区坐标。")
        if "label" in frame and label_key(frame["label"]) != label_key(candidate["label"]):
            raise ValueError(f"填写区名称与印刷标签「{candidate['label']}」不符。请核对候选。")
        used_candidates.add(candidate_id)
        frame["label"] = candidate["label"]
        frame["box_pct"] = candidate["box_pct"]
    auto = page.get("table_columns", ())
    if auto:
        if not detected:
            raise ValueError(f"{page['id']} 未识别到表格，请用 frames 指定填写区的百分比坐标。")
        columns = detected["column_edges_x_pct"]
        rows = detected["row_edges_y_pct"]
        used = set()
        for definition in auto:
            column = definition["column"]
            if column < 1 or column >= len(columns) or column in used:
                raise ValueError(f"{page['id']} 的表格列号无效或重复。")
            used.add(column)
            x, r = columns[column - 1:column + 1]
            y, b = rows[1], rows[-1]
            dx = min(.7, (r - x) / 10)
            frames.append({"id": definition["id"], "label": definition["label"],
                           "box_pct": [x + dx, y + .6, r - dx, b - .6]})
    ids = set()
    for frame in frames:
        if frame["id"] in ids:
            raise ValueError(f"{page['id']} 的填写区 ID 重复。")
        ids.add(frame["id"])
        box_percent(frame["box_pct"])
    return frames


def ensure_inside(box, parent, page_id):
    if box[0] < parent[0] or box[1] < parent[1] or box[2] > parent[2] or box[3] > parent[3]:
        raise ValueError(f"{page_id} 的填写区或表框越出指定纸边，请检查坐标。")


def review_frames(image, frames):
    reviews = []
    for frame in frames:
        if frame.get("allow_printed_ink"):
            continue
        left, top, right, bottom = frame["box_pct"]
        for band in ink_bands(image.crop(pixels_for(frame["box_pct"], image.size)), .065):
            y, b = band["y_pct"]
            reviews.append({"field": frame["id"], "label": frame["label"],
                            "ink_y_pct": [round(top + (bottom - top) * y / 100, 2),
                                          round(top + (bottom - top) * b / 100, 2)],
                            "frame_box_pct": [left, top, right, bottom]})
            break
    return reviews


def drawing_preview(image, frames, paper, table, overlapping):
    preview = image.convert("RGB")
    preview.thumbnail((820, 1100))
    draw = ImageDraw.Draw(preview)
    if paper:
        draw.rectangle(pixels_for(paper, preview.size), outline="#f59e0b", width=3)
    if table:
        draw.rectangle(pixels_for(table, preview.size), outline="#16a34a", width=2)
    for number, frame in enumerate(frames, 1):
        box = pixels_for(frame["box_pct"], preview.size)
        draw.rectangle(box, outline="#dc2626" if frame["id"] in overlapping else "#2859e6", width=2)
        draw.text((box[0] + 3, box[1] + 3), str(number), fill="#1e40af")
    return preview


def build_template(name, pages, summary, start_pages, loop_pages, sheet_size_mm):
    width, height = sheet_size_mm
    layouts, fields = [], {}
    for (page, image, frames, _), row in zip(pages, summary):
        paper = row["paper_box_pct"]
        left, top, right, bottom = paper
        x_scale, y_scale = width / (right - left), height / (bottom - top)
        text_frames = []
        for i, frame in enumerate(frames, 1):
            x, y, r, b = box_percent(frame["box_pct"])
            ensure_inside((x, y, r, b), paper, page["id"])
            role = frame.get("role", "field")
            field_id = frame["id"] if role == "field" else ""
            if field_id:
                field = NamedField(field_id, frame["label"])
                existing = fields.setdefault(field_id, field)
                if existing != field:
                    raise ValueError(f"字段 {field_id} 在不同版式中的名称不一致。")
            region = Region(frame["id"], (x - left) * x_scale, (y - top) * y_scale,
                            (r - x) * x_scale, (b - y) * y_scale)
            text_frames.append(TextFrame(frame["id"], frame["label"], region, role, i, field_id))
        crop = image.crop(pixels_for(paper, image.size))
        layouts.append(PageLayout(page["id"], page["label"], tuple(text_frames),
                                  background=pack_reference_image(crop)))
    return FlowTemplate(name=name, kind="custom", width_mm=width, height_mm=height,
                        layouts=tuple(layouts), start_pages=tuple(start_pages), loop_pages=tuple(loop_pages),
                        fields=tuple(fields.values()), mode="preprinted", calibration="user-measured")


def create_template(workspace, name, pages, start_pages, loop_pages, output_name, sheet_size_mm=None,
                    preview_only=False):
    ids = [page["id"] for page in pages]
    if len(ids) != len(set(ids)) or set((*start_pages, *loop_pages)) != set(ids):
        raise ValueError("每张图片须有唯一版式 ID，起始序列和循环序列须引用全部版式。")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", output_name):
        raise ValueError("输出名称请使用英文字母、数字、下划线或连字符。")
    output = workspace.output(output_name)
    pages_data = []
    summary = []
    for page in pages:
        image_path = workspace.input(page["image"], {".jpg", ".jpeg", ".png"})
        raw = read_image_bytes(image_path)
        image = decode_reference_image(raw)
        detected = detect_table(image)
        table = (box_percent(page["table_box_pct"]) if "table_box_pct" in page
                 else tuple(detected["outer_box_pct"]) if detected else None)
        candidates = (cached_fields(workspace, image, detected, raw)
                      if any("candidate_id" in frame for frame in page.get("frames", ())) else ())
        frames = layout_frames(page, detected, candidates)
        reference = page.get("reference")
        if reference and page.get("table_mm"):
            raise ValueError(f"{page['id']} 请用 reference 或 table_mm 提供一组对应这个版式的实测区域。")
        if reference:
            estimate = box_percent(reference["box_pct"])
            matched = refine_reference_box(image, estimate)
            reference = {**reference, "box_pct": matched}
            if matched != estimate:
                reference["estimated_box_pct"] = estimate
        elif page.get("table_mm"):
            reference = {"label": "表格外框", "size_mm": page["table_mm"], "box_pct": table}
        if "paper_box_pct" in page:
            paper, edge_source = box_percent(page["paper_box_pct"]), "specified"
        elif page.get("full_sheet"):
            paper, edge_source = FULL_IMAGE, "full_sheet"
        elif page.get("full_sheet") is False:
            paper, edge_source = None, "known_cropped"
        else:
            paper = detect_paper_box(image)
            edge_source = "detected" if paper else "unknown"
        reviews = review_frames(image, frames)
        pages_data.append((page, image, frames, table))
        summary.append({"layout": page["id"], "label": page["label"], "source_image": page["image"],
                        "table_box_pct": table, "measured_table_mm": page.get("table_mm"),
                        "paper_box_pct": paper, "paper_edges_source": edge_source, "reference": reference,
                        "frames": frames, "review_printed_ink": reviews})

    size, missing, question = resolve_calibration(summary, sheet_size_mm)
    review_needed = any(row["review_printed_ink"] for row in summary)
    template = (None if preview_only or missing or review_needed
                else build_template(name, pages_data, summary, start_pages, loop_pages, size))
    output.mkdir(exist_ok=False)
    for row, (page, image, frames, table) in zip(summary, pages_data):
        preview = output / f"{page['id']}-preview.png"
        overlapping = {item["field"] for item in row["review_printed_ink"]}
        reference = row["reference"]
        landmark = (reference and reference["box_pct"]) or table
        drawing_preview(image, frames, row["paper_box_pct"], landmark, overlapping).save(preview)
        row["preview"] = str(preview)
        if template:
            svg = output / f"{page['id']}-geometry.svg"
            svg.write_text(geometry_preview(template, page["id"]), encoding="utf-8")
    if preview_only:
        status = "needs_review" if review_needed else "preview_ready"
    else:
        status = "needs_input" if missing else "needs_review" if review_needed else "template_created"
    result = {
        "status": status,
        "frame_review_count": sum(len(row["review_printed_ink"]) for row in summary),
        "missing": missing,
        "start_pages": start_pages,
        "loop_pages": loop_pages,
        "sequence_example": [*start_pages, *loop_pages, *loop_pages],
        "layouts": summary,
        "sheet_size_mm": size,
        "sheet_size_source": ("measured_paper" if sheet_size_mm else "measured_reference") if size else None,
        "preview_legend": "蓝框为填写区，绿框为实测参照或检测表框，橙框为纸边，红框需要调整。",
    }
    if question and not preview_only:
        result["next_question"] = question
    if template:
        target = output / "template.json"
        target.write_text(template_json(template), encoding="utf-8")
        result["template"] = str(target)
    else:
        result["preview_only"] = True
        if preview_only:
            result["guidance"] = "这是供核对填写区和页序的预览。正式制作时再处理毫米标定。"
        elif any(item["field"] == "calibration_conflict" for item in missing):
            result["guidance"] = ("现有 PNG 是几何草稿。请保留每页的原始实测值，交付草稿并只问 next_question。"
                                  "等用户核对后再重试，不能删去有冲突的实测值或任选一页作为统一比例。")
        elif missing:
            result["guidance"] = ("现有 PNG 是几何草稿。可先自行修正红框。对用户只问 next_question，"
                                  "不附加测量要求。纸张宽高无法代替缺失的实体纸边。"
                                  "若纸边状态未知，保持未知。条件尺寸或白边不对称不能证明图像已裁切。"
                                  "没有新增事实时，不通过更换纸边或裁切参数重试。")
        else:
            result["guidance"] = "现有 PNG 是几何草稿。根据 review_printed_ink 修正压到预印内容的红框后重试。"
    receipt = output / ("template-report.json" if template else "draft.json")
    result["report"] = str(receipt)
    receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
