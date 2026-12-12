from pathlib import Path
from types import SimpleNamespace

import pytest

from inkstruct import resource_delete as deletion
from inkstruct.document.form_recognition import table_addresses
from inkstruct.symbol_revisions import replace_completed
from test_symbol_capture import specimen_args
from test_symbol_revisions import captured


def test_owned_file_permanent_delete_and_scope(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    item = library / "font.inkfont"
    item.write_bytes(b"selected")
    external = tmp_path / "external.inkfont"
    external.write_bytes(b"original")
    with pytest.raises(ValueError, match="受管理"):
        deletion.delete_resource(external, library, "permanent")
    with pytest.raises(ValueError, match="明确"):
        deletion.delete_resource(item, library, None)
    assert item.is_file()
    deletion.delete_resource(item, library, "permanent")
    assert not item.exists() and external.read_bytes() == b"original"


def test_unavailable_recycle_never_permanently_deletes(tmp_path, monkeypatch):
    item = tmp_path / "font.inkfont"
    item.write_bytes(b"preserve")
    class Refused:
        def __init__(self, path):
            assert Path(path) == item
        def moveToTrash(self):
            return False
        def errorString(self):
            return "fixture: recycle unavailable"
    monkeypatch.setattr(deletion.QtCore, "QFile", Refused)
    with pytest.raises(OSError, match="recycle unavailable"):
        deletion.delete_resource(item, tmp_path, "trash")
    assert item.read_bytes() == b"preserve"


def test_table_addresses_use_printed_cells_and_ignore_other_tables():
    first = [(10, 10, 36, 25), (51, 10, 16, 25), (10, 40, 36, 25), (51, 40, 16, 25)]
    second = [(x+100, y, w, h) for x,y,w,h in first]
    addresses = table_addresses(first+second, 8)
    assert addresses[first[1]] == "表 1 · B1"
    assert addresses[first[3]] == "表 1 · B2"
    assert addresses[second[1]] == "表 2 · B1"


def test_rerecord_replaces_same_slot_without_leaving_a_backup(tmp_path):
    task, repository, storage, before = captured(tmp_path)
    item = task.items[6]
    path = next(p for p in before if p.stem == item.sample_id)
    args = specimen_args("B", strokes=2)
    canvas = SimpleNamespace(trajectory=args["trajectory"], width=lambda: args["canvas_width"],
                             height=lambda: args["canvas_height"], devicePixelRatioF=lambda: 1.5)
    replace_completed(tmp_path, task, item, storage, canvas)
    assert path.read_bytes() != before[path]
    assert all(p.read_bytes() == raw for p, raw in before.items() if p != path)
    restored = repository.load(repository.path_for(task.task_id))
    assert restored.items[6].sample_id == item.sample_id and restored.completed_count == 8
    assert not list(tmp_path.rglob("*.bak")) and not list(tmp_path.rglob("ready.json"))


def test_rerecord_bad_new_ink_preserves_previous_files(tmp_path):
    task, repository, storage, before = captured(tmp_path)
    canvas = SimpleNamespace(trajectory=specimen_args()["trajectory"], width=lambda: 0,
                             height=lambda: 0, devicePixelRatioF=lambda: 1)
    with pytest.raises(ValueError):
        replace_completed(tmp_path, task, task.items[6], storage, canvas)
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert not list(tmp_path.rglob("ready.json"))



def test_rerecord_resume_after_replace_failure(tmp_path, monkeypatch):
    from inkstruct import symbol_revisions as revisions

    task, _, storage, before = captured(tmp_path)
    item = task.items[6]
    path = next(p for p in before if p.stem == item.sample_id)
    args = specimen_args("B", strokes=2)
    canvas = SimpleNamespace(trajectory=args["trajectory"], width=lambda: args["canvas_width"],
                             height=lambda: args["canvas_height"], devicePixelRatioF=lambda: 1.5)
    from handwriting_collector.paths import native_path
    real = revisions.os.replace
    def fail(src, dst):
        if native_path(dst) == native_path(path):
            raise PermissionError("file is temporarily open")
        return real(src, dst)
    with monkeypatch.context() as patch:
        patch.setattr(revisions.os, "replace", fail)
        with pytest.raises(PermissionError):
            replace_completed(tmp_path, task, item, storage, canvas)
    assert path.read_bytes() == before[path]
    revisions.finish_replacements(tmp_path, task)
    assert path.read_bytes() != before[path] and not list(tmp_path.rglob("ready.json"))
