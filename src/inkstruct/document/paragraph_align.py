"""Explicit paragraph alignment ranges with precise source diagnostics."""

from dataclasses import replace
import re

from .cancellation import check_cancel
from .schema import Diagnostic, SourceSpan

START = r"\begin{paragraphalign}"
END = r"\end{paragraphalign}"
MODES = frozenset({"left", "center", "right"})
LEGACY_MODE = "justify"


def alignment_directive(raw):
    if raw.startswith(START):
        parameter = raw[len(START):].strip()
        match = re.fullmatch(r"\{([^{}]*)\}", parameter)
        if parameter and not match and not (parameter.startswith("{") and "}" not in parameter):
            return None
        mode = match[1] if match and (match[1] in MODES or match[1] == LEGACY_MODE) else ""
        kind = "paragraph_align_start"
    elif raw == END:
        kind, mode = "paragraph_align_end", ""
    else:
        return None
    return kind, mode


def block_paragraph_align(state, start, end, silent):
    field_level = 1 if state.env.get("_inside_named_field") else 0
    if state.level != field_level or state.is_code_block(start):
        return False
    first = state.bMarks[start] + state.tShift[start]
    last = state.eMarks[start]
    raw = str(state.src[first:last]).rstrip()
    directive = alignment_directive(raw)
    if directive is None:
        return False
    kind, mode = directive
    if not silent:
        token = state.push(kind, "", 0)
        token.attrSet("mode", mode)
        token.meta["source_span"] = SourceSpan(state.src.ranges[first].start,
                                               state.src.ranges[first + len(raw) - 1].end)
        token.map = [start, start + 1]
        state.line = start + 1
    return True


def resolve_paragraph_alignment(nodes, diagnostics, cancelled=None):
    """Annotate only complete, unnested ranges and omit their control lines."""
    body = []
    opening = None
    depth = 0
    first = 0
    mode = ""

    def report(node, code, text):
        diagnostics.append(Diagnostic(code, text, node.span, "warning"))

    for node in nodes:
        check_cancel(cancelled)
        if node.kind == "paragraph_align_start":
            selected = dict(node.attributes)["mode"]
            if not selected:
                report(node, "paragraph-align-option", "段落对齐参数应为 left、center 或 right。")
            if depth:
                report(node, "paragraph-align-nested", "段落对齐区块不允许嵌套。")
                mode = ""
            else:
                opening, first, mode = node, len(body), selected
            depth += 1
        elif node.kind == "paragraph_align_end":
            if not depth:
                report(node, "paragraph-align-unexpected-end", "段落对齐结束符没有对应的起始指令。")
                continue
            depth -= 1
            if depth:
                continue
            if mode == LEGACY_MODE:
                report(opening, "paragraph-align-legacy-justify",
                       "justify 区块已停用。正文沿用文档的正文对齐和首行缩进，可删除此起始指令及对应的结束指令。")
            elif mode:
                for index in range(first, len(body)):
                    check_cancel(cancelled)
                    paragraph = body[index]
                    if paragraph.kind == "paragraph":
                        body[index] = replace(paragraph, attributes=(*paragraph.attributes, ("paragraph_align", mode)))
        elif node.kind == "named_field":
            children = resolve_paragraph_alignment(node.children, diagnostics, cancelled)
            body.append(replace(node, children=children))
        else:
            body.append(node)
    if depth:
        report(opening, "paragraph-align-missing-end", "段落对齐区块缺少结束指令 \\end{paragraphalign}。")
    return tuple(body)
