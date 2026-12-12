"""Link printed captions to writable geometry in preprinted template images."""

from hashlib import sha256
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .document.form_recognition import form_lines
from .document.paper_candidates import groups, horizontal, segments
from .editor.paper_ocr import printed_words


def label_key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def word_box(words):
    return (min(x for _, x, _, _, _ in words), min(y for _, _, y, _, _ in words),
            max(x+w for _, x, _, w, _ in words), max(y+h for _, _, y, _, h in words))


def words_text(words):
    text = ""
    for word, *_ in words:
        if text and text[-1].isascii() and text[-1].isalnum() and word[0].isascii() and word[0].isalnum():
            text += " "
        text += word
    return text.strip(" ：:，,。.、")


def localized_words(words, box):
    l, t, r, b = box
    return [word for word in words if l <= word[1] + word[3]/2 < r and t <= word[2] + word[4]/2 < b]


def row_words(words):
    tolerance = max(2, np.median([word[4] for word in words]) * .65) if words else 2
    return [sorted(row, key=lambda word: word[1])
            for row in groups(words, lambda word: word[2]+word[4]/2, tolerance)]


def empty(ink, box):
    l, t, r, b = map(round, box)
    h, w = ink.shape
    if not (0 <= l < r <= w and 0 <= t < b <= h) or r-l < 8 or b-t < 5:
        return False
    area = ink[t:b, l:r]
    return area.mean() < .012 and area.mean(axis=1).max() < .10


def ruled_lines(mask, length):
    closed = horizontal(mask, 7, close=True)
    return [(x, y, a, b) for x, y, a, b, _ in segments(horizontal(closed, length, close=False))
            if a >= length and b <= max(6, mask.shape[0] * .006) and a >= 8*b]


def ruled_fields(ink, words, table_bounds):
    """Keep text and its blank inside the same locally bounded cell."""
    h, w = ink.shape
    horizontal_lines = ruled_lines(ink, max(26, w//12))
    vertical_lines = ruled_lines(ink.T, max(18, h//57))
    for row in row_words(words):
        for word in row:
            _, x, y, a, b = word
            cx, cy = x+a/2, y+b/2
            if table_bounds and localized_words([word], table_bounds):
                continue
            # Limit to the nearest vertical rules spanning this caption.
            edges = sorted(ly+thick/2 for lx, ly, span, thick in vertical_lines if lx-2 < cy < lx+span+2)
            left = max((edge for edge in edges if edge < cx), default=None)
            right = min((edge for edge in edges if edge > cx), default=None)
            if left is None or right is None or right-left < w*.065:
                continue
            lines = [ly+thick/2 for lx, ly, span, thick in horizontal_lines
                     if lx <= left+5 and lx+span >= right-5]
            top = max((edge for edge in lines if edge < cy), default=None)
            bottom = min((edge for edge in lines if edge > cy), default=None)
            if top is None or bottom is None or not h*.018 < bottom-top < h*.105:
                continue
            cell = (left+3, top+2, right-3, bottom-2)
            captions = localized_words(words, cell)
            if not captions or word != captions[0]:
                continue
            rows = row_words(captions)
            if len(rows) != 1:
                continue
            label = word_box(rows[0])
            if label[1] > top + (bottom-top)*.48 or label[0] > left+(right-left)*.45:
                continue
            box = (left+max(5, w*.004), label[3]+max(3,h*.002),
                   right-max(5, w*.004), bottom-max(4,h*.0025))
            if empty(ink, box):
                yield words_text(rows[0]), label, box, "ruled_cell", None, ()


def table_fields(ink, words, table):
    h, w = ink.shape
    top, header_bottom, *_, bottom = [value*h/100 for value in table["row_edges_y_pct"]]
    edges = [value*w/100 for value in table["column_edges_x_pct"]]
    for column, (left, right) in enumerate(zip(edges, edges[1:]), 1):
        printed = localized_words(words, (left, top, right, header_bottom))
        if not printed:
            continue
        text = "".join(words_text(row) for row in row_words(printed))
        dx = min(w*.007, (right-left)*.1)
        box = (left+dx, header_bottom + .006*h, right-dx, bottom-.006*h)
        # Preprinted content in a column (e.g. serials and checkboxes) keeps its
        # caption visible but prevents offering the entire column as writable.
        content = localized_words(words, box)
        if content or not empty(ink, box):
            box = None
        yield text, word_box(printed), box, "table_column", column, ()


def open_fields(ink, words, table_bounds):
    h, w = ink.shape
    outside = [word for word in words if not table_bounds or not localized_words([word], table_bounds)]
    rows = row_words(outside)
    for x, y, a, height in form_lines(ink, width_limit=.8):
        if table_bounds and (table_bounds[0] < x+a/2 < table_bounds[2]
                             and table_bounds[1] <= y <= table_bounds[3]):
            continue
        nearby = [word for word in outside if abs(word[2]+word[4]-y) < height*.65 and word[1] < x]
        associated = [word for word in sorted(nearby, key=lambda word: -word[1])
                      if x-height*5 < word[1] and word[1]+word[3] <= x+height*.15]
        if not associated:
            continue
        end = x
        accepted = []
        for word in associated:
            _, left, _, width, _ = word
            if end-left-width > height*.85:
                break
            accepted.insert(0, word)
            end = left
        box = (x+5, y-height, x+a-5, y-4)
        text = words_text(accepted)
        on_baseline = all(top+size <= y+max(2,size*.35) for text, _, top, _, size in accepted if label_key(text))
        if len(label_key(text)) >= 2 and on_baseline and empty(ink, box):
            yield text, word_box(accepted), box, "underline", None, ()

    for i, row in enumerate(rows):
        l, t, r, b = word_box(row)
        if i+1 < len(rows) and l < w*.20 and r < w*.52 and any(word[0] == "、" for word in row):
            y = min(word[2] for word in rows[i+1])
            # Section headings above tall open regions. Keep away from any
            # following print and conservatively use the central writing width.
            box = (max(w*.08, l), b+.006*h, w*.85, y-.008*h)
            if y-b > h*.045 and empty(ink, box) and (
                    not table_bounds or box[3] < table_bounds[1] or box[1] > table_bounds[3]):
                yield words_text(row), (l,t,r,b), box, "section", None, ()

        # Date lines can have three separated slots before printed unit glyphs.
        names = [word[0] for word in row]
        if names[-3:] != ["年", "月", "日"] or not label_key(words_text(row[:-3])).endswith("日期"):
            continue
        label = word_box(row[:-3])
        left = label[2] + .006*w
        boxes = []
        for name, ux, uy, uw, uh in row[-3:]:
            box = (left, uy-uh*.30, ux-.003*w, uy+uh)
            if not empty(ink, box):
                break
            boxes.append((name, box))
            left = ux+uw+.006*w
        if len(boxes) == 3:
            yield words_text(row[:-3]), label, None, "date_parts", None, boxes


def field_candidates(image, table, image_digest):
    gray = image.convert("L")
    gray.thumbnail((2100, 2100), Image.Resampling.LANCZOS)
    w, h = gray.size
    if min(w, h) < 32:
        return []
    words = [word for word in printed_words(gray) if word[0]]
    if not words:
        return []
    ink = np.asarray(gray).astype(np.int16)+7 <= np.asarray(gray.filter(ImageFilter.GaussianBlur(6.5)))
    scale = (w, h, w, h)
    table_bounds = tuple(val*n/100 for val, n in zip(table["outer_box_pct"], scale)) if table else None

    def percentages(box):
        return [round(point*100/n, 3) for point, n in zip(box, scale)] if box else None

    def row(text, label, box, kind, column, parts):
        record = {"label": text, "label_box_pct": percentages(label), "box_pct": percentages(box), "kind": kind}
        if column is not None:
            record["column"] = column
        if box:
            key = repr((image_digest, text, record["label_box_pct"], record["box_pct"]))
            record["candidate_id"] = sha256(key.encode()).hexdigest()
        if parts:
            record["parts"] = [row(f"{text}（{unit}）", label, area, kind, None, ()) for unit, area in parts]
        return record

    records = []
    if table:
        records.extend(table_fields(ink, words, table))
    records.extend(ruled_fields(ink, words, table_bounds))
    records.extend(open_fields(ink, words, table_bounds))
    def order(item):
        label, kind = item[1], item[3]
        return (table_bounds[1] if kind == "table_column" else label[1], label[0])

    return [row(*item) for item in sorted(records, key=order)[:64]]


def match_fields(fields, requests):
    results = []
    for request in requests:
        text = request["label"]
        scope = request.get("scope")
        hits = [i for i, field in enumerate(fields) if label_key(field["label"]) == label_key(text)
                and (scope is None or (field["kind"] == "table_column") == (scope == "table"))]
        question = None
        if not hits:
            status = "not_found"
        elif len(hits) == 1:
            item = fields[hits[0]]
            status = "matched" if item["box_pct"] else "split" if item.get("parts") else "printed_only"
        else:
            status = "ambiguous"
            selected = [fields[i] for i in hits]
            kinds = {item["kind"] for item in selected}
            if len(hits) == 2 and kinds == {"table_column", "date_parts"}:
                column = next(item["column"] for item in selected if item["kind"] == "table_column")
                question = f"「{text}」指表格第 {column} 列，还是表格外的年月日栏？"
            elif len(hits) == 2 and "table_column" in kinds and len(kinds) > 1:
                question = f"「{text}」指表格里的这一栏，还是表格外的同名栏？"
            else:
                question = f"「{text}」指哪一处？图中识别到 {len(hits)} 处同名印刷栏，请按局部图中的编号确认。"
        results.append({"label": text, "scope": scope, "status": status, "field_indices": [i+1 for i in hits],
                        **({"next_question": question} if question else {})})
    return results


def field_detail(image, field, index):
    label = field["label_box_pct"]
    boxes = [item["box_pct"] for item in field.get("parts", ())]
    if field["box_pct"]:
        boxes.append(field["box_pct"])
    # Detail a tall writing region at its printed label rather than shrinking
    # a whole near-empty column. The JSON retains the complete geometry.
    limit = max(label[3]+8, min((box[1]+6 for box in boxes), default=0))
    boxes = [(l,t,r,min(b,limit)) for l,t,r,b in boxes if t < limit]
    combined = [label, *boxes]
    w, h = image.size
    l, t = (max(0, min(box[i] for box in combined)-1.2) for i in (0,1))
    # Keep the final printed unit visible beside a split date's last blank.
    r = min(100, max(box[2] for box in combined) + (3 if field.get("parts") else 1.2))
    b = min(100, max(box[3] for box in combined) + 1.2)
    x, y = round(l*w/100), round(t*h/100)
    detail = image.crop((x, y, round(r*w/100), round(b*h/100))).convert("RGB")
    draw = ImageDraw.Draw(detail)
    for box, color in [(label, "#d97706"), *((box, "#2563eb") for box in boxes)]:
        draw.rectangle(tuple(round(p*n/100)-offset for p,n,offset in zip(box,(w,h,w,h),(x,y,x,y))),
                       outline=color, width=max(2, detail.width//320))
    draw.text((5, 3), str(index), fill="#1e40af", stroke_width=1, stroke_fill="white")
    return detail
