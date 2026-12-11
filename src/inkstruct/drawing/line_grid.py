"""Centred, independent horizontal strokes for printable measurement sheets."""

from dataclasses import dataclass, fields
from decimal import Decimal
from math import isfinite
from uuid import uuid4


@dataclass(frozen=True)
class LineGrid:
    width_mm: float
    height_mm: float
    margin_mm: float
    line_length_mm: float
    lines_per_group: int
    line_spacing_mm: float
    group_gap_mm: float

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or set(data) != {field.name for field in fields(cls)}:
            raise ValueError("横线绘图参数不完整。")
        for value in data.values():
            if type(value) not in (int, float) or (type(value) is float and not isfinite(value)):
                raise ValueError("横线绘图参数须为有限数字。")
        grid = cls(**data)
        if not (30 <= grid.width_mm <= 600 and 30 <= grid.height_mm <= 900
                and 1 <= grid.margin_mm <= 150 and 1 <= grid.line_length_mm <= grid.width_mm - 2 * grid.margin_mm):
            raise ValueError("线长和留白必须容纳在纸面内。")
        if not (type(grid.lines_per_group) is int and 2 <= grid.lines_per_group <= 50
                and 0.5 <= grid.line_spacing_mm <= 30 and 0.5 <= grid.group_gap_mm <= 100):
            raise ValueError("每组须为 2 至 50 条线，间距须在允许范围内。")
        if not 0 < grid.groups or grid.total_lines > 1000:
            raise ValueError("纸面须能放下至少一组完整横线，整页最多 1000 条。")
        return grid

    @property
    def groups(self):
        height, margin, step, gap = (Decimal(str(value)) for value in (
            self.height_mm, self.margin_mm, self.line_spacing_mm, self.group_gap_mm))
        span = (self.lines_per_group - 1) * step
        available = height - 2 * margin
        return 0 if available < span else int((available + gap) // (span + gap))

    @property
    def total_lines(self):
        return self.groups * self.lines_per_group

    @property
    def distance_mm(self):
        return self.total_lines * self.line_length_mm

    def drawing(self, name):
        from .document import Drawing, Layer

        left = (self.width_mm - self.line_length_mm) / 2
        right = left + self.line_length_mm
        group_span = (self.lines_per_group - 1) * self.line_spacing_mm
        step = group_span + self.group_gap_mm
        top = (self.height_mm - ((self.groups - 1) * step + group_span)) / 2
        lines = []
        for group in range(self.groups):
            for row in range(self.lines_per_group):
                y = top + group * step + row * self.line_spacing_mm
                start, end = (right, left) if (group * self.lines_per_group + row) % 2 else (left, right)
                lines.append(f'<line x1="{start:.9f}" y1="{y:.9f}" x2="{end:.9f}" y2="{y:.9f}"/>')
        width, height = self.width_mm, self.height_mm
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" '
               f'viewBox="0 0 {width} {height}"><g fill="none" stroke="black" stroke-width="0.35">'
               + "".join(lines) + "</g></svg>")
        layer = Layer(uuid4().hex, name, svg.encode("utf-8"), True, 0, 0, width, height, locked=True)
        return Drawing(uuid4().hex, (layer,), width, height)
