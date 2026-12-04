"""Use the installed generation rules with the author's own recorded samples."""

from hashlib import sha256
from .v2_engine import V2Engine, V2Repository, V2Structures, reviewed_bank
from .reviewed_placement import ReviewedPlacementEngine
from .feedback_engine import RepairRules
from ..v636.archive import build as build_archive
from ..samples import sha256_file


def rules_path(repo):
    return repo.path.with_name("generation-v2.sqlite3")


def build(samples, repo, progress, strict):
    structures = V2Structures(V2Repository(repo, rules_path(repo)))
    supported = set(structures.repo.characters())
    samples = [s for s in samples if s["character"] in supported]
    if not samples:
        raise ValueError("样本中没有结构库支持的汉字。")
    archive = build_archive(samples, structures, progress, strict=strict)
    if isinstance(structures, V2Structures) and structures.repo.ink_checks:
        by_digest = {s["digest"]: s for s in archive["samples"]}
        if structures.repo.local_roles:
            from .local_assembly import rejected_roof_crops

            archive["rejected_roof_crops"] = rejected_roof_crops(
                archive, by_digest, structures.repo
            )
        if structures.repo.recheck_parts:
            from inkstruct.v634.archive import Region
            from .source_ownership import partial_tail

            archive["partial_groups"] = []
            for entry in archive["bank"]:
                label = entry["key"].split(":")[0]
                if label not in ("乞", "要"):
                    continue
                reg = Region(by_digest[entry["sample"]], entry["path"], entry["indices"])
                skip = partial_tail(structures.repo.ink_checks[label], reg, structures.repo)
                if skip:
                    archive["partial_groups"].append(dict(entry, skip=skip))
        archive["bank"] = list(reviewed_bank(archive, structures.repo, by_digest))
    return archive


class Engine:
    def __init__(self, repo, archive, index=None, outline=None):
        path = rules_path(repo)
        if sha256_file(path) != archive["structure_v2_sha256"]:
            raise ValueError("结构库 v2 已更新，请重新建档。")
        self.base = V2Engine(V2Repository(repo, path), archive, index=index, outline=outline)
        sample_set = sha256("\n".join(sorted(self.base.samples)).encode()).hexdigest()
        profile = APPROVED_PROFILE.get(sample_set, "")
        self.refiner = ReviewedPlacementEngine(self.base, archive, RepairRules(path), path, profile)

    def generate(self, char, limit=1, replay=True):
        candidates = self.base.generate(char, limit, replay)
        if candidates and candidates[0]["category"] != "R":
            candidates[0], _ = self.refiner.refine(char, candidates[0])
        for candidate in candidates:
            candidate["version"] = "6.3.7"
        return candidates


APPROVED_PROFILE = {
    "a2ca0b414b418fc2d83fd32f9b0ff52f8b87a159f68d38a3ab40abd48caed574": "103a5677264614c102d8acf97cb1de3abec6eedbbb0e242a506767708dfbad6b"
}
