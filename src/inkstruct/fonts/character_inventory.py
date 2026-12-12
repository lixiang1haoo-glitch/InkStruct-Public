"""Read-only character inventory and per-sample handwriting data."""

from collections import Counter
from dataclasses import dataclass, field, replace
from zipfile import ZipFile

from .core import FontPackage, decode
from .exchange import ExchangeFont
from .exchange_codec import EXTENSIONS, CheckedArchive, point_shape
from .library import fingerprint
from .management import group, origin_label

CHANNELS = (("pressure", "pressure", "压力"), ("time", "t_ms", "时间"))
ORIGIN_LABELS = {
    "measured": "原始采集",
    "inherited": "继承",
    "inherited_retimed": "时间重排",
    "synthesized": "合成",
    "unknown": "来源未知",
    "absent": "来源未知",
}


@dataclass
class CharacterTile:
    ink: tuple[bytes, ...] = ()
    pressure: bool = False
    time: bool = False

    @property
    def marks(self):
        return " · ".join(label for available, label in ((self.pressure, "压"), (self.time, "时")) if available)


@dataclass
class CharacterInventory:
    characters: dict[str, dict[str, CharacterTile]] = field(default_factory=dict)
    samples: int = 0
    character_coverage: Counter = field(default_factory=Counter)
    sample_coverage: Counter = field(default_factory=Counter)
    font: FontPackage | ExchangeFont | None = field(default=None, repr=False)

    def extension_location(self, channel):
        if isinstance(self.font, ExchangeFont):
            member = EXTENSIONS["pressure" if channel == "pressure" else "timing"]
            return "已声明独立扩展" if member in self.font.members else "无独立扩展"
        return "内嵌于字形轨迹" if self.sample_coverage[channel] else "无采样值"


def fit_ink(strokes):
    """Fit real geometry without stretching either axis or storing Qt objects in the worker."""
    points = [point for stroke in strokes for point in stroke]
    if not points:
        return ()
    xs, ys = zip(*points)
    left, top = min(xs), min(ys)
    width, height = max(xs) - left, max(ys) - top
    scale = 215 / max(width, height, .001)
    dx, dy = (255 - width * scale) / 2, (255 - height * scale) / 2
    return tuple(bytes(coord for x, y in stroke
                       for coord in (round(dx + (x - left) * scale), round(dy + (y - top) * scale)))
                 for stroke in strokes if stroke)


def _exchange_channels(checked, record, pressure, timing):
    cid = record["candidate_id"]
    entries = ((channel, entry, key) for channel, entry, key in (
        ("pressure", pressure.get(cid), "values"), ("time", timing.get(cid), "t_ms"))
        if entry and any(value is not None for row in entry[key] for value in row))
    ink = None
    present = set()
    for channel, entry, key in entries:
        if ink is None:
            ink = checked.json(record["file"])["strokes"]
        if (ref := entry.get("source_trajectory_ref")) and checked.json(ref)["strokes"] != ink:
            continue
        if not point_shape(entry[key], list(map(len, ink))):
            raise ValueError("动态数组不匹配书写轨迹")
        present.add(channel)
    return present


def character_inventory(path, stamp, cancelled, above_fold=None):
    font = FontPackage(path, verify_all=False)
    exchange = isinstance(font, ExchangeFont)
    grid = CharacterInventory()
    with ZipFile(path) as archive:
        checked = CheckedArchive(archive) if exchange else None
        for char in sorted(font.pools, key=ord):
            if cancelled():
                return None
            tiles = {}
            for record in font.pools[char]:
                if not record["enabled"]:
                    continue
                grid.samples += 1
                category = group(record)
                if category in tiles:
                    continue
                if exchange:
                    ink = checked.json(record["file"])["strokes"]
                else:
                    strokes = decode(font._checked(archive, record["file"]))["strokes"]
                    ink = [[(p["x"], p["y"]) for p in stroke["points"]] for stroke in strokes]
                tiles[category] = CharacterTile(fit_ink(ink))
            if tiles:
                grid.characters[char] = {"全部": next(iter(tiles.values())), **tiles}
        _require_stamp(path, stamp)
        if above_fold:
            above_fold(grid)
        if cancelled():
            return None
        pressure, timing = font.dynamics if exchange else ({}, {})
        if exchange and not (pressure or timing):
            return replace(grid, font=font)

        result = CharacterInventory(samples=grid.samples, font=font)
        for char, tiles in grid.characters.items():
            if cancelled():
                return None
            updated = {category: replace(tile) for category, tile in tiles.items()}
            result.characters[char] = updated
            for record in font.pools[char]:
                if not record["enabled"]:
                    continue
                if exchange:
                    present = _exchange_channels(checked, record, pressure, timing)
                else:
                    strokes = decode(font._checked(archive, record["file"]))["strokes"]
                    present = {channel for channel, key, _ in CHANNELS
                               if any(key in p for stroke in strokes for p in stroke["points"])}
                result.sample_coverage.update(present)
                for tile in (updated["全部"], updated[group(record)]):
                    tile.pressure |= "pressure" in present
                    tile.time |= "time" in present
            result.character_coverage.update(channel for channel, _, _ in CHANNELS
                                             if getattr(updated["全部"], channel))
    _require_stamp(path, stamp)
    return result


def _require_stamp(path, stamp):
    if fingerprint(path) != stamp:
        raise ValueError("字体文件已变化，请刷新后重新查看。")


@dataclass
class SampleChannel:
    points: int
    strokes: int
    origins: Counter
    value_range: tuple | None


def describe_sample(glyph):
    strokes = glyph.font_core["trajectory"]["strokes"]
    channels = {}
    for channel, key, _ in CHANNELS:
        origins = Counter()
        values = []
        for stroke in strokes:
            recorded = [p[key] for p in stroke["points"] if key in p]
            if recorded:
                origins[ORIGIN_LABELS.get(stroke["dynamic_origin"][channel], "来源未知")] += 1
                values.extend(recorded)
        channels[channel] = SampleChannel(len(values), origins.total(), origins,
                                          (min(values), max(values)) if values else None)
    return {
        "ink": fit_ink(glyph.strokes),
        "group": group(glyph.font_core["record"]),
        "origin": origin_label(glyph.font_core["summary"]),
        "generation_category": glyph.font_core["summary"].get("generation_category"),
        "channels": channels,
        "strokes": len(strokes),
        "points": sum(len(s["points"]) for s in strokes),
    }


def character_samples(font, stamp, char, category):
    path = font.path
    _require_stamp(path, stamp)
    records = [r for r in font.pools.get(char, ())
               if r["enabled"] and (category == "全部" or group(r) == category)]
    ordinal = {r["candidate_id"]: i for i, r in enumerate(records, 1)}
    with ZipFile(path) as archive:
        samples = []
        for record in records:
            glyph = font.load_glyph(archive, record)
            sample = describe_sample(glyph)
            info = glyph.font_core["summary"].get("interpolation")
            if info:
                names = [f"样本 {ordinal[p['candidate_id']]}" if p["candidate_id"] in ordinal
                         else p["candidate_id"] for p in info["parents"]]
                sample["origin"] += f"（{names[0]} 与 {names[1]}，后者占 {info['ratio']:.1%}）"
            samples.append(sample)
    _require_stamp(path, stamp)
    return samples
