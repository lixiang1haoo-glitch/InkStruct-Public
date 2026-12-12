"""Validated, frozen layout effects saved with an InkStruct document."""

from dataclasses import dataclass
import json
from math import isfinite
import re


def point_list(value, *, limit=1024, extent=2000):
    if not isinstance(value, (tuple, list)) or not 1 <= len(value) <= limit:
        raise ValueError("插件笔迹点数无效。")
    if any(not isinstance(point, (tuple, list)) or len(point) != 2 or any(
            type(n) not in (int, float) or abs(n) > extent or not isfinite(n) for n in point)
           for point in value):
        raise ValueError("插件笔迹应由有效的二维坐标组成。")
    return tuple(tuple(point) for point in value)


def strokes_fit(strokes, regions, width):
    radius = width / 2
    return all(any(all(x0 + radius <= x <= x1 - radius and y0 + radius <= y <= y1 - radius
                       for x, y in line) for x0, y0, x1, y1 in regions) for line in strokes)


@dataclass(frozen=True)
class PluginEffect:
    owner: str
    provenance: str
    page_break_before: tuple[str, ...] = ()
    keep_with_next: tuple[str, ...] = ()
    page: int | None = None
    strokes: tuple[tuple[tuple[float, float], ...], ...] = ()
    width_mm: float = .3

    def __post_init__(self):
        if (not isinstance(self.owner, str) or not re.fullmatch(r"[a-z][a-z0-9.-]{2,95}", self.owner)
                or not isinstance(self.provenance, str) or len(self.provenance) > 8192):
            raise ValueError("插件排版结果缺少来源。")
        record = json.loads(self.provenance)
        if not isinstance(record, dict) or record.get("plugin_id") != self.owner:
            raise ValueError("插件排版结果的来源不一致。")
        for attr in ("page_break_before", "keep_with_next"):
            values = getattr(self, attr)
            if not isinstance(values, (tuple, list)) or len(values) > 256 or any(
                    not isinstance(key, str) or not 1 <= len(key) <= 160 for key in values):
                raise ValueError("插件分页对象无效。")
            object.__setattr__(self, attr, tuple(dict.fromkeys(values)))
        if self.page is not None and (type(self.page) is not int or not 0 <= self.page < 1000):
            raise ValueError("插件装饰页码无效。")
        if (not isinstance(self.strokes, (tuple, list)) or len(self.strokes) > 128
                or (self.page is None and self.strokes)
                or type(self.width_mm) not in (float, int) or not .05 <= self.width_mm <= 2):
            raise ValueError("插件装饰笔迹无效。")
        object.__setattr__(self, "strokes", tuple(point_list(points, limit=256) for points in self.strokes))
