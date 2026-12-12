"""Compact current-document selectors. The existing apply dialogs own all changes."""

from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PySide6 import QtCore, QtWidgets

from ..fonts.core import package_manifest
from ..fonts.library import fingerprint
from ..global_defaults import GlobalDefaultsStore
from ..resource_catalog import FontMetadata, TemplateStore, workspace_for


@lru_cache(maxsize=16)
def _manifest_name(path, stamp):
    with ZipFile(path) as archive:
        return package_manifest(archive)["name"]


def document_font_name(editor):
    if editor.run_path:
        path = Path(editor.run_path)
        if path.suffix.lower() != ".inkfont":
            return f"生成批次 · {path.name}"
        try:
            entry = FontMetadata(path.parent).read().get(path.name, {})
            stamp = fingerprint(path)
            if entry.get("alias"):
                return entry["alias"]
            summary = entry.get("summary") or {}
            if summary.get("stamp") == list(stamp):
                return summary["manifest"]["name"]
            return _manifest_name(path, stamp)
        except (OSError, ValueError, TypeError, KeyError, BadZipFile):
            return path.stem
    writers = sorted({g.writer_id for pool in editor.resolver.pools.values() for g in pool if g.font_core})
    return "、".join(writers) + " · 本文冻结字形" if writers else "未选择字体"


class DocumentResourcePicker(QtWidgets.QComboBox):
    """Populate the popup on demand, keep the applied value visible until confirmation."""

    def __init__(self, panel, kind):
        super().__init__()
        self.panel = panel
        self.kind = kind
        self.title = "字体" if kind == "font" else "模板"
        self.setObjectName("document_" + kind + "_picker")
        self.setAccessibleName("当前文档" + self.title)
        self.setSizeAdjustPolicy(self.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(4)
        self.setMaximumWidth(205)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setLabelDrawingMode(self.LabelDrawingMode.UseDelegate)
        self.addItem("")
        self.activated.connect(self.apply_choice)

    def set_document_name(self, name):
        self.setItemText(0, name)
        self.setToolTip(f"当前{self.title}：{name}\n点击更换")
        self.setItemData(0, name, QtCore.Qt.ItemDataRole.ToolTipRole)

    def showPopup(self):
        while self.count() > 1:
            self.removeItem(self.count() - 1)
        try:
            for title, value in self.choices():
                self.addItem(title, value)
                self.setItemData(self.count() - 1, title, QtCore.Qt.ItemDataRole.ToolTipRole)
        except (ValueError, OSError, TypeError) as error:
            self.panel.editor.status.setText(str(error))
        self.addItem(f"选择其他{self.title}…")
        super().showPopup()

    def choices(self):
        root = workspace_for(self.panel.editor)
        if self.kind == "template":
            yield "普通页面 · 内置简单模板", "ordinary"
            store = TemplateStore(root / "templates")
            for entry in store.entries():
                revision = entry.get("revision", {}).get("number", 1)
                yield f'{entry["name"]} · 修订 {revision}', entry
            return
        # Only show indexed, readable library entries here; the full picker also
        # inspects new files and offers import and detailed version information.
        directory = root / "fonts"
        for filename, entry in FontMetadata(directory).read().items():
            summary = entry.get("summary") or {}
            path = directory / filename
            if not summary or entry.get("archived") or entry.get("error") or not path.is_file():
                continue
            if summary["stamp"] != list(fingerprint(path)):
                continue
            manifest = summary["manifest"]
            name = entry.get("alias") or manifest["name"]
            yield f'{name} · {manifest["font_version"]}', str(path)

    def apply_choice(self, index):
        if index <= 0:
            return
        value = self.itemData(index)
        self.setCurrentIndex(0)
        panel = self.panel
        try:
            if self.kind == "font":
                if value is None:
                    panel.choose_font()
                else:
                    from ..resources_ui import use_document_font
                    use_document_font(panel.editor, Path(value), panel.editor)
            elif value is None:
                panel.choose_template()
            elif value == "ordinary":
                panel.use_template(GlobalDefaultsStore().ordinary_template())
            else:
                store = TemplateStore(workspace_for(panel.editor) / "templates")
                panel.use_template(store.read(value))
        except (OSError, ValueError, TypeError) as error:
            panel.editor.status.setText(str(error))
        panel.refresh()
