"""Estimate a small page rotation from long, parallel printed rules."""

from io import BytesIO
from math import radians, tan

import numpy as np
from PIL import Image, ImageFilter

from .template_authoring import pack_reference_image


def _white_page(source):
    image = source.convert("RGBA")
    page = Image.new("RGBA", image.size, "white")
    page.alpha_composite(image)
    return page


def suggested_rotation(background):
    """Return the counterclockwise correction in degrees, or None."""
    with Image.open(BytesIO(background.png_bytes())) as source:
        source.thumbnail((768, 768))
        gray = _white_page(source).convert("L")
    width, height = gray.size
    ink = np.asarray(gray).astype(np.int16) + 5 <= np.asarray(
        gray.filter(ImageFilter.GaussianBlur(4.0))
    )
    y, x = np.nonzero(ink)
    if len(x) < 80 or ink.mean() > 0.24:
        return None

    def project(cross, axis, span, length, slope):
        rows = np.rint(cross - slope * (axis - span / 2)).astype(np.int32) + 48
        counts = np.bincount(rows, minlength=length + 96) / span
        band = np.convolve(counts, [0.5, 1.0, 0.5], mode="same")
        peaks = np.maximum(band - 0.17, 0.0)
        return float(peaks @ peaks), rows, band

    def profiles(angle):
        slope = tan(radians(angle))
        return (project(y, x, width, height, slope),
                project(x, y, height, width, -slope))

    def score(angle):
        return sum(p[0] for p in profiles(angle))

    angles = [step / 4 for step in range(-20, 21)]
    angle = max(angles, key=score)
    if not 0.40 <= abs(angle) <= 4.5:
        return None
    candidates = [angle + step / 20 for step in range(-4, 5)]
    best = max(candidates, key=score)
    if not 0.45 <= abs(best) <= 4.5 or score(best) < 1.25 * score(0):
        return None

    def parallel_rules(axis, span, rows, band):
        # A dense line of print may give a peak. Count long, nearly continuous
        # runs only, and count thick strokes once.
        remaining = band.copy()
        found = 0
        while remaining.max() >= 0.22:
            peak = int(remaining.argmax())
            part = axis[np.abs(rows - peak) <= 1]
            columns = np.unique(part)
            if len(columns) >= span * 0.25:
                split = np.split(columns, np.flatnonzero(np.diff(columns) > 3) + 1)
                if max(map(len, split)) >= span * 0.20:
                    found += 1
                    if found == 2:
                        return True
            remaining[max(0, peak-5):peak+6] = 0
        return False

    across, down = profiles(best)
    if not (parallel_rules(x, width, *across[1:]) or parallel_rules(y, height, *down[1:])):
        return None
    return round(best, 2)


def rotated_background(background, degrees):
    """Rotate inside the physical sheet without scaling the paper or source."""
    with Image.open(BytesIO(background.png_bytes())) as source:
        image = _white_page(source)
    return pack_reference_image(image.rotate(
        degrees, resample=Image.Resampling.BICUBIC, fillcolor="white"
    ))
