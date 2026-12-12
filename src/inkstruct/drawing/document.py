"""Source assets, page geometry and editable layer placement, all in millimetres."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import UUID, uuid4

from PIL import Image, ImageOps
from PySide6.QtCore import QSaveFile, QIODevice, QRectF
from PySide6.QtGui import QTransform
from ..document.line_svg import compile_svg, root_data
from ..document.schema import PageProfile
from ..plotter.adapters import plan_from_snapshot
from ..scene.schema import LayoutSnapshot, Page, PaintOp
from .paper import DrawingPaper


def write_atomic(path, data):
    f = QSaveFile(str(path))
    if not f.open(QIODevice.WriteOnly) or f.write(data) != len(data) or not f.commit():
        raise OSError(f.errorString())


@dataclass(frozen=True)
class Layer:
    id: str
    name: str
    data: bytes
    vector: bool
    x: float
    y: float
    w: float
    h: float
    visible: bool = True
    group: str = ""

    angle: float = 0
    locked: bool = False
    writable: bool = True

    def placement(self):
        if not self.angle:
            return QTransform.fromTranslate(self.x, self.y)
        return (QTransform().translate(self.x + self.w / 2, self.y + self.h / 2)
                .rotate(self.angle).translate(-self.w / 2, -self.h / 2))

    @classmethod
    def read(cls, path, paper):
        path = Path(path)
        vector = path.suffix.lower() == ".svg"
        if vector:
            data = path.read_bytes()
            root, w, h, *_ = root_data(data, intrinsic_viewbox=True)
            if "width" not in root.attrib or "height" not in root.attrib:
                from xml.etree import ElementTree

                root.set("width", f"{w}mm")
                root.set("height", f"{h}mm")
                data = ElementTree.tostring(root, encoding="utf-8")
            compile_svg(data, w, h)
            scale = min(1, 0.90 * paper[0] / w, 0.90 * paper[1] / h)
        else:
            with Image.open(path) as src:
                image = ImageOps.exif_transpose(src).convert("RGBA")
                w, h = image.size
                out = io.BytesIO()
                image.save(out, format="PNG")
                data = out.getvalue()
            scale = min(160 / w, 0.9 * paper[0] / w, 0.9 * paper[1] / h)
        w, h = w * scale, h * scale
        return cls(
            uuid4().hex, path.stem, data, vector, (paper[0] - w) / 2, (paper[1] - h) / 2, w, h,
            writable=vector,
        )


def bounds(layers):
    rect = QRectF()
    for layer in layers:
        rect = rect.united(layer.placement().mapRect(QRectF(0, 0, layer.w, layer.h)))
    return rect.getRect()


def rotate_layers(layers, ids, degrees):
    targets = [layer for layer in layers if layer.id in ids]
    if not targets or any(i.locked for i in targets):
        return layers
    x, y, w, h = bounds(targets)
    cx, cy = x + w / 2, y + h / 2
    motion = QTransform().translate(cx, cy).rotate(degrees).translate(-cx, -cy)
    result = []
    for layer in layers:
        if layer.id in ids:
            nx, ny = motion.map(layer.x + layer.w / 2, layer.y + layer.h / 2)
            layer = replace(layer, x=nx - layer.w / 2, y=ny - layer.h / 2,
                            angle=(layer.angle + degrees + 180) % 360 - 180)
        result.append(layer)
    return tuple(result)


def transform(layers, ids, x, y, scale):
    if not all(map(math.isfinite, (x, y, scale))) or scale <= 0:
        raise ValueError("图层尺寸无效")
    if any(i.locked for i in layers if i.id in ids):
        return layers
    ox, oy, _, _ = bounds([i for i in layers if i.id in ids])
    return tuple(
        replace(i, x=x + (i.x - ox) * scale, y=y + (i.y - oy) * scale, w=i.w * scale, h=i.h * scale)
        if i.id in ids
        else i
        for i in layers
    )


@dataclass(frozen=True)
class Drawing:
    id: str
    layers: tuple[Layer, ...] = ()
    width: float = 190
    height: float = 190
    pen: float = 0.35
    paper: DrawingPaper | None = None

    def __post_init__(self):
        if self.paper and (self.width, self.height) != (self.paper.width, self.paper.height):
            raise ValueError("绘图尺寸与所选纸面版式不符。")

    def output_layers(self):
        """Apply the same output policy to the canvas, export and plotter."""
        return tuple(layer for layer in self.layers
                     if layer.visible and layer.vector and layer.writable)

    def scene_snapshot(self):
        ops = []
        for layer in reversed(self.output_layers()):
            placement = layer.placement()
            for path in compile_svg(layer.data, layer.w, layer.h):
                points = tuple(placement.map(float(x), float(y)) for x, y in path)
                ops.append(PaintOp(layer.id, points, self.pen, execution_domain="drawing"))
        key = hashlib.sha256(repr((self.width, self.height, ops)).encode()).hexdigest()
        return LayoutSnapshot(
            key,
            key,
            self.id,
            0,
            PageProfile(self.width, self.height, 0),
            (Page(0, (), tuple(ops)),),
            (),
            key,
            "drawing-v1",
        )

    def snapshot(self):
        snapshot = self.scene_snapshot()
        if not snapshot.pages[0].paint_ops:
            raise ValueError("请选择参与书写的单线图层。")
        plan_from_snapshot(snapshot)
        return snapshot

    def save(self, path):
        rows = [dict(vars(i), data=base64.b64encode(i.data).decode("ascii")) for i in self.layers]
        write_atomic(
            path,
            json.dumps(
                dict(
                    format="inkdraw-1",
                    id=self.id,
                    width=self.width,
                    height=self.height,
                    pen=self.pen,
                    layers=rows,
                    **({"paper": asdict(self.paper)} if self.paper else {}),
                ),
                ensure_ascii=False,
            ).encode(),
        )

    @classmethod
    def load(cls, path):
        try:
            d = json.loads(Path(path).read_bytes())
            if d["format"] != "inkdraw-1":
                raise ValueError("未知绘图格式")
            UUID(d["id"])
            layers = []
            for row in d["layers"]:
                row.setdefault("writable", row.get("vector") and row.get("visible", True))
                i = Layer(**dict(row, data=base64.b64decode(row["data"], validate=True)))
                UUID(i.id)
                if (
                    any(type(flag) is not bool for flag in (i.vector, i.visible, i.locked, i.writable))
                    or not all(math.isfinite(z) for z in (i.x, i.y, i.w, i.h, i.angle))
                    or min(i.w, i.h) <= 0
                ):
                    raise ValueError("图层尺寸无效")
                if i.vector:
                    compile_svg(i.data, i.w, i.h)
                else:
                    with Image.open(io.BytesIO(i.data)) as im:
                        im.verify()
                layers.append(i)
            if len({i.id for i in layers}) != len(layers) or not all(
                math.isfinite(d[k]) and 0 < d[k] <= 2000 for k in ("width", "height", "pen")
            ):
                raise ValueError("绘图尺寸或图层标识无效")
            paper = DrawingPaper(**d["paper"]) if "paper" in d else None
            return cls(d["id"], tuple(layers), d["width"], d["height"], d["pen"], paper)
        except (TypeError, KeyError, OverflowError) as e:
            raise ValueError("绘图文件内容无效") from e
