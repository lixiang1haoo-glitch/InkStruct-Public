"""Drive the shared commands from toolbar, keyboard, and a filtered task list."""
from types import SimpleNamespace

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.capture_workflow_ui import TaskListDialog


def test_task_commands_match_selection_and_keyboard_scope(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    entries = [
        {"state": state, "task": SimpleNamespace(task_id=f"task{i}", name=name,
          writer_id="writer", items=[1], completed_count=0, is_complete=False),
         "kind": "han", "path": tmp_path / f"task{i}" / "state.json", "error": ""}
        for i, (state, name) in enumerate((("active", "日常采集"), ("cancelled", "已经取消")))
    ]
    catalog = SimpleNamespace(tasks=lambda: entries, writers=lambda: {"writer": {"name": "书写者"}})
    dialog = TaskListDialog(catalog)
    dialog.resize(510, 360)
    dialog.show()
    try:
        app.processEvents()
        active, cancelled = (dialog.tree.topLevelItem(index) for index in range(2))
        toolbar = dialog.findChild(QtWidgets.QWidget, "resource_command_bar")
        assert toolbar.geometry().bottom() < dialog.tree.geometry().top()
        assert not dialog.actions["delete"].isEnabled()
        dialog.tree.setCurrentItem(cancelled)
        assert dialog.actions["restore"].isVisible() and not dialog.actions["cancel"].isVisible()
        assert not dialog.open_button.isEnabled()
        dialog.tree.setCurrentItem(active)
        assert dialog.open_button.isEnabled() and dialog.actions["cancel"].isVisible()
        assert not dialog.actions["restore"].isVisible()

        dialog.search.setText("已经取消")
        assert active.isHidden() and not dialog.actions["delete"].isEnabled()
        dialog.search.setFocus()
        QtTest.QTest.keyClick(dialog.search, QtCore.Qt.Key_Delete)
        assert dialog.isVisible()

        dialog.search.clear()
        dialog.tree.setCurrentItem(active)
        dialog.tree.setFocus()
        changes = []
        dialog.change_requested.connect(lambda entry, action: changes.append((entry, action)))
        QtTest.QTest.keyClick(dialog.tree, QtCore.Qt.Key_F2)
        QtTest.QTest.keyClick(dialog.tree, QtCore.Qt.Key_Delete)
        assert changes == [(entries[0], "rename"), (entries[0], "delete")]
        assert dialog.isVisible() and dialog.result_action is None
    finally:
        dialog.close()
