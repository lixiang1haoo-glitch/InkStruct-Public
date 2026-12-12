import base64
from dataclasses import replace
from hashlib import sha256
from io import BytesIO

from PIL import Image
from PySide6 import QtWidgets

from inkstruct.document.flow_template import FlowTemplate
from inkstruct.document.template import TemplateBackground
from inkstruct.document.template_authoring import template_json
from inkstruct.editor.machine_alignment import (
    AlignmentCanvas, cache_measured_paper, measured_paper_picture, page_context, template_family,
)
from inkstruct.resource_catalog import TemplateStore


def test_archived_layout_uses_its_own_image_or_geometry(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    png = BytesIO()
    Image.new("RGB", (48, 64), "#426bb1").save(png, format="PNG")
    raw = png.getvalue()
    background = TemplateBackground(base64.b64encode(raw).decode(), sha256(raw).hexdigest())
    prototype = FlowTemplate()
    face = replace(prototype.layout(0), background=background)
    template = FlowTemplate(kind="custom", name="测试蓝纸", layouts=(face,), loop_pages=(face.layout_id,))
    path = tmp_path / "sheet.json"
    path.write_text(template_json(template), encoding="utf-8")
    library = TemplateStore(tmp_path / "templates")
    entry = library.add(path)
    template = library.read(entry)
    key, size, _, _ = page_context(template, None)
    family = template_family(template, None)
    def read():
        return measured_paper_picture(tmp_path, key, family, None, None, None)
    picture = read()
    assert picture.pixelColor(10, 10).name() == "#426bb1"
    canvas = AlignmentCanvas(size, picture)
    canvas.points = [("纸面原点", (5, 7))]
    canvas.resize(420, 520)
    canvas.show()
    app.processEvents()
    assert canvas.grab().toImage().pixelColor(canvas.rect().center()).name() == "#426bb1"
    canvas.close()
    changed = replace(template, offset_x_mm=3)
    changed_key = page_context(changed, None)[0]
    assert changed_key != key
    assert measured_paper_picture(tmp_path, changed_key, family, None, None, None).isNull()
    cache_measured_paper(tmp_path, key, template, 0)
    library.path(entry["id"]).unlink()
    assert read().pixelColor(10, 10).name() == "#426bb1"
