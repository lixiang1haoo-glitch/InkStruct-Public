"""Export an InkStruct font as one or more KDraw-compatible GFont v3 files."""

from dataclasses import dataclass
import os
from pathlib import Path
from shutil import copyfileobj
import struct
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from . import exchange_codec as codec
from .core import FontPackage
from .gfont import REFERENCE_SIZE, UNITS_PER_EM, checked
from .library import fingerprint


PREVIEW_CHARACTERS = "墨构中永字体一。g"
PREVIEW_LIMIT = 30


@dataclass(frozen=True)
class GFontExport:
    source: Path
    stamp: tuple
    font: object
    eligible: dict
    skipped: tuple

    @property
    def name(self):
        return self.font.manifest["name"]

    @property
    def count(self):
        return max(map(len, self.eligible.values()))


def plan_export(source):
    source = Path(source)
    stamp = fingerprint(source)
    font = FontPackage(source, verify_all=False)
    eligible, skipped = {}, []
    for char, records in sorted(font.pools.items()):
        active = tuple(record for record in records if record["enabled"] and font.provenance[
            record["candidate_id"]]["review_status"] not in {"needs_review", "rejected"})
        if active:
            if codec.valid_character(char) and ord(char) <= 0xffff:
                eligible[char] = active
            else:
                skipped.append(char)
    checked(fingerprint(source) == stamp, "源字体已变化，请重新导出")
    return GFontExport(source, stamp, font, eligible, tuple(skipped))


def export_gfonts(plan, destination, progress):
    """Write one file or publish all numbered files together in a new directory."""
    checked(plan.eligible, "没有可导出的 GFont 字形")
    checked(fingerprint(plan.source) == plan.stamp, "源字体已变化，请重新导出")
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"已有同名文件或目录，请选择其他位置：{destination}")
    count = plan.count
    with TemporaryDirectory(dir=destination.parent) as temporary:
        folder = Path(temporary) / "gfonts"
        folder.mkdir()
        with ZipFile(plan.source) as archive:
            def glyphs(slot):
                for options in plan.eligible.values():
                    yield plan.font.load_glyph(archive, options[slot % len(options)])

            for slot in range(count):
                progress(f"正在导出 GFont · 第 {slot + 1}/{count} 套…")
                suffix = f"-{slot + 1:0{max(2, len(str(count)))}d}" if count > 1 else ""
                filename = f"{destination.name}{suffix}.gfont" if count > 1 else destination.name
                write_gfont(folder / filename, plan.name + suffix, glyphs(slot))
        checked(fingerprint(plan.source) == plan.stamp, "源字体在导出期间发生变化，请重新导出")
        if count > 1:
            folder.rename(destination)
        else:
            publish_file(folder / destination.name, destination)
    return count, len(plan.eligible)


def modified_utf(value):
    units = struct.iter_unpack(">H", value.encode("utf-16-be"))
    body = b"".join(chr(unit).encode("utf-8", "surrogatepass") for (unit,) in units)
    body = body.replace(b"\x00", b"\xc0\x80")
    checked(len(body) <= 65535, "GFont 字体名称太长")
    return struct.pack(">H", len(body)) + body


def glyph_record(glyph):
    char = glyph.character
    checked(codec.valid_character(char) and ord(char) <= 0xffff, f"GFont 无法写入字符 {char!r}")
    coords, ops = [], bytearray()
    for stroke in glyph.strokes:
        for i, (x, y) in enumerate(stroke):
            coords.extend(((x - 0.5) * UNITS_PER_EM, (y - glyph.metrics.baseline) * UNITS_PER_EM))
            ops.append(int(i != 0))
    checked(0 < len(ops) <= codec.MAX_GLYPH_POINTS, f"GFont 字形 {char!r} 的笔迹点数无效")
    floats = struct.pack(f">{len(coords)}f", *coords)
    return struct.pack(">HI", ord(char), len(coords)) + floats + struct.pack(">I", len(ops)) + ops


def publish_file(staged, destination):
    if os.name == "nt":
        staged.rename(destination)
    else:
        os.link(staged, destination)


def write_gfont(destination, name, glyphs):
    """Stage the whole file and publish it without overwriting an existing font."""
    destination = Path(destination)
    characters, preview = set(), {}
    unpacked_size = 0
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staged = Path(temporary) / "font.gfont"
        payload = Path(temporary) / "glyphs.zip"
        with ZipFile(payload, "x", compression=ZIP_DEFLATED) as archive:
            for glyph in glyphs:
                char = glyph.character
                checked(char not in characters, f"单个 GFont 只能保存字符 {char!r} 的一种写法")
                raw = glyph_record(glyph)
                unpacked_size += len(raw)
                checked(unpacked_size <= codec.MAX_UNPACKED, "GFont 字形数据超限")
                characters.add(char)
                if char in PREVIEW_CHARACTERS or len(characters) <= PREVIEW_LIMIT:
                    preview[char] = raw
                archive.writestr(str(ord(char)), raw)
        checked(characters, "没有可导出的 GFont 字形")
        preview_order = tuple(dict.fromkeys((*PREVIEW_CHARACTERS, *preview)))
        inline = [preview[char] for char in preview_order if char in preview][:PREVIEW_LIMIT]
        with staged.open("xb") as stream:
            stream.write(struct.pack(">I", 3) + modified_utf("kvenjoy") + struct.pack(">I", 4))
            for field in (name, "", "InkStruct"):
                stream.write(modified_utf(field))
            stream.write(struct.pack(">IIHI", REFERENCE_SIZE, len(characters), 0, len(inline)))
            for raw in inline:
                stream.write(raw)
            with payload.open("rb") as data:
                copyfileobj(data, stream)
        checked(staged.stat().st_size <= codec.MAX_ARCHIVE, "GFont 文件过大")
        publish_file(staged, destination)
