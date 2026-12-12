"""The installer must still detect busy files when the CIM service is unavailable."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "packaging/windows_install_processes.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not PWSH, reason="Windows PowerShell 7")


def run_check(target, mode="Check", *, cim="throw 'CIM unavailable'"):
    # Substitute the query in this child process only. Keep the actual process
    # enumeration and the installer's exit-code logic under test.
    command = (
        "function Get-CimInstance { " + cim + " }; "
        "& $env:GUARD_SCRIPT -Mode $env:GUARD_MODE -InstallDirectory $env:GUARD_PATH; "
        "exit $LASTEXITCODE"
    )
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
        env={**os.environ, "GUARD_SCRIPT": str(SCRIPT), "GUARD_MODE": mode,
             "GUARD_PATH": str(target) + r"\."},
        capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
    ).returncode


@pytest.mark.parametrize("name", ["InkStruct.exe", "InkStructTool.exe"])
def test_cim_failure_keeps_busy_installation_locked_and_process_alive(tmp_path, name):
    # sort.exe waits for EOF on stdin and does not access the user's workspace.
    helper = tmp_path / name
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/sort.exe", helper)
    with subprocess.Popen([helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        assert run_check(tmp_path / "other") == 0
        assert run_check(tmp_path) == 4
        assert run_check(tmp_path, "Close") == 4
        assert process.poll() is None
        process.communicate(timeout=10)
    assert run_check(tmp_path) == 0


def test_indeterminate_executable_path_blocks_installation(tmp_path):
    assert run_check(tmp_path, cim="[pscustomobject]@{Name='InkStruct.exe'; ProcessId=42}") == 8


def test_cim_still_distinguishes_application_and_mcp(tmp_path):
    rows = """
        $root = [IO.Path]::GetFullPath($env:GUARD_PATH)
        [pscustomobject]@{Name='InkStruct.exe'; ExecutablePath="$root\\InkStruct.exe"}
        [pscustomobject]@{Name='InkStructTool.exe'; ExecutablePath="$root\\InkStructTool.exe";
                          CommandLine='InkStructTool.exe --inkstruct-mcp'}
    """
    assert run_check(tmp_path, cim=rows) == 3
