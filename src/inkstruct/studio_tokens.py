"""Shared Studio design values in Qt logical pixels. Paper and ink use document colors."""

# Pairs are dark, light. Keep selected backgrounds and foregrounds together.
SWATCHES = {
    "window": ("#0c1727", "#eef3f9"),
    "rail": ("#091424", "#f7fafe"),
    "panel": ("#112035", "#ffffff"),
    "card": ("#192d46", "#f1f6fc"),
    "canvas": ("#263b54", "#dce5f0"),
    "paper": ("#ffffff", "#ffffff"),
    "line": ("#2d435e", "#cddae9"),
    "outline": ("#657f9d", "#7488a2"),
    "title": ("#f5f9ff", "#10213b"),
    "text": ("#dce8f6", "#253b56"),
    "muted": ("#aabed6", "#506781"),
    "primary": ("#78baff", "#1558bd"),
    "onPrimary": ("#071e39", "#ffffff"),
    "hover": ("#9bceff", "#104fae"),
    "pressed": ("#5aa6f8", "#0a408f"),
    "accent": ("#70d7f2", "#006984"),
    "selected": ("#183e56", "#ddf1fc"),
    "onSelected": ("#aeedff", "#064e6c"),
    "focus": ("#91deff", "#005cc8"),
    "success": ("#65dfb4", "#006c50"),
    "warning": ("#ffca7b", "#904c00"),
    "danger": ("#ffabb0", "#ac2133"),
    "dangerBg": ("#492336", "#fde7eb"),
    "disabledBg": ("#25384d", "#e8eef5"),
    "disabled": ("#a1b2c6", "#53677e"),
}
DARK = {k: v[0] for k, v in SWATCHES.items()}
LIGHT = {k: v[1] for k, v in SWATCHES.items()}

# Text size, preferred line box, CSS weight. Qt can grow the box for fallback glyphs.
TYPE = {
    "page": (22, 32, 600),
    "panelTitle": (17, 26, 600),
    "section": (15, 22, 600),
    "body": (14, 22, 400),
    "button": (14, 20, 400),
    "cta": (14, 20, 600),
    "caption": (13, 20, 400),
    "editor": (16, 26, 400),
}

SPACING = (4, 8, 12, 16, 24, 32)
HEIGHT = dict(compact=28, control=34, primary=36, row=36, job=40)
RADIUS = dict(control=6, section=10)
PADDING = dict(buttonInline=12, section=16, panel=16)
WIDTH = dict(nav=72, inspector=352, inspectorMin=304)
FOCUS = dict(width=2, gap=2)


def colors(palette):
    return DARK if palette.window().color().lightness() < 128 else LIGHT


def type_rule(name):
    size, _, weight = TYPE[name]
    return f"font-size: {size}px; font-weight: {weight};"
