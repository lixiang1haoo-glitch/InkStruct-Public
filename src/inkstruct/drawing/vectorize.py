"""Turn a monochrome prediction into pen centre lines at the paper scale."""

from collections import defaultdict

import numpy as np
from PIL import Image

from ..document.line_svg import MAX_BYTES
from .line_fit import original_commands, smooth_paths

W = 160
PEN = 0.35


def thin(mask):
    """Zhang–Suen parallel thinning. Keep a one-pixel empty border."""
    a = np.pad(mask.astype(bool), 1)
    while True:
        changed = False
        for phase in (0, 1):
            z = a[1:-1, 1:-1]
            p = [
                a[:-2, 1:-1],
                a[:-2, 2:],
                a[1:-1, 2:],
                a[2:, 2:],
                a[2:, 1:-1],
                a[2:, :-2],
                a[1:-1, :-2],
                a[:-2, :-2],
            ]
            count = np.sum(p, axis=0, dtype=np.uint8)
            crossings = np.sum(
                [~v & p[(i + 1) % 8] for i, v in enumerate(p)], axis=0, dtype=np.uint8
            )
            protect = (
                (p[0] & p[2] & p[4]) | (p[2] & p[4] & p[6])
                if phase == 0
                else (p[0] & p[2] & p[6]) | (p[0] & p[4] & p[6])
            )
            drop = z & (count >= 2) & (count <= 6) & (crossings == 1) & ~protect
            if drop.any():
                z[drop] = False
                changed = True
        if not changed:
            return a[1:-1, 1:-1]


def simplify(points, tolerance):
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        lo, hi = pending.pop()
        if hi <= lo + 1:
            continue
        middle = points[lo + 1 : hi] - points[lo]
        span = points[hi] - points[lo]
        length = float(span @ span)
        if length:
            middle = middle - np.clip(middle @ span / length, 0, 1)[:, None] * span
        distances = np.einsum("ij,ij->i", middle, middle)
        i = int(distances.argmax())
        if distances[i] > tolerance * tolerance:
            pivot = lo + i + 1
            keep.add(pivot)
            pending.extend(((lo, pivot), (pivot, hi)))
    return points[sorted(keep)]


def traces(mask, min_spur):
    # Black border around foreground avoids ximgproc's fixed border pixels.
    sk = thin(mask)
    pixels = set(zip(*np.nonzero(sk.T)))

    def neighbors(p):
        x, y = p
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0), (1, -1), (1, 1), (-1, 1), (-1, -1)):
            q = (x + dx, y + dy)
            if q not in pixels:
                continue
            if dx and dy and ((x + dx, y) in pixels or (x, y + dy) in pixels):
                continue
            yield q

    adj = {p: list(neighbors(p)) for p in sorted(pixels)}
    junctions = {p for p, ns in adj.items() if len(ns) > 2}
    owner = {}
    centers = {}
    for p in adj:
        if p not in junctions or p in owner:
            continue
        nodes = [p]
        owner[p] = p
        for q in nodes:
            for n in adj[q]:
                if n in junctions and n not in owner:
                    owner[n] = p
                    nodes.append(n)
        centers[p] = np.mean(nodes, axis=0).tolist()
    for p, ns in adj.items():
        if len(ns) <= 1:
            owner[p] = p
            centers[p] = p
    edges = set()

    def key(a, b):
        return (a, b) if a < b else (b, a)

    chains = []
    ends = []
    dots = []

    def walk(p, q):
        chain = [p, q]
        edges.add(key(p, q))
        while q not in owner and q != chain[0]:
            a, b = adj[q]
            n = b if a == p else a
            edges.add(key(q, n))
            chain.append(n)
            p, q = q, n
        return chain

    def record(chain):
        start, end = owner.get(chain[0]), owner.get(chain[-1])
        pts = np.asarray(chain, dtype="float64")
        if start is not None:
            pts[0] = centers[start]
        if end is not None:
            pts[-1] = centers[end]
        length = np.linalg.norm(np.diff(pts, axis=0), axis=1).sum()
        if length == 0 or (
            (chain[0] in junctions) != (chain[-1] in junctions) and length < min_spur
        ):
            return
        chains.append(pts)
        ends.append((start, end))

    for p in owner:
        if not adj[p]:
            dots.append(p)
        for q in adj[p]:
            if owner[p] == owner.get(q) or key(p, q) in edges:
                continue
            record(walk(p, q))
    for p, ns in adj.items():
        if p in owner:
            continue
        for q in ns:
            if key(p, q) not in edges:
                record(walk(p, q))
    # Pair nearly straight tangents only inside the same junction.
    buckets = defaultdict(list)
    for i, (a, b) in enumerate(ends):
        for side, j in enumerate((a, b)):
            if j not in junctions:
                continue
            c = chains[i] if side == 0 else chains[i][::-1]
            k = min(len(c) - 1, 5)
            d = c[k] - c[0]
            norm = np.linalg.norm(d)
            if norm:
                buckets[j].append(((i, side), d / norm))
    pairs = {}
    for bucket in buckets.values():
        options = []
        for idx, (a, v) in enumerate(bucket):
            for b, w in bucket[idx + 1 :]:
                score = float(v @ w)
                if a[0] != b[0] and score < -0.58:
                    options.append((score, a, b))
        for _, a, b in sorted(options):
            if a not in pairs and b not in pairs:
                pairs[a] = b
                pairs[b] = a
    used = set()
    paths = []
    starts = [(i, s) for i in range(len(chains)) for s in (0, 1) if (i, s) not in pairs]
    for i, s in starts + [(i, 0) for i in range(len(chains))]:
        if i in used:
            continue
        parts = []
        while i not in used:
            used.add(i)
            p = chains[i] if s == 0 else chains[i][::-1]
            parts.append(p[1:] if parts else p)
            following = pairs.get((i, 1 - s))
            if following is None:
                break
            i, s = following
        paths.append(np.concatenate(parts))
    return paths, dots


def svg_from_image(path, *, stopped=lambda: False):
    def check_cancel():
        if stopped():
            raise InterruptedError("提线已取消")

    check_cancel()
    with Image.open(path) as image:
        gray = np.asarray(image.convert("L"))
    if gray.std() < 5:
        raise ValueError("模型输出没有可用线稿")
    mask = gray < 195
    scale = W / mask.shape[1]
    height = mask.shape[0] * scale
    paths, dots = traces(mask, 0.23 / scale)
    xml = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{height:.4f}mm" viewBox="0 0 {W} {height:.4f}">',
        f'<g fill="none" stroke="black" stroke-width="{PEN}" stroke-linecap="round" stroke-linejoin="round">',
    ]
    polylines = []
    for p in paths:
        if len(p) < 2:
            continue
        pts = (p + 0.5) * scale
        closed = np.array_equal(p[0], p[-1])
        # Filter sub-pixel grid steps, keep endpoints and exact loop closure.
        if len(pts) > 4:
            pts[1:-1] = 0.25 * pts[:-2] + 0.5 * pts[1:-1] + 0.25 * pts[2:]
        poly = simplify(pts, 0.046)
        poly = np.round(poly, 3)
        poly = poly[np.r_[True, np.any(np.diff(poly, axis=0) != 0, axis=1)]]

        if len(poly) < 2:
            dots.append(p[0])
            continue
        if closed and not np.array_equal(poly[0], poly[-1]):
            poly = np.vstack((poly, poly[0]))
        polylines.append(poly)
    # Represent point marks with round-ended paths shorter than 1/10 of the pen width.
    tail = []
    for x, y in dots:
        x = (x + 0.5) * scale
        y = (y + 0.5) * scale
        tail.append(f'<path d="M{x:.3f},{y:.3f} l0.012,0"/>')
    tail.append("</g></svg>")
    if not (polylines or dots):
        raise ValueError("图片中没有可绘制的笔迹")

    def serialize(commands):
        lines = [f'<path d="{path}"/>' for path in commands]
        return "\n".join(xml + lines + tail).encode("utf-8")

    fitted = serialize(smooth_paths(polylines, gray, scale, (W, height), check_cancel))
    if len(fitted) > MAX_BYTES:
        return serialize(original_commands(path) for path in polylines)
    return fitted
