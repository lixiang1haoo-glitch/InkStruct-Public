"""Read mapped spreadsheet records and fill a native template one row at a time."""

import csv
from datetime import date, datetime, time
from itertools import islice
import json
import re
from zipfile import ZipFile

from .document.package import save_package
from .document.schema import StyleProfile
from .document.styles import FlowStyle
from .document.template_authoring import read_template
from .mcp_documents import compose_project, layout_report, project_font, source_and_fields
from .mcp_project_review import preview_page
from .mcp_project_sources import literal_markdown
from .mcp_templates import image_result


MAX_ROWS = 500
MAX_COLS = 64
MAX_FILE_BYTES = 16 * 1024 * 1024


def excel_value(cell):
    value = cell.value
    if cell.data_type in {"f", "e"}:
        return "", "公式或错误值。请将该单元格另存为已确认的值"
    if value is None:
        return "", None
    if isinstance(value, datetime) and value.time() == time():
        return value.date().isoformat(), None
    if isinstance(value, (date, datetime, time)):
        return value.isoformat(), None
    if not isinstance(value, bool) and isinstance(value, (int, float)):
        fmt = cell.number_format
        if isinstance(value, int) and re.fullmatch(r"0{2,20}", fmt):
            return f"{value:0{len(fmt)}d}", None
        if re.fullmatch(r"0\.0{1,15}", fmt):
            return f"{value:.{len(fmt) - 2}f}", None
    return str(value), None


def read_batch(path, sheet):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("数据表超过 16 MiB。")
    if path.suffix.lower() == ".csv":
        if sheet:
            raise ValueError("CSV 没有工作表。")
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = [[(v, None) for v in row] for row in islice(csv.reader(stream, strict=True), MAX_ROWS + 2)]
        except (csv.Error, UnicodeError) as exc:
            raise ValueError("无法读取 CSV，请检查 UTF-8 编码与分隔符。") from exc
        return rows, []
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    with ZipFile(path) as archive:
        if sum(member.file_size for member in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError("Excel 解压后超过 64 MiB。")
    try:
        book = load_workbook(path, read_only=True, keep_links=False)
        try:
            names = book.sheetnames
            if not sheet and len(names) != 1:
                return None, names
            if sheet and sheet not in names:
                raise ValueError("找不到指定的工作表。")
            table = book[sheet or names[0]]
            if (table.max_row or 0) > MAX_ROWS + 1 or (table.max_column or 0) > MAX_COLS:
                raise ValueError("最多读取 500 个数据行和 64 列。")
            rows = [[excel_value(cell) for cell in row] for row in
                    islice(table.iter_rows(), MAX_ROWS + 2)]
            return rows, names
        finally:
            book.close()
    except (InvalidFileException, KeyError) as exc:
        raise ValueError("无法读取此 Excel 文件。") from exc


def batch_fill_projects(workspace, data_file, template, action="inspect", mapping=(),
                        output=None, sheet=None, row=None, font=None):
    base = read_template(workspace.input(template, {".json"}))
    fields = {field.field_id: field for field in getattr(base, "fields", ())}
    if not fields:
        raise ValueError("批量填表需要声明了命名字段的模板。")
    rows, sheets = read_batch(workspace.input(data_file, {".csv", ".xlsx"}), sheet)
    if rows is None:
        return {"status": "needs_input", "sheets": sheets, "next_question": "要使用哪个工作表？"}, ()
    if not rows or len(rows) > MAX_ROWS + 1 or any(len(record) > MAX_COLS for record in rows):
        raise ValueError("数据表须有表头，最多 500 个数据行和 64 列。")
    header = [value.strip() for value, _ in rows[0]]
    while header and not header[-1]:
        header.pop()
    if not header or any(not label for label in header) or len(set(header)) != len(header):
        raise ValueError("表头列名须非空且各不相同。")
    records = [(number, record) for number, record in enumerate(rows[1:], 2)
               if any(value or issue for value, issue in record)]
    if any(any(value or issue for value, issue in record[len(header):]) for _, record in records):
        raise ValueError("存在没有列名的数据列。")
    if not records:
        raise ValueError("数据表没有可填的内容行。")
    details = {"columns": header, "record_count": len(records), "sheets": sheets,
               "template_fields": [{"id": f.field_id, "label": f.label, "required": f.required}
                                   for f in fields.values()]}
    if action == "inspect":
        details["sample"] = [{"row": n, "values": [v[:120] for v, _ in rec[:len(header)]]}
                             for n, rec in records[:3]]
        return {"status": "inspected", **details}, ()
    indices = {item["field_id"]: header.index(item["column"]) for item in mapping if item["column"] in header}
    if not indices or len(indices) != len(mapping) or not indices.keys() <= fields.keys():
        raise ValueError("请用表头列名与模板字段 ID 建立映射，每个字段只能指定一次。")
    if missing := [f.label for f in fields.values() if f.required and f.field_id not in indices]:
        return {"status": "needs_input", "missing_fields": missing,
                "next_question": "哪些数据列对应尚未映射的必填字段？"}, ()
    font_package = project_font(workspace, font)
    if font_package is None:
        return {"status": "needs_input", "next_question": "能提供本次填表使用的 .inkfont 吗？"}, ()
    if action == "preview":
        selected = next((item for item in records if item[0] == row), records[0] if row is None else None)
        if not selected:
            raise ValueError("预览行不存在，请按表格行号选择。")
        records = [selected]
    elif row is not None:
        raise ValueError("单行参数仅用于预览。")
    directory = workspace.output(output) if action == "create" and output else None
    if action == "create" and not directory:
        raise ValueError("批量生成需要一个全新的输出目录。")
    if directory:
        directory.mkdir()
    profile = StyleProfile()
    flow = FlowStyle(template=base)
    reports, attachments = [], []
    for number, record in records:
        values, bad = [], []
        for identifier, index in indices.items():
            value, issue = record[index] if index < len(record) else ("", None)
            if issue or not value.strip():
                bad.append({"field": identifier, "column": header[index], "message": issue or "缺值"})
                continue
            content = value if fields[identifier].value_type in {"number", "date"} else literal_markdown(value)
            values.append({"id": identifier, "markdown": content})
        if bad:
            reports.append({"row": number, "status": "blocked", "input_issues": bad})
            continue
        try:
            raw = source_and_fields("", values, base, "markdown")
            session, fitted, doc, resolver, snapshot, issues = compose_project(
                raw, flow, base.page, profile, workspace.root, font_package)
            report = {"row": number, **layout_report(doc, snapshot, resolver, issues)}
            if not snapshot.exportable or issues:
                report["status"] = "blocked"
            elif directory:
                destination = directory / f"row-{number:03d}.inkdoc"
                report["project_sha256"] = save_package(destination, session, resolver, base.page, profile, flow=fitted)
                report.update(status="project_created", project=str(destination))
            else:
                report["status"] = "previewed"
            if not directory and snapshot.pages:
                with preview_page(snapshot, 0) as image:
                    attachments.append(image_result(image))
            reports.append(report)
        except (ValueError, OSError) as exc:
            reports.append({"row": number, "status": "blocked", "message": str(exc)})
    blocked = sum(result["status"] == "blocked" for result in reports)
    result = {"status": ("batch_complete" if directory else "previewed") if not blocked
              else "batch_incomplete" if directory else "blocked", **details, "rows": reports, "blocked_rows": blocked}
    if directory:
        result["output"] = str(directory)
        (directory / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result, attachments
