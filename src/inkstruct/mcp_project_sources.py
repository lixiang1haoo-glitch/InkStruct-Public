"""Read local document material for the MCP project authoring tools."""

import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .document.editing import MAX_SCALARS


SOURCE_TYPES = {".md", ".markdown", ".txt", ".docx", ".pdf"}
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 64
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OFFICE_MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def literal_markdown(text):
    """Preserve visible plain text within an InkStruct Markdown document."""
    return re.sub(r"([!\"#$%&'()*+,./:;<=>?@\[\\\]^`_{|}~\x2d])", r"\\\1", text)


def word_paragraph(node):
    text = "".join(n.text or "" if n.tag == WORD + "t" else
                   "\n" if n.tag == WORD + "br" else "\t" if n.tag == WORD + "tab" else ""
                   for n in node.iter()).strip()
    # Keep the source's visible punctuation literal inside the generated Markdown.
    return literal_markdown(text)


def word_table(node):
    rows = [["<br>".join(filter(None, map(word_paragraph, cell.findall(WORD + "p"))))
             for cell in row.findall(WORD + "tc")] for row in node.findall(WORD + "tr")]
    if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
        return ""
    rule = ["---"] * len(rows[0])
    return "\n".join("| " + " | ".join(cell.replace("\n", "<br>") for cell in row) + " |"
                     for row in [rows[0], rule, *rows[1:]])


def read_word(path):
    try:
        with ZipFile(path) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > MAX_INPUT_BYTES:
                raise ValueError("Word 正文超过 MCP 导入上限。")
            root = ET.fromstring(archive.read(entry))
    except (BadZipFile, KeyError, ET.ParseError) as exc:
        raise ValueError("无法读取此 .docx 的正文。") from exc
    body = root.find(WORD + "body")
    if body is None:
        raise ValueError("Word 文件缺少正文。")
    unsupported = {
        WORD + "drawing": "内嵌图片或图形", WORD + "pict": "内嵌图片或图形",
        OFFICE_MATH + "oMath": "Word 公式", WORD + "footnoteReference": "脚注",
        WORD + "endnoteReference": "尾注", WORD + "sdt": "内容控件",
        WORD + "gridSpan": "合并单元格", WORD + "vMerge": "合并单元格",
        WORD + "numbering": "自动编号", WORD + "numPr": "自动编号",
    }
    omissions = {unsupported[n.tag] for n in body.iter() if n.tag in unsupported}
    blocks = []
    for node in body:
        if node.tag == WORD + "p":
            block = word_paragraph(node)
            style = node.find(f"{WORD}pPr/{WORD}pStyle")
            name = style.get(WORD + "val", "") if style is not None else ""
            heading = re.fullmatch(r"Heading([1-6])", name, flags=re.I)
            if heading and block:
                block = "#" * int(heading[1]) + " " + block
        elif node.tag == WORD + "tbl":
            block = word_table(node)
            if not block or any(n is not node for n in node.iter(WORD + "tbl")):
                omissions.add("复杂表格")
        else:
            continue
        if block:
            blocks.append(block)
    return "\n\n".join(blocks), sorted(omissions)


def read_pdf(path):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:
        raise ValueError("当前运行环境缺少 pypdf，无法提取 PDF 文字。") from exc
    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise ValueError("请提供已解锁的 PDF 副本。")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise ValueError("PDF 超过 64 页，请先提取所需的正文页。")
            parts = []
            no_text = []
            count = 0
            for number, page in enumerate(reader.pages, 1):
                text = (page.extract_text() or "").strip()
                if not text:
                    no_text.append(number)
                else:
                    count += len(text) + 2
                    if count > MAX_SCALARS:
                        raise ValueError("PDF 文字超过 100,000 字符，请拆分正文。")
                    parts.append(text)
    except PdfReadError as exc:
        raise ValueError("无法读取此 PDF 的文字层。") from exc
    return "\n\n".join(parts), no_text


def read_source(path):
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError("文稿文件超过 20 MiB，请先拆分所需材料。")
    suffix = path.suffix.lower()
    omissions = []
    no_text = []
    if suffix == ".docx":
        source, omissions = read_word(path)
    elif suffix == ".pdf":
        source, no_text = read_pdf(path)
    else:
        try:
            source = path.read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("文稿请保存为 UTF-8 编码。") from exc
    if len(source) > MAX_SCALARS:
        raise ValueError("文稿超过 100,000 字符，请先拆分正文。")
    mode = "markdown" if suffix in {".docx", ".md", ".markdown"} else "plain-text"
    data = {"status": "ok", "file": path.name, "content_mode": mode, "source": source,
            "unsupported_word_content": omissions, "pdf_pages_without_text": no_text}
    if no_text:
        data.update(status="needs_input", next_question="PDF 有页面缺少可读文字。能提供这些页的可搜索 PDF 或识别后的文字吗？")
    elif not source.strip():
        data.update(status="needs_input", next_question="文稿里没有可用文字。能提供正文，或说明希望我起草的内容吗？")
    elif omissions:
        data.update(status="needs_input", next_question="Word 有无法直接转换的内容。能提供这些内容的文字或图片素材，或者确认只采用可提取的部分吗？")
    if suffix == ".pdf":
        data["import_note"] = "提取 PDF 文字层的阅读顺序。复杂表格、公式和图片需要单独核对或提供素材。"
    return data
