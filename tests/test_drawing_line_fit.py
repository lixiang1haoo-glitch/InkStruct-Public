"""Cover bitmap extraction through SVG compilation, including protected geometry."""

from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from inkstruct.document.line_svg import compile_svg, root_data
from inkstruct.drawing import inference
from inkstruct.drawing.vectorize import svg_from_image


def line_art():
    """A super-sampled shallow edge, a sharp corner, and an isolated T junction."""
    image = Image.new("L", (2560, 1440), "white")
    draw = ImageDraw.Draw(image)
    for points in (
        [(8, 10), (66, 15.5)],
        [(12, 46), (22, 35), (28, 43), (37, 42)],
        [(48, 62), (74, 62)],
        [(60, 56), (60, 62)],
    ):
        draw.line([(round(16 * x), round(16 * y)) for x, y in points], fill=0, width=6)
    return image.resize((640, 360), Image.Resampling.LANCZOS)


def test_extraction_publishes_fitted_svg(tmp_path, monkeypatch):
    device = ("Vulkan0", "Mock GPU", False)
    store = SimpleNamespace(
        root=tmp_path, workspace=tmp_path, lock=nullcontext, ensure_runtime=lambda: None
    )
    monkeypatch.setattr(inference, "devices", lambda _root: [device])
    source = line_art()

    def predict(command, **_kwargs):
        # Return the synthetic prediction with the same padding as the model.
        padded = Image.new("L", (640, 368), "white")
        padded.paste(source, (0, 4))
        padded.save(Path(command[command.index("-o") + 1]))
        return SimpleNamespace(poll=lambda: 0, returncode=0)

    monkeypatch.setattr(inference.subprocess, "Popen", predict)
    data = BytesIO()
    source.save(data, format="PNG")
    stages = []
    output = inference.generate(
        store, data.getvalue(), device, 640, "", stages.append, lambda: False
    )
    assert output.parent.parent == tmp_path / "drawing-results"
    assert stages[-1] == "正在拟合单线轨迹"
    svg = output.read_bytes()
    _, width, height, *_ = root_data(svg)
    assert (width, height) == (160, 90)
    paths = [np.asarray(path) for path in compile_svg(svg, width, height)]
    shallow = next(path for path in paths if path[:, 1].max() < 20)
    assert len(shallow) == 2
    assert np.max(np.abs(shallow[:, 1] - (10 + (shallow[:, 0] - 8) * 5.5 / 58))) < 0.075
    corner = next(path for path in paths if path[:, 0].max() < 40 and path[:, 1].min() > 30)
    assert np.min(np.linalg.norm(corner - (22, 35), axis=1)) < 0.4
    junction = [path for path in paths if path[:, 1].min() > 53]
    assert len(junction) == 2
    through, branch = sorted(junction, key=lambda path: -np.ptp(path[:, 0]))
    contact = branch[branch[:, 1].argmax()]
    # The pin can fall inside a straight segment with no explicit vertex at the touch.
    order = np.argsort(through[:, 0])
    assert abs(np.interp(contact[0], through[order, 0], through[order, 1]) - contact[1]) < 0.05


def test_fit_observes_cancellation(tmp_path):
    source = tmp_path / "line.png"
    line_art().save(source)
    checks = iter((False, True))
    with pytest.raises(InterruptedError, match="提线已取消"):
        svg_from_image(source, stopped=lambda: next(checks))
