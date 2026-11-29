"""Adapt GFont pen paths to capture records for generation and symbol publication."""

from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5

from .fonts.exchange_codec import valid_character
from .fonts.gfont import decode_strokes, read_glyphs
from .generation_targets import contains_han
from .sample_library import BundleSample, CaptureBundle, MAX_SAMPLES, row_for
from .writer_samples import MAX_RECORD, MAX_TOTAL, SCHEMAS, validate_sample


def capture_record(char, paths, kind, sample_id):
    # Keep a square, translated em frame. Descenders and overhangs may exceed it.
    # Moving the frame and the symbol guides together preserves their baseline.
    em = 512
    left = min(0.0, min(x for path in paths for x, _ in path))
    top = min(-0.88, min(y for path in paths for _, y in path))
    right = max(1.0, max(x for path in paths for x, _ in path))
    bottom = max(0.12, max(y for path in paths for _, y in path))
    side = em * max(right - left, bottom - top)
    capture = dict(canvas_width=side, canvas_height=side, coordinate_space="logical_px",
                   source_format="gfont", pressure_available=False, timing_available=False)
    strokes = []
    for path in paths:
        points = [dict(x=(x - left) * em, y=(y - top) * em) for x, y in path]
        if kind == "han":
            # The capture schema needs two points per stroke and a monotone time.
            # A stationary pair retains a dot. No timing was measured by GFont.
            if len(points) == 1:
                points.append(points[0].copy())
            for point in points:
                point["t_ms"] = 0
        strokes.append({"points": points})
    return dict(schema_version=SCHEMAS[kind], sample_id=sample_id, writer_id="gfont",
                character=char, codepoint=f"U+{ord(char):04X}", capture=capture, strokes=strokes,
                guides=dict(em_px=em, origin_x_px=-left * em, baseline_y_px=-top * em))


def open_gfont_samples(path):
    size, declared, glyphs = read_glyphs(path)
    samples, skipped, notices = [], [], []
    total = 0
    file_identity = sha256()
    for char, (coords, ops) in sorted(glyphs.items()):
        if not ops or not valid_character(char):
            skipped.append(f"U+{ord(char):04X}")
            continue
        kind = "han" if contains_han(char) else "symbol"
        if kind == "symbol" and len(ops) > 4096:
            skipped.append(f"{char}（超出符号样本点数上限）")
            continue
        paths = decode_strokes(coords, ops, size * (470 / 650))
        identity = sha256(size.to_bytes(4, "big") + ord(char).to_bytes(2, "big") + coords + ops)
        file_identity.update(identity.digest())
        value = capture_record(char, paths, kind, str(uuid5(NAMESPACE_URL, "gfont:" + identity.hexdigest())))
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf8")
        total += len(raw)
        if len(raw) > MAX_RECORD or total > MAX_TOTAL or len(samples) >= MAX_SAMPLES:
            raise ValueError("GFont 超过样本库单次导入容量限制")
        validate_sample(kind, raw, value, path)
        samples.append(BundleSample(raw, value, row_for(path, value, sha256(raw).hexdigest())))
    if not samples:
        raise ValueError("GFont 中没有样本库可用的笔迹")
    if declared != len(glyphs):
        notices.append(f"文件声明 {declared} 字，实际读取 {len(glyphs)} 字。")
    if skipped:
        notices.append(f"已跳过 {len(skipped)} 个空白或不支持的字符，其中包括 " + "、".join(skipped[:8]))
    return CaptureBundle("gfont-" + file_identity.hexdigest()[:20], path.stem[:80], tuple(samples), tuple(notices))
