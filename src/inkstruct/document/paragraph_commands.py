"""Source edits for the Markdown paragraph-alignment toolbar."""

from dataclasses import dataclass

from ._markdown_mapping import located, make_parser
from .named_fields import install_fields
from .paragraph_align import END, MODES, START
from .schema import SourceSpan, new_id
from .source_map import parser_view


@dataclass
class AlignmentBlock:
    mode: str
    opening: SourceSpan
    closing: SourceSpan | None = None
    invalid: bool = False


@dataclass(frozen=True)
class SourceBlock:
    kind: str
    span: SourceSpan
    alignment: AlignmentBlock | None
    field_id: str | None = None
    field_content: SourceSpan | None = None
    scope: SourceSpan | None = None


@dataclass(frozen=True)
class ParagraphSelection:
    span: SourceSpan
    alignment: AlignmentBlock | None

    @property
    def mode(self):
        return self.alignment.mode if self.alignment else ""


def source_blocks(source, *, fields=False):
    """Use the layout parser's block rules without constructing inline glyph identities."""
    view = parser_view(source)
    parser = make_parser()
    if fields:
        install_fields(parser)
    tokens = parser.block.parse(located(view), parser, {}, [])
    lines = [0] + [index + 1 for index, ch in enumerate(view.text) if ch == "\n"]
    lines.append(len(view.text))
    blocks = []
    alignment, depth = None, 0
    scope = None
    for token in tokens:
        if token.type == "named_field_close" and token.level == 0 and scope is not None:
            alignment, depth = outer_alignment, outer_depth
            scope = None
            continue
        if token.level != (1 if scope is not None else 0) or token.map is None or token.nesting < 0:
            continue
        first, last = (lines[index] for index in token.map)
        if first == last:
            continue
        span = view.covering_span(first, last)
        if token.type == "named_field_open":
            inside_start, inside_end = lines[token.map[0] + 1], lines[token.map[1] - 1]
            scope = (view.covering_span(inside_start, inside_end) if inside_start < inside_end
                     else SourceSpan(span.end, span.end))
            blocks.append(SourceBlock(token.type, span, alignment, token.attrGet("field_id"), scope))
            outer_alignment, outer_depth = alignment, depth
            alignment, depth = None, 0
            continue
        if token.type == "paragraph_align_start":
            if depth:
                alignment.invalid = True
            else:
                alignment = AlignmentBlock(token.attrGet("mode") or "", span)
            depth += 1
        blocks.append(SourceBlock(token.type, span, alignment, scope=scope))
        if token.type == "paragraph_align_end" and depth:
            depth -= 1
            if depth == 0:
                alignment.closing = span
                alignment = None
    return blocks


def paragraph_selection(source, blocks, first, last):
    scope = next((block.field_content for block in blocks
                  if block.field_content and block.field_content.start <= first < block.field_content.end
                  and last <= block.field_content.end), None)
    picked = [block for block in blocks if block.scope == scope and (
        (block.span.start <= first < block.span.end or first == block.span.end == len(source)) if first == last
        else first < block.span.end and last > block.span.start
    )]
    paragraphs = [block for block in picked if block.kind == "paragraph_open"]
    if not paragraphs or any(
        block.kind not in {"paragraph_open", "paragraph_align_start", "paragraph_align_end"} for block in picked
    ):
        raise ValueError("将光标放在正文或字段段落内，或选中同一字段内的段落。")
    active = paragraphs[0].alignment
    if any(block.alignment is not active for block in picked):
        raise ValueError("选区跨越不同对齐区块，请分别应用。")
    if active and (active.invalid or not active.mode or active.closing is None):
        raise ValueError("请先修正此处的段落对齐指令。")
    start = paragraphs[0].span.start
    end = paragraphs[-1].span.end
    while end > start and source[end - 1] in "\r\n":
        end -= 1
    return ParagraphSelection(SourceSpan(start, end), active)



def apply_alignment(session, selection, mode):
    """Apply one undoable edit; copy identities for the untouched source between edits."""
    if mode and mode not in MODES:
        raise ValueError("无效的对齐方式。")
    if mode == selection.mode:
        return None
    source = session.source
    newline = "\r\n" if "\r\n" in source else "\r" if "\r" in source else "\n"
    a, b = selection.span.start, selection.span.end
    active = selection.alignment
    begin = f"{START}{{{mode}}}" if mode else ""
    edits = []
    if active:
        opening, closing = active.opening, active.closing
        prior = bool(source[opening.end:a].strip())
        following = bool(source[b:closing.start].strip())
        if prior:
            prefix = END + newline
            if begin:
                prefix += begin + newline
            edits.append((a, a, prefix))
        else:
            old_line = source[opening.start:opening.end]
            line_end = old_line[len(old_line.rstrip("\r\n")):]
            edits.append((opening.start, opening.end, begin + line_end if begin else ""))
        if following:
            suffix = newline + (END + newline if begin else "") + f"{START}{{{active.mode}}}"
            edits.append((b, b, suffix))
        elif not begin:
            edits.append((closing.start, closing.end, ""))
    else:
        edits.extend(((a, a, begin + newline), (b, b, newline + END)))

    edit_start, edit_end = edits[0][0], edits[-1][1]
    pieces, ids = [], []
    pos = edit_start
    for start, end, value in edits:
        pieces.extend((source[pos:start], value))
        ids.extend(session.atom_ids[pos:start])
        ids.extend(new_id() for _ in value)
        pos = end
    session.apply(edit_start, edit_end, "".join(pieces), inserted_ids=ids)
    new_start = a + sum(len(value) - (end - start) for start, end, value in edits if end <= a)
    return SourceSpan(new_start, new_start + b - a)
