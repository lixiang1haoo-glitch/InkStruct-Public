"""Exercise a per-user installer without registering it on the verification host."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from zipfile import ZipFile

from build_windows_installer import digest
from verify_public_windows import synthetic_font, verify


def access_rules(path):
    return subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "([IO.File]::GetAccessControl($env:INKSTRUCT_TEST_PATH)).GetSecurityDescriptorSddlForm("
         "[Security.AccessControl.AccessControlSections]::Access)"],
        env={**os.environ, "INKSTRUCT_TEST_PATH": str(path)}, text=True,
    ).strip()


def verify_locked_upgrade(installer, installed, output, env):
    workspace = output / "mcp-guard-workspace"
    workspace.mkdir()
    tool = installed / "InkStructTool.exe"
    prior = tool.stat().st_mtime_ns, digest(tool)
    with subprocess.Popen([str(tool), "--inkstruct-mcp", "--workspace", str(workspace)],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          cwd=workspace, env=env, creationflags=subprocess.CREATE_NO_WINDOW) as mcp:
        try:
            blocked = subprocess.run(f'"{installer}" /S /ISOLATED /D={installed}', env=env, cwd=output,
                                     timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
            assert blocked.returncode == 12, blocked.returncode
            assert mcp.poll() is None, "Silent setup must not stop existing processes"
            assert (tool.stat().st_mtime_ns, digest(tool)) == prior
        finally:
            mcp.stdin.close()
            try:
                mcp.wait(timeout=10)
            except subprocess.TimeoutExpired:
                mcp.kill()
                mcp.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer-build", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = json.loads(args.installer_build.read_bytes())
    installer = args.installer_build.resolve().with_name(record["file"])
    if digest(installer) != record["sha256"] or digest(args.zip) != record["input_zip_sha256"]:
        raise ValueError("Installer or source ZIP hash does not match the build receipt")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    installed = output / "installed"
    system = Path(os.environ["SystemRoot"])
    env = {**os.environ, "PATH": os.pathsep.join((str(system / "System32"), str(system)))}
    subprocess.run(f'"{installer}" /S /ISOLATED /D={installed}', env=env, cwd=output,
                   timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    with ZipFile(args.zip) as source:
        members = source.namelist()
        for member in members:
            filename = member.removeprefix("InkStruct/")
            if digest(installed / filename) != sha256(source.read(member)).hexdigest():
                raise ValueError(f"Installed file differs from the verified ZIP: {filename}")
    assert (installed / "_internal/licenses/runtime/NSIS-COPYING.txt").is_file()
    library = output / "isolated-workspace" / "fonts"
    reference = library / "参考字体.inkfont"
    assert digest(reference) == digest(installed / reference.name)
    from inkstruct.fonts.management import inspect_font
    mixed = inspect_font(reference, "", preset="mixed")
    assert not mixed["missing"] and b"<polyline" in mixed["svg"]
    formula = inspect_font(reference, "", preset="formula")
    assert not formula["missing"]
    control = library / "normal-file"
    control.touch()
    expected_rules = access_rules(control)
    assert access_rules(reference) == expected_rules
    verify_locked_upgrade(installer, installed, output, env)
    # Recreate the 0.1.152 staging move before upgrading a renamed reference.
    with tempfile.TemporaryDirectory(dir=library) as private:
        staged = Path(private) / reference.name
        staged.write_bytes(reference.read_bytes())
        reference.unlink()
        reference = staged.rename(library / "renamed.inkfont")
    modified = reference.stat().st_mtime_ns
    assert (output / "isolated-desktop/InkStruct.lnk").is_file()
    assert not (output / "isolated-menu/InkStruct.lnk").exists()
    subprocess.run(f'"{installer}" /S /ISOLATED /D={installed}', env=env, cwd=output,
                   timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    assert list(library.glob("*.inkfont")) == [reference] and reference.stat().st_mtime_ns == modified
    assert access_rules(reference) == expected_rules
    font = synthetic_font(output)
    native = verify(installed / "InkStruct.exe", "installed-native", "--windows-style-check", font, output)
    sentinel = installed / "user-files" / "keep.txt"
    sentinel.parent.mkdir()
    sentinel.write_bytes(b"Synthetic data preservation check\n")
    previous = digest(sentinel)
    subprocess.run([str(installed / "Uninstall.exe"), "/S", "/ISOLATED"], env=env, cwd=output,
                   timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline and (installed / "Uninstall.exe").exists():
        time.sleep(.25)
    remaining = [path for path in installed.rglob("*") if path.is_file()]
    if remaining != [sentinel] or digest(sentinel) != previous:
        raise ValueError(f"Uninstall did not remove only the installed payload: {remaining[:10]}")
    assert reference.is_file() and reference.stat().st_mtime_ns == modified
    result = {"reference_font_mixed_and_formula_coverage": True, "reference_font_clean_upgrade_uninstall": True, "installer_sha256": record["sha256"], "installed_zip_members_exact": len(members),
              "silent_upgrade_blocked_while_mcp_running": True,
              "native": native, "uninstall_preserved_synthetic_user_data": True,
              "shell_integration_skipped_for_isolation": True}
    (output / "installer-verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
