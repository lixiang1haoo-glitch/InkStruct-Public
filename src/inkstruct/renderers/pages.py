from __future__ import annotations

import base64
import io
import json
import math
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from html import escape
from itertools import chain
from pathlib import Path

from ..document.cancellation import check_cancel
from ..document.limits import validate_snapshot
from ..scene.schema import LayoutSnapshot
from .preview_paths import simplify_stroke, tolerance_squared

PREVIEW_VERSION = "page-svg-preview-v2"
DEBUG_NOTICE = "调试预览 · 尚不可正式导出"
RASTER_NOTICE = "位图参考页 · 暂不可用于写字机"


@dataclass(frozen=True)
class _PreviewKey:
    # Keep full immutable content for equality; hash collisions never imply a hit.
    content: tuple
    _hash: int = field(init=False, compare=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "_hash", hash(self.content))

    def __hash__(self):
        return self._hash


def preview_key(snapshot, page_index, *, debug=False):
    """Current page content, independent of request revision or overlay marks."""
    _export_gate(snapshot, debug)
    return _PreviewKey(
        (PREVIEW_VERSION, repr(snapshot.page_profile), snapshot.pages[page_index], bool(debug))
    )


def _export_gate(snapshot: LayoutSnapshot, debug: bool, *, cancelled=None) -> None:
    validate_snapshot(snapshot, cancelled=cancelled)
    if not snapshot.exportable and not debug:
        raise ValueError("文档还有待处理的问题，暂不可正式导出。")


def page_svg(snapshot: LayoutSnapshot, page_index: int, *, debug: bool = False) -> str:
    return _page_svg(snapshot, page_index, debug=debug)


def screen_page_svg(snapshot, page_index, spec, *, accelerate, cancelled=None):
    debug = not snapshot.exportable
    _export_gate(snapshot, debug, cancelled=cancelled)
    return draw_screen_svg(page_draw(snapshot, page_index, debug), spec,
                           accelerate=accelerate, cancelled=cancelled)


@dataclass(frozen=True)
class PageDraw:
    width_mm: float
    height_mm: float
    debug: bool
    background: str | None
    images: tuple
    strokes: tuple


def page_draw(snapshot, page_index, debug):
    profile = snapshot.page_profile
    page = snapshot.pages[page_index]
    return PageDraw(profile.width_mm, profile.height_mm, debug,
                    page.background.png_base64 if page.background else None,
                    tuple((ref.bounds, ref.png_base64) for ref in page.images),
                    tuple(chain(page.preview_ops, page.paint_ops)))


def draw_screen_svg(page, spec, *, accelerate, cancelled=None):
    tolerance_sq = tolerance_squared(page, spec) if accelerate else None
    return _draw_svg(page, tolerance_sq=tolerance_sq, cancelled=cancelled)


def _page_svg(snapshot, page_index, *, debug):
    _export_gate(snapshot, debug)
    return _draw_svg(page_draw(snapshot, page_index, debug))


def _draw_svg(page, *, tolerance_sq=None, cancelled=None, reference_notice=True):
    lines = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{page.width_mm}mm" '
            f'height="{page.height_mm}mm" viewBox="0 0 {page.width_mm} {page.height_mm}">'
        ),
        f'<rect width="{page.width_mm}" height="{page.height_mm}" fill="white"/>',
    ]
    if page.background:
        lines.append(
            f'<image x="0" y="0" width="{page.width_mm}" height="{page.height_mm}" '
            f'preserveAspectRatio="none" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xlink:href="data:image/png;base64,{page.background}"/>'
        )
    for bounds, png_base64 in page.images:
        check_cancel(cancelled)
        x, y, right, bottom = bounds
        width, height = right - x, bottom - y
        if png_base64:
            lines.append(
                f'<image x="{x:.6f}" y="{y:.6f}" width="{width:.6f}" height="{height:.6f}" '
                f'preserveAspectRatio="none" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'data-plotter-ready="false" xlink:href="data:image/png;base64,{png_base64}"/>'
            )
        else:
            lines.append(
                f'<rect x="{x:.6f}" y="{y:.6f}" width="{width:.6f}" height="{height:.6f}" fill="#fff1f2" stroke="#dc2626" stroke-width="0.2"/>'
            )
    if page.images and reference_notice:
        lines.append(
            f'<text x="2" y="4" font-size="2.3" fill="#9a3412">{RASTER_NOTICE}</text>'
        )
    for op in page.strokes:
        check_cancel(cancelled)
        stroke = (op.points if tolerance_sq is None
                  else simplify_stroke(op.points, tolerance_sq, cancelled=cancelled))
        attrs = (
            f'fill="none" stroke="{escape(op.color, quote=True)}" '
            f'stroke-width="{op.width_mm:.6f}" stroke-linecap="round" '
            f'stroke-linejoin="round" data-occurrence="{escape(op.occurrence_id, quote=True)}"'
        )
        if len(stroke) == 1:
            x, y = stroke[0]
            lines.append(
                f'<circle cx="{x:.6f}" cy="{y:.6f}" r="{op.width_mm / 2:.6f}" '
                f'fill="{escape(op.color, quote=True)}" data-occurrence="{escape(op.occurrence_id, quote=True)}"/>'
            )
        else:
            points = " ".join(map("%.6f,%.6f".__mod__, stroke))
            lines.append(f'<polyline points="{points}" {attrs}/>')
    if page.debug:
        lines.append(
            '<text x="2" y="4" font-size="3" fill="#dc2626">'
            f"{DEBUG_NOTICE}</text>"
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def png_dimensions(profile, dpi):
    if not math.isfinite(dpi) or dpi <= 0:
        raise ValueError("DPI must be finite and positive")
    scale = dpi / 25.4
    if profile.width_mm * profile.height_mm * scale * scale > 40_000_000:
        raise ValueError("PNG exceeds the 40 million pixel page budget; lower DPI")
    width, height = math.ceil(profile.width_mm * scale), math.ceil(profile.height_mm * scale)
    if width * height > 40_000_000:
        raise ValueError("PNG exceeds the 40 million pixel page budget; lower DPI")
    return width, height


def page_png(snapshot: LayoutSnapshot, page_index: int, *, dpi: float = 144, debug: bool = False,
             reference_notice: bool = True):
    from PIL import Image, ImageDraw

    _export_gate(snapshot, debug)
    width, height = png_dimensions(snapshot.page_profile, dpi)
    scale = dpi / 25.4
    image = Image.new("RGB", (width, height), "white")
    page = snapshot.pages[page_index]
    if page.background:
        with Image.open(io.BytesIO(page.background.png_bytes())) as reference:
            reference = reference.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
            image.paste(reference, (0, 0), reference)
    draw = ImageDraw.Draw(image)
    for reference in page.images:
        x, y, right, bottom = reference.bounds
        box = (round(x * scale), round(y * scale), round(right * scale), round(bottom * scale))
        if reference.png_base64:
            size = (max(1, box[2] - box[0]), max(1, box[3] - box[1]))
            if size[0] * size[1] > 40_000_000:
                raise ValueError("Image render exceeds pixel budget")
            with Image.open(io.BytesIO(base64.b64decode(reference.png_base64))) as reference_image:
                raster = reference_image.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
                image.paste(raster, box[:2], raster)
        else:
            draw.rectangle(box, fill="#fff1f2", outline="#dc2626")
    for op in (*page.preview_ops, *page.paint_ops):
        points = [(x * scale, y * scale) for x, y in op.points]
        stroke_width = max(1, round(op.width_mm * scale))
        if len(points) > 1:
            draw.line(points, fill=op.color, width=stroke_width, joint="curve")
        radius = stroke_width / 2
        for x, y in points:
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=op.color)
    if debug or (page.images and reference_notice):
        _draw_png_notice(draw, DEBUG_NOTICE if debug else RASTER_NOTICE,
                         "#dc2626" if debug else "#9a3412", dpi)
    return image


def _draw_png_notice(draw, text, color, dpi):
    from PIL import ImageFont

    size = max(12, round(dpi * 2.8 / 25.4))
    for name in ("msyh.ttc", "simsun.ttc", "/System/Library/Fonts/PingFang.ttc",
                 "NotoSansCJK-Regular.ttc", "wqy-zenhei.ttc"):
        try:
            font = ImageFont.truetype(name, size)
        except OSError:
            continue
        draw.text((8, 8), text, font=font, fill=color)
        return
    raise ValueError("缺少可绘制中文提示的系统字体，无法导出预览图。")


def export_pages(
    snapshot: LayoutSnapshot,
    output: Path,
    *,
    png: bool = True,
    dpi: float = 144,
    debug: bool = False,
) -> Path:
    """Publish a complete new directory. A failed export never damages old output."""
    _export_gate(snapshot, debug)
    if output.exists():
        raise FileExistsError(f"Use a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".inkstruct-pages-", dir=output.parent))
    try:
        for page in snapshot.pages:
            stem = f"{'debug-' if debug else ''}page-{page.index + 1:03d}"
            (staging / f"{stem}.svg").write_text(
                page_svg(snapshot, page.index, debug=debug), encoding="utf-8"
            )
            if png:
                page_png(snapshot, page.index, dpi=dpi, debug=debug).save(
                    staging / f"{stem}.png", dpi=(dpi, dpi)
                )
        report = {
            "kind": "debug-preview"
            if debug
            else "reference-pages"
            if not snapshot.plotter_exportable
            else "finished-pages",
            "exportable": snapshot.exportable,
            "plotter_exportable": snapshot.plotter_exportable,
            "snapshot": asdict(snapshot),
        }
        (staging / "layout.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return output
