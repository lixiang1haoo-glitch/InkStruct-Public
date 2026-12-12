"""Build the per-user x64 installer from an already verified InkStruct release ZIP."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from inkstruct.fonts import APP_VERSION


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    verification, output = (Path(s).resolve() for s in sys.argv[1:])
    record = json.loads(verification.read_bytes())
    assert record["app_version"] == APP_VERSION
    stem = f"InkStruct-{APP_VERSION}-Windows-x64"
    archive = verification.with_name(stem + ".zip")
    if digest(archive) != record["archive_sha256"]:
        raise ValueError("The verified ZIP has changed")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).with_name("Setup.cs")
    # Hash-only inventory from two matching isolated installs of the NSIS
    # release 8661f67a24bd3fcaae1a6c6a343b72c22632fee990dc2123caf3c6bba95a2a8b.
    nsis = source.with_name("nsis-0.2.20.sha256")
    icon = source.parents[2] / "src/inkstruct/editor/resources/inkstruct.ico"
    output.mkdir(exist_ok=False)
    setup = output / (stem + "-Installer.exe")
    with TemporaryDirectory(dir=output) as folder:
        work = Path(folder)
        legacy = work / "legacy"
        legacy.write_bytes(nsis.read_bytes().replace(b"\r\n", b"\n"))
        if digest(legacy) != "caa0ed52da9be400c0a6465b3b58135d4936515532470e7a946ecb3511237788":
            raise ValueError("Unrecognized NSIS inventory")
        metadata = work / "Version.cs"
        metadata.write_text(
            f'[assembly:System.Reflection.AssemblyFileVersion("{APP_VERSION}.0")]\n'
            f'static class Release {{ public const string Version = "{APP_VERSION}";'
            f' public const string Hash = "{record["archive_sha256"]}"; }}',
            encoding="ascii")
        files = work / "manifest"
        with ZipFile(archive) as z, files.open("x", encoding="utf8") as manifest:
            for member in z.namelist():
                name = member.removeprefix("InkStruct/")
                if name == member or "\n" in name or ":" in name or ".." in name.split("/"):
                    raise ValueError(member)
                manifest.write(f"{sha256(z.read(member)).hexdigest()} {name}\n")
        common = [str(compiler), "/nologo", "/platform:x64", "/target:winexe", "/optimize+",
                  "/codepage:65001", f"/win32icon:{icon}", "/r:System.IO.Compression.dll",
                  f"/resource:{files},manifest"]
        uninstaller = work / "Uninstall.exe"
        subprocess.run([*common, "/define:UNINSTALL", f"/out:{uninstaller}", str(metadata), str(source)], check=True)
        subprocess.run([*common, f"/out:{setup}", f"/resource:{legacy},legacy", f"/resource:{archive},payload",
                        f"/resource:{uninstaller},uninstall", str(metadata), str(source)], check=True)
        report = {"file": setup.name, "sha256": digest(setup), "input_zip_sha256": record["archive_sha256"],
                  "managed": {"compiler": str(compiler), "compiler_sha256": digest(compiler),
                              "source_sha256": digest(source), "manifest_sha256": digest(files),
                              "nsis_inventory_sha256": digest(legacy),
                              "uninstaller_sha256": digest(uninstaller)}}
    (output / "installer-build.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
