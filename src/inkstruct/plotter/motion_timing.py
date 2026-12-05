"""Estimate coordinated pen motion using firmware speed and acceleration limits."""

from dataclasses import dataclass
from math import dist, isfinite, sqrt
import re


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


def path_seconds(strokes, position, up, down, feed, z_feed, limits):
    """Time left at each completed-stroke boundary, including approach and pen lifts."""
    segments = []
    boundaries = [0]
    rates = tuple(rate / 60 for rate in limits.rates)
    current = tuple(position)
    up, down = round(up, 3), round(down, 3)

    def move(target, command_feed):
        nonlocal current
        length = dist(current, target)
        if length:
            direction = tuple((b - a) / length for a, b in zip(current, target))
            segments.append(Segment(length, direction, min(command_feed / 60, axis_limit(direction, rates)),
                                    axis_limit(direction, limits.accelerations)))
        current = target

    move((*current[:2], up), z_feed)
    for stroke in strokes:
        points = [tuple(round(v, 3) for v in point) for point in stroke.points]
        move((*points[0], up), feed)
        move((*points[0], down), z_feed)
        for point in points[1:]:
            move((*point, down), feed)
        move((*points[-1], up), z_feed)
        boundaries.append(len(segments))

    velocity = [0.] + [junction_squared(left, right, limits) for left, right in zip(segments, segments[1:])] + [0.]
    for i in range(len(segments) - 1, -1, -1):
        segment = segments[i]
        velocity[i] = min(velocity[i], velocity[i + 1] + 2 * segment.acceleration * segment.distance)
    for i, segment in enumerate(segments):
        velocity[i + 1] = min(velocity[i + 1], velocity[i] + 2 * segment.acceleration * segment.distance)
    suffix = [0.] * (len(segments) + 1)
    for i in range(len(segments) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + segment_seconds(segments[i], velocity[i], velocity[i + 1])
    return [suffix[boundary] for boundary in boundaries]
