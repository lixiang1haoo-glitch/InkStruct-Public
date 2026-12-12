"""Resolve flat preprinted page geometry using observed edges and measured sizes."""

from statistics import median

import numpy as np


FULL_IMAGE = (0, 0, 100, 100)


def detect_paper_box(image):
    """Find an inset light rectangle against a consistently darker background."""
    gray = image.convert("L")
    gray.thumbnail((600, 600))
    light = np.asarray(gray) > 185
    ys = np.flatnonzero(light.mean(axis=1) >= .42)
    xs = np.flatnonzero(light.mean(axis=0) >= .42)
    height, width = light.shape
    if len(xs) < width * .5 or len(ys) < height * .5:
        return None
    left, top, right, bottom = xs[0], ys[0], xs[-1] + 1, ys[-1] + 1
    if min(left, width - right, top, height - bottom) < 4:
        return None
    inside = light[top:bottom, left:right]
    if min(inside[:3].mean(), inside[-3:].mean(), inside[:, :3].mean(), inside[:, -3:].mean()) < .93:
        return None
    outside = (light[top-4:top, left:right], light[bottom:bottom+4, left:right],
               light[top:bottom, left-4:left], light[top:bottom, right:right+4])
    if max(strip.mean() for strip in outside) > .10:
        return None
    return tuple(round(100 * int(value) / extent, 3)
                 for value, extent in zip((left, top, right, bottom), (width, height, width, height)))


def spans(box):
    return box[2] - box[0], box[3] - box[1]


def contains(outer, inner):
    return (outer[0] <= inner[0] < inner[2] <= outer[2]
            and outer[1] <= inner[1] < inner[3] <= outer[3])


def rescale(size, source_box, target_box):
    return [measured * target / source
            for measured, source, target in zip(size, spans(source_box), spans(target_box))]


def sizes_disagree(measured, projected):
    return any(abs(a - b) > max(1.5, a * .015) for a, b in zip(measured, projected))


def rounded(values):
    return [round(value, 2) for value in values]


def resolve_calibration(rows, supplied_size):
    """Resolve one shared sheet size. Keep measured reference geometry in drafts."""
    candidates = []
    missing_edges = []
    unresolved_reference = []
    for row in rows:
        paper, reference = row["paper_box_pct"], row["reference"]
        if not paper:
            missing_edges.append(row)
        if not reference:
            continue
        box, measured = reference["box_pct"], reference["size_mm"]
        if not box:
            unresolved_reference.append(row)
            continue
        if paper and contains(paper, box):
            estimate = rescale(measured, box, paper)
            row["inferred_sheet_mm"] = rounded(estimate)
            if all(.1 <= extent <= 2000 for extent in estimate):
                candidates.append((row, estimate))
            else:
                unresolved_reference.append(row)
        elif not paper:
            # A cropped image is useful for a local draft, but its extent is not a paper edge.
            row["image_extent_if_full_mm"] = rounded(rescale(measured, box, FULL_IMAGE))
        else:
            unresolved_reference.append(row)
        for frame in row["frames"]:
            x, y, r, b = frame["box_pct"]
            sx, sy = (length / extent for length, extent in zip(measured, spans(box)))
            frame["box_mm_relative_to_reference"] = rounded(
                ((x - box[0]) * sx, (y - box[1]) * sy, (r - x) * sx, (b - y) * sy))

    def labels(group):
        return "、".join(row["label"] for row in group)

    missing = []
    if missing_edges:
        missing.append({"field": "paper_box_pct", "layouts": [row["layout"] for row in missing_edges],
                        "reason": "图像范围尚不能确定为实体纸边。"})
    if unresolved_reference:
        missing.append({"field": "reference_box_pct", "layouts": [row["layout"] for row in unresolved_reference],
                        "reason": "已有实测尺寸，尚不能将尺寸和纸内的有效外框对应。"})
    has_measurement = supplied_size or any(row["reference"] for row in rows)
    if not has_measurement:
        missing.append({"field": "physical_scale", "reason": "图像像素没有可验证的毫米比例。"})
    if missing_edges:
        unknown = [row for row in missing_edges if row["paper_edges_source"] == "unknown"]
        cropped = [row for row in missing_edges if row["paper_edges_source"] == "known_cropped"]
        question = ""
        if unknown:
            question = f"能确认「{labels(unknown)}」的图像四边就是实体纸边吗？"
            question += " 如有裁边，只需补对应页能看见四条纸边的平整图。"
        if cropped:
            question += f"请补「{labels(cropped)}」能看见四条实体纸边的平整图。"
        if not has_measurement:
            question += " 同时给一组实测尺寸即可，可以是整纸宽高，也可以是图中容易指认的矩形宽高。"
        return supplied_size, missing, question
    if unresolved_reference:
        return supplied_size, missing, f"能标出「{labels(unresolved_reference)}」中与已有实测宽高对应的外框四边吗？"
    if not has_measurement:
        return None, missing, "能提供一组实测宽高吗？量整张纸，或量图上容易指认的任意一个矩形都可以。"
    if supplied_size:
        shared = supplied_size
        conflicts = [row for row, _ in candidates if sizes_disagree(
            row["reference"]["size_mm"], rescale(shared, row["paper_box_pct"], row["reference"]["box_pct"]))]
    else:
        shared = rounded([median(axis) for axis in zip(*(size for _, size in candidates))])
        conflicts = [row for index, (row, size) in enumerate(candidates)
                     if any(sizes_disagree(size, other) for i, (_, other) in enumerate(candidates) if i != index)]
    if conflicts:
        details = "；".join(f"{row['label']} {row['inferred_sheet_mm'][0]:g} × "
                           f"{row['inferred_sheet_mm'][1]:g} mm" for row in conflicts)
        question = f"同一模板需要这些页用同一纸张尺寸，但按实测区域反推为 {details}。这几页的实体纸张宽高相同吗？"
        if supplied_size:
            question = f"实测纸张为 {shared[0]:g} × {shared[1]:g} mm，按区域反推为 {details}。能核对该页的实测外框是否标对了吗？"
        return supplied_size, [{"field": "calibration_conflict",
                                "layouts": [row["layout"] for row in conflicts], "reason": details}], question
    return shared, [], None
