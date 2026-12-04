"""Compare the inputs that affect preview pixels, independently of hit testing."""


def same_stroke(before, after):
    return before is after or (
        before.width_mm == after.width_mm
        and before.color == after.color
        and before.points == after.points
    )


def changed_ink(before, after, equal):
    """Skip identical prefix and suffix while preserving drawing order."""
    start = 0
    end_before, end_after = len(before), len(after)
    while start < min(end_before, end_after) and equal(before[start], after[start]):
        start += 1
    while start < min(end_before, end_after) and equal(before[end_before - 1], after[end_after - 1]):
        end_before -= 1
        end_after -= 1
    return (*before[start:end_before], *after[start:end_after])


def stroke_bounds(op):
    x, y = zip(*op.points)
    radius = op.width_mm / 2
    return min(x) - radius, min(y) - radius, max(x) + radius, max(y) + radius


def image_pixels(image):
    return image.bounds, image.png_base64


def changed_bounds(before, after):
    """Return None for a full repaint, () for identical pixels, or a dirty rectangle."""
    if before is after:
        return ()
    if ((before.background and before.background.png_base64)
            != (after.background and after.background.png_base64)):
        return None
    if bool(before.images) != bool(after.images):
        # The reference-image notice also appears or disappears.
        return None
    strokes = changed_ink(
        (*before.preview_ops, *before.paint_ops),
        (*after.preview_ops, *after.paint_ops),
        same_stroke,
    )
    images = changed_ink(before.images, after.images, lambda a, b: image_pixels(a) == image_pixels(b))
    bounds = [stroke_bounds(op) for op in strokes if op.points]
    for image in images:
        left, top, right, bottom = image.bounds
        bounds.append((left - .1, top - .1, right + .1, bottom + .1))
    if not bounds:
        return ()
    left, top, right, bottom = zip(*bounds)
    return min(left), min(top), max(right), max(bottom)
