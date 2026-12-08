"""Pinned optional Windows image-editing runtime and resumable model storage."""

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import shutil
from uuid import uuid4
from urllib.request import Request, urlopen
from zipfile import ZipFile

from PySide6.QtCore import QLockFile
from .document import write_atomic


@dataclass(frozen=True)
class File:
    name: str
    size: int
    digest: str
    url: str


HF = "https://huggingface.co/"
FILES = (
    File(
        "flux-2-klein-4b-Q8_0.gguf",
        4300629440,
        "0bba6951258ec8f92d51114a8fa13e66828297bfff58a738f52729b3ef66fa28",
        HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/main/flux-2-klein-4b-Q8_0.gguf",
    ),
    File(
        "qwen3-4b-Q5_K_M.gguf",
        2889514272,
        "37edbd37f5b7a4d4e7a766400c57def1f790e809de03513b86bf11bb06979695",
        HF + "unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q5_K_M.gguf",
    ),
    File(
        "vae.safetensors",
        336211292,
        "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3",
        HF + "Comfy-Org/flux2-klein/resolve/main/split_files/vae/flux2-vae.safetensors",
    ),
    File(
        "runtime.zip",
        31139756,
        "9373dc79588d8c251dd7d775ec2b75008515f354b4de836b33b64bf3848f3a96",
        "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1171-f93d45b/sd-master-f93d45b-bin-win-vulkan-x64.zip",
    ),
)
TOTAL = sum(f.size for f in FILES)
BUNDLE = "inkstruct-klein4b-v1"


def size(p):
    try:
        return p.stat().st_size
    except FileNotFoundError:
        return 0


def verify(p, spec):
    with p.open("rb") as f:
        if (
            p.stat().st_size != spec.size
            or hashlib.file_digest(f, "sha256").hexdigest() != spec.digest
        ):
            raise ValueError(f"{spec.name} 文件校验失败")


@contextmanager
def staging_directory(parent):
    # These files are published by rename. On Windows they must inherit the
    # destination ACL when created, including during an elevated import.
    stage = parent / (".inkstruct-staging-" + uuid4().hex)
    stage.mkdir()
    try:
        yield stage
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def runtime_receipt():
    return {"files": [f.digest for f in FILES], "runtime_layout": 2}


def unpack_runtime(root):
    archive = root / "runtime.zip"
    verify(archive, FILES[-1])
    runtime = root / "runtime"
    runtime.mkdir(exist_ok=True)
    with staging_directory(runtime) as stage, ZipFile(archive) as source:
        source.extractall(stage)
        for path in stage.iterdir():
            if path.is_file():
                path.replace(runtime / path.name)
    write_atomic(root / "ready.json", json.dumps(runtime_receipt()).encode())


class ModelStore:
    def __init__(self, workspace):
        self.workspace = Path(workspace)
        self.config = self.workspace / "drawing-model-location.json"

    @property
    def root(self):
        parent = (
            Path(json.loads(self.config.read_bytes())["parent"])
            if self.config.exists()
            else self.workspace / "models"
        )
        return parent / BUNDLE

    @property
    def ready(self):
        r = self.root
        return (
            (r / "ready.json").is_file()
            and (r / "runtime/sd-cli.exe").is_file()
            and all(size(r / f.name) == f.size for f in FILES)
        )

    @contextmanager
    def lock(self):
        lock = QLockFile(str(self.workspace / "drawing-model.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise ValueError("提线模型正在使用，请等待当前操作完成。")
        try:
            yield
        finally:
            lock.unlock()

    def received(self):
        r = self.root
        return sum(min(f.size, max(size(r / f.name), size(r / (f.name + ".part")))) for f in FILES)

    def install(self, progress, stopped, local=None):
        with self.lock():
            root = self.root
            root.mkdir(exist_ok=True, parents=True)
            if shutil.disk_usage(root).free < TOTAL - self.received() + 150_000_000:
                raise ValueError("磁盘可用空间不足，请更改模型位置。")
            for spec in FILES:
                target = root / spec.name
                partial = root / (spec.name + ".part")
                if stopped():
                    return
                if target.exists():
                    progress("校验 " + spec.name)
                    try:
                        verify(target, spec)
                        continue
                    except ValueError:
                        # A failed installed payload can be fetched again. Disable use
                        # before replacing it; other verified files still resume.
                        (root / "ready.json").unlink(missing_ok=True)
                        target.unlink()
                offset = size(partial)
                if offset > spec.size:
                    partial.unlink()
                    offset = 0
                if offset < spec.size:
                    if local:
                        src = (Path(local) / spec.name).open("rb")
                        src.seek(offset)
                    else:
                        src = urlopen(
                            Request(
                                spec.url,
                                headers={"Range": f"bytes={offset}-", "User-Agent": "InkStruct"},
                            ),
                            timeout=30,
                        )
                        if src.status == 206:
                            if not src.headers.get("Content-Range", "").startswith(
                                f"bytes {offset}-"
                            ):
                                src.close()
                                raise OSError("服务器返回了错误的续传位置")
                        elif src.status == 200:
                            offset = 0
                        else:
                            src.close()
                            raise OSError("下载服务器未提供文件")
                    with src, partial.open("ab" if offset else "wb") as dst:
                        while block := src.read(1024**2):
                            if stopped():
                                return
                            if dst.tell() + len(block) > spec.size:
                                raise ValueError("下载内容超出清单大小")
                            dst.write(block)
                            progress("正在获取 " + spec.name)
                if size(partial) != spec.size:
                    raise OSError("下载中断，可继续下载")
                progress("校验 " + spec.name)
                try:
                    verify(partial, spec)
                except ValueError:
                    partial.unlink()
                    raise
                partial.replace(target)
            unpack_runtime(root)

    def ensure_runtime(self):
        """Called under the model lock before the first probe or generation."""
        root = self.root
        if not self.ready:
            raise ValueError("请先在资源设置中下载或校验提线模型")
        receipt = json.loads((root / "ready.json").read_bytes())
        if receipt != runtime_receipt():
            # v0.1.185 could leave executables unreadable to the desktop user.
            # Repair from the pinned local archive before loading any of its DLLs.
            unpack_runtime(root)

    @staticmethod
    def discard_at(root):
        # Only remove known managed payloads, including archive members from the pinned ZIP.
        (root / "ready.json").unlink(missing_ok=True)
        archive = root / "runtime.zip"
        if archive.exists() and (root / "runtime").is_dir():
            verify(archive, FILES[-1])
            with ZipFile(archive) as z:
                for n in z.namelist():
                    if Path(n).name == n:
                        (root / "runtime" / n).unlink(missing_ok=True)
        for f in FILES:
            for name in (f.name, f.name + ".part"):
                (root / name).unlink(missing_ok=True)

    def remove(self, *, choice=None):
        with self.lock():
            root = self.root
            if choice is None:  # Existing programmatic cleanup removes only managed files.
                self.discard_at(root)
                return
            from ..resource_delete import delete_resource

            known = {"ready.json", "runtime", *(f.name for f in FILES), *(f.name + ".part" for f in FILES)}
            if any(p.name not in known or p.is_symlink() or p.is_junction() for p in root.iterdir()):
                raise ValueError("模型目录含其他文件，请先移出这些文件")
            archive = root / "runtime.zip"
            runtime = root / "runtime"
            if runtime.is_dir() and any(runtime.iterdir()):
                verify(archive, FILES[-1])
                with ZipFile(archive) as pinned:
                    names = set(pinned.namelist())
                if any(p.name not in names or not p.is_file() or p.is_symlink() for p in runtime.iterdir()):
                    raise ValueError("模型运行目录含其他文件，请先移出这些文件")
            delete_resource(root, root.parent, choice)

    def migrate(self, parent, progress, stopped):
        with self.lock():
            old = self.root.resolve()
            new = (Path(parent) / BUNDLE).resolve()
            if old == new:
                return
            if (
                new.is_relative_to(old)
                or old.is_relative_to(new)
                or (new.exists() and any(new.iterdir()))
            ):
                raise ValueError("请另选一个没有同名模型包的目录")
            new.parent.mkdir(parents=True, exist_ok=True)
            with staging_directory(new.parent) as staged:
                for f in FILES:
                    for name in (f.name, f.name + ".part"):
                        src = old / name
                        if src.is_file():
                            progress("正在迁移 " + name)
                            shutil.copyfile(src, staged / name)
                            if name == f.name:
                                verify(staged / name, f)
                            else:
                                with src.open("rb") as a, (staged / name).open("rb") as b:
                                    if (
                                        hashlib.file_digest(a, "sha256").digest()
                                        != hashlib.file_digest(b, "sha256").digest()
                                    ):
                                        raise OSError("部分下载迁移校验失败")
                            if stopped():
                                return
                if self.ready:
                    unpack_runtime(staged)
                if new.exists():
                    new.rmdir()
                staged.rename(new)
            write_atomic(self.config, json.dumps({"parent": str(new.parent)}).encode())
            self.discard_at(old)
