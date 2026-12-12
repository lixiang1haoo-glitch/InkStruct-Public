"""Reusable drawing paper layouts. Machine measurements stay in PlotterProfiles."""
from dataclasses import asdict, dataclass
import json
from math import isfinite
from pathlib import Path
import re
from uuid import UUID, uuid4

from ..document.schema import PageProfile, digest
from ..resource_catalog import atomic_json, catalog_write


@dataclass(frozen=True)
class DrawingPaper:
    id: str
    name: str
    width: float
    height: float

    def __post_init__(self):
        if not isinstance(self.id, str) or not re.fullmatch(r"preset-[a-z0-9-]+|[0-9a-f]{32}|legacy-[0-9a-f-]{32,36}", self.id):
            raise ValueError("绘图纸面版式标识无效。")
        if self.id.startswith("legacy-"):
            UUID(self.id.removeprefix("legacy-"))
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 160:
            raise ValueError("请填写纸面版式名称（最多 160 字）。")
        if any(type(v) not in (float, int) or not isfinite(v) or not 0 < v <= 2000 for v in (self.width, self.height)):
            raise ValueError("绘图纸面尺寸无效。")

    @property
    def family(self):
        return "drawing-paper:" + self.id

    @property
    def sheet_key(self):
        if self.id.startswith("legacy-"):
            return digest([self.id.removeprefix("legacy-"), "", asdict(PageProfile(self.width, self.height, 0)), None])
        return digest([self.family, float(self.width), float(self.height)])


PRESETS = tuple(DrawingPaper(key, name, width, height) for key, name, width, height in (
    ("preset-a4-p", "A4 纵向", 210, 297), ("preset-a4-l", "A4 横向", 297, 210),
    ("preset-a5-p", "A5 纵向", 148, 210), ("preset-a5-l", "A5 横向", 210, 148),
    ("preset-a3-p", "A3 纵向", 297, 420), ("preset-a3-l", "A3 横向", 420, 297),
    ("preset-square", "方形", 190, 190),
))


class DrawingPapers:
    def __init__(self, workspace):
        self.path = Path(workspace) / "drawing-papers.json"
        self.lock_path = self.path.with_suffix(".lock")

    def entries(self):
        if not self.path.exists():
            return PRESETS
        rows = json.loads(self.path.read_bytes())
        if not isinstance(rows, list):
            raise ValueError("无法读取本机绘图纸面版式。")
        try:
            return (*PRESETS, *(DrawingPaper(**row) for row in rows))
        except TypeError as error:
            raise ValueError("本机绘图版式记录无效。") from error

    @catalog_write
    def remember(self, paper):
        return self._insert(paper, self.entries())

    def _insert(self, paper, entries):
        for existing in entries:
            if existing.id == paper.id:
                if (existing.width, existing.height) != (paper.width, paper.height):
                    raise ValueError("同一绘图版式已有不同的纸面尺寸。")
                return existing
        if paper.id.startswith("preset-"):
            raise ValueError("未知的预设纸面版式。")
        atomic_json(self.path, [asdict(item) for item in (*entries[len(PRESETS):], paper)])
        return paper

    @catalog_write
    def custom(self, name, width, height):
        name = name.strip() or f"自定义 {width:g} × {height:g} mm"
        entries = self.entries()
        for paper in entries[len(PRESETS):]:
            if not paper.id.startswith("legacy-") and (paper.name, paper.width, paper.height) == (name, width, height):
                return paper
        return self._insert(DrawingPaper(uuid4().hex, name, width, height), entries)

    def for_existing(self, doc, path, profiles):
        if doc.paper:
            return self.remember(doc.paper)
        # Before 0.2.20 alignment belonged to each drawing's exact page key.
        # Retain this identity when there is a local mark, even for standard A4.
        size = doc.width, doc.height
        old = DrawingPaper("legacy-" + doc.id, path.stem[:160], *size)
        if profiles and any(old.sheet_key in records for records in profiles.read().get("paper_marks", {}).values()):
            return self.remember(old)
        return next((p for p in PRESETS if (p.width, p.height) == size), None) or self.custom("", *size)
