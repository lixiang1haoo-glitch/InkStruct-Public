"""Reusable-template catalog and selectors, separate from document and defaults."""

import json
import re
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..document.flow_template import FlowTemplate
from ..document.template_authoring import read_template, template_json
from .template_viewport import FitSvgPreview


def catalog_settings():
    return QtCore.QSettings(
        QtCore.QSettings.defaultFormat(), QtCore.QSettings.UserScope, "InkStruct", "TemplateCatalog"
    )


def catalog_paths():
    settings = catalog_settings()
    try:
        value = json.loads(settings.value("recent_paths", "[]", str))
        if not isinstance(value, list):
            return []
        return [Path(p) for p in value[:40] if isinstance(p, str)]
    except (ValueError, TypeError):
        return []


def remember_template(path):
    path = Path(path).absolute()
    paths = [path, *(p for p in catalog_paths() if p != path)]
    catalog_settings().setValue("recent_paths", json.dumps([str(p) for p in paths[:40]]))


def description(template):
    if template is None:
        return "普通页面 · 连续正文自动分页"
    kind = getattr(template, "kind", "legacy")
    return f"{template.name}\n{template.width_mm:g} × {template.height_mm:g} mm · " + (
        "简单模板"
        if kind == "simple"
        else f"自定义模板 · {len(template.start_pages)} 起始 / {len(template.loop_pages)} 循环页 · {len(template.fields)} 字段"
        if kind == "custom"
        else "旧版模板 · 保留原协议与绑定"
    )


def save_reusable_template(editor, path, template):
    from ..document.template_revision import version_template
    from ..resource_catalog import TemplateStore, workspace_for

    versioned = version_template(template)
    raw = template_json(versioned)
    from ..document.template_authoring import parse_template
    parse_template(raw)
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(raw)
    TemplateStore(workspace_for(editor) / 'templates').add(path)
    remember_template(path)

def export_template_json(parent, template):
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent, '导出 JSON', template.name + '.json', '模板 (*.json)'
    )
    if path:
        with Path(path).open('x', encoding='utf-8') as stream:
            stream.write(template_json(template))


def template_filename(name):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip().rstrip('. ')
    if stem.lower().endswith('.json'):
        stem = stem[:-5].rstrip('. ')
    if re.match(r'^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\.|$)', stem, re.I):
        stem = '_' + stem
    return (stem or '模板') + '.json'


def copy_template_as(parent, editor, template):
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent, '另存为新模板', template_filename(template.name), '模板 (*.json)'
    )
    if path:
        save_reusable_template(editor, path, template)
    return path


def save_external_template(path, original, candidate):
    from ..document.template_authoring import parse_template
    from ..document.template_revision import version_template

    path = Path(path)
    if path.is_symlink():
        raise ValueError('不能覆盖符号链接指向的模板，请另存为新模板。')
    raw = template_json(version_template(candidate, parent=original))
    parse_template(raw)
    data = raw.encode('utf-8')
    save = QtCore.QSaveFile(str(path))
    if not save.open(QtCore.QIODevice.WriteOnly):
        raise OSError(save.errorString())
    try:
        if save.write(data) != len(data):
            raise OSError(save.errorString())
        if read_template(path) != original:
            raise ValueError('原模板文件已改变，请重新打开后编辑，或另存为新模板。')
        if not save.commit():
            raise OSError(save.errorString())
    finally:
        if save.isOpen():
            save.cancelWriting()


def template_search(placeholder):
    search = QtWidgets.QLineEdit()
    search.setPlaceholderText(placeholder)
    search.setAccessibleName('搜索模板')
    search.setClearButtonEnabled(True)
    return search


def managed_label(entry):
    return f'{entry["name"]}\n库内 · 修订 {entry.get("revision", {}).get("number", 1)}'


def template_list(name):
    listing = QtWidgets.QListWidget()
    listing.setAccessibleName(name)
    listing.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    listing.setTextElideMode(QtCore.Qt.ElideMiddle)
    listing.setStyleSheet("QListWidget::item { padding: 7px 8px; }")
    return listing


class TemplatePicker(QtWidgets.QDialog):
    def __init__(self, template=None, parent=None, *, default=False):
        super().__init__(parent)
        self.template = template
        self.setWindowTitle("选择新文档默认模板" if default else "更换当前文档模板")
        self.resize(780, 540)
        col = QtWidgets.QVBoxLayout(self)
        col.setContentsMargins(16, 16, 16, 16)
        col.setSpacing(12)
        self.summary = QtWidgets.QLabel(description(template))
        self.summary.setProperty("inkRole", "panelTitle")
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setWordWrap(True)
        col.addWidget(self.summary)
        self.page_meta = QtWidgets.QLabel()
        self.page_meta.setProperty("inkRole", "hint")
        self.page_meta.setTextFormat(QtCore.Qt.PlainText)
        self.page_meta.setWordWrap(True)
        col.addWidget(self.page_meta)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(8)
        self.search = template_search("搜索模板名称、修订或来源文件")
        left.addWidget(self.search)
        self.list = template_list("可选模板")
        self.list.setMinimumHeight(80)
        self.list.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        self.list.addItem("保留当前选择\n" + description(template).splitlines()[0])
        from ..global_defaults import GlobalDefaultsStore
        try:
            ordinary = GlobalDefaultsStore().ordinary_template()
        except (ValueError, TypeError, OSError):
            ordinary = FlowTemplate.ordinary()
        self.options = [template, ordinary]
        self.list.addItem("普通页面\n内置简单模板")
        from ..resource_catalog import TemplateStore, workspace_for
        self.store = TemplateStore(workspace_for(parent) / 'templates')
        try:
            for entry in self.store.entries():
                if not entry['archived']:
                    self.options.append(entry)
                    self.list.addItem(managed_label(entry))
        except (OSError, ValueError):
            self.list.addItem('模板库索引异常，请到模板库查看')
            self.options.append({'unavailable': True})
        for path in catalog_paths():
            self.options.append(path)
            self.list.addItem(path.stem + '\n最近文件' + (' · 文件已移动' if not path.exists() else ''))
        for i, option in enumerate(self.options):
            item = self.list.item(i)
            source = option.get('source', '') if isinstance(option, dict) else str(option) if isinstance(option, Path) else ''
            item.setToolTip((item.text() + '\n' + source).rstrip())
        self.list.setCurrentRow(0)
        self.list.currentRowChanged.connect(self.select)
        self.search.textChanged.connect(self.filter)
        left.addWidget(self.list, 1)
        self.import_button = QtWidgets.QPushButton("从文件导入…")
        self.import_button.setAutoDefault(False)
        self.import_button.clicked.connect(self.load)
        left.addWidget(self.import_button, 0, QtCore.Qt.AlignLeft)
        row.addLayout(left, 5)
        self.preview = FitSvgPreview()
        self.preview.setProperty("inkRole", "previewSurface")
        pane = QtWidgets.QWidget()
        right = QtWidgets.QVBoxLayout(pane)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)
        self.layout_picker = QtWidgets.QComboBox()
        self.layout_picker.setAccessibleName("预览版式")
        self.layout_picker.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.layout_picker.currentIndexChanged.connect(self.render_layout)
        right.addWidget(self.layout_picker)
        right.addWidget(self.preview, 1)
        row.addWidget(pane, 6)
        col.addLayout(row, 1)
        note = QtWidgets.QLabel(
            "模板副本随文档保存；更换保留正文、排版样式、资源和冻结选样。"
            if not default
            else "只设置以后新建文档使用的默认模板，不修改当前文档。"
        )
        note.setWordWrap(True)
        note.setProperty("inkRole", "hint")
        col.addWidget(note)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setProperty("inkTone", "danger")
        self.error.setWordWrap(True)
        col.addWidget(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        confirm.setText("使用此默认模板" if default else "应用到当前文档")
        confirm.setProperty("inkRole", "primary")
        confirm.setDefault(True)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        col.addWidget(self.buttons)
        self.select(0)

    def filter(self, text):
        needle = text.strip().casefold()
        previous = self.list.currentRow()
        first = -1
        with QtCore.QSignalBlocker(self.list):
            for i in range(self.list.count()):
                item = self.list.item(i)
                item.setHidden(needle not in item.toolTip().casefold())
                if first < 0 and not item.isHidden():
                    first = i
            if previous < 0 or self.list.item(previous).isHidden():
                self.list.setCurrentRow(first)
        if self.list.currentRow() != previous:
            self.select(self.list.currentRow())

    def show_preview(self, candidate):
        from .template_library import preview_layouts

        self.preview_candidate = candidate
        with QtCore.QSignalBlocker(self.layout_picker):
            self.layout_picker.clear()
            for key, label in preview_layouts(candidate):
                self.layout_picker.addItem(label, key)
        self.render_layout()

    def render_layout(self, *_):
        from ..document.template_authoring import geometry_preview

        candidate = self.preview_candidate
        try:
            svg = (geometry_preview(candidate, self.layout_picker.currentData()).encode() if candidate else
                   b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 280"><rect width="200" height="280" fill="white" stroke="gray"/></svg>')
            if not self.preview.show_svg(svg):
                raise ValueError("模板预览渲染失败")
        except (ValueError, TypeError, KeyError, OSError) as error:
            self.preview_failed(str(error))
            return
        self.template = candidate
        name, _, details = description(candidate).partition('\n')
        self.summary.setText(name)
        self.page_meta.setText(details)
        self.page_meta.setVisible(bool(details))
        self.error.clear()
        self.error.hide()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)

    def preview_failed(self, error, *, clear_layouts=False):
        self.template = None
        if clear_layouts:
            self.preview_candidate = None
            with QtCore.QSignalBlocker(self.layout_picker):
                self.layout_picker.clear()
        self.summary.setText('模板不可预览')
        self.page_meta.hide()
        self.preview.clear()
        self.error.setText(error)
        self.error.show()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)

    def select(self, index):
        try:
            if not 0 <= index < len(self.options):
                raise ValueError('没有匹配的模板，请修改或清除搜索词。' if self.search.text().strip() else '请选择模板')
            item = self.options[index]
            if isinstance(item, dict):
                if item.get('unavailable'):
                    raise ValueError('模板库索引异常，原数据保留')
                candidate = self.store.read(item)
            else:
                candidate = read_template(item) if isinstance(item, Path) else item
            self.show_preview(candidate)
        except (ValueError, TypeError, OSError, KeyError) as error:
            self.preview_failed(str(error), clear_layouts=True)

    def load(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "导入模板库副本（原文件保留）", "", "模板 (*.json)")
        if path:
            try:
                entry = self.store.add(path)
                remember_template(path)
                row = next((i for i, item in enumerate(self.options)
                            if isinstance(item, dict) and item.get('id') == entry['id']), len(self.options))
                if row == len(self.options):
                    self.options.append(entry)
                    self.list.addItem(managed_label(entry))
                else:
                    self.options[row] = entry
                item = self.list.item(row)
                item.setText(managed_label(entry))
                item.setToolTip(item.text() + '\n' + entry['source'])
                self.search.clear()
                with QtCore.QSignalBlocker(self.list):
                    self.list.setCurrentRow(row)
                self.select(row)
            except (ValueError, TypeError, OSError, KeyError) as error:
                with QtCore.QSignalBlocker(self.list):
                    self.list.setCurrentRow(-1)
                self.preview_failed(str(error), clear_layouts=True)

    def accept(self):
        if self.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled():
            super().accept()


def perform_template_action(editor, action, template, *, target=None, save_revision=None, initial_blank=None):
    from .flow_template_designer import FlowTemplateDesigner
    from .template_designer import TemplateDesignerDialog

    modern = template is None or isinstance(template, FlowTemplate)
    template = template or FlowTemplate(
        width_mm=editor.page.width_mm,
        height_mm=editor.page.height_mm,
        margins_mm=(editor.page.margin_mm,) * 4,
    )
    if modern:
        dialog = FlowTemplateDesigner(
            template, editor, editor=editor, document_mode=action == "document",
            save_revision=save_revision, initial_blank=initial_blank, create_mode=action == "create",
        )
    else:
        dialog = TemplateDesignerDialog(template, editor)
        dialog.setWindowTitle(
            "旧版模板 · 编辑当前文档版式" if action == "document" else
            "旧版模板 · 编辑现有模板" if save_revision is not None else "旧版模板 · 编辑可复用副本"
        )
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(
            "应用到当前文档" if action == "document" else
            "保存修改" if save_revision is not None else "另存为新模板…"
        )
        dialog.saved_revision = None
        if action != "document":
            dialog.buttons.accepted.disconnect()

            def save_legacy():
                try:
                    candidate = dialog.configuration()
                    if save_revision is not None:
                        dialog.saved_revision = save_revision(candidate)
                        dialog.accept()
                        return
                    if copy_template_as(dialog, editor, candidate):
                        dialog.accept()
                except (ValueError, TypeError, OSError, KeyError) as error:
                    dialog.error.setText(str(error))

            dialog.buttons.accepted.connect(save_legacy)
            if save_revision is not None:
                def run_file_action(callback):
                    try:
                        callback(dialog.configuration())
                    except (ValueError, TypeError, OSError, KeyError) as error:
                        dialog.error.setText(str(error))

                copy = dialog.buttons.addButton("另存为新模板…", QtWidgets.QDialogButtonBox.ActionRole)
                export = dialog.buttons.addButton("导出 JSON…", QtWidgets.QDialogButtonBox.ActionRole)
                copy.clicked.connect(lambda: run_file_action(
                    lambda candidate: copy_template_as(dialog, editor, candidate)
                ))
                export.clicked.connect(lambda: run_file_action(
                    lambda candidate: export_template_json(dialog, candidate)
                ))
    if target:
        dialog.focus_target(target)
    try:
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            if action == "document":
                candidate = dialog.configuration()
                editor.template_content_panel.apply_template(candidate)
            return dialog.saved_revision
    except (ValueError, TypeError, OSError) as error:
        QtWidgets.QMessageBox.warning(editor, "模板未应用", str(error))
    finally:
        dialog.deleteLater()
