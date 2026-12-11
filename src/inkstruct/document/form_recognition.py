"""Identify short captioned blanks and the writing area below printed matter."""

import re
from dataclasses import replace
from io import BytesIO
from uuid import uuid4

import numpy as np
from PIL import Image, ImageFilter

from .flow_template import NamedField, TextFrame
from .schema import StyleProfile
from .paper_candidates import body_candidates, groups, horizontal, segments
from .template import Region


def form_lines(ink, *, width_limit=.5):
    h, w = ink.shape
    strokes = horizontal(horizontal(ink, 5, close=True), max(20, w // 20), close=False)
    for x, y, a, b, _ in segments(strokes):
        if not (0.055 * w < a < width_limit * w and b < 0.009 * h and x > 0.03 * w and y > 0.04 * h):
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
                or a < w * .020 or b < h * .017 or area < a * b * .93):
            continue
        enclosed.append((x, y, a, b))
    return enclosed


def read_cell_captions(image, ink, windows, read_words, *, enlarged=False):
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

    step = 130 if enlarged else 65
    result = {}
    # Bound the contact sheet for the Windows OCR engine, even on dense forms.
    for start in range(0, len(strips), 24):
        batch = strips[start:start+24]
        width = min(1536, max((i.width for i in batch if i), default=24))
        sheet = Image.new("L", (width, len(batch)*65), 255)
        for n, strip in enumerate(batch):
            if strip is not None:
                strip.thumbnail((width, 53))
                sheet.paste(strip, (0, n*65+4))
        if enlarged:
            sheet = sheet.resize((width*2, len(batch)*step), Image.Resampling.LANCZOS)
        for text, x, y, _, h in sorted(read_words(sheet), key=lambda word: (int((word[2]+word[4]/2)//step), word[1])):
            index = start + int((y+h/2)//step)
            result[index] = result.get(index, "") + text
    return result


def intersects(a, b):
    x, y, r, s = a
    l, t, right, bottom = b
    return max(x, l) < min(r, right) and max(y, t) < min(s, bottom)


def table_groups(cells, tolerance):
    """Keep printed cells in the same connected table as its writable cells."""
    edges = {i: set() for i in range(len(cells))}
    for i, (x, y, w, h) in enumerate(cells):
        for j in range(i):
            a, b, aw, bh = cells[j]
            side = min(abs(x + w - a), abs(a + aw - x)) <= tolerance
            top = min(abs(y + h - b), abs(b + bh - y)) <= tolerance
            if ((side and min(y+h, b+bh) - max(y,b) > tolerance)
                    or (top and min(x+w,a+aw) - max(x,a) > tolerance)):
                edges[i].add(j)
                edges[j].add(i)
    pending = set(edges)
    tables = []
    while pending:
        connected, stack = set(), [min(pending)]
        while stack:
            i = stack.pop()
            if i not in connected:
                connected.add(i)
                stack.extend(edges[i] - connected)
        pending -= connected
        component = [cells[i] for i in sorted(connected)]
        rows = groups(component, lambda c: c[1], tolerance)
        cols = groups(component, lambda c: c[0], tolerance)
        if len(cols) >= 2 and sum(len(row) >= 2 for row in rows) >= 2:
            tables.append((rows, cols))
    return tables


def table_addresses(tables):
    result = {}
    for table, (rows, cols) in enumerate(tables, 1):
        row_index = {cell: i for i, row in enumerate(rows, 1) for cell in row}
        for i, col in enumerate(cols, 1):
            letters = ""
            while i:
                i, offset = divmod(i - 1, 26)
                letters = chr(65 + offset) + letters
            for cell in col:
                address = f"{letters}{row_index[cell]}"
                result[cell] = f"表 {table} · {address}" if len(tables) > 1 else address
    return result


def printed_caption(words, window):
    left, top, right, bottom = window
    selected = [(text, x, y+h/2, h) for text, x, y, w, h in words
                if left <= x+w/2 < right and top <= y+h/2 < bottom]
    if not selected:
        return ""
    rows = groups(selected, lambda word: word[2], np.median([word[3] for word in selected])*.65)
    return "".join(word[0] for row in rows for word in sorted(row, key=lambda word: word[1]))


def short_caption(label):
    label = re.sub(r"[（(]\s*\d+\s*分\s*[）)]$", "", label.strip(" _：:，,。．."))
    return label if 2 <= len(label) <= 24 and not any(mark in label for mark in "？?；;") else ""


def scoring_labels(tables, cells, blanks, words, tolerance):
    """Use the printed grades and row labels when a full grade-header row is present."""
    names = {}
    blank_cells = set(blanks)
    for rows, columns in tables:
        captions = {c: printed_caption(words, (x, y, x+w, y+h))
                    for col in columns for c in col for x, y, w, h in (c,) if c not in blank_cells}
        for header in rows:
            grades = sorted((cell, captions.get(cell, "")) for cell in header
                            if re.fullmatch("[A-Z]", captions.get(cell, "")))
            letters = [text for _, text in grades]
            if len(letters) < 3 or any(ord(b)-ord(a) != 1 for a, b in zip(letters, letters[1:])):
                continue
            heading_y = header[0][1]
            first_grade_x = grades[0][0][0]
            heads = [(c, label+" 档") for c, label in grades]
            heads.extend((c, title) for c, title in captions.items()
                         if title in {"得分", "分数", "评分", "成绩"} and c[0] > grades[-1][0][0]
                         and c[1] <= heading_y + tolerance and c[1]+c[3] >= heading_y)
            data = []
            for row in rows:
                if row[0][1] <= heading_y:
                    continue
                matching = [(c, name) for c in row if c in blank_cells
                            for head, name in heads if abs(c[0]-head[0]) <= tolerance]
                if not matching:
                    continue
                _, row_y, _, row_height = matching[0][0]
                # A merged description column can disconnect the objective
                # labels from the grade grid. Use boxes on the same row.
                label_boxes = [(x, y, a, b) for x, y, a, b in cells
                               if x+a < first_grade_x and first_grade_x-x < 40*tolerance
                               and abs(y-row_y) <= tolerance and abs(y+b-row_y-row_height) <= tolerance
                               and a < max(4*tolerance, (first_grade_x-x)*.4)]
                labels = [printed_caption(words, (x, y, x+a, y+b))
                          for x, y, a, b in sorted(label_boxes, reverse=True)]
                data.append((matching, next((label for label in labels if 1 <= len(label) <= 12), "")))
            # A missing digit is recoverable when the surrounding numbered labels agree.
            numbered = [(i, m[1], int(m[2])) for i, (_, label) in enumerate(data)
                        if (m := re.fullmatch(r"(.+?)(\d+)", label))]
            offsets = {(stem, number-i) for i, stem, number in numbered}
            series = next(iter(offsets)) if len(numbered) >= 2 and len(offsets) == 1 else None
            for i, (matching, label) in enumerate(data):
                if series and label in {"", series[0]} and series[1]+i > 0:
                    label = f"{series[0]} {series[1]+i}"
                elif match := re.fullmatch(r"(.+?)(\d+)", label):
                    label = f"{match[1]} {match[2]}"
                for cell, title in matching:
                    names[cell] = f"{label or f'第 {i+1} 行'} · {title}"
            break
    return names


def reinforced_underline_captions(image, ink, lines, read_words):
    # Widely spaced cover captions are easier to read as compact labels.
    # Preserve vertical spacing within each line and strengthen thin strokes.
    pitch = 115
    sheet = Image.new("L", (380, len(lines)*pitch), 255)
    for i, (x, y, _, h) in enumerate(lines):
        l, t, r, b = max(0, x-5*h), max(0, y-round(1.25*h)), x+2, y+1
        crop = ink[t:b, l:r]
        gaps = np.diff(np.r_[False, crop.any(axis=0), False].astype(np.int8))
        pos = 25
        for start, end in zip(np.flatnonzero(gaps == 1), np.flatnonzero(gaps == -1), strict=True):
            if end-start <= 3:
                continue
            part = image.crop((l+start, t, l+end, b))
            part = part.resize((round(part.width*1.08), round(part.height*1.4)), Image.Resampling.LANCZOS)
            if pos+part.width >= sheet.width:
                break
            sheet.paste(part.filter(ImageFilter.MinFilter(3)), (pos, i*pitch+18))
            pos += part.width+6
    captions = {}
    for text, _, y, _, h in sorted(read_words(sheet), key=lambda word: (int((word[2]+word[4]/2)//pitch), word[1])):
        index = int((y+h/2)//pitch)
        captions[index] = captions.get(index, "") + text
    return captions


def underline_captions(image, ink, lines, words, read_words):
    names = [caption(words, x, y, h).strip("．.") for x, y, _, h in lines]
    if not all(names):
        windows = [(max(0, x-5*h), max(0, y-round(1.25*h)), x-2, y+1)
                   for x, y, _, h in lines]
        for index, text in read_cell_captions(image, ink, windows, read_words, enlarged=True).items():
            if index < len(names) and not names[index]:
                names[index] = short_caption(text)

    if 3 <= len(lines) <= 16 and sum(bool(name) for name in names) >= 2 and not all(names):
        for index, text in reinforced_underline_captions(image, ink, lines, read_words).items():
            if 0 <= index < len(names) and not names[index]:
                names[index] = short_caption(text)

    # Repeated, aligned lines on an identified cover can still be writable when
    # artwork or wide character spacing defeats the caption OCR for a single row.
    labelled = [line for line, name in zip(lines, names, strict=True) if len(name) >= 2]
    for i, (x, y, a, h) in enumerate(lines):
        if names[i]:
            continue
        if sum(abs(lx-x) <= h*.35 and abs(la-a) <= h*.35 and 0 < abs(ly-y) <= 7*h
               for lx, ly, la, _ in labelled) >= 2:
            names[i] = f"字段 {i+1}"

    # A two-part line such as 班级____级____班 has one label and two units.
    for row in groups(range(len(lines)), lambda i: lines[i][1], 5):
        row.sort(key=lambda i: lines[i][0])
        if len(row) != 2:
            continue
        first, second = row
        x, y, a, h = lines[first]
        nx, _, na, _ = lines[second]
        if names[first] and names[second] in {"级", "年", "月", "日"} and nx-(x+a) <= 1.4*h:
            end = printed_caption(words, (nx+na, y-h, nx+na+1.2*h, y+2))
            if len(end) == 1:
                label = names[first]
                names[first] = f"{label}（{names[second]}）"
                names[second] = f"{label}（{end}）"
    return names


def boxed_form(image, ink, width, height, words, cells, read_words, body_frames, field_limit):
    h, w = ink.shape
    sx, sy = width / w, height / h
    protected = [f for f in body_frames if f.paper_grid]
    tolerance = max(9, round(w * .01))
    tables = table_groups(cells, tolerance)
    addresses = table_addresses(tables)
    blanks, headings, printed, lower_print = [], [], set(), {}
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
            # Keep the empty top of a labelled cell when signature/date
            # or other print occupies its lower portion.
            if a >= w*.30 and b >= h*.08 and dark.size and dark[0]+iy >= b*.50:
                bottom = y+iy+int(dark[0])-round(h*.035)
                if bottom-y >= h*.035:
                    lower_print[cell] = bottom
            continue
        if a >= w*.038 or cell in addresses:
            blanks.append(cell)

    if len(cells) < 3 or len(blanks) + len(headings) + len(lower_print) < 2:
        return (), ()
    largest = max([a*b for _, _, a, b in blanks] + [a*b for (_, _, a, b), _ in headings]
                  + [a*b for _, _, a, b in lower_print]
                  + [f.region.width_mm*f.region.height_mm/(sx*sy)
                     for f in body_frames if not f.paper_grid])
    heading_tops = dict(headings)
    grades = scoring_labels(tables, cells, blanks, words, tolerance)
    rows = groups(blanks + list(heading_tops) + list(lower_print), lambda cell: cell[1], max(5, h*.006))
    body, pending, fields = [], [], []
    deferred = []
    for cell in dict.fromkeys(c for row in rows for c in sorted(row)):
        x, y, a, b = cell
        key = "cell_" + uuid4().hex[:12]
        top = heading_tops.get(cell, y+inset)
        bottom = lower_print.get(cell, y+b-inset)
        region = Region(key, (x+inset)*sx, top*sy, (a-2*inset)*sx, (bottom-top)*sy)
        left_cells = [(cx, cy, cw, ch) for cx, cy, cw, ch in printed
                      if 0 <= x-cx-cw <= max(12,w*.025) and min(y+b,cy+ch)>max(y,cy)]
        if (b >= h*.12 and a < b*.65 and left_cells
                and max(ch for _, _, _, ch in left_cells) < b*.45):
            continue  # A tall attachment slot spans several unrelated printed rows.
        if cell in grades:
            pending.append((region, grades[cell]))
            continue
        aligned = [c for c in left_cells if abs(c[1]-y) <= tolerance
                   and abs(c[1]+c[3]-y-b) <= tolerance]
        if aligned:
            l, t, cw, ch = max(aligned, key=lambda c: c[0]+c[2])
            window = l+3, t+3, l+cw-3, t+ch-3
            read_label = True
        else:
            l, t, right, limit = max(0, x-round(w*.17)), y+3, x-7, y+b-3
            crop = ink[t:limit, l:right]
            rules = np.flatnonzero(crop.mean(axis=0) > .8) if crop.size else []
            separated = len(rules) > 0 and rules[-1]+8 < right-l
            if separated:
                l += int(rules[-1])+3
            window = l, t, right, limit
            read_label = separated or a >= w*.19
        broad = cell in heading_tops or (b >= h*.085 and a >= w*.42 and a*b >= largest*.84)
        label = short_caption(printed_caption(words, window)) if read_label else ""
        deferred.append((region, window, label, addresses.get(cell), broad, cell in lower_print))
    crops = {i: window for i, (_, window, label, addr, broad, clipped) in enumerate(deferred)
             if not label and (not addr or broad or clipped) and words}
    captions = {}
    if crops:
        indices = list(crops)
        captions = {indices[i]: short_caption(text) for i, text in
                    read_cell_captions(image, ink, list(crops.values()), read_words).items()
                    if 0 <= i < len(indices)}
    for i, (region, _, label, address, broad, clipped) in enumerate(deferred):
        name = label or captions.get(i)
        if name:
            pending.append((region, name))
        elif clipped:
            continue
        elif broad:
            body.append(TextFrame(region.name, "正文框", region, order=len(body)+1))
        else:
            pending.append((region, address))
    pending = [entry for row in groups(pending, lambda entry: entry[0].y_mm, 1.0)
               for entry in sorted(row, key=lambda entry: entry[0].x_mm)]
    if len(pending) > field_limit:
        ranked = sorted(range(len(pending)),
                        key=lambda i: pending[i][0].width_mm*pending[i][0].height_mm, reverse=True)
        pending = [pending[i] for i in sorted(ranked[:field_limit])]
    frames = list(body)
    for index, (region, name) in enumerate(pending):
        key = region.name
        label = name or f"字段 {index+1}"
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
    lines = [line for row in rows for line in sorted(row)]
    labels = underline_captions(image, ink, lines, words, read_words)
    for (x, y, a, b), label in zip(lines, labels, strict=True):
        if len(fields) >= field_limit:
            break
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
