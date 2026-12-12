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


def verify_locked_upgrade(installer, installed, output, env, *, target=None):
    workspace = output / ("mcp-guard-" + installed.name)
    workspace.mkdir()
    tool = installed / "InkStructTool.exe"
    prior = tool.stat().st_mtime_ns, digest(tool)
    with subprocess.Popen([str(tool), "--inkstruct-mcp", "--workspace", str(workspace)],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          cwd=workspace, env=env, creationflags=subprocess.CREATE_NO_WINDOW) as mcp:
        try:
            blocked = subprocess.run(f'"{installer}" /S /ISOLATED /D={target or installed}', env=env, cwd=output,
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


def verify_managed_upgrade(previous, installer, receipt, installed, output, env):
    # Pin the trusted fixture before executing it, independently of the old
    # uninstall helper's embedded manifest checked by Setup.cs.
    expected = "40b26cf35a0408f7844ad6e44ec0cb7069b20b4a6895c2c4e2b9a8353b7c312f"
    if digest(previous) != expected:
        raise ValueError("Expected the verified 0.2.22 installer")

    side = output / "InkStruct-0.2.22"

    def run(setup, code, target=installed):
        result = subprocess.run([str(setup), "/S", "/ISOLATED", f"/D={target}"], env=env, cwd=output,
                                timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode == code, (result.returncode, code)

    def snapshot():
        return {p.relative_to(output): digest(p) for tree in (installed, side) for p in tree.rglob("*") if p.is_file()}

    run(previous, 0, side)
    desktop = output / "isolated-desktop"
    (desktop / "InkStruct.lnk").rename(desktop / "InkStruct 0.2.22.lnk")
    helper = side / "Uninstall.exe"
    assert digest(helper) == "e82f81e1719991a7e5858976f2fb17a5bca56f7a1aaab5dac11c093bf45f8295"
    verify_locked_upgrade(installer, side, output, env, target=installed)
    sentinel = side / "personal.txt"
    sentinel.write_bytes(b"synthetic content")
    prior = snapshot()
    original = helper.read_bytes()
    helper.write_bytes(original + b"synthetic edit")
    run(installer, 2)
    assert helper.read_bytes() == original + b"synthetic edit"
    helper.write_bytes(original)
    assert snapshot() == prior
    # Fail after file replacement and before shell integration.
    saved = desktop.rename(output / "saved-desktop")
    desktop.write_bytes(b"occupied")
    try:
        run(installer, 2)
        assert snapshot() == prior
    finally:
        desktop.unlink()
        saved.rename(desktop)
    edited = side / "参考字体.inkfont"
    edited.write_bytes(b"local edit")
    run(installer, 0)
    assert digest(installed / "Uninstall.exe") == receipt["managed"]["uninstaller_sha256"]
    assert not helper.exists() and not (side / "InkStruct.exe").exists()
    assert not (desktop / "InkStruct 0.2.22.lnk").exists()
    assert edited.read_bytes() == b"local edit"
    assert sentinel.read_bytes() == b"synthetic content"
    return {"from": "0.2.22", "previous_sha256": expected, "standard_directory": True,
            "rollback": True, "busy_blocked": True, "modified_helper_refused": True,
            "modified_file_preserved": True, "unmanaged_preserved": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer-build", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous-installer", type=Path, help="Exercise upgrade from the original 0.2.22 installer")
    args = parser.parse_args()
    record = json.loads(args.installer_build.read_bytes())
    installer = args.installer_build.resolve().with_name(record["file"])
    if digest(installer) != record["sha256"] or digest(args.zip) != record["input_zip_sha256"]:
        raise ValueError("Installer or source ZIP hash does not match the build receipt")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    installed = output / ("InkStruct" if args.previous_installer else "installed")
    system = Path(os.environ["SystemRoot"])
    env = {**os.environ, "PATH": os.pathsep.join((str(system / "System32"), str(system)))}
    upgrade = None
    if args.previous_installer:
        upgrade = verify_managed_upgrade(args.previous_installer.resolve(), installer, record, installed, output, env)
    else:
        subprocess.run(f'"{installer}" /S /ISOLATED /D={installed}', env=env, cwd=output,
                       timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    with ZipFile(args.zip) as source:
        members = source.namelist()
        for member in members:
            filename = member.removeprefix("InkStruct/")
            if digest(installed / filename) != sha256(source.read(member)).hexdigest():
                raise ValueError(f"Installed file differs from the verified ZIP: {filename}")
    if "managed" in record:
        assert digest(installed / "Uninstall.exe") == record["managed"]["uninstaller_sha256"]
    else:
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
    if not upgrade:
        verify_locked_upgrade(installer, installed, output, env)
    # Recreate the 0.1.152 staging move before upgrading a renamed reference.
    with tempfile.TemporaryDirectory(dir=library) as private:
        staged = Path(private) / reference.name
        staged.write_bytes(reference.read_bytes())
        reference.unlink()
        reference = staged.rename(library / "renamed.inkfont")
    initial_rules = access_rules(reference)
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
    expected_files = {sentinel: previous}
    if "managed" in record:
        # Verify refusal to overwrite a user-modified file, and preservation on uninstall.
        changed = installed / "参考字体.inkfont"
        changed.write_bytes(b"synthetic local edit")
        expected_files[changed] = digest(changed)
        refused = subprocess.run(f'"{installer}" /S /ISOLATED /D={installed}', env=env, cwd=output,
                                 timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        assert refused.returncode == 2 and digest(changed) == expected_files[changed]
    subprocess.run([str(installed / "Uninstall.exe"), "/S", "/ISOLATED"], env=env, cwd=output,
                   timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline and (installed / "Uninstall.exe").exists():
        time.sleep(.25)
    remaining = [path for path in installed.rglob("*") if path.is_file()]
    if {path: digest(path) for path in remaining} != expected_files:
        raise ValueError(f"Uninstall did not remove only the installed payload: {remaining[:10]}")
    assert reference.is_file() and reference.stat().st_mtime_ns == modified
    assert not (output / "isolated-desktop/InkStruct.lnk").exists()
    result = {"legacy_acl_differed_before_reinstall": initial_rules != expected_rules,
              "modified_payload_preserved": "managed" in record,
              "reference_font_mixed_and_formula_coverage": True, "reference_font_clean_upgrade_uninstall": True, "installer_sha256": record["sha256"], "installed_zip_members_exact": len(members),
              "silent_upgrade_blocked_while_mcp_running": True,
              "native": native, "uninstall_preserved_synthetic_user_data": True,
              "shell_integration_skipped_for_isolation": True}
    if upgrade:
        result["managed_upgrade"] = upgrade
    (output / "installer-verification.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
