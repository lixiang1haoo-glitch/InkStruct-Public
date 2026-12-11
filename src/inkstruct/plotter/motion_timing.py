"""Estimate coordinated pen motion using firmware speed and acceleration limits."""

from dataclasses import dataclass
from math import dist, isfinite, sqrt
import re

_FINAL_CONFIRM_SECONDS = .020


@dataclass(frozen=True)
class MotionLimits:
    rates: tuple[float, float, float]  # mm/min
    accelerations: tuple[float, float, float]  # mm/s²
    junction_deviation: float | None  # mm

    @classmethod
    def from_grbl(cls, lines):
        values = {}
        for line in lines:
            match = re.fullmatch(r"\$(11|11[012]|12[012])\s*=\s*(\d+(?:\.\d+)?)\s*(?:\([^()]*\))?",
                                 line.strip())
            if match:
                values.setdefault(int(match[1]), []).append(float(match[2]))
        def value(key, minimum):
            entries = values.get(key, ())
            if len(entries) == 1 and isfinite(entries[0]) and entries[0] >= minimum:
                return entries[0]
            return None
        rates = tuple(value(key, 1e-6) for key in (110, 111, 112))
        accelerations = tuple(value(key, 1e-6) for key in (120, 121, 122))
        if None in rates or None in accelerations:
            return None
        return cls(rates, accelerations, value(11, 0))


@dataclass(frozen=True)
class Segment:
    distance: float
    direction: tuple[float, float, float]
    speed: float
    acceleration: float


@dataclass(frozen=True)
class TransportTiming:
    seconds_per_command: float
    seconds_per_stroke: float
    firmware: str = ""

    def estimate(self, commands, strokes):
        return commands * self.seconds_per_command + strokes * self.seconds_per_stroke

    def suffix(self, motion_commands):
        total = len(motion_commands) - 1
        return [self.estimate(count, total - i) for i, count in enumerate(motion_commands)]


def openink_transport_timing(firmware):
    # N1 measurements on the current Windows stop-and-wait transport.
    return TransportTiming(.002965, .00966, firmware) if "cx-elite" in firmware.casefold() else None


def openink_motion_command_suffix(strokes):
    """Mirror the registered Windows writer's three-decimal XY and Z command count."""
    if not strokes:
        return [0]
    first_x = strokes[0].points[0][0]
    consumed = 1  # initial pen-up
    boundaries = [0]
    for stroke in strokes:
        consumed += 3  # raised pen, approach XY, pen down
        previous = None
        for x, y in stroke.points[1:]:
            target = round(first_x + x - first_x, 3), round(y, 3)
            if target != previous:
                consumed += 1
                previous = target
        # The next pen-up command confirms this stroke. For the last stroke
        # that command is the final pen lift.
        boundaries.append(consumed + 1)
    return [boundaries[-1] - boundary for boundary in boundaries]


@dataclass(frozen=True)
class WritingEstimate:
    seconds: tuple[float, ...]
    scale: float = 1.

    @property
    def base_seconds(self):
        return self.seconds[0] + _FINAL_CONFIRM_SECONDS if len(self.seconds) > 1 else 0.

    def remaining(self, completed, active_elapsed=None):
        tail = self.seconds[completed]
        if completed == len(self.seconds) - 1:
            return 0.
        scale = self.scale
        if completed and active_elapsed is not None:
            # Hold the cold pace through the first 20 modeled seconds, then
            # introduce the observed pace gradually over the next 40 seconds.
            expected = (self.seconds[0] - tail) * scale
            weight = min(1., max(0., (expected - 20.) / 40.))
            pace = min(2., max(.5, (active_elapsed + 20.) / (expected + 20.)))
            scale *= 1. + weight * (pace - 1.)
        return tail * scale + _FINAL_CONFIRM_SECONDS  # Half of the 40 ms final status poll.


def estimate_writing(seconds, commands, transport):
    host = transport.suffix(commands)
    tail = [0.]
    for i in reversed(range(len(seconds) - 1)):
        stroke = max(seconds[i] - seconds[i + 1], host[i] - host[i + 1])
        tail.append(tail[-1] + stroke)
    return WritingEstimate(tuple(reversed(tail)))


@dataclass
class ActiveWritingTime:
    started: float
    pause_since: float | None = None
    paused_total: float = 0.
    had_pause: bool = False

    def phase(self, phase, now):
        if phase in {"pausing", "paused"}:
            self.had_pause = True
        if phase == "paused" and self.pause_since is None:
            self.pause_since = now
        elif phase == "running" and self.pause_since is not None:
            self.paused_total += now - self.pause_since
            self.pause_since = None

    def elapsed(self, now):
        active_until = self.pause_since if self.pause_since is not None else now
        return max(0., active_until - self.started - self.paused_total)


def axis_limit(direction, limits):
    return min(limit / abs(component) for component, limit in zip(direction, limits) if component)


def junction_squared(left, right, limits):
    dot = sum(a * b for a, b in zip(left.direction, right.direction))
    ceiling = min(left.speed, right.speed) ** 2
    if dot > .999999:
        return ceiling
    if dot < -.999999 or not limits.junction_deviation:
        return 0.
    change = tuple(a - b for a, b in zip(right.direction, left.direction))
    length = dist((0., 0., 0.), change)
    acceleration = axis_limit(tuple(v / length for v in change), limits.accelerations)
    sine = sqrt((1 + dot) / 2)
    return min(ceiling, acceleration * limits.junction_deviation * sine / (1 - sine))


def segment_seconds(segment, entry, exit):
    acceleration = segment.acceleration
    peak = sqrt(min(segment.speed**2, (2 * acceleration * segment.distance + entry + exit) / 2))
    ramp = (2 * peak**2 - entry - exit) / (2 * acceleration)
    return (2 * peak - sqrt(entry) - sqrt(exit)) / acceleration + max(0., segment.distance - ramp) / peak


def path_seconds(strokes, position, up, down, feed, z_feed, limits, *, breakdown=None):
    """Time left at each completed-stroke boundary, including approach and pen lifts."""
    segments = []
    phases = [] if breakdown is not None else None
    boundaries = [0]
    rates = tuple(rate / 60 for rate in limits.rates)
    current = tuple(position)
    up, down = round(up, 3), round(down, 3)

    def move(target, command_feed, phase):
        nonlocal current
        length = dist(current, target)
        if length:
            direction = tuple((b - a) / length for a, b in zip(current, target))
            segments.append(Segment(length, direction, min(command_feed / 60, axis_limit(direction, rates)),
                                    axis_limit(direction, limits.accelerations)))
            if phases is not None:
                phases.append(phase)
        current = target

    move((*current[:2], up), z_feed, "pen_up")
    for stroke in strokes:
        points = [tuple(round(v, 3) for v in point) for point in stroke.points]
        move((*points[0], up), feed, "travel_xy")
        move((*points[0], down), z_feed, "pen_down")
        for point in points[1:]:
            move((*point, down), feed, "ink_xy")
        move((*points[-1], up), z_feed, "pen_up")
        boundaries.append(len(segments))

    velocity = [0.] + [junction_squared(left, right, limits) for left, right in zip(segments, segments[1:])] + [0.]
    for i in range(len(segments) - 1, -1, -1):
        segment = segments[i]
        velocity[i] = min(velocity[i], velocity[i + 1] + 2 * segment.acceleration * segment.distance)
    for i, segment in enumerate(segments):
        velocity[i + 1] = min(velocity[i + 1], velocity[i] + 2 * segment.acceleration * segment.distance)
    suffix = [0.] * (len(segments) + 1)
    for i in range(len(segments) - 1, -1, -1):
        seconds = segment_seconds(segments[i], velocity[i], velocity[i + 1])
        suffix[i] = suffix[i + 1] + seconds
        if breakdown is not None:
            entry = breakdown.setdefault(phases[i], {"seconds": 0., "distance_mm": 0., "segments": 0})
            entry["seconds"] += seconds
            entry["distance_mm"] += segments[i].distance
            entry["segments"] += 1
    return [suffix[boundary] for boundary in boundaries]
