"""Conservative visual feedback for removing the final stop of a body paragraph."""
from dataclasses import dataclass

from PySide6 import QtCore, QtGui

from .preview_changes import image_pixels, same_stroke


def terminal_stop(document, page, source, position, alignment):
    """Find a removable ink occurrence in an already positioned single line."""
    paragraph = next((node for node in document.nodes
                      if node.span.start <= position < node.span.end), None)
    if paragraph is None or paragraph.kind != "paragraph":
        return None
    if dict(paragraph.attributes).get("paragraph_align", alignment) not in {"left", "justify"}:
        return None
    prefix = source[paragraph.span.start:position]
    if not prefix.strip() or "\n" in prefix or "\r" in prefix:
        return None
    if source[position + 1:paragraph.span.end].strip():
        return None
    # Exclude decorated/nested text, which can also change an underline or strike.
    text_node = next((n for root in paragraph.children
                      for n in (root.children if root.kind == "inline" else (root,))
                      if n.kind in {"text", "literal_text"} and n.span.start <= position < n.span.end), None)
    if text_node is None:
        return None
    fragments = [f for f in page.fragments if not f.repeated
                 and paragraph.span.start <= f.span.start < paragraph.span.end]
    target = next((f for f in fragments if f.node_id == text_node.node_id
                   and f.span.start == position and f.span.end == position + 1
                   and f.text == "。" and f.status == "ready" and f.asset_id), None)
    start = paragraph.span.start + len(prefix) - len(prefix.lstrip())
    if (target is None or not any(f.span.start == start for f in fragments)
            or any(f.line_index != target.line_index for f in fragments)):
        return None
    # Require independent ink that already reserves both vertical extents.
    # Removing the stop then leaves line height and baseline unchanged.
    if not any(f is not target and f.asset_id and f.status == "ready"
               and f.logical_bounds[1] <= target.logical_bounds[1] + 1e-9
               and f.logical_bounds[3] >= target.logical_bounds[3] - 1e-9
               for f in fragments):
        return None
    return target


@dataclass
class PeriodPatch:
    index: int
    revision: int
    occurrence_id: str
    box: QtCore.QRectF
    image: QtGui.QImage
    ink: tuple
    adding: bool = False

    def matches(self, before, after):
        if self.adding:
            before, after = after, before
        if (before.source_layout != after.source_layout or before.background != after.background
                or tuple(map(image_pixels, before.images)) != tuple(map(image_pixels, after.images))):
            return False
        previous, stop = [], []
        for op in (*before.preview_ops, *before.paint_ops):
            (stop if op.occurrence_id == self.occurrence_id else previous).append(op)
        current = (*after.preview_ops, *after.paint_ops)
        return (len(previous) == len(current) and all(map(same_stroke, previous, current))
                and len(stop) == len(self.ink) and all(map(same_stroke, stop, self.ink)))
