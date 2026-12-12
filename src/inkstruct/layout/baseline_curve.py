"""Row-scale drift and shorter, correlated vertical motion for body handwriting."""
import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from random import Random
from statistics import fmean, median

from ..assets.glyph_provider import is_han
from ..document.cancellation import check_cancel
from ..document.schema import Diagnostic
from .flow_regions import RegionCursor, ordinary_body_bounds
from .han_variation import TEXT_KINDS


def line_seed(seed, first_occurrence_id):
    """Keep a row's phase stable when unrelated pages change."""
    return int.from_bytes(sha256(f"{seed}:{first_occurrence_id}".encode()).digest()[:8], "big")


def _smooth_noise(count, span, seed):
    rng = Random(seed)
    anchors = []
    pos = -span
    while pos < count + 2 * span:
        anchors.append((pos, rng.uniform(-1, 1)))
        pos += span * rng.uniform(.70, 1.30)
    result = []
    start = 0
    sigma = .44 * span
    for i in range(count):
        while start + 1 < len(anchors) and anchors[start][0] < i - 5 * sigma:
            start += 1
        total = weighted = 0
        for j in range(start, len(anchors)):
            x, value = anchors[j]
            if x > i + 5 * sigma:
                break
            weight = math.exp(-.5 * ((i - x) / sigma) ** 2)
            total += weight
            weighted += weight * value
        result.append(weighted / total)
    return result


def control_offset(points, x):
    """Interpolate smooth vertical corrections between neighbouring handles."""
    if not points:
        return 0.
    j = max(1, min(len(points) - 1, bisect_left(points, x, key=lambda p: p[0])))
    x0, y0 = points[j-1]
    x1, y1 = points[j]
    t = max(0., min(1., (x - x0) / (x1 - x0)))
    return y0 + (y1 - y0) * t*t*(3 - 2*t)


def local_profile(positions, curve, seed):
    """Local component including custom offsets, in fractions of ink height."""
    count = len(positions)
    values = [0.] * count
    if curve.amplitude and count >= 3:
        if curve.preset == "natural":
            samples = _smooth_noise(count, curve.span, seed)
        else:
            phase = Random(seed).uniform(0, math.tau)
            samples = [math.sin(i * math.tau / (2.5 * curve.span) + phase) for i in range(count)]
        center = fmean(positions)
        mean = fmean(samples)
        variance = sum((x - center) ** 2 for x in positions)
        slope = sum((x - center) * (v - mean) for x, v in zip(positions, samples)) / variance if variance else 0
        residual = [v - mean - slope * (x - center) for x, v in zip(positions, samples)]
        magnitude = math.sqrt(fmean(v*v for v in residual))
        if magnitude > 1e-9:
            values = [v * curve.amplitude / magnitude for v in residual]
    if curve.points:
        values = [v + control_offset(curve.points, pos) for v, pos in zip(values, positions)]
    return values


def requested_profile(positions, curve, seed, *, ruled, width_fraction=1.0):
    tilt = curve.ruled_tilt if ruled else curve.tilt
    sign = -1 if curve.direction == "up" or (curve.direction == "auto" and seed & 1) else 1
    return ([(x - .5) * tilt * sign * width_fraction for x in positions],
            local_profile(positions, curve, seed))


class _InkEdges:
    """Only edges near the requested vertical reach can limit the motion."""
    def __init__(self, boxes):
        self.tops = sorted((b[1], b[0], b[2]) for b in boxes)
        self.bottoms = sorted((b[3], b[0], b[2]) for b in boxes)

    def limit(self, box, motion):
        left, top, right, bottom = box
        if motion > 0:
            edges, edge = self.tops, bottom
            start = bisect_left(edges, (edge,))
            stop = bisect_right(edges, (edge + motion / .45, math.inf))
            candidates = range(start, stop)
        else:
            edges, edge = self.bottoms, top
            start = bisect_right(edges, (edge, math.inf)) - 1
            stop = bisect_left(edges, (edge + motion / .45,))
            candidates = range(start, stop-1, -1)
        for i in candidates:
            y, x0, x1 = edges[i]
            if x0 < right and x1 > left:
                return abs(y - edge) * .45
        return abs(motion)


def _fit_row(row, motions, height, bounds, grid, edges):
    top, bottom = bounds[1], bounds[3]
    offset = 0.
    if grid is not None:
        baseline = median(f.baseline_mm for f in row)
        step = min(grid.last - grid.first, max(0, round((baseline-grid.first)/grid.pitch)*grid.pitch)) if grid.pitch else 0.
        rail = grid.first + step
        if grid.cell_width:
            top, bottom = rail - grid.cell_height/2, rail + grid.cell_height/2
        else:
            bottom = min(bottom, rail + .46)
            offset = max(-height * .20, min(0., *(max(0., bottom-f.ink_bounds[3])-dy
                                                   for f, dy in zip(row, motions))))
    requested = [v + offset for v in motions]
    scale = 1.
    for f, delta in zip(row, requested):
        if not delta:
            continue
        room = max(0., bottom-f.ink_bounds[3] if delta > 0 else f.ink_bounds[1]-top)
        scale = min(scale, min(room, edges.limit(f.ink_bounds, delta)) / abs(delta))
    return [dy * scale for dy in requested]


def _row_shifts(page, regions, eligible, config, cancelled):
    groups = defaultdict(list)
    for f in page.fragments:
        if f.container_id or not f.asset_id or not f.ink_bounds or f.occurrence_id not in eligible:
            continue
        x = f.x_mm + f.advance_mm / 2
        for index, (bounds, grid) in enumerate(regions):
            left, top, right, bottom = bounds
            if left-1e-8 <= x <= right+1e-8 and top-1e-8 <= f.baseline_mm <= bottom+1e-8:
                groups[index, f.line_index].append(f)
                break
    shifts = {}
    curve = config.baseline_curve
    if curve.protect:
        boxes = [f.ink_bounds for f in page.fragments if f.ink_bounds]
        boxes.extend(image.bounds for image in page.images)
        edges = _InkEdges(boxes)
    for (index, _), row in groups.items():
        check_cancel(cancelled)
        bounds, grid = regions[index]
        row.sort(key=lambda f: f.x_mm + f.advance_mm/2)
        x = [f.x_mm + f.advance_mm/2 for f in row]
        width = x[-1] - x[0]
        positions = [(u - x[0])/width for u in x] if width > 0 else [.5] * len(x)
        seed = line_seed(config.seed, row[0].occurrence_id)
        drift, local = requested_profile(positions, curve, seed, ruled=grid is not None,
                                         width_fraction=min(1., width/(bounds[2]-bounds[0])))
        han = [f for f in row if is_han(f.text)]
        height = median(f.ink_bounds[3] - f.ink_bounds[1] for f in (han or row))
        motions = [(d + v)*height for d, v in zip(drift, local)]
        if curve.protect:
            motions = _fit_row(row, motions, height, bounds, grid, edges)
        shifts.update((f.occurrence_id, dy) for f, dy in zip(row, motions) if dy)
    return shifts


def apply_baseline_curve(snapshot, document, flow, *, cancelled=None):
    """Translate final ink once; fields, tables, mathematics and decoration stay fixed."""
    config = flow.han_variation
    if not config.enabled or config.baseline_curve is None:
        return snapshot
    eligible = {o.occurrence_id for root in document.nodes for node in root.walk()
                if node.kind in TEXT_KINDS for o in node.occurrences}
    profile = snapshot.page_profile
    diagnostics = list(snapshot.diagnostics)
    pages = []
    cursor = RegionCursor(flow.template, flow.body_margins) if flow.named_fields else None
    for page in snapshot.pages:
        check_cancel(cancelled)
        if cursor:
            cursor.page_index = page.index
            regions = []
            for i in range(len(cursor.frames[flow.template.layout(page.index).layout_id])):
                cursor.frame_index = i
                regions.append((cursor.bounds(), cursor.grid))
        else:
            regions = [(ordinary_body_bounds(flow.template, profile, page.index, flow.body_margins, 0), None)]
        shifts = _row_shifts(page, regions, eligible, config, cancelled)
        if not shifts:
            pages.append(page)
            continue
        fragments = []
        for f in page.fragments:
            dy = shifts.get(f.occurrence_id)
            if dy is not None:
                left, top, right, bottom = f.ink_bounds
                if (top + dy < -1e-8 and top >= -1e-8) or (bottom + dy > profile.height_mm+1e-8 and bottom <= profile.height_mm+1e-8):
                    diagnostics.append(Diagnostic("ink-overflow", "自然书写后的笔迹超出纸张，请调整起伏幅度。", f.span))
                f = replace(f, baseline_mm=f.baseline_mm+dy, ink_bounds=(left, top+dy, right, bottom+dy))
            fragments.append(f)
        operations = tuple(replace(op, points=tuple((x, y+dy) for x, y in op.points))
                           if (dy := shifts.get(op.occurrence_id)) is not None else op for op in page.paint_ops)
        pages.append(replace(page, fragments=tuple(fragments), paint_ops=operations))
    return replace(snapshot, pages=tuple(pages), diagnostics=tuple(diagnostics))
