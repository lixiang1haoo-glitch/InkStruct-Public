"""Measure managed storage off the GUI thread; publish one category at a time."""
import os
from pathlib import Path

from PySide6 import QtCore as C


def units(size):
    if size is None:
        return "暂不可读"
    for threshold, suffix in ((10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
        if size >= threshold:
            return f"{size/threshold:.2f}".rstrip("0").rstrip(".") + " " + suffix
    return f"{size} B"


def measure(path, directories, stopped, sample_root=None, counts=None):
    if stopped.is_set():
        raise InterruptedError
    if path.is_symlink() or path.is_junction():
        return 0
    try:
        entries = os.scandir(path)
    except FileNotFoundError:
        return 0
    total = 0
    with entries:
        for item in entries:
            if stopped.is_set():
                raise InterruptedError
            if item.is_symlink() or item.is_junction():
                continue
            try:
                if item.is_dir(follow_symlinks=False):
                    amount = measure(Path(item.path), directories, stopped, sample_root, counts)
                    total = None if total is None or amount is None else total + amount
                elif total is not None and item.is_file(follow_symlinks=False):
                    total += item.stat(follow_symlinks=False).st_size
                    if sample_root == path.parent.parent and item.name.lower().endswith(".json"):
                        counts[path.parent] = counts.get(path.parent, 0) + 1
            except FileNotFoundError:
                continue
            except PermissionError:
                total = None
    directories[path] = total
    return total


class ScanSignals(C.QObject):
    category = C.Signal(str, object, object, object, object)


class Scan(C.QRunnable):
    def __init__(self, roots, stopped):
        super().__init__()
        self.roots, self.stopped = roots, stopped
        self.signals = ScanSignals()

    def run(self):
        for key, paths in self.roots.items():
            if self.stopped.is_set():
                return
            directories, batches, counts = {}, [], {}
            try:
                amounts = [measure(p, directories, self.stopped, p if key == "样本" else None, counts) for p in paths]
                amount = None if None in amounts else sum(amounts)
                if key == "生成结果" and not self.stopped.is_set():
                    from ..generation_history import batch_history
                    batches = batch_history(paths[0])
            except InterruptedError:
                return
            except (OSError, ValueError):
                amount = None
            if not self.stopped.is_set():
                self.signals.category.emit(key, amount, directories, batches, counts)
