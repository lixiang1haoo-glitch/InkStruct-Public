"""Align physical source lines using the current plain-text layout's advances."""

from bisect import bisect_right
from collections import defaultdict
from math import floor
import re

from .schema import SourceSpan


def align_plain_lines(session, snapshot, first, last, mode):
    """Edit leading whitespace only; return the covered span and number of skipped lines."""
    source = session.source
    endings = list(re.finditer(r"\r\n|\r|\n", source))
    starts = [0, *(match.end() for match in endings)]
    ends = [*(match.start() for match in endings), len(source)]
    first_line = bisect_right(starts, first) - 1
    last_line = bisect_right(starts, last - 1 if last > first else last) - 1
    lines = defaultdict(list)
    for page in snapshot.pages:
        for fragment in page.fragments:
            offset = fragment.span.start
            if starts[first_line] <= offset <= ends[last_line]:
                lines[bisect_right(starts, offset) - 1].append(fragment)

    changes = []
    skipped = 0
    for index in range(first_line, last_line + 1):
        start, end = starts[index], ends[index]
        line = source[start:end]
        content = line.lstrip(" \t\u3000")
        if not content:
            continue
        content_start = end - len(content)
        fragments = lines[index]
        measures = [fragment.plain_line_measure for fragment in fragments if fragment.plain_line_measure is not None]
        if len(measures) != 1 or not any(fragment.span.start == content_start for fragment in fragments):
            skipped += 1
            continue
        width, space = measures[0]
        kept = sum(fragment.advance_mm for fragment in fragments if content_start <= fragment.span.start < end)
        if kept > width + 1e-8:
            skipped += 1
            continue
        if mode == "left":
            spaces = 0
        else:
            # A right-aligned line stays inside the available width. Center
            # rounds to the nearest usable whole space.
            room = max(0., (width - kept) / space)
            spaces = floor(room + 1e-8) if mode == "right" else min(floor(room + 1e-8), floor(room / 2 + 0.5))
        prefix = " " * spaces
        if prefix != line[:content_start - start]:
            changes.append((start, content_start, prefix))

    if not changes:
        return None, skipped
    session.apply_ranges(changes)
    delta = sum(len(prefix) - (end - start) for start, end, prefix in changes)
    return SourceSpan(starts[first_line], ends[last_line] + delta), skipped
