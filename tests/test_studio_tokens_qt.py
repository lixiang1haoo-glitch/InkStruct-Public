"""Studio colors, sizes, live switching and mixed check states."""

import os
import subprocess
import sys

from inkstruct.studio_tokens import DARK, LIGHT


def luminance(hex_code):
    def linear(byte):
        x = byte / 255
        return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4

    return sum(linear(value) * weight for value, weight in zip(
        bytes.fromhex(hex_code[1:]), (.2126, .7152, .0722), strict=True))


def test_studio_contrast():
    for colors in (DARK, LIGHT):
        for foreground, background in (
            ("text", "panel"), ("muted", "card"), ("title", "panel"), ("onPrimary", "primary"),
            ("onPrimary", "hover"), ("onPrimary", "pressed"), ("onSelected", "selected"),
            ("accent", "card"), ("danger", "dangerBg"), ("success", "card"), ("warning", "card"),
            ("disabled", "disabledBg"), ("outline", "panel"), ("outline", "card"), ("focus", "card"),
        ):
            lo, hi = sorted(luminance(colors[key]) for key in (foreground, background))
            target = 3 if foreground in ("outline", "focus") else 4.5
            assert (hi + .05) / (lo + .05) >= target, (foreground, background)


def test_controls_follow_theme_without_recreation(tmp_path):
    program = r"""
from PySide6 import QtWidgets as W, QtGui as G, QtCore as C
from inkstruct.theme import use_platform_theme
from inkstruct.studio_style import DisclosureButton
from inkstruct.studio_tokens import DARK, LIGHT, HEIGHT, TYPE

app = W.QApplication([])
box = W.QWidget()
column = W.QVBoxLayout(box)
controls = {}
for role in ("primary", "compact", "control"):
    b = W.QPushButton("制作并加入字体库")
    b.setProperty("inkRole", role)
    controls[role] = b
    column.addWidget(b)
check = W.QCheckBox()
fold = DisclosureButton("技术详情")
column.addWidget(fold)
check.setTristate(True)
column.addWidget(check)
box.show()
for mode, colors in (("dark", DARK), ("light", LIGHT), ("dark", DARK)):
    use_platform_theme(app, windows11_accents=True, mode=mode)
    app.processEvents()
    box.adjustSize()
    app.processEvents()
    for group in (G.QPalette.Active, G.QPalette.Inactive):
        for role, key in ((G.QPalette.Window, "window"), (G.QPalette.Highlight, "selected"),
                          (G.QPalette.HighlightedText, "onSelected")):
            assert app.palette().color(group, role).name() == colors[key]
    for role, button in controls.items():
        assert button.height() >= HEIGHT[role], (role, button.size())
        assert button.font().pixelSize() == TYPE["button"][0]
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 12
    images = []
    for state in (C.Qt.Unchecked, C.Qt.PartiallyChecked, C.Qt.Checked):
        check.setCheckState(state)
        app.processEvents()
        images.append(check.grab().toImage())
    assert images[0] != images[1] and images[1] != images[2] and images[2] != images[0]
    assert fold.isCheckable() and fold.arrowType() == C.Qt.NoArrow
    for state in (G.QIcon.Off, G.QIcon.On):
        icon = fold.icon().pixmap(32, 32, G.QIcon.Normal, state).toImage()
        assert not icon.isNull()
        points = [(x, y) for x in range(icon.width()) for y in range(icon.height())
                  if icon.pixelColor(x, y).alpha() > 127]
        xs, ys = zip(*points)
        assert (max(xs) - min(xs) > max(ys) - min(ys)) == (state == G.QIcon.On)
        assert any(icon.pixelColor(x, y).name() == colors["muted"] for x, y in points)
"""
    subprocess.run([sys.executable, "-B", "-c", program], cwd=tmp_path, check=True, timeout=30,
                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
