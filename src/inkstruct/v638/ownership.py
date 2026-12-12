"""Two-way source checks for the reviewed 乍 and left-阝 forms."""

import numpy as np

from inkstruct.v631.alignment import normalized, stations
from inkstruct.v634.archive import Region, reference
from inkstruct.v634.geometry import bounds

from .roles import reduce_archive


def points(lines, count=36):
    return [stations(line, count)[0] for line in lines]


def length(line):
    return np.linalg.norm(np.diff(line, axis=0), axis=1).sum()


def distance(a, b):
    return np.linalg.norm(a[:, None] - b[None, :], axis=2).min(axis=1)


def outside(source, selected, guides, slots):
    """Use the original character coordinates to detect sustained neighboring ink."""
    if len(slots) == len(guides):
        return False
    own = np.vstack([guides[i] for i in slots])
    other = np.vstack([line for i, line in enumerate(guides) if i not in slots])
    for i in selected:
        ink = source[i]
        nearby = distance(ink, other)
        distinct = (nearby + 0.055 < distance(ink, own)) & (nearby < 0.21)
        edges = np.flatnonzero(np.diff(np.r_[False, distinct, False])).reshape(-1, 2)
        # A short exit flick is common. A substantial run on the other
        # component, including one connected to the proper path, is excluded.
        if any(length(ink[a:b]) > 0.20 and b - a >= 0.39 * len(ink) for a, b in edges):
            return True
    return False


def ear_issue(repo, sample, entry):
    lines = points(normalized([np.asarray(raw)[:, :2] for raw in sample["strokes"]]))
    guides = points(reference(repo.get(sample["character"])))
    slots = repo.slots[sample["character"], entry["path"]]
    ids = entry["indices"]
    reference_span = np.ptp(np.vstack([guides[i] for i in slots]), axis=0)[1]
    full_reference_span = np.ptp(np.vstack(guides), axis=0)[1]
    full_source_span = np.ptp(np.vstack(lines), axis=0)[1]
    ink_span = np.ptp(np.vstack([lines[i] for i in ids]), axis=0)[1]
    # Measure against the complete source character. Scaling the cut-out
    # to its own box would make the ear's short fold look like a long stem.
    if ink_span < 0.66 * full_source_span * reference_span / full_reference_span:
        return "左耳缺少下行长竖"
    if outside(lines, ids, guides, slots):
        return "左耳带入邻部件"
    return ""


def horizontal_bands(paths, stem):
    """Find substantial right-going segments and allow a natural retrace."""
    bands = []
    for curve in paths:
        for stride in (4, 7, 12, 18):
            start, end = curve[:-stride], curve[stride:]
            dx = end[:, 0] - start[:, 0]
            dy = end[:, 1] - start[:, 1]
            ys = (start[:, 1] + end[:, 1]) * 0.5
            right = np.maximum(start[:, 0], end[:, 0])
            good = (abs(dx) >= 0.15) & (abs(dy) < 0.55 * abs(dx)) & (right > stem + 0.13)
            bands.extend(ys[good])
    return bands


def linked_rails(paths, stem):
    """Two short rails can share a pen path that turns at the right edge."""
    for curve in paths:
        for i, corner in enumerate(curve[3:-3], 3):
            if not (0.36 < corner[1] < 0.72 and corner[0] > stem + 0.22):
                continue
            leads = curve[:i]
            returns = curve[i + 1 :]
            starts = leads[(corner[0] - leads[:, 0] > 0.24) & (abs(leads[:, 1] - corner[1]) < 0.19)]
            ends = returns[
                (corner[0] - returns[:, 0] > 0.25) & (abs(returns[:, 1] - corner[1]) < 0.20)
            ]
            if (
                len(starts)
                and len(ends)
                and np.any(
                    (ends[:, None, 1] - starts[None, :, 1] > 0.14)
                    & (abs(ends[:, None, 0] - starts[None, :, 0]) < 0.25)
                )
            ):
                return True
    return False


def zha_complete(lines):
    """Check the upper branch, descending stem and the lower ink without counting lifts."""
    low, high = bounds(lines)
    span = high - low
    if min(span) < 1e-8:
        return False
    paths = [(stations(line, 48)[0] - low) / span for line in lines]
    stems = []
    for curve in paths:
        for i, point in enumerate(curve[:-8]):
            follow = curve[i + 8 :]
            possible = np.flatnonzero(
                (follow[:, 1] - point[1] > 0.48)
                & (point[1] < 0.56)
                & (follow[:, 1] > 0.76)
                & (abs(follow[:, 0] - point[0]) < 0.18)
            )
            for j in possible:
                section = curve[i : i + int(j) + 9]
                if np.ptp(section[:, 0]) < 0.26:
                    stems.append((float(np.ptp(section[:, 1])), float(np.median(section[:, 0]))))
    if not stems:
        return False
    _, stem = max(stems)
    cloud = np.vstack(paths)
    if not (0.20 < stem < 0.80 and np.any((cloud[:, 0] < stem - 0.19) & (cloud[:, 1] < 0.53))):
        return False
    # A stray continuation on the lower-left is outside 乍's active region.
    for curve in paths:
        left_tail = (curve[:, 0] < stem - 0.27) & (curve[:, 1] > 0.58)
        if left_tail.mean() > 0.25:
            return False
    bands = horizontal_bands(paths, stem)
    usable = [y for y in bands if 0.35 < y < 0.82]
    if usable and max(usable) > 0.55 and max(usable) - min(usable) > 0.14:
        return True
    if linked_rails(paths, stem):
        return True
    # Some cursive writers fuse the two lower strokes into a single turning
    # trace. Require that turn in actual ink and its right-hand exit.
    for curve in paths:
        for i, point in enumerate(curve[2:-4], 2):
            if not (0.36 < point[1] < 0.85 and point[0] > stem + 0.02):
                continue
            earlier, later = curve[:i], curve[i + 1 :]
            approaches = (earlier[:, 1] < point[1] - 0.085) & (earlier[:, 0] > point[0] + 0.075)
            exits = (later[:, 0] > point[0] + 0.15) & (abs(later[:, 1] - point[1]) < 0.11)
            if approaches.any() and exits.any():
                return True
    # A long continuous turn may go through the lower right without producing
    # horizontal rails. The same pen path must contain the stem and return.
    return len(paths) == 1 and np.any(
        (cloud[:, 0] > stem + 0.32) & (cloud[:, 1] > 0.58) & (cloud[:, 1] < 0.87)
    )


def check_zha(region):
    lines = region.lines
    lengths = [length(line) for line in lines]
    normal = max(lengths)
    # The reviewed 乍 structure has no isolated tap. Only exclude distinct
    # near-zero passages here, regardless of whether they expand its box.
    keep = [k for k, value in enumerate(lengths) if value >= 0.035 * normal and value > 0]
    if not keep:
        return None, "乍缺少有效主体"
    body = [lines[i] for i in keep]
    if not zha_complete(body):
        return None, "乍缺少关键笔势或笔迹越界"
    # If a complete body remains after removing a long *disjoint* path,
    # reject the candidate; its ownership is unresolved.
    if len(body) > 1:
        for i, line in enumerate(body):
            rest = body[:i] + body[i + 1 :]
            low, high = bounds(rest)
            gap = distance(stations(line, 20)[0], np.vstack(points(rest, 24))).min()
            if gap > 0.25 * max(high - low) and zha_complete(rest):
                return None, "乍带入远处笔迹"
    indices = [region.indices[i] for i in keep]
    return indices, "剔除误触点" if indices != list(region.indices) else ""


def prepare_ownership(archive, repo, check=lambda: None):
    """Filter or trim transfer records. Whole-character playback uses original samples."""
    revised, _ = reduce_archive(archive, repo)
    by_digest = {row["digest"]: row for row in archive["samples"]}
    accepted = []
    audit = []
    for entry in revised["bank"]:
        check()
        row = by_digest[entry["sample"]]
        char = row["character"]
        path = entry["path"]
        _, label, _, _, form, _ = repo.rows[char][path]
        if form == "mound-left":
            issue = ear_issue(repo, row, entry)
            if issue:
                audit.append((char, entry["indices"], issue))
                continue
        elif label == "乍":
            ink = Region(row, path, entry["indices"])
            keep, issue = check_zha(ink)
            if keep is not None:
                source = points(normalized([np.asarray(raw)[:, :2] for raw in row["strokes"]]))
                guides = points(reference(repo.get(char)))
                if outside(source, keep, guides, repo.slots[char, path]):
                    keep, issue = None, "乍带入邻部件"
            if issue:
                audit.append((char, entry["indices"], issue))
            if keep is None:
                continue
            entry = dict(entry, indices=keep)
        accepted.append(entry)

    roots = dict(revised["roots"])
    root_zha = []
    for digest in roots.get("乍", []):
        check()
        row = by_digest[digest]
        indices = list(range(len(row["strokes"])))
        keep, issue = check_zha(Region(row, "root", indices))
        if issue:
            audit.append(("乍", indices, issue))
        if keep == indices:
            root_zha.append(digest)
        elif keep is not None:
            # Retain original ordinal/path metadata. Enter the cleaned offer in
            # the same component pool used for other forms of right-side 乍.
            accepted.append(
                dict(
                    key="乍:乍:right:⿰:5", path="root", indices=keep, sample=digest, aligned=False
                )
            )
    if "乍" in roots:
        roots["乍"] = root_zha
    return dict(revised, bank=accepted, roots=roots), audit
