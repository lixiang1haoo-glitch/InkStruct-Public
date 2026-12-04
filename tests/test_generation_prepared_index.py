from hashlib import sha256

from inkstruct.v637.prepared import snapshot


def test_index_reuse_and_recovery_preserve_existing_readers(tmp_path):
    profile = dict(
        path=str(tmp_path / "author637.json.gz"),
        sha256="a",
        database_sha256="b",
        structure_v2_sha256="c",
    )
    builds = []

    def create(folder):
        builds.append(folder)
        (folder / "data").write_bytes(b"verified lookup")

    first = snapshot(profile, "author", create)
    assert snapshot(profile, "author", create) == first
    assert len(builds) == 1

    (first / "data").write_bytes(b"interrupted write")
    second = snapshot(profile, "author", create)
    assert first != second and (second / "data").read_bytes() == b"verified lookup"
    profile["structure_v2_sha256"] = sha256(b"new rules").hexdigest()
    third = snapshot(profile, "author", create)
    assert third != second
    assert (second / "data").read_bytes() == (third / "data").read_bytes()
