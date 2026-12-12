"""Check tracked-file boundaries without reading ignored user data."""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_ROOTS = {"handoff", "检查项目", "artifacts", "data", "profiles", "outputs", "workspaces", ".venv", "build", "dist", "release"}
EXCLUDED_SUFFIXES = {".inkreview", ".inkfont", ".inkdoc", ".sqlite3", ".pt", ".pth", ".ckpt", ".apk", ".aab", ".jks", ".keystore"}
COLLECTOR_ROOT = "artifacts/external/data_collection/"
COLLECTOR_FILES = {
    "README.md", "CHANGELOG.md", "requirements.txt",
    "handwriting_collector/assets/builtin_diffink_220.json",
}
# Only the published, synthetic two-shape examples may use these package extensions.
PUBLIC_EXAMPLE_SHA256 = {
    "site/public/developer-examples/two-shapes-v1.inkfont":
        "b012c28a45ae459d84463aca1fd04070f5801a5908db52c53b9a47f7eac7023c",
    "site/public/developer-examples/two-shapes.inkdoc":
        "550311ef2737e8188c24113482dca8d63bec33d443e83947c92ebdf0a408711a",
    "site/public/developer-examples/two-shapes.inkfont":
        "5a6cdeaaa8e9cb9abd0eca2bb408f50d19028f2de1b5a99f656cdff6df7d2da0",
}
SECRET_PATTERNS = (
    re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{40,}\b"),
)


def main() -> int:
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
    errors = []
    checked = 0
    for raw in names:
        if not raw:
            continue
        name = raw.decode("utf-8")
        path = ROOT / name
        collector = name.removeprefix(COLLECTOR_ROOT)
        collector_source = collector != name and (
            collector in COLLECTOR_FILES
            or (collector.startswith("handwriting_collector/") and path.suffix == ".py")
        )
        environment_file = path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example")
        excluded_root = name.split("/")[0] in EXCLUDED_ROOTS and not collector_source
        expected = PUBLIC_EXAMPLE_SHA256.get(name)
        if expected and (
            path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            errors.append(f"Changed public example: {name}")
            continue
        if excluded_root or (path.suffix in EXCLUDED_SUFFIXES and not expected) or environment_file:
            errors.append(f"Excluded tracked path: {name}")
            continue
        if not path.is_file():
            continue
        data = path.read_bytes()
        if len(data) >= 100_000_000:
            errors.append(f"Oversize tracked file: {name}")
        if any(pattern.search(data) for pattern in SECRET_PATTERNS):
            errors.append(f"Potential credential in: {name}")
        checked += 1
    for error in errors:
        print(error)
    print(f"Checked {checked} tracked files; {len(errors)} findings. Pattern checks do not replace content review.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
