"""Physical page routing, elapsed-time estimates and durable stroke checkpoints."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import dist, isfinite
from pathlib import Path
from time import monotonic

from ..resource_catalog import atomic_json
from .export import ROUTING_VERSION

def lengths(strokes, start=None):
    travel = ink = 0.
    for stroke in strokes:
        if start is not None:
            travel += dist(start, stroke.points[0])
        ink += sum(dist(a, b) for a, b in zip(stroke.points, stroke.points[1:]))
        start = stroke.points[-1]
    return travel, ink


def motion_seconds(distance, count, feed):
    return distance * 60 / feed + count * .35


def estimate_seconds(strokes, feed, start=None):
    travel, ink = lengths(strokes, start)
    return motion_seconds(travel + ink, len(strokes), feed)


@dataclass(frozen=True)
class ProgressFile:
    path: Path
    total: int
    optimized: bool = True
    placement: dict | None = None

    elapsed_before: float = 0.
    clock_start: float | None = None
    partial_time: bool = False
    skipped_prefix: int = 0

    def elapsed(self):
        return self.elapsed_before + (monotonic() - self.clock_start if self.clock_start is not None else 0.)

    def restore_time(self, record):
        self = replace(self, skipped_prefix=record.get("skipped_prefix", 0))
        seconds = record.get("elapsed_seconds")
        if type(seconds) in (int, float) and 0 <= seconds < 1e12:
            return replace(self, elapsed_before=seconds, partial_time=bool(record.get("partial_time")))
        return replace(self, elapsed_before=0., partial_time=bool(record.get("completed") or record.get("check_stroke")))

    @classmethod
    def for_page(cls, folder, document, page, background, device):
        record = asdict(page)
        # The stroke sequence and geometry determine the recoverable prefix.
        # Keep existing recovery filenames when adding optional font dynamics.
        for stroke in record["strokes"]:
            stroke.pop("pressures")
        encoded = json.dumps([document, record, background, device],
                             ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        return cls(Path(folder) / "plotter-progress" / (sha256(encoded).hexdigest() + ".json"),
                   len(page.strokes))

    def read(self):
        data = self.read_record()
        return (data["completed"], data["check_stroke"]) if data else (0, False)

    def read_record(self):
        """Validate the checkpoint and the whole interval that may already be on paper."""
        try:
            data = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return None
        if not isinstance(data, dict):
            raise ValueError("续写记录格式无效。")
        placement = data.get("placement")
        if placement is not None and (not isinstance(placement, dict) or
                                      not isinstance(placement.get("setup"), str) or
                                      not isinstance(placement.get("anchor"), list)):
            raise ValueError("续写记录中的纸面对位信息无效。")
        done, pending = data.get("completed"), data.get("check_stroke")
        skipped = data.get("skipped_prefix", 0)
        if (data.get("total") != self.total or type(done) is not int or not 0 <= done <= self.total
                or type(skipped) is not int or not 0 <= skipped <= done
                or type(pending) is not bool or (pending and done == self.total)):
            raise ValueError("本页续写记录无效，请核对纸面。")
        end = data.get("review_through", done + int(pending))
        if type(end) is not int or not done <= end <= self.total or pending != (end > done):
            raise ValueError("续写笔序范围无效。")
        return data

    def review_through(self):
        data = self.read_record()
        if not data:
            return 0
        return data.get("review_through", data["completed"] + int(data["check_stroke"]))

    def save(self, done, pending):
        self.save_range(done, done + int(pending))

    def save_range(self, done, possible):
        timing = {}
        if self.clock_start is not None or self.elapsed_before or self.partial_time:
            timing = {"elapsed_seconds": self.elapsed(), "partial_time": self.partial_time}
        if self.skipped_prefix:
            timing["skipped_prefix"] = self.skipped_prefix
        atomic_json(self.path, {**timing, "total": self.total, "completed": done, "check_stroke": possible > done,
                                "review_through": possible,
                                "optimized": self.optimized, "route_version": ROUTING_VERSION, "placement": self.placement})


def timing_factor(path):
    try:
        value = float(json.loads(path.read_bytes())["factor"])
        if isfinite(value) and value > 0:
            return value
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 1.


def record_time(path, seconds, estimate):
    if seconds > 0 and estimate > 0:
        measured = seconds / estimate
        factor = (timing_factor(path) + measured) / 2 if path.exists() else measured
        atomic_json(path, {"factor": factor, "last_seconds": seconds})
