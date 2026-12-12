"""Native entry points for capability-scoped extension invocations."""

from base64 import b64encode
from dataclasses import replace
from itertools import pairwise
from math import dist
from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets

from ..document.markdown import parse_markdown
from ..fonts.core import write_archive
from ..layout.blocks import body_blocks
from ..layout.flow_regions import body_regions
from .online_plugins import PluginRequest
from .plugin_catalog import PLUGIN_ERRORS
from .plugin_contract import HOOK_TITLES
from .plugin_results import checked, generated_font, layout_effect, output_file, panel_content, plain
from .plugin_runner import invoke
from .review import atomic_write, file_hash


DOCUMENT_HOOKS = {"layout.paginate", "layout.decorate", "document.import", "document.export", "ui.render"}


def small_file(path, limit):
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"此扩展输入最多接受 {limit // 1024} KiB。")
    return data


def document_payload(editor, hook):
    document = parse_markdown(editor.source_session, dialect=editor.flow.source_dialect,
                              field_blocks=editor.flow.named_fields)
    if hook == "layout.paginate":
        blocks = body_blocks(document, editor.flow, frame_breaks=bool(editor.flow.named_fields))
        return {"blocks": [{"id": block.node.node_id, "kind": block.node.kind,
                            "text": document.source[block.node.span.start:block.node.span.end][:800]}
                           for block in blocks if block.node.kind not in {"pagebreak", "framebreak"}]}
    if hook == "document.export":
        return {"source": document.source, "mode": editor.flow.content_mode}
    snapshot = editor.snapshot
    page = editor.page_picker.value() - 1
    if (not snapshot or not editor.canvas.isEnabled() or snapshot.revision != editor.revision
            or not 0 <= page < len(snapshot.pages)):
        raise ValueError("请先等待当前页的预览准备完成。")
    regions = body_regions(editor.flow, snapshot.page_profile, page, editor.style.stroke_width_mm)
    if not regions:
        raise ValueError("当前页没有可添加装饰的正文框。")
    x0, y0, x1, y1 = zip(*regions, strict=True)
    geometry = [{"id": f.fragment_id, "bounds_mm": f.selection_bounds}
                for f in snapshot.pages[page].fragments if f.ink_bounds is not None]
    return {"page": page, "bounds_mm": (min(x0), min(y0), max(x1), max(y1)),
            "regions_mm": regions, "ink": geometry}


class PluginWorkbench(QtCore.QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.library = host.plugin_library
        self.editor = host.editor
        self.task = None
        self.library.hook_requested.connect(self.start)
        self.mount(host.generator.menuBar().addMenu("插件"), {"generation.provider", "ui.render"})
        self.toolbar_button = QtWidgets.QToolButton(self.editor)
        self.toolbar_button.setText("插件")
        self.toolbar_button.setAccessibleName("排版插件")
        self.toolbar_button.setObjectName("document_plugin_menu")
        self.toolbar_button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        toolbar = self.editor.centralWidget().layout().itemAt(0).layout()
        toolbar.insertWidget(toolbar.indexOf(self.editor.export_button), self.toolbar_button)
        toolbar_menu = QtWidgets.QMenu(self.toolbar_button)
        self.toolbar_button.setMenu(toolbar_menu)
        self.mount(toolbar_menu, DOCUMENT_HOOKS)
        self.library.plugins_changed.connect(self.refresh_toolbar)
        self.refresh_toolbar()
        self.editor.editor.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.editor.editor.customContextMenuRequested.connect(self.source_menu)
        if panel := self.library.panel:
            panel.plugin_compute_actions = lambda menu: self.populate(
                menu, {"plotter.suggest", "plotter.start_at"})
            panel.plugin_commands.reload(panel.mounted_plugins)
            panel.refresh_buttons()

    def refresh_toolbar(self):
        self.toolbar_button.setVisible(any(DOCUMENT_HOOKS.intersection(plugin.hooks or {})
                                           for plugin in self.library.catalog.active()))

    def mount(self, menu, hooks):
        menu.aboutToShow.connect(lambda: self.refresh_menu(menu, hooks))
        self.refresh_menu(menu, hooks)

    def refresh_menu(self, menu, hooks):
        menu.clear()
        if not self.populate(menu, hooks):
            action = menu.addAction("此处暂无已启用的扩展")
            action.setEnabled(False)

    def populate(self, menu, hooks):
        possible = [(plugin, hook) for plugin in self.library.catalog.active()
                    for hook in plugin.hooks or {} if hook in hooks]
        for plugin, hook in possible:
            action = menu.addAction(f"{plugin.name} · {HOOK_TITLES[hook]}…")
            action.triggered.connect(lambda checked=False, p=plugin, h=hook: self.start(p, h))
        return bool(possible)

    def source_menu(self, point):
        control = self.editor.editor
        menu = control.createStandardContextMenu()
        plugins = menu.addMenu("插件")
        if not self.populate(plugins, DOCUMENT_HOOKS - {"ui.render"}):
            plugins.menuAction().setVisible(False)
        menu.exec(control.mapToGlobal(point))
        menu.deleteLater()

    def input_for(self, hook):
        if hook in {"document.import", "generation.provider"}:
            if hook == "document.import":
                path, _ = QtWidgets.QFileDialog.getOpenFileName(self.host, "选择要交给插件的文件")
                if not path:
                    return None
                return {"name": Path(path).name, "base64": b64encode(small_file(path, 640 << 10)).decode("ascii")}
            characters, accepted = QtWidgets.QInputDialog.getText(self.host, "生成字形", "输入要生成的字符")
            if not accepted:
                return None
            characters = "".join(dict.fromkeys(char for char in characters if not char.isspace()))
            if not 1 <= len(characters) <= 512:
                raise ValueError("请输入 1–512 个不同的字符。")
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self.host, "选择笔迹样本（无需样本时点取消）", "", "笔迹数据 (*.json *.jsonl);;所有文件 (*)")
            samples = (small_file(path, 640 << 10).decode("utf-8-sig") if path else "")
            return {"characters": characters, "samples": samples}
        if hook in {"plotter.suggest", "plotter.start_at"}:
            panel = self.library.panel
            if not panel or not panel.job or not panel.paper_page or not panel.profile or panel.busy:
                raise ValueError("请先在写字机面板准备本页作业。")
            payload = {"page": panel.job.index, "stroke_count": len(panel.job.strokes),
                       "feed_mm_min": panel.motion_feed, "z_feed_mm_min": panel.profile.job_z_feed,
                       "maximum_feed_mm_min": panel.xy_feed_limit}
            paper = panel.paper_page
            payload["drawn_mm"] = sum(dist(start, end) for stroke in paper.strokes
                                      for start, end in pairwise(stroke.points))
            payload["execution_order"] = "original" if panel.original_order.isChecked() else "optimized"
            if hook == "plotter.start_at":
                payload["completed_strokes"] = panel.done
                payload["stroke_ids"] = [stroke.name for stroke in panel.job.strokes[:4096]]
            return payload
        if hook == "ui.render":
            return {}
        return document_payload(self.editor, hook)

    def token(self, hook):
        if hook.startswith("plotter."):
            panel = self.library.panel
            return (id(panel.job), id(panel.paper_page), id(panel.snapshot), panel.page_list.currentRow(),
                    panel.page_orientation, panel.registration, panel.connection_id, panel.profile,
                    panel.motion_feed, panel.done, panel.uncertain, panel.pen_raised,
                    panel.current_page_ready(), panel.plugin_commands.generation)
        return (self.editor.source_session.document_id, self.editor.revision, self.editor.flow,
                self.editor.page_picker.value() if hook == "layout.decorate" else None,
                id(self.editor.snapshot) if hook == "layout.decorate" else None)

    def enabled(self, plugin):
        self.library.catalog.refresh()
        return plugin in self.library.catalog.active()

    def start(self, plugin, hook):
        if self.task or self.library.writing:
            return
        try:
            if not self.enabled(plugin):
                raise ValueError("插件已停用或版本已变化，请重新选择。")
            payload = self.input_for(hook)
            if payload is None:
                return
            options = self.library.catalog.options_for(plugin)
            token = self.token(hook)
        except PLUGIN_ERRORS as error:
            self.error(error)
            return
        cancel = Event()
        self.progress = QtWidgets.QProgressDialog("正在运行 " + plugin.name, "取消", 0, 0, self.host)
        self.progress.setWindowTitle(HOOK_TITLES[hook])
        self.progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        self.progress.canceled.connect(cancel.set)
        self.progress.show()
        self.pending = (plugin, hook, payload, token, cancel)
        self.task = PluginRequest(lambda: invoke(plugin, hook, payload, options, cancelled=cancel.is_set))
        self.task.result.finished.connect(self.finish, QtCore.Qt.ConnectionType.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self.task)

    @QtCore.Slot(object, str)
    def finish(self, value, error):
        plugin, hook, payload, token, cancel = self.pending
        self.pending = self.task = None
        self.progress.reset()
        self.progress.deleteLater()
        if cancel.is_set():
            return
        try:
            if error:
                raise ValueError(error)
            output, evidence = value

            def current():
                if (not self.enabled(plugin) or self.library.writing or
                        (hook not in {"generation.provider", "ui.render"} and token != self.token(hook))):
                    raise ValueError("文档或作业已变化，请重新运行扩展。")

            current()
            self.present(plugin, hook, payload, output, evidence, current)
        except (*PLUGIN_ERRORS, ArithmeticError) as failure:
            self.error(failure)

    def present(self, plugin, hook, payload, output, evidence, current):
        if hook == "generation.provider":
            records, members, manifest = generated_font(plugin, payload, output, evidence)
            missing = set(payload["characters"]) - {record["character"] for record in records}
            summary = f"{len(records)} 份候选" + (f"\n未返回 {len(missing)} 个字符" if missing else "")
            if self.review(plugin, hook, summary, glyphs=output["candidates"][:12]):
                name, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self.host, "保存插件字体", f"{plugin.plugin_id}.inkfont", "InkStruct 字体 (*.inkfont)")
                if name:
                    current()
                    write_archive(Path(name).with_suffix(".inkfont"), members, manifest)
        elif hook in {"layout.paginate", "layout.decorate"}:
            effect = layout_effect(plugin, hook, payload, output, evidence)
            if effect.strokes:
                summary = f"第 {effect.page + 1} 页 · 新增 {len(effect.strokes)} 笔"
            else:
                by_id = {block["id"]: block["text"] for block in payload["blocks"]}
                sections = [*(f"在此段前换页：{by_id[key][:60]}" for key in effect.page_break_before),
                            *(f"与下一段连排：{by_id[key][:60]}" for key in effect.keep_with_next)]
                summary = "\n".join(sections)
            if not summary:
                raise ValueError("插件没有提出排版改动。")
            if self.review(plugin, hook, summary, decoration=effect.strokes, payload=payload):
                current()
                editor = self.editor
                retained = tuple(v for v in editor.flow.plugin_effects
                                 if (v.owner != effect.owner or v.page != effect.page))
                editor.apply_document_edit((), target_flow=replace(editor.flow, plugin_effects=(*retained, effect)))
                self.host.show_document()
        elif hook == "document.import":
            checked(output, ("markdown",))
            source = plain(output["markdown"], 500_000)
            if self.review(plugin, hook, source, apply_label="追加到当前文档"):
                current()
                at = len(self.editor.source_session.source)
                self.editor.apply_document_edit(((at, at, ("\n\n" if at else "") + source),))
                self.host.show_document()
        elif hook == "document.export":
            extension, raw = output_file(output)
            if self.review(plugin, hook, f"文件格式  .{extension}\n大小  {len(raw):,} 字节", apply_label="另存为…"):
                name, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self.host, "保存插件输出", f"文档.{extension}", f"插件输出 (*.{extension})")
                if name:
                    current()
                    path = Path(name).with_suffix("." + extension)
                    atomic_write(path, raw, file_hash(path))
        elif hook == "ui.render":
            current()
            self.show_view(plugin, output)
        else:
            self.plotter(plugin, hook, payload, output, current)

    def plotter(self, plugin, hook, payload, output, current):
        panel = self.library.panel
        if hook == "plotter.start_at":
            checked(output, ("first_stroke",))
            start = output["first_stroke"]
            if type(start) is not int or not 1 <= start <= payload["stroke_count"]:
                raise ValueError("插件返回的起笔序号不在本页作业中。")
            if self.review(plugin, hook, f"请核对纸面。将跳过前 {start - 1} 笔，从第 {start} 笔开始。",
                           apply_label="确认起笔位置"):
                current()
                retained = bool(getattr(panel.worker, "retained_port", None))
                reason, _ = panel.write_blocker(retained, panel.candidate is not None, panel.current_page_ready())
                if reason or panel.outdated_progress:
                    raise ValueError(reason or "本页有旧版续写记录，请先在写字机面板核对。")
                panel.start_writing(manual_start=start - 1, proposal_blocker=current)
            return
        checked(output, optional=("feed_mm_min", "z_feed_mm_min"))
        xy = output.get("feed_mm_min", payload["feed_mm_min"])
        z = output.get("z_feed_mm_min", payload["z_feed_mm_min"])
        if (not output or type(xy) is not int or not 60 <= xy <= payload["maximum_feed_mm_min"]
                or type(z) is not int or not 60 <= z <= payload["z_feed_mm_min"]):
            raise ValueError("插件进给建议超过设备允许范围。Z 轴建议只能保持或降低当前进给。")
        if self.review(plugin, hook, f"仅应用于当前页下一次正式书写\nXY {xy} mm/min · Z {z} mm/min",
                       apply_label="用于下一次书写"):
            current()
            panel.set_plugin_feed(xy, z)

    def review(self, plugin, hook, summary, *, glyphs=(), decoration=(), payload=None, apply_label="应用"):
        dialog = QtWidgets.QDialog(self.host)
        dialog.setWindowTitle(f"{plugin.name} · {HOOK_TITLES[hook]}")
        dialog.resize(640, 460)
        layout = QtWidgets.QVBoxLayout(dialog)
        text = QtWidgets.QPlainTextEdit(summary)
        text.setReadOnly(True)
        layout.addWidget(text, 1)
        if glyphs or decoration:
            scene = QtWidgets.QGraphicsScene(dialog)
            if decoration:
                for x0, y0, x1, y1 in payload["regions_mm"]:
                    scene.addRect(x0, y0, x1-x0, y1-y0, QtGui.QPen(QtGui.QColor("#8090a0"), .4))
                for item in payload["ink"][:1000]:
                    a, b, c, d = item["bounds_mm"]
                    scene.addRect(a, b, c-a, d-b, QtGui.QPen(QtGui.QColor("#8090a0"), .15))
                self.add_lines(scene, decoration, 0, QtGui.QPen(QtGui.QColor("#137cc5"), .45))
            else:
                for index, item in enumerate(glyphs):
                    self.add_lines(scene, item["strokes"], index * 1.3, QtGui.QPen(QtGui.QColor("#137cc5"), .035))
            preview = QtWidgets.QGraphicsView(scene, dialog)
            layout.addWidget(preview, 3)
            QtCore.QTimer.singleShot(0, lambda: preview.fitInView(scene.itemsBoundingRect(),
                                                                QtCore.Qt.AspectRatioMode.KeepAspectRatio))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(apply_label, QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    @staticmethod
    def add_lines(scene, strokes, offset, pen):
        for points in strokes:
            x, y = points[0]
            path = QtGui.QPainterPath(QtCore.QPointF(x + offset, y))
            if len(points) == 1:
                path.lineTo(x + offset + pen.widthF(), y)
            for x, y in points[1:]:
                path.lineTo(x + offset, y)
            scene.addPath(path, pen)

    def show_view(self, plugin, output):
        title, lines, drawing = panel_content(output)
        name = "plugin_view_" + plugin.plugin_id
        if existing := self.host.findChild(QtWidgets.QDockWidget, name):
            self.host.removeDockWidget(existing)
            existing.deleteLater()
        dock = QtWidgets.QDockWidget(title, self.host)
        dock.setObjectName(name)
        dock.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        content = QtWidgets.QWidget(dock)
        layout = QtWidgets.QVBoxLayout(content)
        if lines:
            text = QtWidgets.QPlainTextEdit(lines, content)
            text.setReadOnly(True)
            layout.addWidget(text)
        if drawing:
            (width, height), paths = drawing
            scene = QtWidgets.QGraphicsScene(0, 0, width, height, content)
            color = dock.palette().color(QtGui.QPalette.ColorRole.Text)
            pen = QtGui.QPen(color, max(width, height) / 300)
            self.add_lines(scene, paths, 0, pen)
            view = QtWidgets.QGraphicsView(scene, content)
            view.setMinimumSize(210, 180)
            layout.addWidget(view, 1)
            QtCore.QTimer.singleShot(0, lambda: view.fitInView(scene.sceneRect(),
                                                             QtCore.Qt.AspectRatioMode.KeepAspectRatio))
        dock.setWidget(content)
        self.host.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.show()

    def error(self, error):
        QtWidgets.QMessageBox.warning(self.host, "插件无法完成操作", str(error))
