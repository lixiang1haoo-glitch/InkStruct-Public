"""Opt-in local MCP tools for the InkStruct console companion."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

from .fonts import APP_VERSION

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_REQUEST = 2 * 1024 * 1024
INSTRUCTIONS = (
    "For preprinted templates, inspect the supplied images, retain the requested start and loop sequence, "
    "and call create_template before asking about calibration. Accept measured paper width/height OR measured "
    "width/height of a table or another identifiable rectangle. A measured region and observed paper edges "
    "let the tool infer the shared physical sheet size. Do not ask for paper measurements when the tool can "
    "calculate them. Never equate image edges with physical paper edges without evidence of a full-page image. "
    "Keep unknown paper coverage unknown. Asymmetric margins and mismatched conditional estimates do not prove cropping. "
    "Use printed_ink_bands to place fields, fix collisions you can resolve, and leave signature lines blank by default. "
    "For needs_input, fix any independently reviewable frame problems, show the previews, and relay next_question "
    "as the sole request for new information. Do not retry with guessed changes to the page edges or crop status. "
    "Do not propose measuring paper as a substitute for missing paper edges. Do not add a ruler or a second "
    "measurement if the question only needs the edges. Preserve every supplied measurement. If calibration_conflict "
    "appears, stop after providing the draft and asking next_question. Never drop a discrepant page's measurement, "
    "invent a correction, or pick one page's scale to bypass the conflict. Continue after the user's answer. "
    "When template_created, call inspect_template "
    "to check the result and give the saved file without seeking another confirmation. "
    "The project export tool stops on blocking errors; do not offer partial export or missing-glyph omission."
)


def obj(**properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


def required(schema, *keys):
    return {**schema, "required": keys}


def array(items, minimum=0, maximum=64):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


TEXT = {"type": "string", "minLength": 1, "maxLength": 1024}
ID = {**TEXT, "pattern": r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"}
BOX = array({"type": "number", "minimum": 0, "maximum": 100}, 4, 4)
SIZE = array({"type": "number", "minimum": .1, "maximum": 2000}, 2, 2)
PAGE = required(obj(
    id=ID, label=TEXT, image={**TEXT, "description": "Image path under the configured workspace."},
    table_mm={**SIZE, "description": "Measured OUTER table [width, height] in millimetres, never sheet dimensions."},
    table_box_pct=BOX,
    reference=required(obj(
        label=TEXT, size_mm={**SIZE, "description": "Measured [width, height] of this rectangle."},
        box_pct={**BOX, "description": "Image coordinates of the same rectangle's outer edges."}),
        "label", "size_mm", "box_pct"),
    paper_box_pct={**BOX, "description": "Actual paper edges observed in this flat, aligned image."},
    full_sheet={"type": "boolean", "description": "True for a known aligned whole sheet (e.g. PDF-page render or "
                "confirmed whole scan); false only when an actual edge is known to be cut off. Omit if uncertain. "
                "Asymmetric margins or two different conditional sheet estimates are not evidence of cropping."},
    frames=array(required(obj(id=ID, label=TEXT, box_pct=BOX,
                              role={"type": "string", "enum": ["field", "body"]},
                              allow_printed_ink={"type": "boolean"}), "id", "label", "box_pct")),
    table_columns=array(required(obj(column={"type": "integer", "minimum": 1, "maximum": 40},
                                     id=ID, label=TEXT), "column", "id", "label"), maximum=20),
), "id", "label", "image")


def tool(name, description, schema, read_only):
    return {"name": name, "description": description, "inputSchema": schema, "annotations": {
        "readOnlyHint": read_only, "destructiveHint": False, "openWorldHint": False,
    }}


TOOLS = (
    tool("inspect_template_image",
         "Inspect one preprinted PNG/JPEG and return a thumbnail and suggested table lines in image percentages. "
         "Use the thumbnail and printed_ink_bands (actual row and segment coordinates) to identify page roles "
         "and place writing in blank regions. This cannot measure physical paper.",
         required(obj(image=TEXT), "image"), True),
    tool("create_template",
         "Create a reusable InkStruct v3 preprinted template from image pages, or save draft previews and return "
         "the exact missing inputs. Start with whichever is known: measured sheet_size_mm, table_mm, or "
         "reference.size_mm for another rectangle. Both measurements are optional inputs, not two required steps. "
         "When paper edges are known or detected, a measured region can determine the sheet dimensions. "
         "Supply start_pages and loop_pages in reading order. For a single repeating page, set start_pages to [] "
         "and loop_pages to that page's ID. All boxes are "
         "[left, top, right, bottom] in image percentages. Inside each pages item, use frames for custom areas, or table_columns "
         "for measured table cells below the header (1-based; do not include preprinted labels or serials). "
         "If the user specifies which fields to fill, leave all other fields untouched, including signatures. "
         "Review the returned review_printed_ink list and revise overlapping boxes using a new output directory. "
         "For preprinted checkboxes use small boxes in their blank interiors, not the whole column. "
         "Use full_sheet only for evidence-backed complete page images, or paper_box_pct for known inset edges. "
         "If uncertain, omit edges and let the tool detect or report the missing fact. Never substitute a standard "
         "paper size. Use next_question after available inspection and preview; ask only what it still needs.",
         required(obj(name=TEXT, pages=array(PAGE, 1, 8), start_pages=array(ID, maximum=32),
                      loop_pages=array(ID, maximum=32),
                      output_name={**TEXT, "description": "Name of a new directory under the workspace."},
                      sheet_size_mm={**SIZE, "description": "Measured whole-paper [width, height] in millimetres, "
                                     "shared by these page variants. Omit to infer from measured regions."}),
                  "name", "pages", "start_pages", "loop_pages", "output_name"), False),
    tool("inspect_template",
         "Read a saved InkStruct template JSON and validate geometry. Return paper measurements, layouts, "
         "start/loop sequence and writable field IDs.",
         required(obj(template=TEXT), "template"), True),
    tool("inspect_project",
         "Open a saved .inkdoc, lay it out with its frozen font and template, and report page count and issues.",
         required(obj(project=TEXT), "project"), True),
    tool("export_project",
         "Export a saved .inkdoc to a new PDF file or a new directory of plotter SVGs. "
         "Use explicit one-based pages for plotter SVG; omit pages for the whole PDF. "
         "If the result requires confirmation for image omission or glyph differences, ask the user before retrying. "
         "This never sends commands to a writer.",
         required(obj(project=TEXT, output=TEXT,
                      format={"type": "string", "enum": ["pdf", "plotter_svg"]},
                      pages=array({"type": "integer", "minimum": 1}, 1, 256),
                      accept_image_omission={"type": "boolean"}, accept_glyph_differences={"type": "boolean"}),
                  "project", "output", "format"), False),
)
TOOL_MAP = {spec["name"]: spec for spec in TOOLS}


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("MCP 工作目录必须是现有文件夹。")

    def path(self, value):
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root) or resolved == self.root:
            raise ValueError("只能访问配置的 MCP 工作目录中的文件。")
        return resolved

    def input(self, value, extensions):
        path = self.path(value)
        if path.suffix.lower() not in extensions or not path.is_file():
            raise ValueError(f"找不到所需格式的文件：{Path(value).name}")
        return path

    def output(self, value):
        path = self.path(value)
        if path.exists() or path.is_symlink() or not path.parent.is_dir():
            raise ValueError("请选择一个新文件或目录名称，且上级目录已经存在。")
        return path


def validate(value, schema, label):
    kind = schema["type"]
    valid = {
        "object": isinstance(value, dict), "array": isinstance(value, list),
        "string": isinstance(value, str), "number": type(value) in (int, float),
        "integer": type(value) is int, "boolean": type(value) is bool,
    }[kind]
    if not valid:
        raise ValueError(f"{label} 类型须为 {kind}。")
    if kind == "object":
        props = schema["properties"]
        missing = set(schema.get("required", ())) - value.keys()
        extra = value.keys() - props.keys()
        if missing or extra:
            raise ValueError(f"{label} 缺少字段 {sorted(missing)}，未定义字段 {sorted(extra)}。")
        for key, item in value.items():
            validate(item, props[key], f"{label}.{key}")
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError(f"{label} 数组长度超出允许范围。")
        for index, item in enumerate(value):
            validate(item, schema["items"], f"{label}[{index}]")
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 4096):
            raise ValueError(f"{label} 字符串长度超出允许范围。")
        if ("pattern" in schema and not re.fullmatch(schema["pattern"], value)
                or "enum" in schema and value not in schema["enum"]):
            raise ValueError(f"{label} 值无效。")
    elif kind in {"number", "integer"}:
        if not math.isfinite(value) or not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            raise ValueError(f"{label} 数值超出允许范围。")


def _invoke(workspace, name, arguments):
    if name == "inspect_template_image":
        from .mcp_templates import inspect_image

        return inspect_image(workspace.input(arguments["image"], {".jpg", ".jpeg", ".png"}))
    if name == "create_template":
        from .mcp_templates import create_template

        return create_template(workspace, **arguments), ()
    from .mcp_documents import inspect_template, project_tool

    if name == "inspect_template":
        return inspect_template(workspace.input(arguments["template"], {".json"})), ()
    return project_tool(workspace, name, **arguments), ()


def call_tool(workspace, name, arguments):
    try:
        if name not in TOOL_MAP:
            raise ValueError("未知 InkStruct 工具。")
        validate(arguments, TOOL_MAP[name]["inputSchema"], "arguments")
        data, attachments = _invoke(workspace, name, arguments)
        failed = False
    except (ValueError, OSError, TypeError, KeyError, RuntimeError, OverflowError) as error:
        data, attachments, failed = {"status": "error", "message": str(error)}, (), True
    return {
        "content": [
            {"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}, *attachments,
        ],
        "isError": failed,
        "structuredContent": data,
    }


def serve(workspace, incoming, outgoing):
    initialized = False
    while line := incoming.readline(MAX_REQUEST + 1):
        request_id = None
        try:
            if len(line) > MAX_REQUEST:
                while line and not line.endswith(b"\n"):
                    line = incoming.readline(MAX_REQUEST + 1)
                raise ValueError("MCP 请求过长")
            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError("无效的 JSON-RPC 请求")
            request_id = request.get("id")
            method = request.get("method")
            if not isinstance(method, str):
                raise ValueError("JSON-RPC method 缺失")
            if "id" not in request:
                continue
            if type(request_id) not in (str, int):
                request_id = None
                raise ValueError("JSON-RPC id 无效")
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("JSON-RPC params 必须是对象")
            error = None
            if method == "initialize":
                version = params.get("protocolVersion")
                initialized = True
                result = {"protocolVersion": version if version in PROTOCOLS else PROTOCOLS[0],
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "inkstruct", "version": APP_VERSION},
                          "instructions": INSTRUCTIONS}
            elif method == "ping":
                result = {}
            elif not initialized and method != "server/discover":
                error = (-32002, "MCP server has not been initialized")
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str):
                    raise ValueError("工具名称必须是字符串")
                result = call_tool(workspace, name, params.get("arguments", {}))
            else:
                error = (-32601, "Method not found")
        except (ValueError, RecursionError) as exc:
            error = (-32700 if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)) else -32600, str(exc))
        response = {"jsonrpc": "2.0", "id": request_id}
        if error:
            response["error"] = {"code": error[0], "message": error[1]}
        else:
            response["result"] = result
        outgoing.write(json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
        outgoing.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description="InkStruct local MCP tools (stdio)")
    parser.add_argument("--workspace", type=Path, required=True, help="dedicated directory for input files and results")
    args = parser.parse_args(argv)
    if sys.stdin is None or sys.stdout is None:
        parser.error("请使用控制台版 InkStructTool 启动 MCP。")
    try:
        workspace = Workspace(args.workspace)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return serve(workspace, sys.stdin.buffer, sys.stdout.buffer) or 0


if __name__ == "__main__":
    raise SystemExit(main())
