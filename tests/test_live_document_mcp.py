import os
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop collaboration")
def test_live_draft_edits_share_the_user_undo_history(tmp_path):
    script = r'''
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore, QtTest, QtWidgets
from inkstruct.assistant_settings import WORKSPACE_KEY
from inkstruct.editor.mixed import MixedWindow
from inkstruct.global_defaults import GlobalDefaultsStore
from inkstruct.document.flow_template import FlowTemplate

root = Path(sys.argv[1])
workspace = root / "documents"
workspace.mkdir()
app = QtWidgets.QApplication([])
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(root / "settings"))
settings = GlobalDefaultsStore.make_settings()
settings.setValue(WORKSPACE_KEY, str(workspace))
settings.sync()
source = "# 11\n\n| 11 | 22 |\n| --- | --- |\n| 33 | 44 |\n"
w = MixedWindow(source=source)
w.recovery_timer.setInterval(100_000)
w.resize(1110, 780)
w.show()

def wait(condition, timeout=18):
    remaining = timeout * 20
    while not condition():
        assert remaining > 0, w.status.text()
        QtTest.QTest.qWait(50)
        remaining -= 1

def ready():
    return w.snapshot and w.snapshot.revision == w.revision and w.canvas.snapshot is w.snapshot

def decide(label):
    dialog = app.activeModalWidget()
    assert isinstance(dialog, QtWidgets.QMessageBox)
    next(button for button in dialog.buttons() if button.text() == label).click()

def rpc(name, args=None):
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": name, "arguments": args or {}}},
    ]
    payload = b"".join(json.dumps(row).encode() + b"\n" for row in messages)
    with ThreadPoolExecutor(1) as pool:
        call = pool.submit(subprocess.run,
                           [sys.executable, "-B", "-m", "inkstruct.mcp_server", "--workspace", str(workspace)],
                           input=payload, capture_output=True, timeout=17)
        wait(call.done)
        result = call.result()
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout.splitlines()[-1])["result"]
    assert not response["isError"], response
    return response

def inspect(**options):
    return rpc("inspect_open_document", options)["structuredContent"]

def fit(doc, table):
    return rpc("edit_open_document", {"document_id": doc["document_id"], "tables": [{
        "node_id": table["node_id"], "expected_target": table["table"]["expected_target"], "fit_to_frame": True,
    }]})["structuredContent"]

def table(doc):
    return next(block for block in doc["blocks"] if block["kind"] == "table")

def overflow():
    return any(issue.code in {"table-page-width-overflow", "template-body-no-progress"}
               for issue in w.snapshot.diagnostics)

def undo():
    w.editor.setFocus()
    QtTest.QTest.keyClick(w.editor, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
    wait(ready)

try:
    wait(ready)
    node = next(node for node in w.markdown_document.nodes if node.kind == "table")
    w.apply_table_settings(node.node_id, replace(w.flow.table, total_width_mode="fixed", width_mm=270))
    wait(ready)
    assert overflow()
    assert inspect()["status"] == "not_shared"
    QtCore.QTimer.singleShot(50, lambda: decide("取消"))
    QtTest.QTest.mouseClick(w.live_document.button, QtCore.Qt.MouseButton.LeftButton)
    assert w.live_document.session is None
    QtCore.QTimer.singleShot(50, lambda: decide("允许协作"))
    QtTest.QTest.mouseClick(w.live_document.button, QtCore.Qt.MouseButton.LeftButton)
    before = inspect()
    assert before["unsaved"] and before["preview_ready"]
    target = table(before)
    assert {"table-page-width-overflow", "template-body-no-progress"} & set(target["related_issues"])

    # The user can type elsewhere after the Agent reads the table.
    w.editor.moveCursor(w.editor.textCursor().MoveOperation.Start)
    QtTest.QTest.keyClicks(w.editor, "22")
    user_source = w.source_session.source
    wait(ready)
    assert fit(before, target)["status"] == "applied"
    wait(ready)
    assert not overflow() and w.source_session.source == user_source
    assert w.session_path is None and w.dirty
    view = rpc("inspect_open_document", {"preview_page_number": 1})
    assert view["structuredContent"]["preview_ready"] and view["content"][1]["mimeType"] == "image/jpeg"
    undo()
    assert overflow() and w.source_session.source == user_source
    undo()
    undo()
    assert w.source_session.source == source

    # A change to that same table invalidates only the old table target.
    w.apply_table_settings(node.node_id, replace(w.flow.table, total_width_mode="fixed", width_mm=250))
    assert fit(before, target)["status"] == "check_target"
    assert w.flow.table_for(node.node_id).width_mm == 250

    wait(ready)
    fresh = inspect()
    replacement = rpc("edit_open_document", {"document_id": fresh["document_id"], "replacements": [{
        "node_id": table(fresh)["node_id"], "row": 2, "column": 1, "expected_text": "33", "replacement": "55",
    }]})["structuredContent"]
    assert replacement["status"] == "applied" and "| 55 | 44 |" in w.source_session.source
    undo()
    assert w.source_session.source == source

    previous_template = inspect()["template"]
    (workspace / "blank.json").write_text(
        json.dumps(asdict(FlowTemplate(name="Test Blank", mode="blank"))), encoding="utf-8"
    )
    result = rpc("edit_open_document", {"document_id": fresh["document_id"], "template": {
        "file": "blank.json", "expected_target": previous_template["expected_target"],
    }})["structuredContent"]
    assert result["status"] == "applied" and w.flow.template.name == "Test Blank"
    undo()
    assert inspect()["template"] == previous_template

    w.dirty = False
    w.new_document()
    assert inspect()["status"] == "not_shared"
    assert sorted(path.name for path in workspace.iterdir()) == ["blank.json"]
finally:
    w.dirty = False
    w.close()
    w.pool.waitForDone()
'''
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", script, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True,
        text=True, encoding="utf-8", timeout=100,
    )
    assert result.returncode == 0, result.stdout + result.stderr
