"""Role-specific author-ink placement and structure overlays for 6.3.8."""

from collections import defaultdict
from contextlib import closing
from functools import cached_property, lru_cache
import sqlite3

import numpy as np

from inkstruct.v631.alignment import stations
from inkstruct.v634.archive import Region, reference
from inkstruct.v634.geometry import bounds, pack, relation
from inkstruct.v636.singles import profile
from inkstruct.v637.reviewed_placement import grouped
from inkstruct.v637.v2_engine import V2Engine, V2Repository


def resample(line):
    return stations(line, 36)[0]


def unit_box(line, low, extent):
    return (line - low) / np.maximum(extent, 1e-8)


def has_ear_turn(lines):
    """An upper lobe reverses horizontally; a long stem continues below it."""
    low, high = bounds(lines)
    if min(high - low) < 1e-8:
        return False
    curves = [unit_box(resample(line), low, high - low) for line in lines]
    stem = any(
        a[1] < 0.37
        and np.any((p[i + 1 :, 1] > max(0.71, a[1] + 0.48)) & (abs(p[i + 1 :, 0] - a[0]) < 0.66))
        for p in curves
        for i, a in enumerate(p[:-2])
    )
    if not stem:
        return False
    for curve in curves:
        for i, start in enumerate(curve[:-4]):
            if start[1] > 0.36:
                continue
            for j in range(i + 2, len(curve) - 2):
                tip = curve[j]
                if tip[1] > 0.44 or tip[0] - start[0] < 0.20:
                    continue
                following = curve[j + 1 :]
                if np.any(
                    (tip[0] - following[:, 0] > 0.18)
                    & (following[:, 1] > tip[1] + 0.12)
                    & (following[:, 1] < 0.70)
                ):
                    return True
    return False


class RoleRepository(V2Repository):
    def __init__(self, base, path):
        super().__init__(base, path)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            self.requirements = dict(db.execute("SELECT * FROM g638_component_requirements"))
            self.stroke_roles = defaultdict(dict)
            for label, ordinal, role in db.execute("SELECT * FROM g638_component_stroke_roles"):
                self.stroke_roles[label][ordinal - 1] = role
            self.alternates = dict(
                (label, (ordinal - 1, length, donor))
                for label, ordinal, length, donor in db.execute(
                    "SELECT * FROM g638_group_alternates"
                )
            )


def reduce_archive(archive, repo):
    """Keep the 6.3.7 archive record format and recheck candidate ownership for v2 roles."""
    samples = {row["digest"]: row for row in archive["samples"]}
    accepted = []
    excluded = []
    for entry in archive["bank"]:
        row = samples[entry["sample"]]
        _, _, _, _, form, _ = repo.rows[row["character"]][entry["path"]]
        requirement = repo.requirements.get(form)
        if requirement == "ear-turn-and-stem":
            ink = Region(row, entry["path"], entry["indices"]).lines
            if not has_ear_turn(ink):
                excluded.append(entry)
                continue
        if row["character"] == "丑" and entry["path"] in {"root.0", "root.1"}:
            excluded.append(entry)
            continue
        accepted.append(entry)
    return dict(archive, bank=accepted), excluded


def directed_fold(p, leftward):
    """Require a forward bar, then a real descent. Short return hooks are allowed."""
    low, high = bounds([p])
    q = unit_box(p, low, high - low)
    for i, top in enumerate(q[2:-3], 2):
        before, after = q[:i], q[i + 1 :]
        begins = (
            (top[0] - before[:, 0] > (0.29 if leftward else 0.38))
            & (abs(top[1] - before[:, 1]) < 0.25)
            & (before[:, 1] < 0.49)
        )
        if not begins.any() or top[1] > 0.45:
            continue
        delta = after - top
        if leftward:
            follows = (delta[:, 1] > 0.51) & (delta[:, 0] < -0.34)
        else:
            follows = (delta[:, 1] > 0.56) & (abs(delta[:, 0]) < 0.50)
        if follows.any():
            return True
    return False


def acceptable(line, anchor, role):
    p, q = resample(line), resample(anchor)
    width, height = np.ptp(p, axis=0)
    aw, ah = np.ptp(q, axis=0)
    if role == "dot-right":
        delta = p[-1] - p[0]
        return delta[0] > 0.42 * aw and delta[1] > 0.24 * ah and height >= 0.48 * ah
    if role == "short-left":
        delta = p[-1] - p[0]
        return (
            delta[0] < -0.30 * aw and delta[1] > 0.27 * ah and p[:, 0].max() < q[:, 0].max() + 0.04
        )
    if role == "upright":
        return p[-1, 1] - p[0, 1] > 0.66 * ah and width < max(0.09, aw * 2.1)
    if role in {"basebar", "crossbar"}:
        dx = p[-1, 0] - p[0, 0]
        return dx > (0.82 if role == "basebar" else 0.66) * aw and height < max(0.075, dx * 0.30)
    low = p.min(axis=0)
    high = p.max(axis=0)
    allowance = 0.035 + 0.16 * np.array([aw, ah])
    if np.any(low < q.min(axis=0) - allowance) or np.any(high > q.max(axis=0) + allowance):
        return False
    if not (0.53 * ah <= height and 0.56 * aw <= width):
        return False
    return directed_fold(p, leftward=role == "fold-left")


def fit_box(lines, anchors):
    low, high = bounds(lines)
    target_low, target_high = bounds(anchors)
    span = high - low
    extent = target_high - target_low
    axis = int(np.argmax(extent))
    scale = extent[axis] / max(span[axis], 1e-8)
    raw = extent / np.maximum(span, 1e-8)
    scales = np.clip(raw, scale / 1.65, scale * 1.65)
    # For flat anchors the long axis sets length. Keep the hand's shallow curvature.
    scales = np.where(extent < max(extent) * 0.12, scale, scales)
    return [(line - (high + low) / 2) * scales + (target_high + target_low) / 2 for line in lines]


def disagreement(line, anchor):
    a, b = resample(line), resample(anchor)
    d = np.linalg.norm(a - b, axis=1)
    return float(d.mean() + 0.18 * (d[0] + d[-1]))


def misplaced(line, anchor, neighbors):
    """Penetrating a distinct neighboring part is costly; near contacts remain eligible."""
    placed, expected = pack([line]), pack([anchor])
    return sum(
        relation(placed, actual) == 2 and relation(expected, guide) == 0
        for actual, guide in neighbors
    )


class RoleAssembler(V2Engine):
    def __init__(self, repo, archive, *, index=None, outline=None, collect_index=False):
        super().__init__(repo, archive, index=index, outline=outline, collect_index=collect_index)
        self.reliable_sources = {self.uid(r) for r, *_ in self.strokes.regions}
        self.author_index = index

    @cached_property
    def donor_features(self):
        if self.author_index is not None:
            ids = np.load(self.author_index / "role-donors.npy", mmap_mode="r", allow_pickle=False)
            shapes = np.load(
                self.author_index / "role-shapes.npy", mmap_mode="r", allow_pickle=False
            )
            transforms = np.load(
                self.author_index / "role-transforms.npy", mmap_mode="r", allow_pickle=False
            )
            return ids, shapes, transforms
        keys, shapes, transforms = [], [], []
        for sample_index, sample in enumerate(self.samples.values()):
            for i in range(len(sample["strokes"])):
                region = Region(sample, "single", [i])
                line = region.lines[0]
                if max(np.ptp(line, axis=0)) < 1e-7:
                    continue
                shape, center, radius = profile(line)
                keys.append((sample_index, i))
                shapes.append(shape)
                transforms.append((*center, radius))
        return np.asarray(keys, dtype=np.int32), np.asarray(shapes), np.asarray(transforms)

    @cached_property
    def donor_samples(self):
        return tuple(self.samples.values())

    def save_role_index(self, folder):
        for name, values in zip(
            ("donors", "shapes", "transforms"), self.donor_features, strict=True
        ):
            np.save(folder / f"role-{name}.npy", values, allow_pickle=False)

    def roles(self, graph):
        roles, groups = {}, []
        for path, record in self.repo.rows[graph.character].items():
            label = record[1]
            ids = self.repo.slots[graph.character, path]
            for index, role in self.repo.stroke_roles.get(label, {}).items():
                if index < len(ids):
                    roles[ids[index]] = role
            alternate = self.repo.alternates.get(label)
            if alternate:
                start, length, donor = alternate
                window = tuple(ids[start : start + length])
                if len(window) == length:
                    groups.append((window, donor))
        return roles, groups

    @lru_cache(2048)
    def options(self, char, slot, role):
        anchor = reference(self.structures.graph(char))[slot]
        keys, shapes, transforms = self.donor_features
        if not len(keys):
            return []
        shape, center, radius = profile(anchor)
        gaps = np.linalg.norm(shapes - shape, axis=2).mean(axis=1)
        ranked = []
        for index in np.argsort(gaps, kind="stable"):
            if gaps[index] > 0.51:
                break
            sample_index, raw_index = keys[index]
            region = Region(self.donor_samples[int(sample_index)], "single", [int(raw_index)])
            src_center, src_radius = transforms[index, :2], transforms[index, 2]
            if region.char == char or (
                self.strict and self.uid(region) not in self.reliable_sources
            ):
                continue
            raw = region.lines[0]
            uniform = (raw - src_center) * (radius / src_radius) + center
            bounded = fit_box([raw], [anchor])[0]
            for line in (uniform, bounded):
                if not acceptable(line, anchor, role):
                    continue
                cost = disagreement(line, anchor)
                cost += 0.014 if self.uid(region) not in self.reliable_sources else 0.0
                ranked.append((cost, region, line))
            # Enough distinct ink choices for the local intersection check.
            if len({self.uid(r) for _, r, _ in ranked}) >= 18:
                break
        return sorted(ranked, key=lambda row: row[0])

    def connected_alternate(self, char, ids, donor):
        refs = [self.active_refs[i] for i in ids]
        for sample in self.by_char.get(donor, ()):
            if len(sample["strokes"]) != len(refs) or donor == char:
                continue
            region = Region(sample, "root", list(range(len(refs))))
            fit = fit_box(region.lines, refs)
            for dx in (0.0, -0.03, 0.03):
                for dy in (0.0, -0.03, 0.03):
                    placed = [line + [dx, dy] for line in fit]
                    errors = [
                        disagreement(line, ref) for line, ref in zip(placed, refs, strict=True)
                    ]
                    if (
                        max(errors) < 0.135
                        and np.mean(errors) < 0.10
                        and acceptable(placed[1], refs[1], "fold-left")
                        and acceptable(placed[2], refs[2], "dot-right")
                    ):
                        yield np.mean(errors), region, placed

    def repair_roles(self, glyph):
        if glyph["category"] == "R":
            return glyph
        char = glyph["character"]
        graph = self.structures.graph(char)
        roles, alternates = self.roles(graph)
        if not roles:
            return glyph
        parts = grouped(glyph, self.samples)
        changed = []
        for ids, donor in alternates:
            if not all((i,) in parts for i in ids):
                continue
            if all(
                acceptable(parts[i,][2][0], self.active_refs[i], roles[i])
                for i in ids
                if i in roles
            ):
                continue
            option = min(
                self.connected_alternate(char, ids, donor), key=lambda row: row[0], default=None
            )
            if option:
                _, region, placed = option
                for i in ids:
                    del parts[i,]
                parts[ids] = (donor, region, placed)
                changed.append("同作者子部件")
        for slot, role in roles.items():
            key = (slot,)
            if key not in parts:
                continue
            label, previous, paths = parts[key]
            if previous and acceptable(paths[0], self.active_refs[slot], role):
                continue
            anchor = self.active_refs[slot]
            neighbors = [
                (pack(ink), pack([self.active_refs[i] for i in other]))
                for other, (_, _, ink) in parts.items()
                if other != key
            ]
            candidates = self.options(char, slot, role)
            if role == "short-frame":
                # Small vertical shifts can clear a neighboring group while keeping the fold short.
                candidates = [
                    (cost + abs(dy) * 0.45, region, line + [0, dy])
                    for cost, region, line in candidates
                    for dy in (0.0, 0.021, -0.021)
                    if acceptable(line + [0, dy], anchor, role)
                ]
            if candidates:
                _, region, line = min(
                    candidates,
                    key=lambda row: row[0] + 0.031 * misplaced(row[2], anchor, neighbors),
                )
                parts[key] = (label, region, [line])
            elif previous:
                parts[key] = (None, None, [anchor])
            else:
                continue
            changed.append(role)
        if not changed:
            return glyph
        present = [region for _, region, _ in parts.values() if region is not None]
        if not present:
            kind = "S"
        elif len(present) < len(parts):
            kind = "M"
        else:
            kind = "A" if any(r.path == "single" for r in present) else "P"
        result = self.output(char, kind, [(ids, *entry) for ids, entry in parts.items()])
        result["local_repairs"] = list(dict.fromkeys([*glyph.get("local_repairs", []), *changed]))
        result["placements"] = [
            row for row in glyph.get("placements", []) if tuple(row["slots"]) in parts
        ]
        return result

    def restore_zuo_height(self, glyph):
        """Keep 阼's right-hand 乍 tall enough to balance the accepted left ear."""
        if glyph["character"] != "阼" or glyph["category"] == "R":
            return glyph
        left, right = ((0, 1), (2, 3, 4, 5, 6))
        parts = grouped(glyph, self.samples)
        if set(parts) != {left, right}:
            return glyph
        label, donor, original = parts[right]
        if not donor or parts[left][1] is None:
            return glyph
        anchor_lo, anchor_hi = bounds([self.active_refs[i] for i in right])
        available = anchor_hi - anchor_lo
        placed_lo, placed_hi = bounds(original)
        if placed_hi[1] - placed_lo[1] >= 0.82 * available[1]:
            return glyph
        # 阼 has no dot in its right component. A remote pen tap can dominate
        # the donor box even when it contributes no recognizable part.
        if len(donor.indices) > 1:
            for i, line in enumerate(donor.lines):
                body = [ink for j, ink in enumerate(donor.lines) if i != j]
                body_lo, body_hi = bounds(body)
                size = max(body_hi - body_lo)
                length = np.linalg.norm(np.diff(line, axis=0), axis=1).sum()
                gap = np.linalg.norm(line[:, None] - np.concatenate(body)[None, :], axis=2).min()
                if length < 0.035 * size and gap > 0.48 * size:
                    donor = Region(
                        donor.sample, donor.path, [n for j, n in enumerate(donor.indices) if i != j]
                    )
                    break
        native_lo, native_hi = bounds(donor.lines)
        native = native_hi - native_lo
        if np.min(native) < 1e-8:
            return glyph
        full = available / native
        # Fit the whole component with one transform to preserve its joins.
        axes = full if max(full) / min(full) < 1.3 else np.array([full[0], full[1] * 0.88])
        distortion = float(max(axes) / min(axes))
        if distortion > 2.25:
            return glyph
        placed = [
            (line - (native_lo + native_hi) / 2) * axes + (anchor_lo + anchor_hi) / 2
            for line in donor.lines
        ]
        left_ink = pack(parts[left][2])
        if relation(pack(placed), left_ink) > relation(pack(original), left_ink):
            return glyph
        parts[right] = (label, donor, placed)
        result = self.output("阼", glyph["category"], [(ids, *row) for ids, row in parts.items()])
        result["local_repairs"] = [*glyph.get("local_repairs", []), "乍恢复右部高度"]
        result["placements"] = [
            dict(row, method="limited", axis_ratio=round(distortion, 3))
            if tuple(row["slots"]) == right
            else row
            for row in glyph.get("placements", [])
        ]
        return result
