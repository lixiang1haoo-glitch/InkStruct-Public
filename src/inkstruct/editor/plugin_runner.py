"""Run one authorized extension invocation in a disposable child process."""

from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from ..fonts import APP_VERSION
from .plugin_worker import MAX_FRAME, decode, frame


def command(module):
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("InkStructTool.exe")), "--inkstruct-plugin-worker", str(module)]
    return [sys.executable, "-B", "-m", "inkstruct.editor.plugin_worker", str(module)]


def invoke(plugin, hook, payload, options, *, cancelled=lambda: False, seed=None, timeout=None):
    if not plugin.module or hook not in plugin.hooks:
        raise ValueError("所选插件未提供此扩展。")
    seed = token_hex(8) if seed is None else seed
    if not isinstance(seed, str) or not re.fullmatch("[0-9a-f]{16}", seed):
        raise ValueError("插件随机种子无效。")
    timeout = timeout if timeout is not None else (120 if hook == "generation.provider" else 5)
    arguments = {"hook": hook, "api_version": 1, "seed": seed,
                 "timeout_ms": int(timeout * 1000), "options": options, "input": payload}
    digest = sha256(plugin.module + frame(arguments)).hexdigest()
    arguments["input_tag"] = digest
    capabilities = [{"id": hook, "api_versions": [1], "permissions": sorted(plugin.hooks[hook])}]
    initialization = {"host_version": APP_VERSION, "protocol_versions": [1], "requested_hooks": capabilities,
                      "plugin_id": plugin.plugin_id, "plugin_version": plugin.version}
    requests = b"".join(frame({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params})
                        for identifier, method, params in (
                            ("init", "plugin/initialize", initialization), ("call", "plugin/invoke", arguments),
                            ("end", "plugin/shutdown", {})))
    if cancelled():
        raise InterruptedError("已取消插件调用。")
    allow = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
    if sys.platform == "win32":
        # platform.machine() falls back to these two fields when WMI is
        # unavailable. Wasmtime needs the architecture to load its DLL.
        allow.update({"PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432"})
    if not getattr(sys, "frozen", False):
        allow.add("PYTHONPATH")
    env = {key: value for key, value in os.environ.items() if key.upper() in allow}
    env["PYTHONUTF8"] = "1"
    with TemporaryDirectory(prefix="inkstruct-plugin-") as work:
        module = Path(work) / "module.wasm"
        module.write_bytes(plugin.module)
        creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        with subprocess.Popen(command(module), cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=creation) as child:
            deadline = monotonic() + timeout + 3
            request = requests
            while True:
                if cancelled() or monotonic() >= deadline:
                    child.kill()
                    child.communicate()
                    if cancelled():
                        raise InterruptedError("已取消插件调用。")
                    raise TimeoutError("插件执行超时。")
                try:
                    raw, _ = child.communicate(input=request, timeout=.1)
                    break
                except subprocess.TimeoutExpired:
                    request = None
    if len(raw) > MAX_FRAME * 3:
        raise ValueError("插件响应总长度超出限制。")
    replies = [decode(line) for line in raw.splitlines()]
    for reply in replies:
        if reply.get("jsonrpc") != "2.0":
            raise ValueError("插件响应协议无效。")
        if "error" in reply:
            raise ValueError("插件执行失败 · " + reply["error"]["message"])
    if ([line.get("id") for line in replies] != ["init", "call", "end"]
            or replies[0]["result"] != {"protocol_version": 1, "plugin_id": plugin.plugin_id,
                                         "plugin_version": plugin.version, "accepted_hooks": capabilities}
            or replies[1]["result"].get("input_tag") != digest):
        raise ValueError("插件响应与本次调用不一致。")
    return replies[1]["result"]["output"], {
        "plugin_id": plugin.plugin_id, "version": plugin.version, "module_sha256": sha256(plugin.module).hexdigest(),
        "api_version": 1, "hook": hook, "options": dict(options), "seed": seed, "input_tag": digest,
    }
