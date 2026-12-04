"""Report completed items from a preflight phase without flooding the Qt event queue."""
from time import monotonic


def counted(items, label, progress):
    if progress is None:
        yield from items
        return
    total = len(items)
    progress(label, 0, total)
    last = monotonic()
    for done, item in enumerate(items, 1):
        yield item
        now = monotonic()
        if done == total or now - last >= 0.1:
            progress(label, done, total)
            last = now
