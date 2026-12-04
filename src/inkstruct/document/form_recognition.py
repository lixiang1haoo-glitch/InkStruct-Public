"""Identify short captioned blanks and the writing area below printed matter."""

from dataclasses import replace
from io import BytesIO
from uuid import uuid4

import numpy as np
from PIL import Image, ImageFilter

from .flow_template import NamedField, TextFrame
from .schema import StyleProfile
from .paper_candidates import body_candidates, horizontal, segments
from .template import Region


def form_lines(ink):
    h, w = ink.shape
    strokes = horizontal(horizontal(ink, 5, close=True), max(20, w // 20), close=False)
    for x, y, a, b, _ in segments(strokes):
        if not (0.055 * w < a < 0.5 * w and b < 0.009 * h and x > 0.03 * w):
            continue
        height = max(8, round(h * 0.020))
        # Text immediately to the left, clean paper above the underline.
        above = ink[max(0, y - height) : max(0, y - 2), x + 5 : x + a - 5]
        left = ink[max(0, y - height) : y + 2, max(0, x - height * 2) : x]
        if above.size and left.size and above.mean() < 0.018 and left.mean() > 0.025:
            yield x, y, a, height


def caption(words, x, y, height):
    near = sorted(
        (
            (text, left, width)
            for text, left, top, width, h in words
            if abs(top + h - y) < height * 0.6 and top < y and left + width <= x + height * 0.15
        ),
        key=lambda w: -w[1],
    )
    end = x
    result = []
    for text, left, width in near:
        if end - left - width > height * 0.85:
            break
        result.append(text)
        end = left
    return "".join(reversed(result)).strip(" _：:，,。")[:60]


def recognize(background, width, height, read_words):
    body = body_candidates(background, width, height)
    with Image.open(BytesIO(background.png_bytes())) as source:
        image = source.convert("L")
    image.thumbnail((1600, 1600))
    w, h = image.size
    ink = np.asarray(image).astype(float) + 7 <= np.asarray(
        image.filter(ImageFilter.GaussianBlur(6.5))
    )
    sx, sy = width / w, height / h

    def inside_grid(x, y):
        return any(
            f.paper_grid
            and f.region.x_mm <= x * sx <= f.region.x_mm + f.region.width_mm
            and f.region.y_mm <= y * sy <= f.region.y_mm + f.region.height_mm
            for f in body
        )

    lines = [(x, y, a, b) for x, y, a, b in form_lines(ink) if not inside_grid(x + a / 2, y)]
    words = read_words(image) if lines else []
    fields, frames, used = [], [], []
    rows = []
    for line in sorted(lines, key=lambda item: item[1]):
        if not rows or line[1] - rows[-1][0][1] > line[3] * 0.35:
            rows.append([])
        rows[-1].append(line)
    for x, y, a, b in (line for row in rows for line in sorted(row)):
        label = caption(words, x, y, b)
        if not label and words:
            continue
        if not label and not any(
            abs(other[1] - y) < b * 0.35 and abs(other[0] - x) > a * 0.6 for other in lines
        ):
            continue
        key = "field_" + uuid4().hex[:12]
        label = label or f"字段 {len(fields)+1}"
        # Include one normal writing line when the space above the underline is clear.
        # Printed matter and earlier fields limit expansion on tightly spaced forms.
        default = StyleProfile()
        preferred = max(b, int(np.ceil((default.line_height_mm + default.stroke_width_mm) / sy)))
        top = max(0, y - preferred)
        extra = ink[top : max(top, y - b), x + 3 : x + a - 3]
        if extra.size:
            printed = np.flatnonzero(extra.mean(axis=1) > 0.025)
            if len(printed):
                top += int(printed[-1]) + 1
        for previous_x, previous_y, previous_width in used:
            if max(x, previous_x) < min(x + a, previous_x + previous_width):
                top = max(top, previous_y + 1)
        if top >= y:
            continue
        fields.append(NamedField(key, label, required=False))
        region = Region(key, x * sx, top * sy, a * sx, (y - top) * sy)
        frames.append(TextFrame(key, label, region, role="field", field_id=key))
        used.append((x, y, a))
    for f in body:
        if not f.paper_grid:
            r = f.region
            l, t, right, bottom = (round(v / k) for v, k in zip(r.bounds, (sx, sy, sx, sy)))
            if any(
                l <= x + a / 2 <= right and y <= bottom and y >= t - h * 0.12 for x, y, a in used
            ):
                inner = ink[t:bottom, max(l + 5, 0) : right - 5]
                printed = np.flatnonzero(inner.mean(axis=1) > 0.024) if inner.size else []
                if len(printed):
                    top = t + int(printed[-1]) + max(5, h // 140)
                    if bottom - top < h * 0.04:
                        continue
                    f = replace(f, region=replace(r, y_mm=top * sy, height_mm=(bottom - top) * sy))
        frames.append(f)
    return tuple(frames), tuple(fields)
