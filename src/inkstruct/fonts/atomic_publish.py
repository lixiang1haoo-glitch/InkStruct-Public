"""Publish verified font bytes without replacing a competing publication."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile


def publish_staged(staged, target):
    """Windows may forbid hard links. Rename only a private file next to the target."""
    try:
        os.link(staged, target)
        return
    except PermissionError as exc:
        if os.name != "nt" or getattr(exc, "winerror", None) != 5:
            raise
    staged, target = Path(staged), Path(target)
    if staged.suffix == ".tmp" and staged.parent.resolve() == target.parent.resolve():
        # Only write_archive owns a disposable temporary sibling. On Windows
        # os.rename fails atomically if another process already published.
        os.rename(staged, target)
        return
    # Other callers may still inspect their staging file. Keep it intact and
    # inherit permissions from the destination, not a protected temp folder.
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
        sibling = Path(handle.name)
    try:
        shutil.copyfile(staged, sibling)
        with staged.open("rb") as src, sibling.open("rb") as dst:
            if hashlib.file_digest(src, "sha256").digest() != hashlib.file_digest(dst, "sha256").digest():
                raise ValueError("字体临时副本校验失败，未发布。")
        os.rename(sibling, target)
    finally:
        sibling.unlink(missing_ok=True)
