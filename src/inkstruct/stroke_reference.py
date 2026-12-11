from __future__ import annotations

import gzip
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

Point = tuple[float, float]
Stroke = list[Point]
StrokeReferenceMap = dict[str, list[Stroke]]

REFERENCE_SCHEMA_VERSION = "inkstruct_stroke_references_v1"
REFERENCE_QUANTIZATION = 1024


def encode_reference_bundle(
    references: Mapping[str, Sequence[Sequence[Sequence[float]]]],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    encoded: dict[str, list[list[list[int]]]] = {}
    for character, strokes in references.items():
        encoded[str(character)] = [
            [
                [
                    round(min(1.0, max(0.0, float(point[0]))) * REFERENCE_QUANTIZATION),
                    round(min(1.0, max(0.0, float(point[1]))) * REFERENCE_QUANTIZATION),
                ]
                for point in stroke
            ]
            for stroke in strokes
        ]
    return {
        "schema_version": REFERENCE_SCHEMA_VERSION,
        "quantization": REFERENCE_QUANTIZATION,
        "character_count": len(encoded),
        "source": dict(source or {}),
        "strokes": encoded,
    }


def write_reference_bundle(
    path: Path,
    references: Mapping[str, Sequence[Sequence[Sequence[float]]]],
    *,
    source: Mapping[str, Any] | None = None,
) -> None:
    payload = encode_reference_bundle(references, source=source)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9, newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
        stream.write("\n")


def load_reference_bundle(path: Path) -> StrokeReferenceMap:
    with gzip.open(Path(path), "rt", encoding="utf-8") as stream:
        payload = json.load(stream)
    if payload.get("schema_version") != REFERENCE_SCHEMA_VERSION:
        raise RuntimeError("标准笔顺参考数据版本不受支持")
    quantization = int(payload.get("quantization", 0))
    if quantization <= 0:
        raise RuntimeError("标准笔顺参考数据缺少有效量化参数")
    result: StrokeReferenceMap = {}
    for character, strokes in payload.get("strokes", {}).items():
        result[str(character)] = [
            [(float(point[0]) / quantization, float(point[1]) / quantization) for point in stroke]
            for stroke in strokes
        ]
    if int(payload.get("character_count", -1)) != len(result):
        raise RuntimeError("标准笔顺参考数据字符数量校验失败")
    return result


def create_stroke_reference_widget_class(QtCore, QtGui, QtWidgets):
    """Create the Qt widget lazily so non-desktop InkStruct imports stay lightweight."""

    class StrokeReferenceWidget(QtWidgets.QWidget):
        def __init__(
            self,
            reference_provider: Callable[[str], Sequence[Sequence[Sequence[float]]] | None],
            parent=None,
        ):
            super().__init__(parent)
            self._reference_provider = reference_provider
            self._character: str | None = None
            self._strokes: list[Stroke] = []
            self.setObjectName("strokeReferenceWidget")
            self.setMinimumSize(230, 260)
            self.setMaximumWidth(330)
            self.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Preferred,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            self.setToolTip("当前汉字的标准笔顺参考")

        def set_character(self, character: str | None) -> None:
            normalized = character if character and len(character) == 1 else None
            if normalized != self._character:
                self._character = normalized
                value = self._reference_provider(normalized) if normalized else None
                self._strokes = [
                    [(float(point[0]), float(point[1])) for point in stroke]
                    for stroke in (value or [])
                ]
                self.update()

        def sizeHint(self):
            return QtCore.QSize(280, 440)

        @staticmethod
        def _smooth_path(points, box):
            mapped = [
                QtCore.QPointF(
                    box.left() + min(1.0, max(0.0, point[0])) * box.width(),
                    box.top() + min(1.0, max(0.0, point[1])) * box.height(),
                )
                for point in points
            ]
            path = QtGui.QPainterPath()
            if not mapped:
                return path
            path.moveTo(mapped[0])
            if len(mapped) == 1:
                return path
            for index in range(1, len(mapped) - 1):
                midpoint = (mapped[index] + mapped[index + 1]) / 2.0
                path.quadTo(mapped[index], midpoint)
            path.lineTo(mapped[-1])
            return path

        def paintEvent(self, event) -> None:
            del event
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            palette = self.palette()
            paper = palette.base().color()
            dark = paper.lightness() < 128
            muted_color = "#AEB9C7" if dark else "#64748B"
            guide_color = "#69727F" if dark else "#CBD5E1"
            painter.fillRect(self.rect(), palette.window())

            margin = 14.0
            title_height = 32.0
            status_height = 34.0
            available_height = max(80.0, self.height() - title_height - status_height - 3 * margin)
            side = min(max(80.0, self.width() - 2 * margin), available_height)
            left = (self.width() - side) / 2.0
            top = margin + title_height
            box = QtCore.QRectF(left, top, side, side)

            title_font = painter.font()
            title_font.setPointSize(11)
            title_font.setWeight(QtGui.QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(palette.windowText().color())
            title = f"笔顺提示  ·  {self._character}" if self._character else "笔顺提示"
            painter.drawText(
                QtCore.QRectF(margin, margin, self.width() - 2 * margin, title_height),
                int(QtCore.Qt.AlignmentFlag.AlignCenter),
                title,
            )

            painter.fillRect(box, paper)
            painter.setPen(QtGui.QPen(QtGui.QColor(guide_color if dark else "#94A3B8"), 1.25))
            painter.drawRect(box)
            grid_pen = QtGui.QPen(
                QtGui.QColor(guide_color),
                1.0,
                QtCore.Qt.PenStyle.DashLine,
            )
            painter.setPen(grid_pen)
            center_x = box.left() + box.width() / 2.0
            center_y = box.top() + box.height() / 2.0
            painter.drawLine(
                QtCore.QPointF(center_x, box.top()), QtCore.QPointF(center_x, box.bottom())
            )
            painter.drawLine(
                QtCore.QPointF(box.left(), center_y), QtCore.QPointF(box.right(), center_y)
            )
            painter.drawLine(box.topLeft(), box.bottomRight())
            painter.drawLine(box.topRight(), box.bottomLeft())

            expected = len(self._strokes)
            painter.setPen(QtGui.QPen(
                QtGui.QColor(muted_color),
                4.5,
                QtCore.Qt.PenStyle.SolidLine,
                QtCore.Qt.PenCapStyle.RoundCap,
                QtCore.Qt.PenJoinStyle.RoundJoin,
            ))
            for stroke in self._strokes:
                painter.drawPath(self._smooth_path(stroke, box))

            number_font = painter.font()
            number_font.setPointSize(7)
            painter.setFont(number_font)
            for index, stroke in enumerate(self._strokes, 1):
                if not stroke:
                    continue
                px, py = stroke[0]
                anchor = QtCore.QPointF(box.left() + px * box.width(), box.top() + py * box.height())
                label = QtCore.QRectF(anchor.x() - 8, anchor.y() - 13, 16, 11)
                painter.fillRect(label, QtGui.QColor(paper))
                painter.setPen(QtGui.QColor(muted_color))
                painter.drawText(label, int(QtCore.Qt.AlignmentFlag.AlignCenter), str(index))

            status_rect = QtCore.QRectF(
                margin,
                box.bottom() + margin,
                self.width() - 2 * margin,
                status_height,
            )
            status_font = painter.font()
            status_font.setPointSize(10)
            status_font.setWeight(QtGui.QFont.Weight.DemiBold)
            painter.setFont(status_font)
            status_color = muted_color
            if not self._character:
                status = "载入任务后显示"
            elif not self._strokes:
                status = "暂无标准笔顺参考"
                status_color = "#FCD38B" if dark else "#B45309"
            else:
                status = f"标准笔顺 · {expected} 笔"
            painter.setPen(QtGui.QColor(status_color))
            painter.drawText(
                status_rect,
                int(QtCore.Qt.AlignmentFlag.AlignCenter),
                status,
            )

    return StrokeReferenceWidget
