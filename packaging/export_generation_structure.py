"""Project the reviewed structure v2 snapshot to the fields used for synthesis."""

import argparse
from contextlib import closing
import hashlib
import lzma
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

# Full review pages, hand-drawn samples and review comments are not runtime inputs.
COLUMNS = {
    "occurrences": "character,path,parent,glyph_label,family,position,form_id,status",
    "occurrence_strokes": "character,path,ordinal",
    "decomposition_review": "character,path,status WHERE status='split_needs_review'",
    "reuse_review_cases": "case_id,character,path,source_character,source_path",
    "reuse_review_decisions": "case_id,reference_decision,accepted_methods_json,rejected_methods_json,author_style_stage",
    "metadata": "key,value WHERE key IN ('decomposition_and_reuse_audit','common_shape_roles')",
    "reviewed_outline_roles": "*",
    "local_attachments": "*",
    "common_part_checks": "*",
    "common_part_roles": "*",
    "common_frame_slots": "*",
    "feedback_stroke_semantics": "*",
    "feedback_source_alignment": "*",
    "feedback_component_extraction": "*",
    "feedback_repair_targets": "*",
    "feedback_placement_rules": "*",
    "feedback_recording_keys": "*",
}


def export(snapshot, output):
    with TemporaryDirectory() as temp:
        path = Path(temp) / "generation-v2.sqlite3"
        with closing(sqlite3.connect(path.as_uri(), uri=True)) as db:
            db.execute("ATTACH DATABASE ? AS reviewed", (snapshot.resolve().as_uri() + "?mode=ro",))
            for table, selection in COLUMNS.items():
                cols, _, where = selection.partition(" WHERE ")
                condition = (" WHERE " + where) if where else ""
                db.execute(
                    f"CREATE TABLE {table} AS SELECT {cols} FROM reviewed.{table}{condition} ORDER BY rowid"
                )
            db.commit()
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        raw = path.read_bytes()
        output.write_bytes(lzma.compress(raw))
        return hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(export(args.snapshot, args.output))
