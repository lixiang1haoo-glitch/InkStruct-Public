"""Identify short captioned blanks and the writing area below printed matter."""

from dataclasses import replace
from io import BytesIO
from uuid import uuid4

import numpy as np
from PIL import Image, ImageFilter

from .flow_template import NamedField, TextFrame
from .schema import StyleProfile
from .paper_candidates import body_candidates, groups, horizontal, segments
from .template import Region


def form_lines(ink):
    h, w = ink.shape
    strokes = horizontal(horizontal(ink, 5, close=True), max(20, w // 20), close=False)
    for x, y, a, b, _ in segments(strokes):
        if not (0.055 * w < a < 0.5 * w and b < 0.009 * h and x > 0.03 * w and y > 0.04 * h):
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


def boxed_cells(ink):
    """Find enclosed rectangular spaces using local dividers, including merged cells."""
    h, w = ink.shape

    def line_mask(mask):
        # Closing bridges faint or slightly bowed strokes in a photographed form.
        expanded = np.asarray(Image.fromarray(mask.astype(np.uint8)).filter(ImageFilter.MaxFilter(3)))
        return horizontal(horizontal(expanded, 9, close=True), max(18, mask.shape[1] // 27), close=False)

    edges = line_mask(ink) | line_mask(ink.T).T
    if not edges.any():
        return []
    edges = np.asarray(Image.fromarray(edges.astype(np.uint8)).filter(ImageFilter.MaxFilter(5)))
    enclosed = []
    for x, y, a, b, area in segments(edges == 0):
        if (x <= 0 or y <= 0 or x + a >= w or y + b >= h
                or a < w * .035 or b < h * .017 or area < a * b * .93):
            continue
        enclosed.append((x, y, a, b))
    return enclosed


def read_cell_captions(image, ink, windows, read_words):
    if not windows:
        return {}
    strips = []
    for l, t, r, b in windows:
        crop = ink[t:b, l:r]
        # If the caption abuts a spanning label, use only the text on its side
        # of the column rule. The spanning label names several neighboring rows.
        if crop.size:
            rules = np.flatnonzero(crop.mean(axis=0) > .8)
            if len(rules) and rules[-1] < crop.shape[1]-8:
                l += int(rules[-1])+3
                crop = ink[t:b, l:r]
        if not crop.size:
            strips.append(None)
            continue
        # Pull apart lines of print, then close horizontal gaps between separated
        # characters. This also puts a vertical caption in OCR reading order.
        changes = np.diff(np.r_[False, crop.any(axis=1), False].astype(np.int8))
        lines = []
        for y, end in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1), strict=True):
            if end-y < 4:
                continue
            line = crop[y:end]
            changes = np.diff(np.r_[False, line.any(axis=0), False].astype(np.int8))
            for x, right in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1), strict=True):
                if right-x >= 3:
                    lines.append(image.crop((l+x, t+y, l+right, t+end)))
        if not lines:
            strips.append(None)
            continue
        height = max(p.height for p in lines)
        strip = Image.new("L", (sum(p.width+3 for p in lines)+16, height+12), 255)
        x = 8
        for patch in lines:
            strip.paste(patch, (x, (strip.height-patch.height)//2))
            x += patch.width+3
        strips.append(strip)

    sheet = Image.new("L", (max((i.width for i in strips if i), default=24), len(strips)*65), 255)
    for n, strip in enumerate(strips):
        if strip is not None:
            strip.thumbnail((sheet.width, 53))
            sheet.paste(strip, (0, n*65+4))
    result = {}
    for text, x, y, _, h in sorted(read_words(sheet), key=lambda word: (int((word[2]+word[4]/2)//65), word[1])):
        index = int((y+h/2)//65)
        result[index] = result.get(index, "") + text
    return result


def intersects(a, b):
    x, y, r, s = a
    l, t, right, bottom = b
    return max(x, l) < min(r, right) and max(y, t) < min(s, bottom)


def boxed_form(image, ink, width, height, words, cells, read_words, body_frames, field_limit):
    h, w = ink.shape
    sx, sy = width / w, height / h
    protected = [f for f in body_frames if f.paper_grid]
    blanks, headings, printed = [], [], set()
    inset = max(1, round(w * .002))
    for cell in cells:
        x, y, a, b = cell
        bounds = x*sx, y*sy, (x+a)*sx, (y+b)*sy
        if any(intersects(bounds, frame.region.bounds) for frame in protected):
            continue
        ix, iy = max(3, round(a*.025)), max(3, round(b*.025))
        inner = ink[y+iy:y+b-iy, x+ix:x+a-ix]
        if not inner.size:
            continue
        dark = np.flatnonzero(inner.mean(axis=1) > .009)
        has_words = any(x+ix <= left+tw*.5 < x+a-ix and y+iy <= top+th*.5 < y+b-iy
                        for _, left, top, tw, th in words)
        if inner.mean() > .004 or has_words:
            printed.add(cell)
            # A broad area can start with its own printed heading or instructions.
            # Keep it when the lower part still contains a continuous empty area.
            if a >= w*.43 and b >= h*.085 and dark.size and dark[-1]+iy <= b*.27:
                top = y + iy + int(dark[-1]) + max(4, round(h*.008))
                if y+b-top >= h*.06:
                    headings.append((cell, top))
            continue
        if a >= w*.038:
            blanks.append(cell)

    if len(cells) < 3 or len(blanks) + len(headings) < 2:
        return (), ()
    largest = max([a*b for _, _, a, b in blanks] + [a*b for (_, _, a, b), _ in headings]
                  + [f.region.width_mm*f.region.height_mm/(sx*sy)
                     for f in body_frames if not f.paper_grid])
    heading_tops = dict(headings)
    rows = groups(blanks + list(heading_tops), lambda cell: cell[1], max(5, h*.006))
    body, pending, fields = [], [], []
    for cell in (c for row in rows for c in sorted(row)):
        x, y, a, b = cell
        key = "cell_" + uuid4().hex[:12]
        top = heading_tops.get(cell, y+inset)
        region = Region(key, (x+inset)*sx, top*sy, (a-2*inset)*sx, (y+b-inset-top)*sy)
        if cell in heading_tops or (b >= h*.085 and a >= w*.42 and a*b >= largest*.84):
            body.append(TextFrame(key, "正文框", region, order=len(body)+1))
            continue
        left_cells = [(cx, cy, cw, ch) for cx, cy, cw, ch in printed
                      if 0 <= x-cx-cw <= max(12,w*.025) and min(y+b,cy+ch)>max(y,cy)]
        if left_cells:
            l, t, cw, ch = max(left_cells, key=lambda c: c[0]+c[2])
            window = l+3, max(y, t)+3, l+cw-3, min(y+b,t+ch)-3
        else:
            window = max(0, x-round(w*.15)), y+3, x-9, y+b-3
        if (b >= h*.12 and a < b*.65 and left_cells
                and max(ch for _, _, _, ch in left_cells) < b*.45):
            continue  # A tall attachment slot spans several unrelated printed rows.
        pending.append((region, window))
    if len(pending) > field_limit:
        ranked = sorted(range(len(pending)),
                        key=lambda i: pending[i][0].width_mm*pending[i][0].height_mm, reverse=True)
        pending = [pending[i] for i in sorted(ranked[:field_limit])]
    captions = read_cell_captions(image, ink, [window for _, window in pending], read_words)
    frames = list(body)
    for index, (region, _) in enumerate(pending):
        key = region.name
        label = captions.get(index, "").strip(" _：:，,。")[:60] or f"字段 {index+1}"
        fields.append(NamedField(key, label, required=False))
        frames.append(TextFrame(key, label, region, role="field", field_id=key))
    return tuple(frames), tuple(fields)


def recognize(background, width, height, read_words, *, field_limit=64):
    body = body_candidates(background, width, height)
    with Image.open(BytesIO(background.png_bytes())) as source:
        image = source.convert("L")
    image.thumbnail((1600, 1600))
    w, h = image.size
    ink = np.asarray(image).astype(float) + 7 <= np.asarray(
        image.filter(ImageFilter.GaussianBlur(6.5))
    )
    cells = boxed_cells(ink)
    boxed, declared = (), ()
    words = None
    if len(cells) >= 3:
        words = read_words(image)
        boxed, declared = boxed_form(image, ink, width, height, words, cells, read_words,
                                     body, field_limit)
        body = tuple(f for f in body if not any(
            intersects(f.region.bounds, other.region.bounds) for other in boxed
        ))
    sx, sy = width / w, height / h

    def inside_grid(x, y):
        return any(
            f.paper_grid
            and f.region.x_mm <= x * sx <= f.region.x_mm + f.region.width_mm
            and f.region.y_mm <= y * sy <= f.region.y_mm + f.region.height_mm
            for f in body
        )

    def overlaps_box(x, y, a, b):
        return any(max(x*sx, f.region.x_mm) < min((x+a)*sx, f.region.bounds[2])
                   and max((y-b)*sy, f.region.y_mm) < min(y*sy, f.region.bounds[3])
                   for f in boxed)

    lines = [(x, y, a, b) for x, y, a, b in form_lines(ink)
             if not inside_grid(x + a / 2, y) and not overlaps_box(x, y, a, b)]
    if words is None:
        words = read_words(image) if lines else []
    fields, frames, used = list(declared), list(boxed), []
    rows = []
    for line in sorted(lines, key=lambda item: item[1]):
        if not rows or line[1] - rows[-1][0][1] > line[3] * 0.35:
            rows.append([])
        rows[-1].append(line)
    for x, y, a, b in (line for row in rows for line in sorted(row)):
        if len(fields) >= field_limit:
            break
        label = caption(words, x, y, b)
        if label.startswith(("□", "囗", "☐")):
            continue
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
        if top >= y or overlaps_box(x, y, a, y-top):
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
    bodies = sorted((f for f in frames if f.role == "body"),
                    key=lambda f: (f.region.y_mm, f.region.x_mm))
    return (tuple(replace(f, order=i) for i, f in enumerate(bodies, 1))
            + tuple(f for f in frames if f.role != "body"), tuple(fields))
