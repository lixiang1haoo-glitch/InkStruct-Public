"""One explicit disposition for files owned by an InkStruct resource library."""

from pathlib import Path
from shutil import rmtree

from PySide6 import QtCore, QtWidgets


def delete_choice(parent, name, impact):
    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("删除资源")
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    box.setText(f"删除「{name}」？")
    box.setInformativeText(impact)
    trash = box.addButton("放入系统回收站", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    permanent = box.addButton("永久删除", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
    cancel.setText("取消")
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return {trash: "trash", permanent: "permanent"}.get(box.clickedButton())


def owned_path(path, root):
    """Reject external paths, symlinks and junctions before a removal."""
    path, root = Path(path).absolute(), Path(root).absolute()
    target, boundary = path.resolve(strict=True), root.resolve(strict=True)
    if target == boundary or not target.is_relative_to(boundary):
        raise ValueError("所选资源不在受管理目录内")
    relative = path.relative_to(root)
    current = root
    for component in relative.parts:
        current /= component
        if current.is_symlink() or current.is_junction():
            raise ValueError("库内链接指向的文件不能在此删除")
    return target


def delete_resource(path, root, choice):
    """A failed recycle operation never switches to permanent deletion."""
    target = owned_path(path, root)
    if choice == "trash":
        resource = QtCore.QFile(str(target))
        if not resource.moveToTrash():
            raise OSError(f"未能放入系统回收站。{resource.errorString()}")
    elif choice == "permanent":
        if target.is_dir():
            rmtree(target)
        else:
            target.unlink()
    else:
        raise ValueError("必须明确选择删除方式")
