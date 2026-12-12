"""GPU selection, measured estimates and local image-to-centreline inference."""

import ctypes
import math
from pathlib import Path
import re
import statistics
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import UUID, uuid4
import io
import json
from PIL import Image

from .document import write_atomic
from .models import FILES
from .vectorize import svg_from_image

PROMPT = (
    "Redraw the supplied illustration as clean black single-line ink on plain white paper. "
    "Preserve the composition, identity, pose, hands, and main props. Simplify the background and highlights. "
    "Use long thin contours and white interiors. Avoid hatching, shading and large solid black regions."
)
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def windows_order():
    """DXGI high-performance order. Query GetDesc1 without creating a graphics device."""
    if not hasattr(ctypes, "windll"):
        return []
    from ctypes import c_void_p as P, c_uint as U, c_long as H, byref

    class Desc(ctypes.Structure):
        _fields_ = [
            ("name", ctypes.c_wchar * 128),
            ("ids", U * 4),
            ("memory", ctypes.c_size_t * 3),
            ("luid", ctypes.c_uint32 * 2),
            ("flags", U),
        ]

    def guid(s):
        return (ctypes.c_ubyte * 16).from_buffer_copy(UUID(s).bytes_le)

    def method(obj, index, *argtypes):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(P))).contents
        return ctypes.WINFUNCTYPE(H, P, *argtypes)(table[index])

    factory = P()
    lib = ctypes.windll.dxgi
    if (
        lib.CreateDXGIFactory1(byref(guid("c1b6694f-ff09-44a9-b03c-77900a0a1d17")), byref(factory))
        < 0
    ):
        return []
    names = []
    try:
        for index in range(32):
            adapter = P()
            if (
                method(factory, 29, U, U, P, ctypes.POINTER(P))(
                    factory,
                    index,
                    2,
                    byref(guid("29038f61-3839-4626-91fd-086879011a05")),
                    byref(adapter),
                )
                < 0
            ):
                break
            try:
                info = Desc()
                if method(adapter, 10, P)(adapter, byref(info)) >= 0 and not info.flags & 2:
                    names.append(info.name)
            finally:
                method(adapter, 2)(adapter)
    finally:
        method(factory, 2)(factory)
    return names


def probe_devices(store):
    with store.lock():
        try:
            store.ensure_runtime()
            return devices(store.root)
        except PermissionError as error:
            raise ValueError(f"无法访问提线运行文件。请在「设置 → 资源 → 模型」核对存储位置并校验文件。\n{store.root}") from error


def devices(root):
    exe = root / "runtime/sd-cli.exe"
    p = subprocess.run(
        [str(exe), "--list-devices"],
        cwd=exe.parent,
        capture_output=True,
        timeout=25,
        creationflags=HIDDEN,
    )
    out = p.stdout.decode(errors="replace") + "\n" + p.stderr.decode(errors="replace")
    result = []
    for key, name in re.findall(r"^(Vulkan\d+)\s+([^\r\n]+)", out, re.M):
        uma = bool(re.search(r"= " + re.escape(name.strip()) + r" .*?uma: 1", out))
        result.append((key, name.strip(), uma))
    if not result:
        raise ValueError("未找到可用 Vulkan 显卡。请检查显卡驱动。")
    return result


def presets(name, integrated):
    if "5070 Ti" in name:
        return ((1024, 11), (1280, 12))
    if "4060 Laptop" in name:
        return ((768, 22), (1024, 34))
    if integrated and name.replace(" ", "") == "Intel(R)Arc(TM)Graphics":
        return ((512, 120), (768, 270))
    return ((512, None), (768, None)) if integrated else ((768, None), (1024, None))


def history(workspace):
    try:
        records = json.loads((workspace / "drawing-times.json").read_bytes())
        return [
            r
            for r in records
            if isinstance(r, list)
            and len(r) == 4
            and isinstance(r[0], str)
            and all(isinstance(n, (int, float)) and math.isfinite(n) and n > 0 for n in r[1:])
        ]
    except (ValueError, TypeError, OSError):
        return []


def dims(side, w, h):
    scale = side / max(w, h)
    return tuple(max(1, round(v * scale)) for v in (w, h))


def estimate(name, side, w, h, prior, records):
    ow, oh = dims(side, w, h)
    samples = [
        float(t)
        for gpu, r, p, t in records
        if gpu == name and r == side and 0.85 <= ow * oh / p <= 1.15
    ]
    if samples:
        return statistics.median(samples[-5:]), "本机实测"
    if prior:
        return prior * (0.3 + 0.7 * ow * oh / side**2), "粗估" if side == 512 else "同型号参考"
    return None, "待本机估时"


def recommend(gpus, records):
    try:
        ranking = windows_order()
    except OSError:
        ranking = []

    def rank(gpu):
        _, name, integrated = gpu
        return ranking.index(name) if name in ranking else len(ranking) + int(integrated)

    # Compare like workloads only when every candidate has a comparable price.
    measured = [
        estimate(name, 768, 1, 1, dict(presets(name, uma)).get(768), records)[0]
        for _, name, uma in gpus
    ]
    if all(measured):
        return min(zip(measured, gpus), key=lambda pair: pair[0])[1]
    return min(gpus, key=rank)


def generate(store, data, gpu, side, request, progress, stopped):
    begin = time.monotonic()
    with store.lock(), TemporaryDirectory(prefix="inkstruct-line-") as tmp:
        store.ensure_runtime()
        root = store.root
        if gpu not in devices(root):
            raise ValueError("所选显卡已改变，请重新选择")
        tmp = Path(tmp)
        image = Image.open(io.BytesIO(data)).convert("RGBA")
        w, h = dims(side, *image.size)
        W, H = math.ceil(w / 16) * 16, math.ceil(h / 16) * 16
        ox, oy = (W - w) // 2, (H - h) // 2
        image = image.resize((w, h), Image.Resampling.LANCZOS)
        inp = Image.new("RGB", (W, H), "white")
        inp.paste(image, (ox, oy), image)
        inp.save(tmp / "input.png")
        command = [
            str(root / "runtime/sd-cli.exe"),
            "--diffusion-model",
            FILES[0].name,
            "--llm",
            FILES[1].name,
            "--vae",
            FILES[2].name,
            "--backend",
            gpu[0],
            "--mmap",
            "--flash-attn",
            "on",
            "--vae-tiling",
            "--vae-tile-size",
            "512",
            "--vae-tile-overlap",
            "0.125",
            "--steps",
            "4",
            "--cfg-scale",
            "1",
            "--sampling-method",
            "euler",
            "--scheduler",
            "flux2",
            "-W",
            str(W),
            "-H",
            str(H),
            "-r",
            str(tmp / "input.png"),
            "-p",
            PROMPT + " " + request,
            "-s",
            "4101",
            "-o",
            str(tmp / "output.png"),
        ]
        progress("正在加载本地模型")
        with (tmp / "run.log").open("wb") as log:
            proc = subprocess.Popen(
                command, cwd=root, stdout=log, stderr=subprocess.STDOUT, creationflags=HIDDEN
            )
            try:
                with (tmp / "run.log").open("rb") as reader:
                    tail = ""
                    while proc.poll() is None:
                        if stopped():
                            raise InterruptedError("提线已取消")
                        chunk = reader.read().decode(errors="replace")
                        if chunk:
                            tail = (tail + chunk)[-8192:]
                            steps = re.findall(
                                r"(\d+)/(\d+)\s+-\s+[\d.]+s/it(?: - ETA ([\d:]+))?", tail
                            )
                            if steps:
                                a, b, eta = steps[-1]
                                progress(
                                    f"当前阶段 {a}/{b}" + (f" · 本阶段剩余 {eta}" if eta else "")
                                )
                        time.sleep(0.25)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        if proc.returncode:
            log = (tmp / "run.log").read_text(errors="replace")[-2000:]
            raise ValueError("显卡计算中断，请尝试快速档或更换显卡。\n" + log[-500:])
        progress("正在拟合单线轨迹")
        with Image.open(tmp / "output.png") as im:
            im.crop((ox, oy, ox + w, oy + h)).save(tmp / "line.png")
        svg = svg_from_image(tmp / "line.png", stopped=stopped)
        from ..document.line_svg import compile_svg, root_data

        _, width, height, *_ = root_data(svg)
        compile_svg(svg, width, height)
        if stopped():
            raise InterruptedError("提线已取消")
        leaf = store.workspace / "drawing-results" / uuid4().hex
        leaf.mkdir(parents=True)
        write_atomic(leaf / "line.svg", svg)
        records = history(store.workspace)
        records.append([gpu[1], side, w * h, time.monotonic() - begin])
        write_atomic(store.workspace / "drawing-times.json", json.dumps(records[-200:]).encode())
        return leaf / "line.svg"
