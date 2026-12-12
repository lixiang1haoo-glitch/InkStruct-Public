import io
import json
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

from inkstruct.harness_setup import HarnessDesktop, install_connection, patch_text
from inkstruct.mcp_connection import confirmed, receipt_path
from inkstruct.mcp_server import Workspace, serve


SERVER = {"command": r"C:\Program Files\InkStruct\InkStructTool.exe",
          "args": ["--inkstruct-mcp", "--workspace", r"C:\我的 工作文件夹"]}
FIRST = "a" * 32
SECOND = "d" * 32


@pytest.mark.parametrize("source", [
    "[]\n", "[{id: kept}, # note\n ]\n", "---\n- id: kept\n  config: !local {foo: true}\n...\n",
    "# existing options\r\n- id: kept\r\n  disabled: true\r\n",
])
def test_patch_keeps_other_entries_and_can_reconfigure(source):
    changed = patch_text(source, SERVER, FIRST)
    changed_again = patch_text(changed, SERVER, SECOND)
    old_rows = yaml.compose(source).value
    assert len(yaml.compose(changed_again).value) == len(old_rows)+1
    assert "mcp-inkstruct-desktop" in changed_again and FIRST not in changed_again and SECOND in changed_again
    if "note" in source:
        assert "# note" in changed_again
    if "existing options" in source:
        assert changed_again.startswith(source)
    if "!local" in source:
        assert "- id: kept\n  config: !local {foo: true}\n" in changed_again
    cfg = yaml.safe_load(changed_again.replace("!local ", ""))[-1]["insert"][0]["config"]
    assert cfg["args"] == [*SERVER["args"], "--connection-id", SECOND]
    assert cfg["command"] == SERVER["command"]


def test_install_backs_up_and_never_takes_over_an_existing_inkstruct_entry(tmp_path):
    patch = tmp_path / "cordis.patch.yml"
    old = b"\xef\xbb\xbf# user settings\r\n- id: kept\r\n  disabled: false\r\n"
    patch.write_bytes(old)
    desktop = HarnessDesktop(Path("DeepSeek Harness.exe"), patch, "0.2.2-rc.5")
    _, backup = install_connection(desktop, SERVER)
    assert backup.read_bytes() == old
    assert patch.read_bytes().startswith(old)
    custom = b"- insert: [{id: own, config: {serverName: inkstruct}}]\n"
    patch.write_bytes(custom)
    with pytest.raises(ValueError, match="已有 InkStruct"):
        install_connection(desktop, SERVER)
    assert patch.read_bytes() == custom
    assert len(list(tmp_path.glob("*.bak"))) == 1


def test_receipt_requires_a_real_successful_tool_call(tmp_path, monkeypatch):
    monkeypatch.setenv("INKSTRUCT_AI_RECEIPTS_HOME", str(tmp_path / "receipts"))
    workspace = Workspace(tmp_path)
    seq = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "invalid"}},
    ]

    def run(messages, connection_id):
        payload = b"".join(json.dumps(msg).encode() + b"\n" for msg in messages)
        result = io.BytesIO()
        serve(workspace, io.BytesIO(payload), result, connection_id)
        return [json.loads(line) for line in result.getvalue().splitlines()]

    run(seq, FIRST)
    assert not confirmed(FIRST)
    seq.append({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "verify_connection"}})
    assert run(seq, None)[-1]["result"]["structuredContent"]["status"] == "connected"
    assert not confirmed(FIRST)
    receipt = receipt_path(FIRST)
    receipt.parent.mkdir()
    receipt.write_bytes(b"{")
    run(seq, FIRST)
    assert confirmed(FIRST) and not confirmed(SECOND)
