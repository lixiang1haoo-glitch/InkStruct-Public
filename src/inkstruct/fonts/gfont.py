"""Import pen-plotter GFont v3/v5 stroke records into the unified font format."""

from io import BytesIO
from pathlib import Path
import struct
import tempfile
from uuid import NAMESPACE_URL, uuid5
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from . import exchange_codec as codec


REFERENCE_SIZE = 650
UNITS_PER_EM = 470.0


def checked(condition, reason):
    if not condition:
        raise ValueError(reason)


def take(stream, size):
    data = stream.read(size)
    checked(len(data) == size, "GFont 数据不完整")
    return data


def integer(stream):
    return int.from_bytes(take(stream, 4), "big")


def utf(stream):
    data = take(stream, int.from_bytes(take(stream, 2), "big"))
    return data.replace(b"\xc0\x80", b"\x00").decode("utf-8", "surrogatepass")


def header_bytes(cipher):
    # GFont v5 header framing: 16-round TEA with feedback from both blocks.
    keys = struct.unpack(">4I", bytes.fromhex("01090809000802060109090200080208"))
    previous_word = previous_cipher = 0
    plain = bytearray()
    mask = 0xffffffff
    for (block,) in struct.iter_unpack(">Q", cipher):
        left, right = divmod(block ^ previous_word, 1 << 32)
        for round_no in range(16, 0, -1):
            total = 0x9e3779b9 * round_no
            right = (right - (((left << 4) + keys[2]) ^ (left + total) ^ ((left >> 5) + keys[3]))) & mask
            left = (left - (((right << 4) + keys[0]) ^ (right + total) ^ ((right >> 5) + keys[1]))) & mask
        previous_word = (left << 32) | right
        plain.extend((previous_word ^ previous_cipher).to_bytes(8, "big"))
        previous_cipher = block
    checked(plain[-7:] == bytes(7), "GFont v5 字体头损坏")
    return BytesIO(plain[3 + (plain[0] & 7):-7])


def read_header(stream):
    version = integer(stream)
    checked(version in (3, 5), f"不支持 GFont v{version}，请选择 v3 或 v5")
    header = stream
    if version == 5:
        length = integer(stream)
        checked(16 <= length <= 512 * 1024 and length % 8 == 0, "GFont v5 字体头长度无效")
        header = header_bytes(take(stream, length))
    utf(header)
    integer(header)
    for _ in range(3):
        utf(header)
    size, declared = integer(header), integer(header)
    utf(header)
    if version == 5:
        utf(header)
        checked(not header.read(1), "GFont v5 字体头包含未知字段")
    checked(size > 0 and declared <= 65536, "GFont 字号或字符数无效")
    return size, declared


def record(stream):
    code, scalars = struct.unpack(">HI", take(stream, 6))
    checked(scalars % 2 == 0 and scalars <= 2 * codec.MAX_GLYPH_POINTS, "GFont 字形点数无效")
    coords = take(stream, scalars * 4)
    count = integer(stream)
    checked(count == scalars // 2, "GFont 坐标与笔迹指令数量不符")
    ops = take(stream, count)
    checked(not ops or (ops[0] == 0 and max(ops) <= 1), "GFont 笔迹指令无效")
    return chr(code), (coords, ops)


def read_glyphs(path):
    with path.open("rb") as source:
        data = source.read(codec.MAX_ARCHIVE + 1)
    checked(len(data) <= codec.MAX_ARCHIVE, "GFont 文件过大")
    stream = BytesIO(data)
    size, declared = read_header(stream)
    count = integer(stream)
    checked(count <= 65536, "GFont 内嵌字形数无效")
    inline = dict(record(stream) for _ in range(count))
    glyphs = {}
    archive_offset = stream.tell()
    if archive_offset < len(data):
        with ZipFile(stream) as archive:
            infos = archive.infolist()
            checked(len(infos) <= 65536 and sum(i.file_size for i in infos) <= codec.MAX_UNPACKED,
                    "GFont 字形目录过大")
            checked(not infos or min(i.header_offset for i in infos) == archive_offset, "GFont 字形目录位置无效")
            for info in infos:
                checked(info.file_size <= 10 + codec.MAX_GLYPH_POINTS * 9, "GFont 字形过大")
                name = info.filename
                buf = BytesIO(archive.read(info))
                char, glyph = record(buf)
                checked((name == str(ord(char)) or name == char) and char not in glyphs and not buf.read(1),
                        "GFont 字形目录与内容不符")
                glyphs[char] = glyph
    glyphs.update(inline)
    checked(glyphs and (archive_offset < len(data) or len(glyphs) == declared), "GFont 字形目录不完整")
    return size, declared, glyphs


def decode_strokes(coords, ops, units):
    """Convert GFont coordinates to baseline-relative em, preserving pen lifts."""
    strokes = []
    for op, (x, y) in zip(ops, struct.iter_unpack(">ff", coords), strict=True):
        if not op:
            strokes.append([])
        strokes[-1].append([0.5 + x / units, y / units])
    codec.trajectory_shape({"strokes": strokes})
    return strokes


def convert(paths, destination, progress):
    index, members = {}, {}
    points = 0
    notices = []
    with ZipFile(destination, "x") as archive:
        def write(name, raw):
            archive.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
            members[name] = {"bytes": len(raw), "sha256": codec.digest(raw)}

        for path in paths:
            progress(f"正在转换 {path.name}…")
            try:
                size, declared, glyphs = read_glyphs(path)
                if declared != len(glyphs):
                    notices.append(f"{path.name} 声明 {declared} 字，实际字形目录有 {len(glyphs)} 字")
                # GFont's origin is at the baseline, horizontally centered.
                # Our GFont exporter uses 470 stroke units at reference size 650.
                units = size * (UNITS_PER_EM / REFERENCE_SIZE)
                usable = False
                for number, (char, (coords, ops)) in enumerate(glyphs.items()):
                    if number % 500 == 0:
                        progress(f"{path.name} · 已读取 {number}/{len(glyphs)} 字")
                    if not ops or not codec.valid_character(char):
                        continue
                    usable = True
                    payload = {"strokes": decode_strokes(coords, ops, units)}
                    raw = codec.encode(payload)
                    cid = codec.digest(ord(char).to_bytes(2, "big") + raw)[:48]
                    candidates = index.setdefault(char, [])
                    if cid in candidates:
                        continue
                    checked(len(members) < codec.MAX_CANDIDATES, "合并后超过统一字库 30,000 份候选上限，请分别导入")
                    points += len(ops)
                    checked(points <= codec.MAX_POINTS, "转换后超过统一字库点数上限，请分别导入")
                    candidates.append(cid)
                    write(f"glyphs/{cid}.json", raw)
                checked(usable, "没有可导入的笔迹")
            except (ValueError, BadZipFile, OSError, RuntimeError, EOFError) as error:
                raise ValueError(f"{path.name}：{error}") from error
        checked(index, "GFont 没有可导入的笔迹")
        write("index.json", codec.encode(index))
        title = paths[0].stem if len(paths) == 1 else f"{paths[0].stem} 等 {len(paths)} 套合并"
        identity = uuid5(NAMESPACE_URL, "inkstruct:gfont:" + members["index.json"]["sha256"] + ":" + title)
        manifest = {"format": "inkfont", "format_version": 1, "font_id": str(identity),
                    "name": title[:128], "members": members}
        archive.writestr(ZipInfo("manifest.json"), codec.encode(manifest), compress_type=ZIP_DEFLATED)
    return notices


def import_gfonts(paths, root, progress, *, merge=False):
    from .library import fingerprint, import_font, publish_exchange

    paths = [Path(path) for path in paths]
    checked(paths, "请选择 GFont 文件")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    groups = [paths] if merge else [[p] for p in paths]
    notices, results = [], []
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage = Path(temp)
        for i, group in enumerate(groups):
            package = stage / f"{i}.inkfont"
            notices.extend(convert(group, package, progress))
            # Fully verify the entire selection before making a library entry visible.
            results.append(import_font(package, stage / "verified", progress))
            package.unlink()
        added = []
        try:
            for result in results:
                source = Path(result["path"])
                target = root / source.name
                if publish_exchange(source, target, result["content_hash"]):
                    added.append((source, target))
                result["path"] = str(target)
        except Exception:
            for source, target in reversed(added):
                if target.exists() and target.samefile(source):
                    target.unlink()
            raise

    entries = {item["path"]: (fingerprint(item["path"]), *item["entry"][1:]) for item in results}
    result = results[-1]
    result["entry"] = entries[result["path"]]
    result["import_entries"] = entries
    if len(groups) > 1:
        result["message"] = f"已分别导入 {len(entries)} 套 GFont 字体。"
    if notices:
        result["message"] += " · " + "；".join(notices)
    return result
