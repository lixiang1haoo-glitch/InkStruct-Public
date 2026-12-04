"""Experimental adapter from reviewed structure v2 rows to the 6.3.6 assembler."""

from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from functools import lru_cache
import json
import sqlite3

import numpy as np

from inkstruct.geometry import bbox
from inkstruct.schemas import ComponentNode
from inkstruct.v631.alignment import stations
from inkstruct.v631.component_admission import ordered_root_correspondence
from inkstruct.v634.archive import Region, Structures, reference
from inkstruct.v634.geometry import bounds, pack
from inkstruct.v636.engine import Engine, extra_crossings
from inkstruct.v636.singles import StrokePool
from .common_ink import FrameStrokePool, part_complete


class V2Repository:
    def __init__(self, base, path):
        self.base = base
        self.path = path
        self.get = lru_cache(4096)(self._get)
        self.old = Structures(base)
        self.rows = defaultdict(dict)
        self.slots = defaultdict(list)
        self.rules = defaultdict(dict)
        self.bad_splits = set()
        self.ink_checks = {}
        self.shared_forms = {}
        self.frame_slots = set()
        self.recheck_parts = False
        self.attachments = defaultdict(list)
        self.local_roles = False
        self.outline_roles = defaultdict(list)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for char, path, parent, label, family, position, form, status in db.execute("""
                SELECT character,path,parent,glyph_label,family,position,form_id,status
                FROM occurrences ORDER BY character,path
            """):
                self.rows[char][path] = parent, label, family, position, form, status
            for char, path, ordinal in db.execute(
                "SELECT * FROM occurrence_strokes ORDER BY character,path,ordinal"
            ):
                self.slots[char, path].append(ordinal - 1)
            self.bad_splits.update(
                db.execute("""
                SELECT character,path FROM decomposition_review WHERE status='split_needs_review'
            """)
            )
            for char, path, donor, donor_path, decision, allowed, denied, stage in db.execute("""
                SELECT c.character,c.path,c.source_character,c.source_path,d.reference_decision,
                       d.accepted_methods_json,d.rejected_methods_json,d.author_style_stage
                FROM reuse_review_cases c JOIN reuse_review_decisions d USING(case_id)
            """):
                self.rules[char, path][donor, donor_path] = (
                    decision,
                    json.loads(allowed),
                    json.loads(denied),
                    stage,
                )
            raw = db.execute(
                "SELECT value FROM metadata WHERE key='decomposition_and_reuse_audit'"
            ).fetchone()[0]
            self.revision = json.loads(raw)["revision"]
            if db.execute("SELECT 1 FROM metadata WHERE key='common_shape_roles'").fetchone():
                revision = int(
                    db.execute(
                        "SELECT value FROM metadata WHERE key='common_shape_roles'"
                    ).fetchone()[0]
                )
                self.recheck_parts = revision >= 2
                self.local_roles = revision >= 3
                if revision >= 4:
                    for c, role, ids in db.execute(
                        "SELECT character,role,slots_json FROM reviewed_outline_roles"
                    ):
                        self.outline_roles[c].append((role, tuple(i - 1 for i in json.loads(ids))))
                if self.local_roles:
                    for c, u, l, label in db.execute("SELECT * FROM local_attachments"):
                        self.attachments[c].append((u, l, label))
                self.ink_checks = dict(db.execute("SELECT * FROM common_part_checks"))
                self.shared_forms = {
                    (c, p): form for c, p, form in db.execute("SELECT * FROM common_part_roles")
                }
                self.frame_slots = {
                    (c, i - 1) for c, i in db.execute("SELECT * FROM common_frame_slots")
                }

    def characters(self):
        return self.base.characters()

    def form(self, char, path):
        return self.rows[char][path][4]

    def _get(self, char):
        before = self.old.graph(char)
        old = {node.path: node for node in before.components}
        ids = {path: char + "/" + path for path in self.rows[char]}
        children = defaultdict(list)
        for path, (parent, *_) in self.rows[char].items():
            children[parent].append(path)
        nodes = []
        for path, (parent, label, family, role, form, status) in self.rows[char].items():
            indices = self.slots[char, path]
            raw = [before.strokes[i] for i in indices]
            extent = (
                bbox([p for stroke in raw for p in stroke.median]) if raw else (0.0, 0.0, 0.0, 0.0)
            )
            prev = old.get(path)
            enabled = bool(family) and status not in {
                "reviewed_group",
                "local_group",
                "stroke_only_or_unmapped",
            }
            enabled &= (char, path) not in self.bad_splits
            usable = char if parent is None else label if enabled else f"U+{ord(char):04X}/{path}"
            variant = (
                form if parent and enabled and form and not form.startswith("default-") else usable
            )
            layout = prev.layout if prev else None
            roles = [self.rows[char][child][3] for child in children[path]]
            layout = {
                ("left", "right"): "⿰",
                ("top", "bottom"): "⿱",
                ("overlap-primary", "overlap-secondary"): "⿻",
            }.get(tuple(roles), layout)
            nodes.append(
                ComponentNode(
                    ids[path],
                    path,
                    usable,
                    variant,
                    role,
                    ids.get(parent),
                    [ids[c] for c in children[path]],
                    [s.stroke_id for s in raw],
                    extent,
                    layout,
                    1.0 if parent is None or enabled else 0.4,
                )
            )
        if nodes[0].path != "root":
            raise ValueError(f"missing root for {char}")
        return replace(before, components=nodes, source_version=before.source_version + "+v2")


class V2Structures(Structures):
    def __init__(self, repo):
        self.repo = repo
        super().__init__(repo)

    @staticmethod
    def _expand(repo, char):
        return repo.get(char)

    def _bridge(self, char, path):
        graph = self.graph(char)
        node = next(n for n in graph.components if n.path == path)
        if node.confidence < 0.8 or len(node.canonical) != 1:
            return None
        try:
            if (
                self.repo.form(char, path) != self.repo.form(node.canonical, "root")
                and node.glyph_variant != node.canonical
            ):
                return None
            ordered_root_correspondence(
                self.graph(node.canonical), graph, replace(node, glyph_variant=node.canonical)
            )
        except (KeyError, ValueError):
            return None
        return node.canonical


def geometry_cost(line, target):
    new, _, _ = stations(line, 16)
    ref, _, _ = stations(target, 16)
    return float(np.linalg.norm(new - ref, axis=1).mean())


def reviewed_bank(archive, repo, samples):
    for entry in archive["bank"]:
        region = Region(samples[entry["sample"]], entry["path"], entry["indices"])
        key = entry["key"].split(":")
        key[1] = repo.shared_forms.get((region.char, region.path), key[1])
        if key[1] == "ding-foot":
            from .local_assembly import takes_roof

            if takes_roof(region, repo):
                continue
        check = repo.ink_checks.get(key[0])
        if check in ("three-levels", "crossbar", "beggar-top", "west-top"):
            from .source_ownership import verify_source

            indices = verify_source(check, region, repo)
            if not indices:
                continue
            yield dict(entry, key=":".join(key), indices=indices)
        elif part_complete(check, region.lines):
            yield dict(entry, key=":".join(key))


class V2Engine(Engine):
    def __init__(
        self, repo, archive, *, author_stage=False, index=None, outline=None, collect_index=False
    ):
        self.repo = repo
        self.author_stage = author_stage
        self.structures = V2Structures(repo)
        self.samples = {r["digest"]: r for r in archive["samples"]}
        self.roots = archive["roots"]
        self.partial_groups = defaultdict(list)
        for e in archive.get("partial_groups", []):
            label, variant, *_ = e["key"].split(":")
            self.partial_groups[label, variant].append(
                (e["skip"], Region(self.samples[e["sample"]], e["path"], e["indices"]))
            )
        self.by_char = defaultdict(list)
        self.parts = defaultdict(list)
        self.bridges = defaultdict(list)
        self.by_region = defaultdict(list)
        for sample in archive["samples"]:
            self.by_char[sample["character"]].append(sample)
        from .prepared import read, load_pool, restore_region

        state = read(index / "pool.json") if index is not None else None
        self.outline_index = outline
        self.prepared_bank = []
        records = (
            state["bank"]
            if state is not None
            else (
                (e, self.structures.bridge(self.samples[e["sample"]]["character"], e["path"]))
                for e in reviewed_bank(archive, repo, self.samples)
            )
        )
        for entry, bridge in records:
            if collect_index:
                self.prepared_bank.append((entry, bridge))
            region = Region(self.samples[entry["sample"]], entry["path"], entry["indices"])
            canonical, variant, role, layout, size = entry["key"].split(":")
            self.parts[canonical, variant, int(size)].append((region, role, layout))
            self.by_region[region.char, region.path].append(region)
            if bridge:
                self.bridges[bridge].append(region)
        self.strict = archive.get("strict", False)
        self.strict_singles = (
            {(digest, i) for digest, i, _, strong in archive["singles"] if strong}
            if self.strict
            else set()
        )
        args = archive["singles"], self.samples, self.structures, self.strict
        if state is not None:
            self.strokes = load_pool(index, state, self.samples, self.structures, self.strict)
        elif repo.frame_slots:
            self.strokes = FrameStrokePool(*args, repo.frame_slots)
        else:
            self.strokes = StrokePool(*args)
        self.descriptor = lru_cache(8192)(self._descriptor)
        self.placements = {}
        self.walk_tails = []
        self.outline_repair = None
        if state is not None:
            self.walk_tails = [
                (cost, restore_region(self.samples, key)) for cost, key in state["walk"]
            ]
        elif repo.local_roles:
            from .local_assembly import walk_donors

            self.walk_tails = walk_donors(self.samples.values(), repo)

    def components(self, char, graph, node, ids, target, is_root):
        if not is_root and node.confidence < 0.8:
            return []
        base = pack(target)
        neighbors = [(ref, ref) for i, ref in enumerate(self.packed_refs) if i not in ids]
        rules = self.repo.rules.get((char, node.path), {})
        choices = {
            self.uid(region): (score, region)
            for score, region, *_ in super().components(char, graph, node, ids, target, is_root)
        }
        # An intact recorded root can otherwise drop out of the six proposals
        # before the experimental ranker ever sees it. Keep it for right-side
        # components for which the hierarchy already confirms correspondence.
        intact = set()
        if self.repo.recheck_parts and not is_root and node.role == "right":
            bridge = self.structures.bridge(char, node.path)
            if not bridge and node.canonical == node.glyph_variant and node.canonical in self.roots:
                # Recheck candidates whose root correspondence failed on aspect
                # ratio. Verify each ordered stroke after fitting the two boxes.
                root_lines = reference(self.repo.get(node.canonical))
                if len(root_lines) == len(target):

                    def signature(lines):
                        low, high = bounds(lines)
                        return np.array(
                            [
                                stations((line - low) / np.maximum(high - low, 1e-8), 16)[0]
                                for line in lines
                            ]
                        )

                    gaps = np.linalg.norm(signature(root_lines) - signature(target), axis=-1)
                    if gaps.mean() < 0.12 and gaps.mean(1).max() < 0.16 and gaps.max() < 0.37:
                        bridge = node.canonical
            for digest in self.roots.get(bridge, ()):
                sample = self.samples[digest]
                region = Region(sample, "root", list(range(len(sample["strokes"]))))
                intact.add(self.uid(region))
                choices.setdefault(self.uid(region), (0.0, region))
        for (source, path), (verdict, _, _, stage) in rules.items():
            if verdict != "accepted_trial" and not (
                self.author_stage and stage == "future_author_trial"
            ):
                continue
            if path == "root":
                regions = [
                    Region(self.samples[d], path, range(len(self.samples[d]["strokes"])))
                    for d in self.roots.get(source, ())
                ]
            else:
                regions = self.by_region[source, path]
            for region in regions:
                choices.setdefault(self.uid(region), (0.0, region))
        lo, hi = bounds(target)
        dest = (lo + hi) * 0.5
        out = []
        for prior, region in choices.values():
            if region.char == char:
                continue
            rule = rules.get((region.char, region.path))
            author_trial = bool(rule and self.author_stage and rule[3] == "future_author_trial")
            if rule and rule[0] != "accepted_trial" and not author_trial:
                continue
            if not rule and not is_root:
                src = self.descriptor(region.char, region.path)
                dst = self.descriptor(char, node.path)
                difference = np.linalg.norm(src - dst, axis=-1)
                if difference.mean() > 0.18 or difference.max() > 0.42:
                    continue
            a, b = bounds(region.lines)
            if min(b - a) < 1e-7 or min(hi - lo) < 1e-7:
                continue
            full = (hi - lo) / (b - a)
            center = (a + b) * 0.5
            modes = rule[1] if rule and not author_trial else ("fill", "limited", "uniform")
            best = None
            for mode in modes:
                cap = {
                    "fill": float("inf"),
                    "limited": 1.15 if rule and not author_trial else 1.30,
                    "uniform": 1.0,
                }[mode]
                axes = np.minimum(full, full.min() * cap)
                placed = [(line - center) * axes + dest for line in region.lines]
                crossings = extra_crossings(placed, base, neighbors)
                score = (
                    crossings * 2.0
                    + abs(np.log(axes[0] / axes[1])) * 0.1
                    + (0.12 if mode != "fill" else 0.0)
                )
                score += 0.2 * prior
                if len(placed) == len(target):
                    score += 1.5 * np.mean(
                        [geometry_cost(line, anchor) for line, anchor in zip(placed, target)]
                    )
                if best is None or score < best[0]:
                    best = (score, mode, axes, crossings)
            if best is None or (author_trial and best[3]):
                continue
            score, mode, axes, _ = best
            self.placements[tuple(ids), self.uid(region)] = {
                "method": mode,
                "axis_ratio": round(float(max(axes) / min(axes)), 3),
                "source": region.char,
                "source_path": region.path,
                "target_path": node.path,
                "scope": "author_trial" if author_trial else "reviewed" if rule else "automatic",
            }
            out.append((score, region, axes, center, dest))
        if intact and any(self.uid(v[1]) in intact for v in out):
            clean = [
                v
                for v in out
                if self.uid(v[1]) in intact
                and self.placements[tuple(ids), self.uid(v[1])]["scope"] == "automatic"
                and not extra_crossings(
                    [(line - v[3]) * v[2] + v[4] for line in v[1].lines], base, neighbors
                )
            ]
            if clean and not rules:
                return sorted(clean, key=lambda item: item[0])[:6]
        return sorted(out, key=lambda item: item[0])[:6]

    @staticmethod
    def uid(region):
        return region.sample["digest"], region.path, tuple(region.indices)

    def rerank_singles(self, char, graph, glyph):
        if glyph["category"] not in ("A", "M"):
            return glyph
        groups, live, anchors = {}, {}, {}
        for src, stroke in zip(glyph["sources"], glyph["strokes"], strict=True):
            ids = tuple(src["slots"])
            if ids not in groups:
                groups[ids] = (src, [], [])
            _, indices, lines = groups[ids]
            if src["source_raw_order"] is not None:
                indices.append(src["source_raw_order"] - 1)
            lines.append(np.array([(p["x"], p["y"]) for p in stroke["points"]]))
        for ids, (_, _, lines) in groups.items():
            live[ids] = pack(lines)
            anchors[ids] = pack([self.active_refs[i] for i in ids])
        replacements = {}
        for ids, (src, _, current) in reversed(list(groups.items())):
            if src["kind"] != "author_single_stroke":
                continue
            (index,) = ids
            anchor = self.active_refs[index]
            baseline = anchors[ids]
            neighbors = [
                (geometry, anchors[other]) for other, geometry in live.items() if other != ids
            ]
            current_crossings = extra_crossings(current, baseline, neighbors)
            if not current_crossings:
                continue
            choices = {}
            for variant in range(8):
                choice = self.strokes.choice(
                    char, index, graph.strokes[index].median, anchor, variant
                )
                if not choice:
                    break
                region, lines = choice
                uid = self.uid(region)
                if (char, index) in self.repo.frame_slots:
                    uid += (lines[0].tobytes(),)
                if uid in choices:
                    if (char, index) in self.repo.frame_slots:
                        continue
                    break
                crossings = extra_crossings(lines, baseline, neighbors)
                choices[uid] = (crossings, geometry_cost(lines[0], anchor), region, lines)
            if choices:
                crossings, _, region, lines = min(choices.values(), key=lambda item: item[:2])
                if crossings < current_crossings:
                    replacements[ids] = (region, lines)
                    live[ids] = pack(lines)
        if not replacements:
            return glyph
        result = []
        for ids, (src, indices, lines) in groups.items():
            if ids in replacements:
                region, lines = replacements[ids]
            else:
                region = (
                    Region(self.samples[src["source_sha256"]], src["path"], indices)
                    if indices
                    else None
                )
            result.append((ids, src["component"], region, lines))
        return self.output(char, glyph["category"], result)

    def generate(self, char, limit=1, replay=True):
        self.active_char = char
        if replay and len(self.by_char.get(char, ())) >= limit:
            results = super().generate(char, limit, replay)
            for glyph in results:
                glyph.update(placements=[], version="6.3.7")
            return results
        graph = self.structures.graph(char)
        self.placements = {}
        self.active_refs = reference(graph)
        self.packed_refs = [pack([line]) for line in self.active_refs]
        # The component selector already fits permitted axes. The inherited
        # candidate assembler therefore receives no additional scale cap.
        results = [
            self.rerank_singles(char, graph, glyph)
            for glyph in super().generate(
                char, limit, replay, comparison_cap=float("inf"), distinct_plans=True
            )
        ]
        if self.partial_groups:
            results = [self.restore_partial(graph, glyph) for glyph in results]
        if self.repo.local_roles:
            from .local_assembly import assemble

            results = [assemble(self, graph, glyph) for glyph in results]
        if char in self.repo.outline_roles:
            from .reviewed_outline import OutlineRepair

            if self.outline_repair is None:
                self.outline_repair = OutlineRepair(self, self.outline_index)
            results = [self.outline_repair.apply(char, g) for g in results]
        for glyph in results:
            regions = defaultdict(list)
            for source in glyph["sources"]:
                if source["kind"] == "author_complete_component":
                    key = (tuple(source["slots"]), source["source_sha256"], source["path"])
                    regions[key].append(source["source_raw_order"] - 1)
            glyph["placements"] = [
                dict(slots=list(ids), **self.placements[ids, (digest, path, tuple(indices))])
                for (ids, digest, path), indices in regions.items()
                if (ids, (digest, path, tuple(indices))) in self.placements
            ]
            glyph["version"] = "6.3.7"
        return results

    def restore_partial(self, graph, glyph):
        if glyph["category"] not in ("A", "M"):
            return glyph
        from .reviewed_placement import grouped

        groups = grouped(glyph, self.samples)
        changed = False
        for node in graph.components:
            ids = tuple(self.repo.slots[graph.character, node.path])
            offers = []
            for skip, region in self.partial_groups.get((node.canonical, node.glyph_variant), ()):
                tail = ids[skip:]
                if (
                    region.char == graph.character
                    or not tail
                    or not all((i,) in groups for i in tail)
                ):
                    continue
                target = [self.active_refs[i] for i in tail]
                low, high = bounds(region.lines)
                a, b = bounds(target)
                if min(high - low) < 1e-7:
                    continue
                axes = (b - a) / (high - low)
                axes = np.minimum(axes, min(axes) * 1.30)
                placed = [(l - (high + low) / 2) * axes + (a + b) / 2 for l in region.lines]
                neighbors = [
                    (pack(g[2]), pack([self.active_refs[i] for i in other]))
                    for other, g in groups.items()
                    if set(other).isdisjoint(tail)
                ]
                score = extra_crossings(placed, pack(target), neighbors) + 0.1 * abs(
                    np.log(axes[0] / axes[1])
                )
                offers.append((score, region, placed, tail))
            if not offers:
                continue
            _, region, placed, tail = min(offers, key=lambda q: q[0])
            for i in tail:
                del groups[(i,)]
            path = "single" if len(tail) == 1 else region.path + "/tail"
            groups[tail] = (
                node.canonical + "余部",
                Region(region.sample, path, region.indices),
                placed,
            )
            changed = True
        if not changed:
            return glyph
        missing = any(r is None for _, r, _ in groups.values())
        kind = (
            "M"
            if missing
            else "A"
            if any(r.path == "single" for _, r, _ in groups.values())
            else "P"
        )
        return self.output(graph.character, kind, [(ids, *v) for ids, v in groups.items()])
