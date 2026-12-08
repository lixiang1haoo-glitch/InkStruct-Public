"""Fit raster-derived paths while preserving corners and contacts in drawing millimetres."""

import itertools
import math
import re
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from ..document.svg_geometry import IDENTITY, MAX_POINTS, Flattener

GAP_LOCK = 0.105
SAMPLE_STEP = 0.12
MAX_CHANGE = 0.19


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def cells(a, b, pad=0.0):
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    return itertools.product(
        range(math.floor(x0 - pad), math.floor(x1 + pad) + 1),
        range(math.floor(y0 - pad), math.floor(y1 + pad) + 1),
    )


def pair_candidates(paths, pad):
    grid = defaultdict(list)
    for si, path in enumerate(paths):
        for i, (a, b) in enumerate(itertools.pairwise(path)):
            keys = tuple(cells(a, b, pad))
            prior = set().union(*(grid.get(key, ()) for key in keys))
            for sj, j in prior:
                if si == sj and (
                    i - j == 1
                    or (j == 0 and i == len(path) - 2 and np.array_equal(path[0], path[-1]))
                ):
                    continue
                yield sj, j, paths[sj][j], paths[sj][j + 1], si, i, a, b
            for key in keys:
                grid[key].append((si, i))


def intersection(a, b, c, d):
    r, s = b - a, d - c
    det = cross(r, s)
    if abs(det) < 1e-10:
        return None
    delta = c - a
    t, u = cross(delta, s) / det, cross(delta, r) / det
    if -1e-7 <= t <= 1 + 1e-7 and -1e-7 <= u <= 1 + 1e-7:
        return float(np.clip(t, 0, 1)), float(np.clip(u, 0, 1)), a + t * r
    return None


def contacts(paths, anchors=None, *, check_cancel):
    result = defaultdict(set)
    for index, (si, i, a, b, sj, j, c, d) in enumerate(
        pair_candidates(paths, GAP_LOCK if anchors is not None else 0.0)
    ):
        if index % 4096 == 0:
            check_cancel()
        found = intersection(a, b, c, d)
        if found is not None:
            t, u, point = found
            point = tuple(np.round(point, 5))
            result[(si, sj)].add(point)
            if anchors is not None:
                anchors[si][i].append((t, point))
                anchors[sj][j].append((u, point))
        if anchors is None or si == sj:
            continue
        # Protect T endpoints which almost touch another stroke; their original gap stays.
        for src, k, p, t, dst, l, v, w in (
            (si, i, a, 0, sj, j, c, d),
            (si, i, b, 1, sj, j, c, d),
            (sj, j, c, 0, si, i, a, b),
            (sj, j, d, 1, si, i, a, b),
        ):
            vertex = k + t
            if vertex not in (0, len(paths[src]) - 1):
                continue
            direction = w - v
            length_squared = direction @ direction
            if not length_squared:
                continue
            u = float(np.clip((p - v) @ direction / length_squared, 0, 1))
            closest = v + u * direction
            if np.linalg.norm(p - closest) <= GAP_LOCK:
                # For a near-touch, leave a small untouched neighborhood on the through stroke.
                original_length = np.linalg.norm(direction)
                for s in (
                    max(0.0, u - 0.18 / original_length),
                    u,
                    min(1.0, u + 0.18 / original_length),
                ):
                    q = tuple(np.round(v + s * direction, 5))
                    anchors[dst][l].append((s, q))
    return result


def augment(path, pins):
    points = [path[0]]
    locked = {0}
    for i, (a, b) in enumerate(itertools.pairwise(path)):
        for t, point in sorted(pins.get(i, [])):
            point = tuple(np.round(point, 3))
            if t <= 1e-6 or math.dist(point, a) <= 0.0011:
                locked.add(len(points) - 1)
            elif t >= 1 - 1e-6 or math.dist(point, b) <= 0.0011:
                continue
            elif t < 1 - 1e-6:
                if math.dist(points[-1], point) > 0.0011:
                    points.append(point)
                locked.add(len(points) - 1)
        points.append(b)
        if any(t >= 1 - 1e-6 or math.dist(np.round(p, 3), b) <= 0.0011 for t, p in pins.get(i, [])):
            locked.add(len(points) - 1)
    locked.add(len(points) - 1)
    return np.asarray(points, float), locked


def cumulative(points):
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]


def interpolate(points, at, samples):
    return np.column_stack([np.interp(samples, at, points[:, i]) for i in (0, 1)])


def corners(points, at):
    total = at[-1]
    scores = np.zeros(len(points))
    for window in (0.42, 0.85):
        left = points - interpolate(points, at, np.maximum(0.0, at - window))
        right = interpolate(points, at, np.minimum(total, at + window)) - points
        norms = np.linalg.norm(left, axis=1) * np.linalg.norm(right, axis=1)
        cos = np.sum(left * right, axis=1) / np.maximum(norms, 1e-12)
        score = np.rad2deg(np.arccos(np.clip(cos, -1, 1)))
        score[(at < 0.30) | (at > total - 0.30) | (norms < 0.04)] = 0
        scores = score if window == 0.42 else np.minimum(scores, score)
    selected = []
    for i in np.argsort(-scores):
        if scores[i] < 29.0:
            break
        if all(abs(at[i] - at[j]) >= 0.43 for j in selected):
            selected.append(int(i))
    return set(selected)


def path_distance(samples, line):
    # Keep the temporary distance matrix small for long, detailed strokes.
    block_size = max(1, 120_000 // max(1, len(line) - 1))
    return np.concatenate(
        [
            _distance_block(samples[i : i + block_size], line)
            for i in range(0, len(samples), block_size)
        ]
    )


def _distance_block(samples, line):
    a = line[:-1]
    edges = np.diff(line, axis=0)
    vec = samples[:, None, :] - a[None, :, :]
    t = np.clip(
        np.einsum("mni,ni->mn", vec, edges) / np.maximum(np.sum(edges**2, axis=1), 1e-12), 0, 1
    )
    return np.sqrt(np.min(np.sum((vec - t[:, :, None] * edges) ** 2, axis=2), axis=1))


def sampled(path):
    at = cumulative(path)
    return interpolate(
        path, at, np.linspace(0, at[-1], max(2, math.ceil(at[-1] / SAMPLE_STEP) + 1))
    )


def agreement(original, candidate):
    return float(
        max(
            path_distance(sampled(original), candidate).max(),
            path_distance(sampled(candidate), original).max(),
        )
    )


def fmt(point):
    return f"{point[0]:.5f},{point[1]:.5f}"


def cubic_fit(points, at, spacing):
    count = max(1, math.ceil(at[-1] / spacing))
    knots = np.linspace(0, at[-1], count + 1)
    samples = np.linspace(0.0, at[-1], max(7, math.ceil(at[-1] / 0.19) + 1))
    poly = interpolate(points, at, samples)
    controls = []
    for knot in knots:
        nearby = np.abs(samples - knot) <= 1.28
        t = samples[nearby] - knot
        weight = np.exp(-0.5 * (t / 0.46) ** 2) ** 0.5
        design = np.column_stack((np.ones(len(t)), t, t**2))
        coef = np.linalg.lstsq(
            design * weight[:, None], poly[nearby] * weight[:, None], rcond=None
        )[0]
        controls.append((coef[0], coef[1]))
    controls[0] = (points[0], controls[0][1])
    controls[-1] = (points[-1], controls[-1][1])
    output = []
    for (p0, v0), (p1, v1), step in zip(controls, controls[1:], np.diff(knots)):
        output.append(f"C{fmt(p0 + v0 * step / 3)} {fmt(p1 - v1 * step / 3)} {fmt(p1)}")
    return "".join(output)


def flatten(commands):
    flat = Flattener(0.05)
    flat.path(commands, IDENTITY)
    (points,) = flat.paths
    return np.asarray(points, float)


def near_straight(points):
    chord = points[-1] - points[0]
    length = np.linalg.norm(chord)
    if length < 1.20:
        return False
    deviation = path_distance(points, points[[0, -1]])
    projected = (points - points[0]) @ chord / length
    return (
        deviation.max() <= 0.19
        and np.sqrt(np.mean(deviation**2)) <= 0.105
        and np.min(np.diff(projected)) >= -0.11
    )


def fit_span(points, bounds):
    at = cumulative(points)
    base = "".join("L" + fmt(point) for point in points[1:])
    if len(points) < 4 or at[-1] < 1.40:
        return base, False
    if near_straight(points):
        target = points[[0, -1]]
        error = agreement(points, target)
        if error <= MAX_CHANGE:
            return "L" + fmt(points[-1]), True
    for spacing in (1.80, 1.12, 0.78):
        commands = cubic_fit(points, at, spacing)
        candidate = flatten("M" + fmt(points[0]) + commands)
        if (candidate < 0).any() or (candidate > bounds).any():
            continue
        error = agreement(points, candidate)
        if error <= MAX_CHANGE and len(candidate) <= len(points) + 2:
            return commands, True
    return base, False


def original_commands(path):
    return "M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in path)


def compact_linear_runs(commands, corners):
    """Remove redundant vertices on straight lines, including inserted junction samples."""

    def kept(line):
        if len(line) < 3:
            return line[1:]
        points = np.asarray(line, float)
        pins = {0, len(line) - 1} | {i for i, point in enumerate(line) if point in corners}
        cuts = sorted(pins)
        pending = list(itertools.pairwise(cuts))
        while pending:
            lo, hi = pending.pop()
            if hi - lo <= 1:
                continue
            deviation = path_distance(points[lo + 1 : hi], points[[lo, hi]])
            i = int(np.argmax(deviation))
            if deviation[i] > 0.0011:
                pivot = lo + i + 1
                pins.add(pivot)
                pending.extend(((lo, pivot), (pivot, hi)))
        return [line[i] for i in sorted(pins) if i]

    result = []
    line = []
    for command in re.findall(r"[MLC][^MLC]+", commands):
        point = tuple(map(float, command[1:].split()[-1].split(",")))
        if command[0] == "L":
            line.append(point)
        else:
            result.extend("L" + fmt(p) for p in kept(line))
            result.append(command)
            line = [point]
    result.extend("L" + fmt(p) for p in kept(line))
    return "".join(result)


def orthogonal_line(points):
    """Find the least-squares axis of the points, using perpendicular distances."""
    center = points.mean(axis=0)
    centered = points - center
    _, vectors = np.linalg.eigh(centered.T @ centered)
    return center, vectors[:, -1]


def bilinear_sample(image, grid):
    """Sample cross-sections in pixel-centre coordinates, with white beyond the raster."""
    indices = np.floor(grid).astype(int)
    fraction = grid - indices
    x, y = indices[..., 0], indices[..., 1]
    fx, fy = fraction[..., 0], fraction[..., 1]
    height, width = image.shape

    def at(ix, iy):
        valid = (ix >= 0) & (ix < width) & (iy >= 0) & (iy < height)
        return np.where(valid, image[np.clip(iy, 0, height - 1), np.clip(ix, 0, width - 1)], 0.0)

    top = at(x, y) * (1 - fx) + at(x + 1, y) * fx
    bottom = at(x, y + 1) * (1 - fx) + at(x + 1, y + 1) * fx
    return top * (1 - fy) + bottom * fy


def gray_centerline(image, center, direction, observed, pixel):
    normal = np.asarray((-direction[1], direction[0]))
    positions = (observed - center) @ direction
    core = observed[(positions >= positions[0] + 0.5) & (positions <= positions[-1] - 0.5)]
    if len(core) < 12:
        return None
    probes = core - np.outer((core - center) @ normal, normal)
    offsets = np.linspace(-max(0.55, 2.2 * pixel), max(0.55, 2.2 * pixel), 81)
    grid = (probes[:, None, :] + offsets[None, :, None] * normal) / pixel - 0.5
    bands = bilinear_sample(image, grid)
    edges = np.concatenate((bands[:, :6], bands[:, -6:]), axis=1)
    profiles = np.maximum(bands - np.median(edges, axis=1)[:, None], 0)
    signal = profiles.max(axis=1)
    usable = (signal >= 64) & (edges.max(axis=1) <= bands.max(axis=1) * 0.22)
    if np.mean(usable) < 0.9:
        return None
    # A second stroke or a truncated profile changes the centroid across window sizes.
    wide = profiles[usable]
    narrow = wide[:, 10:-10]
    wide_mid = wide @ offsets / wide.sum(axis=1)
    if np.any(narrow.sum(axis=1) == 0):
        return None
    narrow_mid = narrow @ offsets[10:-10] / narrow.sum(axis=1)
    if np.quantile(np.abs(wide_mid - narrow_mid), 0.95) > 0.15 * pixel:
        return None
    refined = probes[usable] + np.outer(wide_mid, normal)
    midpoint, vector = orthogonal_line(refined)
    refined_normal = np.asarray((-vector[1], vector[0]))
    if (
        max(abs(part.mean()) for part in np.array_split((refined - midpoint) @ refined_normal, 7))
        > 0.23 * pixel
    ):
        return None
    return midpoint, vector


def project_endpoints(points, center, direction, pixel, bounds):
    if ((points[-1] - points[0]) @ direction) < 0:
        direction = -direction
    positions = (points - center) @ direction
    if np.any(np.diff(positions) < -0.10):
        return None
    projected = center + np.outer(positions[[0, -1]], direction)
    if np.max(np.linalg.norm(projected - points[[0, -1]], axis=1)) > min(0.24, 0.99 * pixel):
        return None
    projected = np.round(projected, 3)
    if (projected < 0).any() or (projected > bounds).any():
        return None
    if agreement(points, projected) > min(0.25, 1.08 * pixel):
        return None
    return projected


def straight_candidate(points, pixel, image, bounds):
    at = cumulative(points)
    if len(points) < 4 or at[-1] < max(3.2, 16 * pixel):
        return None
    if np.linalg.norm(points[-1] - points[0]) < 0.96 * at[-1]:
        return None
    # Use equal distances along the stroke. Exclude the first and last raster cap.
    inset = min(0.75, at[-1] * 0.14)
    sample = np.linspace(inset, at[-1] - inset, math.ceil(at[-1] / (0.7 * pixel)) + 1)
    observed = interpolate(points, at, sample)
    center, direction = orthogonal_line(observed)
    if ((points[-1] - points[0]) @ direction) < 0:
        direction = -direction
    normal = np.asarray((-direction[1], direction[0]))
    residual = (observed - center) @ normal
    # Physical size of a raster pixel controls the allowed staircase band.
    if np.quantile(np.abs(residual), 0.95) > 0.73 * pixel or np.max(np.abs(residual)) > 1.0 * pixel:
        return None
    # A straight edge's signed error oscillates about zero. Reject coherent bows.
    if max(abs(chunk.mean()) for chunk in np.array_split(residual, 7)) > 0.38 * pixel:
        return None
    projected = project_endpoints(points, center, direction, pixel, bounds)
    if projected is None:
        return projected
    refinement = gray_centerline(image, center, direction, observed, pixel)
    if refinement is not None:
        corrected = project_endpoints(points, *refinement, pixel, bounds)
        if (
            corrected is not None
            and np.max(np.linalg.norm(corrected - projected, axis=1)) <= 0.5 * pixel
        ):
            return corrected
    return projected


def changed_contacts(original, current, limit=0.024):
    changes = set()
    for pair in set(original) | set(current):
        a, b = original.get(pair, set()), current.get(pair, set())
        if any(not any(math.dist(v, q) <= limit for q in b) for v in a) or any(
            not any(math.dist(v, q) <= limit for q in a) for v in b
        ):
            changes.add(pair)
    return changes


@dataclass(frozen=True)
class FittedPath:
    commands: str
    points: np.ndarray


def fit_around_anchors(points, pins, bounds):
    path, fixed = augment(points, pins)
    sharp = corners(path, cumulative(path))
    cuts = sorted(fixed | sharp)
    segments = [fit_span(path[a : b + 1], bounds) for a, b in itertools.pairwise(cuts)]
    original = FittedPath(original_commands(points), points)
    if not any(changed for _, changed in segments):
        return original
    commands = compact_linear_runs(
        "M" + fmt(path[0]) + "".join(cmd for cmd, _ in segments),
        {tuple(np.round(path[i], 5)) for i in sharp},
    )
    candidate = flatten(commands)
    if path_distance(path[cuts], candidate).max() > 0.002:
        return original
    if any(np.min(np.linalg.norm(candidate - path[i], axis=1)) > 0.00002 for i in sharp):
        return original
    return FittedPath(commands, candidate)


def protect_near_endpoints(paths, protected, gap):
    for i, si, a, b, j, sj, c, d in pair_candidates(paths, gap):
        if i == j or (i in protected and j in protected):
            continue
        for index, vertex, p, start, end in (
            (i, si, a, c, d),
            (i, si + 1, b, c, d),
            (j, sj, c, a, b),
            (j, sj + 1, d, a, b),
        ):
            if vertex not in (0, len(paths[index]) - 1):
                continue
            edge = end - start
            length_squared = edge @ edge
            if not length_squared:
                continue
            u = np.clip((p - start) @ edge / length_squared, 0.0, 1.0)
            if math.dist(p, start + u * edge) <= gap:
                protected.update((i, j))
                break


def preserve_contacts(base, fitted, changed, contacts_before, limit, check_cancel):
    if not changed:
        return base, contacts_before
    for _ in range(12):
        check_cancel()
        observed = contacts(tuple(result.points for result in fitted), check_cancel=check_cancel)
        problems = changed_contacts(contacts_before, observed, limit)
        if not problems:
            return fitted, observed
        revert = {i for pair in problems for i in pair} & changed
        if not revert:
            break
        for i in revert:
            fitted[i] = base[i]
        changed.difference_update(revert)
    return base, contacts_before


def smooth_paths(paths, gray, pixel, bounds, check_cancel):
    """Return one SVG subpath per stroke, preserving their order and open or closed geometry."""
    if not paths:
        return ()
    original = [FittedPath(original_commands(path), path) for path in paths]
    if sum(map(len, paths)) >= MAX_POINTS:
        return tuple(path.commands for path in original)
    pins = [defaultdict(list) for _ in paths]
    original_contacts = contacts(paths, pins, check_cancel=check_cancel)
    fitted = []
    for path, anchors in zip(paths, pins, strict=True):
        check_cancel()
        fitted.append(fit_around_anchors(path, anchors, bounds))
    changed = {i for i, result in enumerate(fitted) if result.points is not paths[i]}
    curved, curved_contacts = preserve_contacts(
        original, fitted, changed, original_contacts, 0.022, check_cancel
    )
    curves = tuple(path.points for path in curved)
    protected = {i for pair in set(original_contacts) | set(curved_contacts) for i in pair}
    protect_near_endpoints(paths, protected, 0.24)
    protect_near_endpoints(curves, protected, 0.24)
    image = 255.0 - gray.astype(np.float32)
    fitted = list(curved)
    changed = set()
    for i, (path, curve) in enumerate(zip(paths, curves, strict=True)):
        check_cancel()
        if i in protected or np.array_equal(path[0], path[-1]):
            continue
        if corners(path, cumulative(path)) or corners(curve, cumulative(curve)):
            continue
        line = straight_candidate(path, pixel, image, bounds)
        if line is not None and math.dist(*line) > 0.1 and not np.array_equal(line, curve):
            fitted[i] = FittedPath(original_commands(line), line)
            changed.add(i)
    fitted, _ = preserve_contacts(curved, fitted, changed, curved_contacts, 0.024, check_cancel)
    if sum(len(path.points) for path in fitted) >= MAX_POINTS:
        fitted = original
    return tuple(path.commands for path in fitted)
