"""Install one InkStruct connection in an initialized Harness desktop profile."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from .editor.review import atomic_write
from .mcp_connection import valid_connection_id


CLIENT_PLUGIN = "@deepseek-ai/dsh-mcp-client"
ROW_ID = "mcp-inkstruct-desktop"
EXE = "DeepSeek Harness.exe"
MAX_PATCH_BYTES = 2 * 1024 * 1024
TESTED_VERSIONS = {"0.2.2-rc.5", "0.2.3-alpha.3"}


@dataclass(frozen=True)
class HarnessDesktop:
    program: Path
    patch: Path
    version: str


def desktop_installations():
    if os.name != "nt":
        return
    import winreg

    # Per-user installers and machine-wide installations both register here.
    for registry in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key = winreg.OpenKey(registry, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
        except OSError:
            continue
        with key:
            for index in range(winreg.QueryInfoKey(key)[0]):
                try:
                    with winreg.OpenKey(key, winreg.EnumKey(key, index)) as entry:
                        if winreg.QueryValueEx(entry, "DisplayName")[0] == "DeepSeek Harness":
                            version = winreg.QueryValueEx(entry, "DisplayVersion")[0]
                            yield Path(winreg.QueryValueEx(entry, "InstallLocation")[0]) / EXE, version
                except OSError:
                    continue


def locate_desktop(program=None):
    home = Path(os.environ["DSH_HOME"]).expanduser() if os.environ.get("DSH_HOME") else Path.home() / ".dsh"
    profile = home / "profiles" / "desktop"
    registered = dict(desktop_installations())
    if program is None:
        default = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DeepSeek Harness" / EXE
        program = next((path for path in (default, *registered) if path.is_file()), None)
    if program is None or not program.is_file() or program.name.casefold() != EXE.casefold():
        raise FileNotFoundError("找不到 DeepSeek Harness 桌面版。")
    patch = profile / "cordis.patch.yml"
    if not (profile / "package.json").is_file() or not patch.is_file():
        raise ValueError("请先打开 DeepSeek Harness 桌面版一次，让它创建配置。")
    version = registered.get(program, "")
    if not version:
        launcher = program.parent / "resources/runtime/cli/bin/dsh.cmd"
        if not launcher.is_file():
            raise ValueError("无法识别 DeepSeek Harness 版本，请使用手动配置。")
        # The installed CLI launcher uses the same Electron executable in Node mode.
        version = desktop_version(program, launcher)
    if version not in TESTED_VERSIONS:
        raise ValueError(f"当前 DeepSeek Harness 版本（{version or '未知'}）请使用手动配置。")
    return HarnessDesktop(program, patch, version)


def desktop_version(program, launcher):
    # Electron Windows version resources omit the release channel. Read the
    # bundled CLI wrapper to find its Node entry, without launching the GUI.
    text = launcher.read_text(encoding="utf-8-sig")
    module = re.search(r'"%~dp0([^"]+\.m?js)"', text, flags=re.I)
    if not module:
        return ""
    cli = launcher.parent / module.group(1).lstrip("\\/")
    cli = cli.resolve()
    if not cli.is_relative_to(program.parent.resolve()):
        return ""
    runner = subprocess.run([str(program), "--expose-internals", str(cli), "--version"], capture_output=True, timeout=8,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"})
    return runner.stdout.decode("utf-8", errors="replace").strip() if runner.returncode == 0 else ""


def desktop_running():
    system = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
    result = subprocess.run([str(system), "/FI", f"IMAGENAME eq {EXE}", "/FO", "CSV", "/NH"],
                            capture_output=True, timeout=8, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return f'"{EXE}"'.lower().encode() in result.stdout.lower()


def row_for(server, connection_id):
    if not valid_connection_id(connection_id):
        raise ValueError("连接编号无效。")
    return {"id": ROW_ID, "name": CLIENT_PLUGIN, "config": {
        "serverName": "inkstruct", "transport": "stdio", "command": server["command"],
        "args": [*server["args"], "--connection-id", connection_id],
        "failOnStartupError": False,
    }}


def pairs(node):
    return {k.value: v for k, v in node.value if isinstance(k, ScalarNode)} if isinstance(node, MappingNode) else {}


def scalar(node):
    return node.value if isinstance(node, ScalarNode) else None


def find_managed(rows):
    existing = None
    for operation in rows:
        spec = pairs(operation)
        inserted = spec.get("insert")
        candidates = inserted.value if isinstance(inserted, SequenceNode) else ()
        if scalar(spec.get("id")) in {ROW_ID, "mcp-inkstruct", "inkstruct"}:
            raise ValueError("Harness 配置已经为 InkStruct 设置了自定义条目，请在客户端中核对。")
        for candidate in candidates:
            row = pairs(candidate)
            cfg = pairs(row.get("config"))
            if scalar(cfg.get("serverName")) != "inkstruct" and scalar(row.get("id")) != ROW_ID:
                continue
            args = cfg.get("args")
            values = [scalar(item) for item in args.value] if isinstance(args, SequenceNode) else []
            owned = (len(candidates) == 1 and set(spec) == {"insert"} and scalar(row.get("id")) == ROW_ID
                     and scalar(row.get("name")) == CLIENT_PLUGIN and set(row) == {"id", "name", "config"}
                     and set(cfg) == {"serverName", "transport", "args", "command", "failOnStartupError"}
                     and len(values) >= 2 and values[-2] == "--connection-id" and valid_connection_id(values[-1]))
            if existing is not None or not owned:
                raise ValueError("Harness 已有 InkStruct 连接。请先核对已有连接，再使用手动配置。")
            existing = operation, values[-1]
    return existing


def patch_text(original, server, connection_id):
    """Replace only our operation. Keep unrelated bytes, comments and tags."""
    root = yaml.compose(original)
    if root is not None and not isinstance(root, SequenceNode):
        raise ValueError("Harness 配置格式无法自动合并，请使用手动配置。")
    rows = root.value if root else ()
    existing = find_managed(rows)
    encoded = json.dumps({"insert": [row_for(server, connection_id)]}, ensure_ascii=True)
    newline = "\r\n" if "\r\n" in original else "\n"
    if existing:
        owned, _ = existing
        start, end = owned.start_mark.index, owned.end_mark.index
        result = original[:start] + encoded + original[end:]
    elif root is not None and root.flow_style:
        point = rows[-1].end_mark.index if rows else root.start_mark.index + 1
        result = original[:point] + (", " if rows else "") + encoded + original[point:]
    else:
        point = root.end_mark.index if root is not None else len(original)
        prefix = original[:point]
        separator = "" if not prefix or prefix.endswith(("\r", "\n")) else newline
        result = prefix + separator + "- " + encoded + newline + original[point:]
    installed = find_managed(yaml.compose(result).value)
    if installed is None or installed[1] != connection_id:
        raise ValueError("无法验证写入的 InkStruct 连接，请使用手动配置。")
    return result


def install_connection(desktop, server):
    patch = desktop.patch
    if patch.is_symlink():
        raise ValueError("Harness 配置是链接，请使用手动配置。")
    with patch.open("rb") as stream:
        original = stream.read(MAX_PATCH_BYTES + 1)
    if len(original) > MAX_PATCH_BYTES:
        raise ValueError("Harness 配置过大，请使用手动配置。")
    connection_id = uuid4().hex
    bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
    try:
        text = patch_text(original.decode("utf-8-sig"), server, connection_id)
    except (yaml.YAMLError, UnicodeError, RecursionError) as error:
        raise ValueError("无法读取 Harness 配置，请使用手动配置。") from error
    backup = patch.with_name(f"{patch.name}.inkstruct-{connection_id[:8]}.bak")
    with backup.open("xb") as stream:
        stream.write(original)
    atomic_write(patch, bom + text.encode("utf-8"), sha256(original).hexdigest())
    return connection_id, backup
