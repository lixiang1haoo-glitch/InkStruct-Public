"""Immutable 6.3.4 archive, generation batch and font adapter."""

import gzip
import json
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from ..assets.glyph_provider import GlyphMetrics
from ..fonts.core import encoded, sha, validate_trajectory, validate_summary
from ..generation_workflow import STRUCTURE_V2_METHODS, structure_v2_path, workflow_version, write
from ..samples import iter_index, sha256_file
from .archive import Structures, extract
from .engine import Engine

CATEGORIES = {"R": "整字回放", "P": "纯部件", "M": "混合", "S": "仅参考字形"}


def build_archive(writer, batch, repo, folder, cancelled=lambda: False, *, method="v634"):
    def check():
        if cancelled():
            raise InterruptedError("已取消建档")

    samples = []
    for raw in iter_index(Path(batch["index"])):
        check()
        if raw.writer_id != writer:
            raise ValueError("样本作者不符")
        strokes = [[[p.x, p.y, p.pressure, p.t_ms] for p in line.points] for line in raw.strokes]
        if not any(np.ptp(np.asarray(line)[:, :2], axis=0).max() >= 1e-8 for line in strokes):
            continue
        samples.append(
            dict(
                character=raw.character,
                id=raw.sample_id,
                digest=raw.source_sha256,
                pressure=raw.pressure_available,
                timing=raw.capture.get("timing_available") is not False,
                strokes=strokes,
            )
        )
    if not samples:
        raise ValueError("没有包含有效笔迹的样本。")
    if method in STRUCTURE_V2_METHODS:
        if method.startswith("v638"):
            from ..v638.workflow import build
        else:
            from ..v637.workflow import build
        archive = build(samples, repo, check, strict=method.endswith("-strict"))
        archive["structure_v2_sha256"] = sha256_file(structure_v2_path(repo.path, method))
    elif method in {"v636", "v636-strict"}:
        from ..v636.archive import build

        archive = build(samples, Structures(repo), check, strict=method == "v636-strict")
    else:
        bank, roots = extract(samples, Structures(repo), check)
        archive = dict(samples=samples, roots=roots, bank=bank)
    archive["writer"] = writer
    version = workflow_version(method)
    folder.mkdir(parents=True)
    path = folder / f"author{method[1:]}.json.gz"
    with gzip.open(path, "wb", compresslevel=2) as file:
        file.write(encoded(archive))
    record = dict(
        method=method,
        workflow_version=version,
        index_sha256=batch["index_sha256"],
        database_sha256=sha256_file(repo.path),
        effective_donors=len(archive["samples"]),
        path=str(path),
        sha256=sha256_file(path),
        source_samples=len(samples),
    )
    bank_count = len(archive["bank"])
    if "structure_v2_sha256" in archive:
        record["structure_v2_sha256"] = archive["structure_v2_sha256"]
        # Serialise immutable lookup tables once, then share them with all Windows workers.
        del archive
        from ..v637.prepared import prepare_core
        prepare_core(repo, record, check)
    write(folder / "application-build.json", record)
    return record, dict(
        profile=str(path),
        message=f"建档完成 · {len(samples)} 份原录 · {bank_count} 个可复用部件",
    )


def load_engine(repo, writer, profile, index=None, outline=None):
    if index is None:
        with gzip.open(profile["path"], "rt", encoding="utf8") as file:
            archive = json.load(file)
    else:
        from ..v637.prepared import mapped_archive
        archive = mapped_archive(index)
    if archive["writer"] != writer:
        raise ValueError("档案作者不符")
    if profile.get("method") in {"v638", "v638-strict"}:
        from ..v638.workflow import Engine as ReviewedEngine
        return ReviewedEngine(repo, archive, index, outline)
    if profile.get("method") in {"v637", "v637-strict"}:
        from ..v637.workflow import Engine as StructureEngine
        return StructureEngine(repo, archive, index, outline)
    if profile.get("method") in {"v636", "v636-strict"}:
        from ..v636.engine import Engine as AuthorEngine

        return AuthorEngine(repo, archive)
    return Engine(repo, archive)


def worker_start(database, writer, profile, index=None, outline=None):
    from ..structures import StructureRepository

    global _worker_engine
    _worker_engine = load_engine(StructureRepository(database), writer, profile, index, outline)


def compute(engine, char, limit, replay):
    try:
        candidates = engine.generate(char, limit, replay)
        unique = {}
        for candidate in candidates:
            adapt(candidate)
            key = sha(
                encoded([[(p["x"], p["y"]) for p in s["points"]] for s in candidate["strokes"]])
            )
            unique.setdefault(key, candidate)
        originals = list(unique.values())
        if not originals:
            raise ValueError("没有通过校验的原候选")
        added = []
        if 2 <= len(originals) < limit and all(c.get("version") == "6.3.8" for c in originals):
            from ..v638.interpolation_sources import supplement

            # A rejected trial must not discard the original writings or previously
            # accepted interpolations for this character.
            try:
                for candidate in supplement(originals, limit):
                    try:
                        adapt(candidate)
                    except (KeyError, ValueError):
                        continue
                    added.append(candidate)
            except (KeyError, ValueError, ArithmeticError):
                pass
        final = originals + added
        data = gzip.compress(encoded(final), compresslevel=2, mtime=0)
        required = [[p["category"] for p in c["interpolation"]["parents"]] for c in added]
        return data, [c["category"] for c in final], required, None
    except (KeyError, ValueError) as error:
        return None, [], [], str(error)


def worker_compute(char, limit, replay):
    return compute(_worker_engine, char, limit, replay)


def results(repo, writer, profile, chars, limit, replay, workers, cancelled):
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    from collections import deque
    from multiprocessing import get_context
    from ..generation_parallel import worker_count

    count = worker_count(len(chars), workers)
    index = outline = None
    if profile.get("method") in STRUCTURE_V2_METHODS:
        from ..v637.prepared import prepare_core, prepare_outline
        def check():
            if cancelled():
                raise InterruptedError("已取消索引准备")
        try:
            index = prepare_core(repo, profile, check)
            outline = prepare_outline(repo, profile, index, chars, replay, limit, check)
        except InterruptedError:
            return
    completed = 0
    if count > 1:
        pending = deque()
        remaining = iter(chars)
        try:
            with ProcessPoolExecutor(
                count,
                mp_context=get_context("spawn"),
                initializer=worker_start,
                initargs=(repo.path, writer, profile, index, outline),
            ) as pool:
                try:
                    while not cancelled():
                        while len(pending) < count * 2 and (c := next(remaining, None)):
                            pending.append((c, pool.submit(worker_compute, c, limit, replay)))
                        if not pending:
                            return
                        char, job = pending.popleft()
                        result = job.result()
                        completed += 1
                        yield char, result
                finally:
                    for _, job in pending:
                        job.cancel()
            return
        except (BrokenProcessPool, OSError):
            pass  # Resume after the last accepted character using the same archive.
    engine = load_engine(repo, writer, profile, index, outline)
    for char in chars[completed:]:
        if cancelled():
            return
        yield char, compute(engine, char, limit, replay)


def run(
    output,
    writer,
    requested,
    repo,
    profile,
    progress,
    cancelled,
    manifest,
    limit,
    replay,
    workers=1,
):
    output.mkdir(parents=True)
    write(output / "target-manifest.json", manifest)
    info = dict(
        schema=f"inkstruct_{profile.get('method', 'v634').split('-')[0][1:]}_run_v1",
        writers=[writer],
        method=profile.get("workflow_version", "6.3.4"),
        version=profile.get("workflow_version", "6.3.4"),
        characters=[],
        requested_characters=requested,
        failed=[],
        files={},
        categories={},
        profile=profile,
        created_at=datetime.now(UTC).isoformat(),
        status="running",
    )
    write(output / "protocol.json", info)
    counts = Counter()
    for char, (data, categories, required, error) in results(
        repo, writer, profile, requested, limit, replay, workers, cancelled
    ):
        if error:
            info["failed"].append(dict(character=char, reason=error))
        else:
            (output / f"{ord(char):04X}.json.gz").write_bytes(data)
            info["files"][char] = sha(data)
            info["categories"][char] = categories
            if required:
                info.setdefault("interpolation_parent_categories", {})[char] = required
            info["characters"].append(char)
            counts[categories[0]] += 1
        if progress:
            progress(
                dict(
                    completed_count=len(info["characters"]),
                    failed_count=len(info["failed"]),
                    requested_count=len(requested),
                    character=char,
                )
            )
    attempted = set(info["characters"]) | {row["character"] for row in info["failed"]}
    info["pending"] = [c for c in requested if c not in attempted]
    info["status"] = (
        "cancelled"
        if info["pending"]
        else "completed_with_errors"
        if info["failed"]
        else "completed"
    )
    write(output / "protocol.json", info)
    result = dict(
        status=info["status"],
        completed_count=len(info["characters"]),
        failed_count=len(info["failed"]),
        completed_preview="".join(info["characters"][:24]),
        categories=counts,
        variant_character_count=sum(len(v) > 1 for v in info["categories"].values()),
    )
    if profile.get("method") in {"v638", "v638-strict"}:
        pools = info["categories"].values()
        result["interpolation"] = {
            "original_candidates": sum(sum(kind != "I" for kind in pool) for pool in pools),
            "attempted_characters": sum(2 <= sum(k != "I" for k in pool) < limit for pool in pools),
            "supplemented_characters": len(info.get("interpolation_parent_categories", {})),
            "filled_characters": sum("I" in pool and len(pool) == limit for pool in pools),
            "expected_candidates": limit,
        }
    write(output / "summary.json", result)
    return result


def records(root, writer, protocol, characters):
    from ..fonts.importer import _read

    if protocol["writers"] != [writer]:
        raise ValueError("生成批次作者不符")
    for char in characters:
        if not isinstance(char, str) or len(char) != 1:
            raise ValueError("批次字符无效")
        path = root / f"{ord(char):04X}.json.gz"
        if sha256_file(path) != protocol["files"][char]:
            raise ValueError("字形文件校验失败：" + char)
        candidates = _read(path)
        if [c["category"] for c in candidates] != protocol["categories"][char] or any(
            c["character"] != char for c in candidates
        ):
            raise ValueError("候选与批次清单不一致")
        if "I" in protocol["categories"][char]:
            from ..v638.interpolation_sources import validate_parents

            validate_parents(candidates)
            required = [[p["category"] for p in c["interpolation"]["parents"]]
                        for c in candidates if c["category"] == "I"]
            if required != protocol.get("interpolation_parent_categories", {}).get(char):
                raise ValueError("插值生成来源分类与批次清单不符")
        for candidate in candidates:
            yield (
                candidate,
                None,
                {
                    "stroke_sources": candidate["sources"],
                    "legacy_source_hash": sha(encoded(candidate)),
                },
                protocol,
            )


def adapt(candidate):
    char, strokes, sources = (candidate[k] for k in ("character", "strokes", "sources"))
    if len(strokes) != len(sources) or any(s["order"] != i for i, s in enumerate(sources, 1)):
        raise ValueError("字形来源与笔迹数不符")
    refs = [s["order"] for s in sources if s["kind"] == "reference"]
    version = candidate.get("version", "6.3.4")
    singles = [
        s["order"] for s in sources if s["kind"] == "author_single_stroke" and version in {"6.3.6", "6.3.7", "6.3.8"}
    ]
    author = [
        s["order"]
        for s in sources
        if s["kind"] == "author_complete_component" or s["order"] in singles
    ]
    kind = candidate["category"]
    if kind == "I":
        valid = version == "6.3.8" and all(s["kind"] == "interpolated" for s in sources)
        refs = [s["order"] for s in sources if s["uses_reference"]]
        author = [s["order"] for s in sources if not s["uses_reference"]]
    elif kind == "R":
        valid = len(author) == len(strokes) and all(
            s["character"] == char and s["path"] == "root" for s in sources
        )
    elif kind == "P":
        valid = (
            len(author) == len(strokes)
            and not singles
            and (version in {"6.3.6", "6.3.7", "6.3.8"} or len({tuple(s["slots"]) for s in sources}) >= 2)
        )
    elif kind == "A":
        valid = bool(singles) and len(author) == len(strokes)
    elif kind == "M":
        valid = bool(refs and author)
    else:
        valid = kind == "S" and len(refs) == len(strokes)
    if not valid or any(
        s["character"] == char for s in sources if kind not in {"I", "R"} and s["kind"] != "reference"
    ):
        raise ValueError("候选的来源分类与证据矛盾")
    glyph = dict(
        schema_version="inkfont_trajectory_v1",
        character=char,
        strokes=strokes,
        coordinate_space="em-y-down-baseline-0.88",
    )
    summary = dict(
        source_kind="generated",
        author_source_status="reference_only"
        if len(refs) == len(strokes)
        else "partial"
        if refs
        else "complete",
        task_status="completed",
        protocol_status="valid",
        review_status="unreviewed",
        generation_version=version,
        generation_method=version,
        generation_mode="same_character" if kind == "R" else "cross_character",
        generation_category=kind,
        component_keys=sorted({s["component"] for s in sources if s.get("component")}),
        author_strokes=author,
        reference_strokes=refs,
        unknown_strokes=[],
    )
    if kind == "I":
        summary.update(generation_mode="interpolation", interpolation=candidate["interpolation"])
    validate_trajectory(glyph)
    validate_summary(summary, len(strokes))
    return glyph, asdict(GlyphMetrics()), summary
