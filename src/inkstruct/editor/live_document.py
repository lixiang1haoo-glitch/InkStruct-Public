"""Share one open document with the local InkStruct MCP client."""

from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from PySide6 import QtWidgets

from ..assistant_settings import WORKSPACE_KEY
from ..document.markdown import parse_markdown
from ..document.schema import digest
from ..document.source import utf16_to_scalar
from ..global_defaults import GlobalDefaultsStore
from ..mcp_live_transport import LiveDocumentServer, NOT_SHARED
from ..mcp_project_review import (
    document_nodes, find_node, preview_page, project_structure, remap_overrides,
    replacement_ranges, table_override,
)
from ..mcp_templates import image_result


def node_text(document, node):
    return document.source[node.span.start:node.span.end]


def table_target(document, node, flow):
    return digest([node_text(document, node), asdict(flow.table_for(node.node_id))])


def template_target(flow):
    template = flow.template
    return {"name": template.name if template else "页面设置",
            "expected_target": digest([asdict(template) if template else None,
                                       [asdict(binding) for binding in flow.template_bindings]])}


def table_updates(flow, document, nodes, request):
    overrides = dict(flow.table_overrides)
    used = set()
    for options in request:
        node = find_node(nodes, options["node_id"], "table")
        if node.node_id in used:
            raise ValueError("每张表格只提交一组调整。")
        used.add(node.node_id)
        if options["expected_target"] != table_target(document, node, flow):
            raise ValueError("目标表格的内容或参数已变动，请重新检查这张表。")
        style = flow.table_for(node.node_id)
        updated = table_override(style, options)
        if updated != style:
            overrides[node.node_id] = updated
    return tuple(overrides.items())


class LiveDocument:
    def __init__(self, editor, button):
        self.editor, self.button = editor, button
        self.server = LiveDocumentServer(editor, self.dispatch)
        self.session = self.workspace = self.share_id = None
        self.button.setToolTip("允许本机 AI 客户端读取和编辑这份文档")
        self.button.clicked.connect(self.toggle)

    @staticmethod
    def configured_workspace():
        value = GlobalDefaultsStore.make_settings().value(WORKSPACE_KEY, "", str)
        return Path(value).resolve() if value else None

    def toggle(self):
        w = self.editor
        if self.session is not None:
            self.stop()
            return
        if w.legacy_review:
            w.status.setText("请先将校对记录另存为 .inkdoc，再开启文档协作。")
            return
        workspace = self.configured_workspace()
        if workspace is None or not workspace.is_dir():
            from ..settings_dialog import open_settings

            open_settings(w, category="assistant")
            return
        box = QtWidgets.QMessageBox(w)
        box.setWindowTitle("与 AI 协作")
        box.setText("允许本机 AI 客户端读取和修改这份打开的文档？")
        box.setInformativeText("这包括未保存的内容。应用内可以撤销改动。关闭文档或点击「结束 AI 协作」即可收回访问。")
        allow = box.addButton("允许协作", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("取消", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        session = w.source_session
        box.exec()
        if box.clickedButton() is not allow or w.source_session is not session:
            return
        try:
            self.server.start(workspace)
        except (ValueError, OSError) as error:
            w.status.setText(str(error))
            return
        self.session, self.workspace, self.share_id = session, workspace, uuid4().hex
        self.button.setText("结束 AI 协作")
        self.button.setToolTip("当前文档正在与本机 AI 客户端协作")
        w.status.setText("AI 可以读取和编辑此文档。可在客户端告诉 AI 要改哪里。")

    def stop(self):
        if self.session is None:
            return
        self.server.stop()
        self.session = self.workspace = self.share_id = None
        self.button.setText("与 AI 协作…")
        self.button.setToolTip("允许本机 AI 客户端读取和编辑这份文档")

    def dispatch(self, tool, arguments):
        from ..mcp_server import LIVE_TOOLS, validate

        w = self.editor
        validate(arguments, LIVE_TOOLS[tool]["inputSchema"], "arguments")
        if self.session is not w.source_session or self.workspace != self.configured_workspace():
            return NOT_SHARED, ()
        if w.editor.composing or w.source_error:
            return {"status": "editor_busy", "message": "请先完成输入法输入或处理编辑器中的源码提示。"}, ()
        if w.project_open.worker is not None or QtWidgets.QApplication.activeModalWidget():
            return {"status": "editor_busy", "message": "请先完成 InkStruct 中正在进行的文件操作或对话框。"}, ()
        if tool == "inspect_open_document":
            return self.inspect(**arguments)
        if arguments["document_id"] != self.share_id:
            return {"status": "document_changed", "message": "共享文档已变动，请重新读取并核对任务对象。"}, ()
        return self.edit(**arguments), ()

    def inspect(self, start_line=1, preview_page_number=None):
        w = self.editor
        snapshot = w.snapshot
        document = w.markdown_document
        response = {"document_id": self.share_id,
                    "title": Path(w.session_path).name if w.session_path else "未命名文档",
                    "unsaved": not w.session_path or w.dirty, "mode": w.mode,
                    "preview_ready": False}
        if (not snapshot or snapshot.revision != w.revision or not document
                or document.source != w.source_session.source):
            return {**response, "status": "preview_pending", "message": w.status.text()}, ()
        structure = project_structure(document, w.flow, snapshot, start_line)
        nodes = document_nodes(document)
        for block in structure["blocks"]:
            if "table" in block:
                block["table"]["expected_target"] = table_target(document, nodes[block["node_id"]], w.flow)
        cursor = w.editor.textCursor()
        offsets = w.buffer.boundaries()
        left = offsets[utf16_to_scalar(w.buffer.display, cursor.selectionStart())]
        right = offsets[utf16_to_scalar(w.buffer.display, cursor.selectionEnd())]
        selected = [block["node_id"] for block in structure["blocks"] if
                    nodes[block["node_id"]].span.start <= left < nodes[block["node_id"]].span.end]
        issues = [{"code": issue.code, "message": issue.message, "line": document.source.count("\n", 0, issue.span.start) + 1}
                  for issue in snapshot.diagnostics[:40]]
        response.update(structure, status="inspected", preview_ready=True, pages=len(snapshot.pages),
                        issues=issues, selected_text=document.source[left:right][:800], cursor_blocks=selected,
                        template=template_target(w.flow))
        if preview_page_number is None:
            return response, ()
        if not 1 <= preview_page_number <= len(snapshot.pages):
            raise ValueError("请指定预览中的页码。")
        with preview_page(snapshot, preview_page_number - 1) as image:
            return {**response, "preview_page": preview_page_number}, (image_result(image),)

    def edit(self, document_id, replacements=(), tables=(), append_text=None, template=None):
        w = self.editor
        before = w.flow
        session = w.source_session
        document = parse_markdown(session, dialect=before.source_dialect, field_blocks=before.named_fields)
        nodes = document_nodes(document)
        if template is not None:
            if replacements or tables or append_text:
                raise ValueError("请单独提交更换模板，以便复核新页面。")
            return self.change_template(document_id, before, document, template)
        try:
            changes = replacement_ranges(document, nodes, replacements)
            styles = table_updates(before, document, nodes, tables)
        except ValueError as error:
            return {"status": "check_target", "message": str(error), "document_id": document_id}
        changes = [(start, end, text) for start, end, text in changes if session.source[start:end] != text]
        if append_text:
            if changes and changes[-1][1] == len(session.source):
                raise ValueError("末尾替换和追加请分开提交。")
            changes.append((len(session.source), len(session.source), append_text))
        if not changes and styles == before.table_overrides:
            return {"status": "unchanged", "document_id": document_id}
        # Resolve all ranges before recording the undo step. Keep the existing
        # source and notation intact for layout-only edits.
        w.apply_document_edit(changes, table_overrides=styles)
        return {"status": "applied", "document_id": document_id, "text_changes": len(changes),
                "tables": len(tables), "undo_steps": 1, "preview_ready": False,
                "message": "已修改打开的文档。预览正在更新，可在 InkStruct 撤销。"}

    def change_template(self, document_id, flow, document, options):
        from ..document.template_authoring import read_template
        from ..mcp_server import Workspace
        from .resource_apply import template_replacement

        current = template_target(flow)
        if options["expected_target"] != current["expected_target"]:
            return {"status": "check_target", "message": "当前模板已变动，请重新检查模板。"}
        target = read_template(Workspace(self.workspace).input(options["file"], {".json"}))
        updated, invalid = template_replacement(flow, target, document)
        if invalid:
            return {"status": "template_incompatible", "fields_or_bindings": list(invalid),
                    "message": "新模板缺少已有填写区或绑定，请先核对这些项目。"}
        if updated == flow:
            return {"status": "unchanged", "document_id": document_id}
        self.editor.apply_document_edit((), target_flow=updated)
        return {"status": "applied", "document_id": document_id, "undo_steps": 1, "preview_ready": False,
                "message": f"已将「{current['name']}」换成「{target.name}」。预览正在更新，可在 InkStruct 撤销。"}
