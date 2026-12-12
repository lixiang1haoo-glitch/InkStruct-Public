"""Immutable author indexes. Workers map numeric tables and fetch original pen paths on demand."""

from collections import defaultdict
from functools import lru_cache
import gzip
import json
import mmap
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import numpy as np

from ..samples import sha256_file
from ..v634.archive import Region
from ..v636.singles import slot_context, StrokePool
from .common_ink import FrameStrokePool


def dump(path, data):
    def scalar(value):
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError(type(value).__name__)

    with path.open("w", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, separators=(",", ":"), default=scalar)


def read(path):
    return json.loads(path.read_bytes())


def snapshot(profile, kind, create):
    """Publish only complete generations. Concurrent readers retain their own directory."""
    parent = Path(profile["path"]).parent
    pointer = parent / f"prepared-{kind}-v1.json"
    identity = [profile[k] for k in ("sha256", "database_sha256", "structure_v2_sha256")]
    try:
        record = read(pointer)
        folder = parent / record["directory"]
        if (
            folder.parent == parent
            and record["identity"] == identity
            and record["files"]
            and all(
                Path(k).name == k and sha256_file(folder / k) == v
                for k, v in record["files"].items()
            )
        ):
            return folder
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with tempfile.TemporaryDirectory(dir=parent, prefix="index-build-") as stage:
        folder = Path(stage) / ("index-" + uuid4().hex)
        folder.mkdir()
        create(folder)
        files = {f.name: sha256_file(f) for f in folder.iterdir()}
        published = parent / folder.name
        folder.rename(published)
        pending = Path(stage) / "ready.json"
        dump(pending, dict(directory=published.name, identity=identity, files=files))
        os.replace(pending, pointer)
    return published


class Sample(dict):
    def __init__(self, row, fetch):
        super().__init__(row)
        self.fetch = fetch

    def __getitem__(self, key):
        if key == "strokes":
            return self.fetch(*super().__getitem__("ink_range"))
        return super().__getitem__(key)


def mapped_archive(folder):
    archive = read(folder / "archive.json")
    with (folder / "ink.bin").open("rb") as file:
        mapping = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)

    @lru_cache(256)
    def fetch(start, end):
        return json.loads(mapping[start:end])

    archive["samples"] = [Sample(row, fetch) for row in archive["samples"]]
    return archive


def region_key(region):
    return region.sample["digest"], region.path, list(region.indices)


def restore_region(samples, key):
    digest, path, indices = key
    return Region(samples[digest], path, indices)


def donors(rows):
    return [(region_key(r), center.tolist(), radius) for r, center, radius in rows]


def save_core(folder, archive, engine):
    samples = []
    with (folder / "ink.bin").open("wb") as file:
        for sample in archive["samples"]:
            row = sample.copy()
            start = file.tell()
            file.write(json.dumps(row.pop("strokes"), separators=(",", ":")).encode())
            samples.append(dict(row, ink_range=[start, file.tell()]))
    dump(folder / "archive.json", dict(archive, samples=samples))
    pool = engine.strokes
    for i, values in enumerate(pool.features):
        np.save(folder / f"feature-{i}.npy", values, allow_pickle=False)
    state = dict(
        bank=engine.prepared_bank,
        walk=[(score, region_key(r)) for score, r in engine.walk_tails],
        features=len(pool.features),
        regions=donors(pool.regions),
        by_type=pool.by_type,
        by_context=list(pool.by_context.items()),
    )
    if isinstance(pool, FrameStrokePool):
        state.update(
            frames=donors(pool.frame_donors),
            soil_slots=list(pool.soil_slots.items()),
            soil_donors=[
                (pos, [(score, region_key(r)) for score, r in rows])
                for pos, rows in pool.soil_donors.items()
            ],
        )
    dump(folder / "pool.json", state)


def load_pool(folder, state, samples, structures, strict):
    frames = structures.repo.frame_slots
    cls = FrameStrokePool if frames else StrokePool
    pool = cls.__new__(cls)
    pool.strict = strict
    pool.authors_chars = {row["character"] for row in samples.values()}
    pool.contexts = lru_cache(256)(lambda char: slot_context(structures.graph(char)))
    pool.by_type = state["by_type"]
    pool.by_context = {tuple(k): v for k, v in state["by_context"]}
    pool.features = [
        np.load(folder / f"feature-{i}.npy", mmap_mode="r", allow_pickle=False)
        for i in range(state["features"])
    ]

    def restored(rows):
        return [
            (restore_region(samples, key), np.asarray(center), radius)
            for key, center, radius in rows
        ]

    pool.regions = restored(state["regions"])
    pool.prepare_lookup()
    if frames:
        pool.frames = frames
        pool.frame_choices = {}
        pool.frame_donors = restored(state["frames"])
        pool.frame_keys = {(r.sample["digest"], r.indices[0]) for r, _, _ in pool.frame_donors}
        pool.soil_slots = {tuple(k): v for k, v in state["soil_slots"]}
        pool.soil_donors = {
            pos: [(score, restore_region(samples, key)) for score, key in rows]
            for pos, rows in state["soil_donors"]
        }
    return pool


def prepare_core(repo, profile, check=lambda: None):
    from .v2_engine import V2Engine, V2Repository

    def create(folder):
        check()
        with gzip.open(profile["path"], "rt", encoding="utf8") as file:
            archive = json.load(file)
        from ..generation_workflow import structure_v2_path

        method = profile["method"]
        database = structure_v2_path(repo.path, method)
        if method.startswith("v638"):
            from ..v638.roles import RoleAssembler, RoleRepository

            engine = RoleAssembler(RoleRepository(repo, database), archive, collect_index=True)
            engine.save_role_index(folder)
        else:
            engine = V2Engine(V2Repository(repo, database), archive, collect_index=True)
        check()
        save_core(folder, archive, engine)

    return snapshot(profile, "author", create)


def prepare_outline(repo, profile, core, chars, replay, limit, check):
    """Prepare shape search once, only when at least one target needs synthesized alternatives."""
    import sqlite3
    from contextlib import closing
    from .v2_engine import V2Repository
    from .reviewed_outline import OutlineRepair

    from ..generation_workflow import structure_v2_path

    database = structure_v2_path(repo.path, profile["method"])
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        targets = {
            c for (c,) in db.execute("SELECT DISTINCT character FROM reviewed_outline_roles")
        }
    needed = targets.intersection(chars)
    if not needed:
        return None
    archive = mapped_archive(core)
    if replay:
        from collections import Counter

        counts = Counter(s["character"] for s in archive["samples"])
        if all(counts[c] >= limit for c in needed):
            return None

    def create(folder):
        from types import SimpleNamespace

        check()
        samples = {s["digest"]: s for s in archive["samples"]}
        strict = archive.get("strict", False)
        context = SimpleNamespace(
            samples=samples,
            repo=V2Repository(repo, database),
            strict=strict,
            strict_singles={(d, i) for d, i, _, strong in archive["singles"] if strong}
            if strict
            else set(),
        )
        outline = OutlineRepair(context)
        check()
        order = {digest: i for i, digest in enumerate(samples)}
        for name in ("shapes", "source_shapes", "source_cost", "double_fold", "frames"):
            np.save(folder / (name + ".npy"), getattr(outline, name), allow_pickle=False)
        np.save(
            folder / "raw.npy",
            np.asarray(
                [(order[r.sample["digest"]], r.indices[0]) for r in outline.raw], dtype=np.int32
            ).reshape(-1, 2),
            allow_pickle=False,
        )
        dump(
            folder / "labels.json",
            {
                k: [(s["digest"], p, ids) for s, p, ids in rows]
                for k, rows in outline.by_label.items()
            },
        )

    return snapshot(profile, "outline", create)


class RawRegions:
    def __init__(self, folder, samples):
        self.keys = np.load(folder / "raw.npy", mmap_mode="r", allow_pickle=False)
        self.samples = list(samples.values())

    def __len__(self):
        return len(self.keys)

    def __getitem__(self, index):
        row, stroke = self.keys[index]
        return Region(self.samples[int(row)], "single", [int(stroke)])


def read_outline(outline, folder, samples):
    for name in ("shapes", "source_shapes", "source_cost", "double_fold", "frames"):
        setattr(outline, name, np.load(folder / (name + ".npy"), mmap_mode="r", allow_pickle=False))
    outline.raw = RawRegions(folder, samples)
    outline.by_label = defaultdict(
        list,
        {
            k: [(samples[d], p, ids) for d, p, ids in rows]
            for k, rows in read(folder / "labels.json").items()
        },
    )
