"""Local Windows trial diagnostics. The serial thread performs no diagnostic disk I/O."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4
import logging

from ..fonts import APP_VERSION
from ..resource_catalog import atomic_json
from .eta_history import EtaHistory, EtaSample, history_scale
from .motion_timing import (
    ActiveWritingTime, estimate_writing, openink_motion_command_suffix, openink_transport_timing, path_seconds,
)

_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plotter-timing")
_BINS_MS = (1, 2, 5, 10, 20, 40, 80, 160, 320, 1000)


@dataclass
class Durations:
    count: int = 0
    seconds: float = 0.
    max_seconds: float = 0.
    bins: list[int] = field(default_factory=lambda: [0] * (len(_BINS_MS) + 1))

    def add(self, seconds):
        self.count += 1
        self.seconds += seconds
        self.max_seconds = max(seconds, self.max_seconds)
        for i, limit in enumerate(_BINS_MS):
            if seconds * 1000 <= limit:
                self.bins[i] += 1
                return
        self.bins[-1] += 1


def store(directory, name, build, saved=None):
    def write():
        try:
            payload = build()
            atomic_json(Path(directory) / f"{name}.json", payload)
            if saved is not None:
                saved(payload)
        except Exception:
            logging.getLogger(__name__).exception("Could not write plotter timing record")
    try:
        _WRITER.submit(write)
    except RuntimeError:
        pass  # The application may already be exiting.


class JobTiming:
    def __init__(self, directory, page, start, journal, submitted, *, clock=monotonic,
                 device_id=None, motion_started=None):
        self.directory = directory
        self.id = uuid4().hex
        self.started_utc = datetime.now(timezone.utc).isoformat()
        self.clock = clock
        self.submitted = submitted
        self.active_time = ActiveWritingTime(submitted)
        self.motion_started = motion_started
        self.pace_start = None
        self.history = EtaHistory(Path(directory).with_name("plotter-eta-history"), device_id) if device_id else None
        self.entered = clock()
        self.page = page
        self.job_key = journal.path.stem if journal is not None else None
        self.start = self.done = start
        self.thresholds = [(p, start + ((len(page.strokes) - start) * p + 99) // 100)
                           for p in (25, 50, 75, 100)]
        self.checkpoints = [(0, start, 0., 0.)]
        self.window_stride = max(32, (len(page.strokes) - start + 199) // 200)
        self.windows = [(start, 0., {})]
        self.metrics = {}
        self.commands = Counter()
        self.status_counts = Counter()
        self.status_spans = Counter()
        self.status_received = None
        self.pending = None
        self.first_motion_sent = None
        self.confirmed_end = None
        self.accepted = None
        self.native_started = None
        self.motion = None
        self.settings = None
        self.firmware = None
        self.outcome = "failed"
        self.finished_at = None
        self.fault_return = None
        self.ack_unmatched = 0
        self.ack_replaced = 0
        self.pause_requests = 0
        self.reported_feed = None
        self.feed_overrides = Counter()

    def add(self, label, seconds):
        if label not in self.metrics:
            self.metrics[label] = Durations()
        self.metrics[label].add(seconds)

    def bind(self, link, state, feed, down, z_feed):
        self.accepted = self.clock()
        limits = link.timing_limits
        self.firmware = link.firmware_report
        self.settings = dict(xy_feed_mm_min=feed, z_feed_mm_min=z_feed, pen_up_mm=link.drive.up,
                             pen_down_mm=down, limits=asdict(limits) if limits else None)
        if limits is not None:
            self.motion = (state.position, link.drive.up, down, feed, z_feed, limits)

    def sent(self, line, began):
        if line == "?":
            self.commands["status_query"] += 1
            return
        if line.startswith("G1 X"):
            label = "xy"
        elif line.startswith("G1 G90 Z"):
            label = "z"
        elif line.endswith("\n"):
            label = "setup_or_barrier"
        else:
            self.commands["realtime"] += 1
            return
        if label in {"xy", "z"} and self.first_motion_sent is None:
            self.first_motion_sent = began
            self.pace_start = self.active_time.elapsed(began)
            if self.motion_started is not None:
                self.motion_started(began)
        if self.pending is not None:
            self.ack_replaced += 1
        self.pending = (label, began)
        self.commands[label] += 1

    def ack(self):
        if self.pending is None:
            self.ack_unmatched += 1
            return
        label, began = self.pending
        self.pending = None
        self.add("ack_wait_" + label, self.clock() - began)

    def status(self, state, line):
        now = self.clock()
        category = state.split(":", 1)[0]
        if category not in {"Idle", "Run", "Hold", "Alarm", "Door", "Jog", "Home"}:
            category = "other"
        self.status_counts[category] += 1
        if self.status_received is not None:
            before, when = self.status_received
            delta = now - when
            self.status_spans[before] += delta
            self.add("status_interval", delta)
        self.status_received = category, now
        fields = line.rstrip(">").split("|")[1:]
        for field in fields:
            label, _, value = field.partition(":")
            number = value.partition(",")[0]
            if len(number) > 8 or not number.isascii() or not number.isdecimal():
                continue
            value = int(number)
            if label in {"FS", "F"} and category == "Run":
                low, high, count = self.reported_feed or (value, value, 0)
                self.reported_feed = min(low, value), max(high, value), count + 1
            elif label == "Ov":
                self.feed_overrides[value if 0 <= value <= 255 else "other"] += 1

    def phase(self, phase):
        self.active_time.phase(phase, self.clock())

    def progress(self, done):
        self.done = done
        while self.thresholds and done >= self.thresholds[0][1]:
            percent, _ = self.thresholds.pop(0)
            now = self.clock()
            self.checkpoints.append((percent, done, now - self.submitted, self.active_time.elapsed(now)))
        if done - self.windows[-1][0] >= self.window_stride:
            self.sample_window()

    def sample_window(self):
        self.windows.append((self.done, self.clock() - self.submitted, {
            key: stats.seconds for key, stats in self.metrics.items()
            if key != "status_interval"
        }))

    def end(self, outcome):
        self.finished_at = self.clock()
        self.outcome = outcome
        if self.done > self.windows[-1][0]:
            self.sample_window()

    def save(self, history_changed=None):
        if self.finished_at is None:
            self.end("failed")

        def record(payload):
            bucket = payload["history_bucket"]
            base = payload["model_cold_unscaled_s"]
            if (bucket is None or self.job_key is None or self.outcome != "completed" or self.start != 0
                    or self.done != len(self.page.strokes) or self.confirmed_end is None
                    or self.pause_requests or self.active_time.had_pause or self.feed_overrides.keys() - {100}
                    or self.ack_unmatched or self.ack_replaced
                    or self.commands["xy"] + self.commands["z"] != payload["estimated_motion_commands"]):
                return
            actual = self.confirmed_end - self.submitted
            if actual <= 0. or base <= 0.:
                return
            sample = EtaSample(self.job_key, base, actual)
            name = self.started_utc.replace(":", "") + "-" + self.id
            atomic_json(self.history.folder / bucket / f"{name}.json", asdict(sample))
            if history_changed is not None:
                history_changed()

        store(self.directory, self.id, self.report, record)

    def report(self):
        breakdown = {}
        remaining = None
        strokes = self.page.strokes[self.start:]
        commands = openink_motion_command_suffix(strokes)
        calibration = openink_transport_timing(self.firmware or "")
        stream = calibration.suffix(commands) if calibration is not None else None
        if self.motion is not None and strokes:
            try:
                remaining = path_seconds(strokes, *self.motion, breakdown=breakdown)
            except (ArithmeticError, ValueError):
                breakdown.clear()
        writing = bucket = None
        if remaining and calibration is not None:
            writing = estimate_writing(remaining, commands, calibration)
            if self.history is not None:
                bucket = self.history.bucket(self.motion, calibration, stream[0], remaining[0])
                writing = replace(writing, scale=history_scale(bucket, before=self.started_utc.replace(":", "")))
        checkpoints = []
        for percent, done, elapsed, active_elapsed in self.checkpoints:
            index = done - self.start
            modeled = remaining[index] if remaining is not None else None
            pace_elapsed = (max(0., active_elapsed - self.pace_start)
                            if percent and self.pace_start is not None else None)
            display = writing.remaining(index, pace_elapsed) if writing is not None else modeled
            checkpoints.append(dict(percent=percent, completed_strokes=done, actual_elapsed_s=elapsed,
                                    active_elapsed_s=active_elapsed, pace_elapsed_s=pace_elapsed,
                                    model_remaining_s=modeled,
                                    displayed_estimate_remaining_s=display,
                                    estimated_remaining_motion_commands=commands[index],
                                    model_elapsed_s=remaining[0] - modeled if remaining is not None else None))
        windows = [dict(completed_strokes=done, actual_elapsed_s=elapsed,
                        model_elapsed_s=remaining[0] - remaining[done - self.start] if remaining is not None else None,
                        cumulative_host_seconds=times) for done, elapsed, times in self.windows]
        display_total = writing.remaining(0) if writing is not None else remaining[0] if remaining else None
        return dict(schema=3, app_version=APP_VERSION, kind="write", run_id=self.id, outcome=self.outcome,
                    started_utc=self.started_utc, job_key=self.job_key, page=self.page.index + 1,
                    firmware=self.firmware, settings=self.settings, total_strokes=len(self.page.strokes),
                    started_at_stroke=self.start, completed_strokes=self.done,
                    wall_write_s=self.finished_at - self.submitted,
                    desktop_queue_s=self.entered - self.submitted,
                    host_preflight_s=self.accepted - self.entered if self.accepted is not None else None,
                    native_preflight_s=(self.native_started - self.accepted
                                        if self.native_started is not None else None),
                    first_motion_sent_s=(self.first_motion_sent - self.submitted
                                         if self.first_motion_sent is not None else None),
                    last_completion_report_s=(self.confirmed_end - self.submitted
                                              if self.confirmed_end is not None else None),
                    fault_return_s=self.fault_return, user_pause_requests=self.pause_requests,
                    model_total_s=remaining[0] if remaining else None, model_motion=breakdown,
                    estimated_motion_commands=commands[0], display_model_total_s=display_total,
                    model_stream_s=stream[0] if stream is not None else None,
                    history_bucket=bucket.name if bucket is not None else None,
                    model_cold_unscaled_s=writing.base_seconds if writing is not None else None,
                    history_scale=writing.scale if writing is not None else None,
                    transport_calibration=asdict(calibration) if calibration is not None else None,
                    controller_status_count=dict(self.status_counts),
                    run_reported_feed_min_max_count=self.reported_feed, feed_override_reports=dict(self.feed_overrides),
                    seconds_between_status_samples_by_previous_state=dict(self.status_spans),
                    sent_command_count=dict(self.commands), ack_unmatched=self.ack_unmatched,
                    ack_replaced=self.ack_replaced, ack_pending_at_end=self.pending is not None,
                    histogram_bin_upper_ms=[*_BINS_MS, None],
                    host_measurements={k: asdict(v) for k, v in self.metrics.items()},
                    checkpoints=checkpoints, progress_windows=windows)


def save_return(directory, run_id, seconds, outcome):
    store(directory, run_id + "-return", lambda: dict(
        schema=1, app_version=APP_VERSION, kind="return", run_id=run_id,
        saved_utc=datetime.now(timezone.utc).isoformat(), wall_return_s=seconds, outcome=outcome))
