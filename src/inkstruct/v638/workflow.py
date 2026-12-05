"""Build and use the reviewed 6.3.8 author archive through the desktop workflow."""

from hashlib import sha256

from ..generation_workflow import structure_v2_path
from ..samples import sha256_file
from ..v637.feedback_engine import RepairRules
from ..v637.reviewed_placement import ReviewedPlacementEngine
from ..v637.workflow import APPROVED_PROFILE, build as build_base
from .ownership import prepare_ownership
from .roles import RoleAssembler, RoleRepository


def rules_path(repo):
    return structure_v2_path(repo.path, "v638")


def build(samples, repo, check, strict):
    # Use the established extraction and add the reviewed ownership checks
    # before publishing transfer records. Replay still reads the original ink.
    archive = build_base(samples, repo, check, strict)
    revised, _ = prepare_ownership(archive, RoleRepository(repo, rules_path(repo)), check)
    return revised


class Engine:
    def __init__(self, repo, archive, index=None, outline=None):
        path = rules_path(repo)
        if sha256_file(path) != archive["structure_v2_sha256"]:
            raise ValueError("6.3.8 结构库已更新，请重新建档。")
        self.base = RoleAssembler(RoleRepository(repo, path), archive, index=index, outline=outline)
        sample_set = sha256("\n".join(sorted(self.base.samples)).encode()).hexdigest()
        self.refiner = ReviewedPlacementEngine(
            self.base,
            archive,
            RepairRules(path),
            path,
            APPROVED_PROFILE.get(sample_set, ""),
        )

    def generate(self, char, limit=1, replay=True):
        candidates = self.base.generate(char, limit, replay)
        if candidates and candidates[0]["category"] != "R":
            candidates[0], _ = self.refiner.refine(char, candidates[0])
        for i, glyph in enumerate(candidates):
            candidates[i] = self.base.restore_zuo_height(self.base.repair_roles(glyph))
            candidates[i]["version"] = "6.3.8"
        return candidates
