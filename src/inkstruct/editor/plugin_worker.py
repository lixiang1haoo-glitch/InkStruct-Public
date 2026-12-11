"""Headless JSON-RPC runner for capability-free WebAssembly plugin modules."""

import json
from math import isfinite
from pathlib import Path
import sys


MAX_FRAME = 1 << 20
MAX_MODULE = 8 << 20


def object_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("消息含重复字段。")
        result[key] = value
    return result


def decode(raw):
    def finite(value):
        raise ValueError(f"消息含非法数值 {value}。")
    def parse_float(value):
        number = float(value)
        return number if isfinite(number) else finite(value)

    if len(raw) > MAX_FRAME or raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("插件消息长度或编码无效。")
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=object_keys, parse_constant=finite, parse_float=parse_float)
    if not isinstance(result, dict):
        raise ValueError("插件消息须为 JSON 对象。")
    return result


def frame(value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(payload) > MAX_FRAME:
        raise ValueError("插件消息超过 1 MiB。")
    return payload


def evaluate(raw, argument):
    import wasmtime

    if not raw.startswith(b"\0asm\x01\0\0\0") or len(raw) > MAX_MODULE:
        raise ValueError("插件模块格式或大小无效。")
    config = wasmtime.Config()
    config.consume_fuel = True
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine, raw)
    if module.imports:
        raise ValueError("隔离模块不能导入宿主调用或 WASI。")
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=64 << 20, table_elements=10000, instances=1, tables=2, memories=1)
    store.set_fuel(120_000_000)
    runtime = wasmtime.Instance(store, module, [])
    exports = runtime.exports(store)
    memory = exports.get("memory")
    alloc, invoke = exports.get("inkstruct_alloc"), exports.get("inkstruct_invoke")
    if not isinstance(memory, wasmtime.Memory) or not isinstance(alloc, wasmtime.Func) or not isinstance(invoke, wasmtime.Func):
        raise ValueError("插件缺少 memory、inkstruct_alloc 或 inkstruct_invoke。")
    data = frame(argument).rstrip(b"\n")
    start = alloc(store, len(data))
    if type(start) is not int or not 0 <= start <= memory.data_len(store) - len(data):
        raise ValueError("插件提供的输入内存无效。")
    memory.write(store, data, start)
    encoded = invoke(store, start, len(data))
    if type(encoded) is not int or encoded < 0:
        raise ValueError("插件返回的结果指针无效。")
    first, count = encoded >> 32, encoded & 0xffffffff
    if not 0 < count <= MAX_FRAME or first + count > memory.data_len(store):
        raise ValueError("插件返回的结果范围无效。")
    return decode(bytes(memory.read(store, first, first + count)))


def main(argv=None):
    import wasmtime

    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        return 2
    executable = Path(argv[0])
    with executable.open("rb") as file:
        module = file.read(MAX_MODULE + 1)
    ready = False
    invoked = False

    def send(message):
        sys.stdout.buffer.write(frame(message))
        sys.stdout.buffer.flush()

    while raw := sys.stdin.buffer.readline(MAX_FRAME + 1):
        identifier = None
        try:
            request = decode(raw)
            identifier, method = request["id"], request["method"]
            params = request.get("params", {})
            if request.get("jsonrpc") != "2.0" or not isinstance(identifier, str) or not isinstance(params, dict):
                raise ValueError("JSON-RPC 请求无效。")
            if method == "plugin/initialize" and not ready:
                if 1 not in params["protocol_versions"]:
                    raise ValueError("插件与宿主的协议版本不兼容。")
                result = {"protocol_version": 1, "plugin_id": params["plugin_id"],
                          "plugin_version": params["plugin_version"], "accepted_hooks": params["requested_hooks"]}
                ready = True
            elif method == "plugin/invoke" and ready and not invoked:
                result = {"input_tag": params["input_tag"], "output": evaluate(module, params)}
                invoked = True
            elif method == "plugin/shutdown" and ready:
                send({"jsonrpc": "2.0", "id": identifier, "result": {}})
                break
            else:
                raise ValueError("插件调用顺序无效。")
            send({"jsonrpc": "2.0", "id": identifier, "result": result})
        except (ValueError, TypeError, KeyError, wasmtime.WasmtimeError, wasmtime.Trap, OverflowError, RecursionError) as error:
            send({"jsonrpc": "2.0", "id": identifier,
                  "error": {"code": -32602, "message": (str(error).splitlines() or [type(error).__name__])[0][:300]}})
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
