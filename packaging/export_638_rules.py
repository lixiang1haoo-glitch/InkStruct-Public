"""Reproduce the 6.3.8 structure overlay from the checksummed 6.3.7 snapshot."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sqlite3
import tempfile


OVERLAY_SQL = """
            CREATE TABLE g638_component_requirements (
                form TEXT PRIMARY KEY, requirement TEXT NOT NULL
            );
            INSERT INTO g638_component_requirements VALUES ('mound-left','ear-turn-and-stem');

            CREATE TABLE g638_component_stroke_roles (
                label TEXT NOT NULL, ordinal INTEGER NOT NULL, role TEXT NOT NULL,
                PRIMARY KEY (label,ordinal)
            );
            INSERT INTO g638_component_stroke_roles VALUES
                ('衤',2,'fold-left'), ('衤',4,'short-left'), ('衤',5,'dot-right'),
                ('而',4,'short-frame'), ('卩',1,'short-frame'),
                ('歹',3,'fold-left'), ('歹',4,'dot-right'),
                ('丑形折竖',1,'long-frame'), ('丑形折竖',2,'upright'),
                ('丑形横组',1,'crossbar'), ('丑形横组',2,'basebar');

            CREATE TABLE g638_group_alternates (
                label TEXT PRIMARY KEY, first_ordinal INTEGER NOT NULL,
                length INTEGER NOT NULL, donor_root TEXT NOT NULL
            );
            INSERT INTO g638_group_alternates VALUES ('歹',2,3,'夕');

            UPDATE occurrences SET glyph_label='丑形折竖', family=NULL, form_id=NULL, status='local_group'
            WHERE character='丑' AND path='root.0';
            UPDATE occurrences SET glyph_label='丑形横组', family=NULL, form_id=NULL, status='local_group'
            WHERE character='丑' AND path='root.1';
        """

def export(base, output):
    lock = json.loads(Path(__file__).with_name("public-resources.lock.json").read_bytes())
    prior = base.read_bytes()
    rules = lock["generation_structure_638"]
    if sha256(prior).hexdigest() != rules["snapshot_sha256"]:
        raise ValueError("Unexpected 6.3.7 input database")
    with tempfile.TemporaryDirectory() as folder:
        db_path = Path(folder) / "generation-v2-638.sqlite3"
        db_path.write_bytes(prior)
        with closing(sqlite3.connect(db_path)) as db, db:
            db.executescript(OVERLAY_SQL)
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Invalid structure overlay")
        revised = db_path.read_bytes()
    if sha256(revised).hexdigest() != rules["file_sha256"]:
        raise ValueError("Structure overlay differs from the approved trial")
    packed = lzma.compress(revised, preset=6)
    if sha256(packed).hexdigest() != rules["packed_sha256"]:
        raise ValueError("Packed structure overlay checksum mismatch")
    with output.open("xb") as stream:
        stream.write(packed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.base, args.output)
