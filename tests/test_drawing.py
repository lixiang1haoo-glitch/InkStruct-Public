from dataclasses import replace
from hashlib import sha256
import io
from zipfile import ZipFile

from PIL import Image
import pytest

from inkstruct.drawing.document import Drawing, Layer, rotate_layers, transform
from inkstruct.drawing.inference import estimate, presets, recommend
from inkstruct.drawing import models
from inkstruct.plotter.adapters import plan_from_snapshot
from inkstruct.plotter.svg import page_svg


def make_layer(tmp):
    asset = tmp / "line.svg"
    asset.write_text(
        '<svg viewBox="0 0 20 20"><g stroke="black" fill="none"><path d="M1 2L2 3"/></g></svg>'
    )
    return replace(Layer.read(asset, (20, 20)), x=0, y=0, w=20, h=20)


def test_output_roundtrip(tmp_path):
    layer = make_layer(tmp_path)
    raster = tmp_path / "reference.png"
    Image.new("RGB", (20, 20), "white").save(raster)
    ref = Layer.read(raster, (20, 20))
    layers = transform((layer, ref), {layer.id}, 2, 3, 0.5)
    doc = Drawing(layer.id, layers, 20, 20)
    file = tmp_path / "scene.inkdraw"
    doc.save(file)
    loaded = Drawing.load(file)
    assert loaded == doc
    plan = plan_from_snapshot(loaded.snapshot()).pages[0]
    assert [s.points for s in plan.strokes] == [((2.5, 4.0), (3.0, 4.5))]
    assert "0.350000" in page_svg(plan)
    with pytest.raises(ValueError):
        replace(doc, layers=(ref, replace(layer, writable=False))).snapshot()
    with pytest.raises(ValueError, match="bounds"):
        replace(doc, layers=(replace(layer, x=19),)).snapshot()


def test_output_requires_visible_writable_vector_layers(tmp_path):
    layer = make_layer(tmp_path)
    hidden = replace(layer, id="hidden", x=3, visible=False)
    preview_only = replace(layer, id="ignored", x=6, writable=False)
    raster = replace(layer, id="bitmap", x=9, vector=False)
    doc = Drawing(layer.id, (hidden, preview_only, layer, raster), 20, 20)
    assert doc.output_layers() == (layer,)
    reference = replace(doc, layers=(layer,))
    assert doc.snapshot() == reference.snapshot()
    assert doc.scene_snapshot() == reference.scene_snapshot()
    with pytest.raises(ValueError, match="请选择参与书写"):
        replace(doc, layers=(hidden,)).snapshot()


def test_placement_simulated_n1(tmp_path):
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows OpenInk")
    from test_plotter_machine import SimulatedGrbl
    from inkstruct.plotter.grbl import GrblLink, MotionControl
    from inkstruct.plotter.openink import write_page
    from inkstruct.plotter.physical import PaperRegistration, position_page
    from inkstruct.plotter.profiles import DeviceProfile
    from inkstruct.plotter.write_session import ProgressFile

    layer = make_layer(tmp_path)
    layer = replace(layer, angle=90, locked=True)
    hidden = replace(layer, id="hidden", visible=False, angle=0)
    drawing = Drawing(layer.id, (layer, hidden, replace(layer, id="ignored", writable=False)), 20, 20)
    page = plan_from_snapshot(drawing.snapshot()).pages[0]
    assert len(page.strokes) == 1
    assert page_svg(page) == page_svg(plan_from_snapshot(replace(drawing, layers=(layer,)).snapshot()).pages[0])
    job = position_page(page, PaperRegistration((10, 9)))
    serial = SimulatedGrbl()
    serial.position[:] = (10.0, 10.0, 0.0)
    profile = serial.verified_profile(DeviceProfile.create("模拟 N1", "SIM"))
    link = GrblLink(serial, drive=profile.pen_drive)
    link.connect(profile.control_evidence, commissioning=True)
    journal = ProgressFile(tmp_path / "progress.json", 1)
    write_page(
        link,
        job,
        None,
        MotionControl(),
        feed=903,
        height=profile.pen_drive.down,
        z_feed=744,
        journal=journal,
    )
    assert journal.read() == (1, False)
    assert b"G1 X28.000 Y10.000 F903\n" in serial.commands
    assert b"G1 X27.000 Y11.000 F903\n" in serial.commands


def test_eligible_gpu_ranking_and_estimates(monkeypatch):
    from inkstruct.drawing import inference

    gpus = [("Vulkan0", "Integrated", True), ("Vulkan1", "Discrete", False)]
    monkeypatch.setattr(inference, "windows_order", lambda: ["Discrete", "Integrated"])
    assert recommend(gpus, []) == gpus[1]
    assert estimate("Discrete", 768, 1, 1, None, []) == (None, "待本机估时")
    records = [["Discrete", 768, 768 * 768, 5], ["Integrated", 768, 768 * 768, 35]]
    assert recommend(gpus, records) == gpus[1]
    assert estimate("Discrete", 768, 1, 1, None, records) == (5, "本机实测")
    assert presets("NVIDIA GeForce RTX 4060 Laptop GPU", False)[0] == (768, 22)


def test_resource_resume_migrate_repair_and_remove(tmp_path, monkeypatch):
    donor = tmp_path / "donor"
    donor.mkdir()
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as z:
        z.writestr("sd-cli.exe", b"simulation")
    payloads = [("model.bin", b"a" * 4096), ("runtime.zip", buffer.getvalue())]
    specs = []
    for name, data in payloads:
        (donor / name).write_bytes(data)
        specs.append(models.File(name, len(data), sha256(data).hexdigest(), ""))
    monkeypatch.setattr(models, "FILES", tuple(specs))
    monkeypatch.setattr(models, "TOTAL", sum(f.size for f in specs))
    store = models.ModelStore(tmp_path)
    store.root.mkdir(parents=True)
    (store.root / "model.bin.part").write_bytes(b"a" * 128)
    assert store.received() == 128 and not store.ready
    store.install(lambda m: None, lambda: True, donor)
    assert store.received() == 128
    store.install(lambda m: None, lambda: False, donor)
    assert store.ready
    (store.root / "model.bin").write_bytes(b"b" * 4096)
    store.install(lambda m: None, lambda: False, donor)
    assert (store.root / "model.bin").read_bytes() == b"a" * 4096
    # A 185 receipt triggers an offline rebuild. Only a verified ZIP can replace
    # the old files, and the completed repair must not repeat on every probe.
    import json
    stamp = store.root / "ready.json"
    stamp.write_text(json.dumps([spec.digest for spec in specs]))
    binary = store.root / "runtime" / "sd-cli.exe"
    binary.write_bytes(b"legacy")
    archive = store.root / "runtime.zip"
    archive.write_bytes(b"X"*specs[-1].size)
    with pytest.raises(ValueError, match="校验失败"):
        store.ensure_runtime()
    assert binary.read_bytes()==b"legacy"
    archive.write_bytes(buffer.getvalue())
    store.ensure_runtime()
    assert binary.read_bytes()==b"simulation"
    assert json.loads(stamp.read_bytes())==models.runtime_receipt()
    modified = binary.stat().st_mtime_ns
    store.ensure_runtime()
    assert binary.stat().st_mtime_ns==modified
    old = store.root
    (old / "other.txt").write_text("keep")
    store.migrate(tmp_path / "new", lambda m: None, lambda: False)
    assert store.ready and not (old / "model.bin").exists()
    assert (old / "other.txt").exists()
    with store.lock(), pytest.raises(ValueError):
        store.remove()
    store.remove()
    assert not store.ready and donor.joinpath("model.bin").exists()

def test_rotate_group_and_open_legacy(tmp_path):
    import json
    from uuid import uuid4

    a = make_layer(tmp_path)
    b = replace(a, id=uuid4().hex, x=30)
    ids = {a.id, b.id}
    rotated = rotate_layers((a,b), ids, 90)
    assert [(i.x,i.y,i.angle) for i in rotated] == [(15,-15,90),(15,15,90)]
    assert rotate_layers(rotated, ids, -90) == (a,b)
    doc = Drawing(a.id, (replace(a, visible=False, locked=True, angle=90), b))
    path = tmp_path / "rows.inkdraw"
    doc.save(path)
    restored = Drawing.load(path)
    assert restored == doc
    assert restored.output_layers() == (b,)
    old = json.loads(path.read_bytes())
    for row in old["layers"]:
        for key in ("writable", "locked", "angle"):
            row.pop(key)
    path.write_text(json.dumps(old))
    legacy = Drawing.load(path)
    assert [i.writable for i in legacy.layers] == [False, True]

def test_fractional_rotation_uses_layer_center(tmp_path):
    from math import cos, sin, radians
    layer = make_layer(tmp_path)
    turns = rotate_layers((layer,), {layer.id}, 37.25)
    pen = Drawing(layer.id, turns).scene_snapshot().pages[0].paint_ops[0]
    rad = radians(37.25)
    assert pen.points[0] == pytest.approx((10-9*cos(rad)+8*sin(rad),10-9*sin(rad)-8*cos(rad)))
    assert turns[0].angle == 37.25
