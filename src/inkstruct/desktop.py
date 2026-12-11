from __future__ import annotations

import sys
import threading
import traceback
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path

from .generation_workflow import GenerationWorkflow, identity, resources


def _qt():
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError as error:
        raise RuntimeError("desktop application requires inkstruct[desktop]") from error
    return QtCore, QtWidgets


def main(argv=None, *, create_only=False, workspace=None, database=None):
    QtCore, QtWidgets = _qt()
    from .generation_progress_ui import GenerationProgress
    from .theme import set_tone
    from .ui_behavior import AdaptiveActions, compact_field

    if find_spec("handwriting_collector") is None:
        from .collector import _collector_source

        try:
            source = _collector_source()
        except RuntimeError:
            pass  # The editable author picker still accepts an external ID.
        else:
            sys.path.insert(0, str(source))

    root = Path(workspace) if workspace else resources()
    db = Path(database) if database else resources() / "artifacts/structures/characters.sqlite3"
    service = GenerationWorkflow(root, db)
    arguments = list(argv or sys.argv)

    class Signals(QtCore.QObject):
        finished = QtCore.Signal(object)
        failed = QtCore.Signal(str)

    class Worker(QtCore.QRunnable):
        def __init__(self, function):
            super().__init__()
            self.function, self.signals = function, Signals()

        @QtCore.Slot()
        def run(self):
            try:
                self.signals.finished.emit(self.function())
            except Exception as error:  # noqa: BLE001 - worker boundary, traceback only in diagnostic file
                folder = root / "generation" / "errors"
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / (identity() + ".log")
                path.write_text(traceback.format_exc(), encoding='utf-8')
                message = str(error).splitlines()[0] or type(error).__name__
                self.signals.failed.emit(message + "\n诊断记录：" + str(path))

    class WorkflowWidget(QtWidgets.QWidget):
        generation_progress = QtCore.Signal(object)
        generation_preparation = QtCore.Signal(str, str)
        publish_requested = QtCore.Signal()
        history_publish_requested = QtCore.Signal(object, str)

        def __init__(self):
            super().__init__()
            from .generation_variants import DEFAULT_CANDIDATES, MAX_CANDIDATES

            self.pool = QtCore.QThreadPool.globalInstance()
            self.cancel_event = threading.Event()
            self.busy = False
            self.last_generated_run = None
            self.last_generated_writer = None
            self.last_generated_batch = None
            self.last_generated_configuration = None
            self.generated_failures = ()
            self.generation_configuration = None
            self.previous_batch = False
            self.history_dialog = None
            self.generation_active = False
            self.generation_error = ""
            self.generation_stage = ""
            self.target_manifest = None
            self.current_document_provider = None
            self.capture_root_provider = None
            self.manual_samples = False
            self.sample_scan = None
            self.sample_status = None
            self.sample_request = None
            self.sample_revision = 0
            self.pending_capture_writer = None

            outer = QtWidgets.QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            surface = QtWidgets.QWidget()
            surface.setMaximumWidth(940)
            outer.addWidget(surface, 1)
            layout = QtWidgets.QVBoxLayout(surface)
            heading = QtWidgets.QHBoxLayout()
            title = QtWidgets.QLabel("生成字形")
            title.setProperty("inkRole", "title")
            heading.addWidget(title, 1)
            self.history_button = QtWidgets.QPushButton("历史结果…")
            self.history_button.setObjectName("generation_history")
            self.history_button.clicked.connect(self.open_generation_history)
            heading.addWidget(self.history_button)
            layout.addLayout(heading)
            form = QtWidgets.QFormLayout()
            form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            layout.addLayout(form)
            from .capture_management import CaptureCatalog
            from .capture_workflow_ui import WriterPicker

            self.writer = WriterPicker(lambda: CaptureCatalog(self.capture_root_provider()
                if self.capture_root_provider else root / "capture"), "demo_writer", allow_external=True)
            self.writer.setObjectName("writer")
            self.writer.setAccessibleName("书写者")
            self.sample_details = QtWidgets.QPushButton("样本来源…")
            self.sample_details.setObjectName("generation_sample_details")
            self.sample_details.setCheckable(True)
            writer_row = QtWidgets.QHBoxLayout()
            writer_row.addWidget(compact_field(self.writer, maximum=340))
            writer_row.addWidget(self.sample_details)
            writer_row.addStretch(1)
            form.addRow("书写者", writer_row)
            self.sample_summary = QtWidgets.QLabel()
            self.sample_summary.setWordWrap(True)
            self.sample_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            form.addRow("", self.sample_summary)
            self.source_panel = QtWidgets.QWidget()
            source_layout = QtWidgets.QVBoxLayout(self.source_panel)
            source_layout.setContentsMargins(0, 0, 0, 0)
            self.samples = QtWidgets.QLineEdit()
            self.samples.setObjectName("sample_directory")
            self.samples.setAccessibleName("样本目录")
            self.samples.setPlaceholderText("选择该作者的汉字采集目录")
            source_layout.addWidget(self.samples)
            self.browse = QtWidgets.QPushButton("选择目录…")
            self.browse.clicked.connect(self.choose_samples)
            self.follow_samples = QtWidgets.QPushButton("跟随采集目录")
            self.follow_samples.clicked.connect(self.use_capture_samples)
            source_layout.addWidget(AdaptiveActions((self.browse, self.follow_samples)))
            self.sample_detail = QtWidgets.QLabel()
            self.sample_detail.setWordWrap(True)
            self.sample_detail.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.sample_detail.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            source_layout.addWidget(self.sample_detail)
            self.source_panel.hide()
            self.sample_details.toggled.connect(self.source_panel.setVisible)
            form.addRow("", self.source_panel)
            self.sample_notice = QtWidgets.QLabel()
            self.sample_notice.setWordWrap(True)
            self.sample_notice.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.sample_notice.hide()
            form.addRow("", self.sample_notice)

            self.target_builtin_button = QtWidgets.QPushButton("内置字表…")
            self.target_builtin_button.clicked.connect(self.choose_builtin_targets)
            self.target_current_button = QtWidgets.QPushButton("从当前排版提取")
            self.target_current_button.clicked.connect(self.choose_current_document)
            self.target_other = QtWidgets.QPushButton("其他来源…")
            self.target_actions = AdaptiveActions((self.target_current_button, self.target_builtin_button,
                                                   self.target_other))
            target_area = QtWidgets.QWidget()
            target_layout = QtWidgets.QVBoxLayout(target_area)
            target_layout.setContentsMargins(0, 0, 0, 0)
            target_layout.setSpacing(4)
            target_layout.addWidget(self.target_actions)
            form.addRow("生成字表", target_area)
            self.target_summary = QtWidgets.QLabel("选择要生成的汉字范围。")
            self.target_summary.setWordWrap(True)
            self.target_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            target_layout.addWidget(self.target_summary)
            self.target_details_button = QtWidgets.QPushButton("查看清单…")
            self.target_details_button.clicked.connect(self.show_target_details)
            self.target_change = QtWidgets.QPushButton("更换字表…")
            selection_menu = QtWidgets.QMenu(self)
            self.current_action = selection_menu.addAction(self.target_current_button.text(), self.choose_current_document)
            selection_menu.addAction(self.target_builtin_button.text(), self.choose_builtin_targets)
            self.target_file_action = selection_menu.addAction("导入字表…", self.choose_target_file)
            selection_menu.addAction("从文档提取汉字…", self.choose_target_document)
            self.target_other.setMenu(selection_menu)
            self.target_change.setMenu(selection_menu)
            self.target_selection_actions = AdaptiveActions((self.target_details_button, self.target_change))
            target_layout.addWidget(self.target_selection_actions)

            self.options_toggle = QtWidgets.QToolButton()
            self.options_toggle.setObjectName("generation_options")
            self.options_toggle.setCheckable(True)
            self.options_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
            self.options_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.options_toggle.setAccessibleName("生成选项")
            layout.addWidget(self.options_toggle, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
            self.options_panel = QtWidgets.QWidget()
            generation_form = QtWidgets.QFormLayout(self.options_panel)
            generation_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
            self.options_toggle.toggled.connect(self.toggle_options)
            self.options_panel.hide()
            layout.addWidget(self.options_panel)

            self.method = QtWidgets.QComboBox()
            self.method.setObjectName("generation_method")
            self.method.addItem("原录优先（宽松）", "v638")
            self.method.addItem("严格判定", "v638-strict")
            self.method.setToolTip("严格判定只使用证据较充分的部件和单笔，可能增加参考笔画。")
            generation_form.addRow("生成方式", compact_field(self.method))
            self.parallelism = QtWidgets.QComboBox()
            self.parallelism.setObjectName('generation_parallelism')
            from .generation_parallel import MAX_WORKERS, WORKER_PRESETS
            self.parallelism.addItem('自动（小任务串行）', 'auto')
            self.parallelism.addItem('串行', 1)
            for count in WORKER_PRESETS:
                self.parallelism.addItem(f'{count} 进程', count)
            self.parallelism.addItem('高并行（按本机资源）', 'max')
            self.parallelism.setToolTip(
                f'自动模式最多 4 进程，高并行最多 {MAX_WORKERS} 进程。实际并发受目标字数、CPU 和可用内存限制。'
                '进程不可用时保留完成结果并串行恢复。'
            )
            generation_form.addRow('计算方式', compact_field(self.parallelism))
            self.candidate_preferences = QtCore.QSettings("InkStruct", "Generation")
            self.candidate_default = DEFAULT_CANDIDATES
            self.candidate_limit = QtWidgets.QSpinBox()
            self.candidate_limit.setObjectName("generation_candidate_limit")
            self.candidate_limit.setAccessibleName("每字成品上限")
            self.candidate_limit.setRange(1, MAX_CANDIDATES)
            self.candidate_limit.setSuffix(" 份")
            self.candidate_limit.setValue(self.preferred_candidate_limit())
            self.candidate_limit.setToolTip(
                "优先保留作者原录和完整部件候选。实际份数取决于真实来源和完整检查；"
                "增加上限会增加尝试次数、生成时间和包体。"
            )

            generation_form.addRow("每字最多保留", compact_field(self.candidate_limit))
            self.source_score = QtWidgets.QCheckBox("计算来源分")
            self.source_score.setObjectName("generation_source_score")
            self.source_score.setToolTip("按候选的笔迹来源计分。")
            self.diversity_score = QtWidgets.QCheckBox("计算多样性分")
            self.diversity_score.setObjectName("generation_diversity_score")
            self.diversity_score.setToolTip("按默认排版实际可轮换的不同字形数计分。")
            generation_form.addRow("生成指标", self.source_score)
            generation_form.addRow("", self.diversity_score)

            run_panel = QtWidgets.QFrame()
            run_panel.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
            run_layout = QtWidgets.QVBoxLayout(run_panel)
            run_row = QtWidgets.QHBoxLayout()
            self.status = QtWidgets.QLabel()
            self.status.setWordWrap(True)
            self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.status.setProperty("inkRole", "status")
            run_row.addWidget(self.status, 1)
            self.generate_button = QtWidgets.QPushButton("开始生成")
            self.generate_button.setObjectName("generate_button")
            self.generate_button.setProperty("inkRole", "primary")
            self.generate_button.clicked.connect(self.do_generate)
            run_row.addWidget(self.generate_button)
            self.cancel_button = QtWidgets.QPushButton("取消生成")
            self.cancel_button.clicked.connect(self.cancel_generation)
            run_row.addWidget(self.cancel_button, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
            self.cancel_button.hide()
            run_layout.addLayout(run_row)
            self.progress_panel = GenerationProgress(self)
            run_layout.addWidget(self.progress_panel)
            layout.addWidget(run_panel)

            divider = QtWidgets.QFrame()
            divider.setFrameShape(QtWidgets.QFrame.Shape.HLine)
            layout.addWidget(divider)
            result_head = QtWidgets.QHBoxLayout()
            self.result_title = QtWidgets.QLabel("生成结果")
            self.result_title.setProperty("inkRole", "heading")
            result_head.addWidget(self.result_title, 1)
            layout.addLayout(result_head)
            self.result_summary = QtWidgets.QLabel("生成完成后可查看字形并制作字体。")
            self.result_summary.setWordWrap(True)
            self.result_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.score_summary = QtWidgets.QLabel()
            self.score_summary.setObjectName("generation_score_summary")
            self.score_summary.setWordWrap(True)
            self.score_summary.hide()
            self.publish_batch_summary = QtWidgets.QLabel()
            self.publish_batch_summary.setWordWrap(True)
            self.publish_batch_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.publish_batch_summary.hide()
            layout.addWidget(self.publish_batch_summary)
            layout.addWidget(self.result_summary)
            layout.addWidget(self.score_summary)
            self.inspect_button = QtWidgets.QPushButton("查看字形…")
            self.inspect_button.setObjectName("generation_current_batch")
            self.inspect_button.clicked.connect(lambda: self.open_generation_history(batch=self.last_generated_run))
            self.failure_details = QtWidgets.QPushButton("查看未完成的字…")
            self.failure_details.clicked.connect(self.show_failed_characters)
            self.publish_button = QtWidgets.QPushButton("制作字体…")
            self.publish_button.setObjectName("generation_to_font_library")
            self.publish_button.setToolTip("使用旁边所列的生成批次制作字体包")
            self.publish_button.clicked.connect(self.publish_requested.emit)
            self.result_actions = QtWidgets.QHBoxLayout()
            self.result_actions.addWidget(self.publish_button)
            self.result_actions.addWidget(self.inspect_button)
            self.result_actions.addWidget(self.failure_details)
            self.result_actions.addStretch()
            layout.addLayout(self.result_actions)
            details = QtWidgets.QToolButton()
            details.setText("运行记录")
            details.setCheckable(True)
            details.setArrowType(QtCore.Qt.ArrowType.RightArrow)
            details.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            layout.addWidget(details)
            self.log = QtWidgets.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.document().setMaximumBlockCount(1000)
            layout.addWidget(self.log, 1)
            self.log.hide()
            details.toggled.connect(self.log.setVisible)
            details.toggled.connect(lambda checked: details.setArrowType(
                QtCore.Qt.ArrowType.DownArrow if checked else QtCore.Qt.ArrowType.RightArrow))
            layout.addStretch()
            self.generation_progress.connect(self.show_generation_progress)
            self.generation_preparation.connect(self.show_generation_preparation)
            self.writer.textChanged.connect(self.writer_changed)
            self.samples.textChanged.connect(self.manual_sample_source)
            self.method.currentIndexChanged.connect(self.refresh_sample_source)
            self.candidate_limit.valueChanged.connect(self.remember_candidate_limit)
            self.parallelism.currentIndexChanged.connect(self.refresh)
            self.source_score.toggled.connect(self.refresh)
            self.diversity_score.toggled.connect(self.refresh)
            self.sample_timer = QtCore.QTimer(self, interval=3500)
            self.sample_timer.timeout.connect(self.poll_samples)
            self.sample_timer.start()
            self.refresh()

        def toggle_options(self, checked):
            self.options_toggle.setArrowType(
                QtCore.Qt.ArrowType.DownArrow if checked else QtCore.Qt.ArrowType.RightArrow)
            self.options_panel.setVisible(checked)

        def use_capture_samples(self):
            self.manual_samples = False
            self.refresh_sample_source()

        def manual_sample_source(self):
            self.manual_samples = bool(self.samples.text().strip())
            self.refresh_sample_source()

        def capture_writer_chosen(self, writer):
            if self.busy:
                self.pending_capture_writer = writer
            else:
                self.writer.reload(writer)
                self.writer_changed()

        def writer_changed(self):
            if self.manual_samples and self.capture_root_provider and not Path(self.samples.text().strip()).is_dir():
                self.manual_samples = False
            self.refresh_sample_source()

        def refresh_sample_source(self, *_):
            from .capture_management import valid_writer

            if not self.manual_samples and self.capture_root_provider:
                writer = self.writer.text().strip()
                target = Path(self.capture_root_provider()) / "samples" / writer
                with QtCore.QSignalBlocker(self.samples):
                    self.samples.setText(str(target.resolve()) if valid_writer(writer) else "")
            values = self.values()
            if values != self.sample_request:
                self.sample_request = values
                self.sample_status = None
                self.sample_revision += 1
                self.generation_error = ""
            self.refresh()
            self.scan_sample_source()

        def poll_samples(self):
            if self.isVisible() and not self.busy:
                self.refresh_sample_source()

        def showEvent(self, event):
            super().showEvent(event)
            self.refresh_sample_source()

        def scan_sample_source(self):
            if self.sample_scan or self.busy or not self.sample_request:
                return
            writer, source, method = values = self.sample_request
            if not writer or not source or not Path(source).is_dir():
                return
            previous = self.sample_status
            revision = self.sample_revision

            def scan():
                try:
                    return revision, service.sample_status(writer, source, method, previous)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    return revision, {"error": str(error)}

            self.sample_scan = Worker(scan)
            self.sample_scan.signals.finished.connect(self.samples_scanned)
            self.sample_scan.signals.failed.connect(self.sample_scan_failed)
            self.pool.start(self.sample_scan)

        def samples_scanned(self, response):
            self.sample_scan = None
            revision, result = response
            if revision == self.sample_revision and not self.busy:
                self.sample_status = result
                self.refresh()
            elif not self.busy:
                self.scan_sample_source()

        def sample_scan_failed(self, message):
            self.sample_scan = None
            self.log.appendPlainText(message)

        def refresh_sample_summary(self):
            writer, source, _ = self.values()
            origin = "手选目录" if self.manual_samples else "自动跟随采集目录"
            status = self.sample_status or {}
            path = status.get("path") or (str(Path(source).resolve()) if source else "未选择")
            line = f"书写者 {writer} · {origin}" if writer else "选择书写者后会查找对应的采集样本。"
            detail = [path] if source else []
            notices = []
            if "error" in status:
                line += "\n核对失败：" + status["error"]
            elif status:
                at = status["imported_at"]
                at = datetime.fromisoformat(at).astimezone().strftime("%Y-%m-%d %H:%M:%S") if at else "尚未导入"
                donors = status["donors"]
                line += f" · 已导入 {status['imported']} 份"
                detail.append(f"上次导入 {at} · 有效供体 {donors if donors is not None else '—'}")
                if status.get("connected"):
                    groups = status["connected"]
                    detail.append(f"连笔整字 {groups['whole']} 个 · 部件 {groups['parts']} 个")
                if status["foreign"]:
                    notices.append("作者归属不符：目录包含 " + "、".join(status["foreign"]))
                if status["changed"]:
                    notices.append("有样本变化尚未纳入当前档案。下次开始生成时会自动更新。")
            elif source:
                line += "\n" + ("正在核对样本归属与导入记录…" if Path(source).is_dir() else "样本目录不存在")
            self.sample_summary.setText(line)
            self.sample_detail.setText("\n".join(detail))
            self.sample_summary.setToolTip("\n".join(status.get("records", ())))
            self.sample_notice.setText("\n".join(notices))
            self.sample_notice.setVisible(bool(notices))

        def resume_sample_status(self):
            writer, self.pending_capture_writer = self.pending_capture_writer, None
            if writer is not None:
                self.writer.setText(writer)
            self.refresh_sample_source()

        def values(self):
            return self.writer.text().strip(), self.samples.text().strip(), self.method.currentData()

        def open_generation_history(self, _checked=False, *, batch=None):
            from .generation_history_ui import GenerationHistoryDialog

            dialog = self.history_dialog
            if dialog is None:
                capture = self.capture_root_provider() if self.capture_root_provider else root / "capture"
                dialog = GenerationHistoryDialog(service.root, capture, self.writer.text().strip(),
                                                   self.window(), can_publish=create_only)
                dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
                dialog.destroyed.connect(self.clear_history_dialog)
                dialog.publish_requested.connect(self.history_publish_requested)
                self.history_dialog = dialog
            if batch:
                dialog.focus_batch(Path(batch))
                dialog.reload("")
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

        def clear_history_dialog(self):
            self.history_dialog = None

        def preferred_candidate_limit(self):
            try:
                value = int(self.candidate_preferences.value("candidate_limit", self.candidate_default))
            except (TypeError, ValueError, OverflowError):
                return self.candidate_default
            if not self.candidate_limit.minimum() <= value <= self.candidate_limit.maximum():
                return self.candidate_default
            return value

        def remember_candidate_limit(self, value):
            self.candidate_preferences.setValue("candidate_limit", value)
            self.refresh()

        def configuration(self):
            return (self.values(), self.target_manifest, self.parallelism.currentData(),
                    self.candidate_limit.value(), self.source_score.isChecked(),
                    self.diversity_score.isChecked())

        def availability(self):
            ready = service.readiness(*self.values())
            targets = self.target_manifest
            if not self.writer.text().strip():
                return False, "请选择书写者。"
            if self.sample_status and self.sample_status.get("foreign"):
                return False, "请选择属于当前书写者的样本目录。"
            if not ready["start"]:
                return False, ready["message"]
            if not targets or not targets["requested"]:
                return False, "请选择生成字表。"
            if targets["unsupported"]:
                return False, f"字表有 {len(targets['unsupported'])} 个字不受支持，请查看清单。"
            if self.sample_status and self.sample_status.get("changed"):
                return True, "开始后先更新样本并建档，再生成字形。"
            return True, ready["message"]

        def refresh(self):
            has_batch = bool(self.last_generated_run)
            configuration = self.configuration()
            current = has_batch and not self.generation_active and not self.previous_batch and (
                self.last_generated_configuration == configuration)
            self.progress_panel.setVisible(
                self.generation_active or self.generation_configuration == configuration)
            self.refresh_sample_summary()
            can_start, status = self.availability()
            if can_start and current and not self.generation_error:
                status = "当前配置已有结果，可重新生成。"
            self.status.setText("正在处理，请稍候…" if self.busy else self.generation_error or status)
            self.status.setVisible(not self.generation_active)
            set_tone(self.status, "danger" if self.generation_error and not self.busy else "")
            self.generate_button.setEnabled(can_start and not self.busy)
            self.generate_button.setVisible(not self.generation_active)
            self.generate_button.setText("重新生成" if current else "开始生成")
            self.cancel_button.setVisible(self.generation_active)
            self.target_details_button.setEnabled(bool(self.target_manifest) and not self.busy)
            self.target_actions.setVisible(self.target_manifest is None)
            self.target_selection_actions.setVisible(self.target_manifest is not None)
            self.target_actions.setEnabled(not self.busy)
            self.target_selection_actions.setEnabled(not self.busy)
            self.target_current_button.setEnabled(bool(self.current_document_provider) and not self.busy)
            self.current_action.setEnabled(self.target_current_button.isEnabled())
            for widget in (self.writer, self.samples, self.browse, self.follow_samples, self.options_panel):
                widget.setEnabled(not self.busy)
            self.options_toggle.setText(f"生成选项 · {self.method.currentText()} · 每字最多 {self.candidate_limit.value()} 个字形")
            self.result_title.setText("本次结果" if current else "上次结果" if has_batch else "生成结果")
            self.inspect_button.setVisible(has_batch)
            self.failure_details.setVisible(has_batch and bool(self.generated_failures))
            self.publish_button.setVisible(create_only and has_batch)
            self.publish_button.setEnabled(has_batch and not self.busy)
            self.publish_button.setText("制作字体…" if current else "制作上次批次…")
            for button, primary in ((self.generate_button, not current), (self.publish_button, current)):
                role = "primary" if primary else ""
                if button.property("inkRole") != role:
                    button.setProperty("inkRole", role)
                    button.style().unpolish(button)
                    button.style().polish(button)

        def show_failed_characters(self):
            dialog = QtWidgets.QDialog(self)
            dialog.setWindowTitle("未完成的字")
            dialog.resize(650, 430)
            layout = QtWidgets.QVBoxLayout(dialog)
            label = QtWidgets.QLabel(self.last_generated_batch)
            label.setWordWrap(True)
            layout.addWidget(label)
            detail = QtWidgets.QPlainTextEdit()
            detail.setReadOnly(True)
            detail.setPlainText("\n".join(f"{item['character']} · {item['reason']}" for item in self.generated_failures))
            layout.addWidget(detail)
            close = QtWidgets.QPushButton("关闭")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            dialog.exec()

        def show_target_details(self):
            manifest = self.target_manifest
            if manifest is None:
                return
            dialog = QtWidgets.QDialog(self)
            dialog.setWindowTitle("生成目标清单")
            dialog.resize(760, 500)
            layout = QtWidgets.QVBoxLayout(dialog)
            summary = QtWidgets.QLabel(self.target_summary.text())
            summary.setWordWrap(True)
            summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            layout.addWidget(summary)
            details = QtWidgets.QPlainTextEdit()
            details.setReadOnly(True)
            origin = manifest["source"]
            missing = origin.get("unsupported_in_structure_library", manifest["unsupported"])
            requested = origin.get("complete_requested", manifest["requested"])
            details.setPlainText("实际目标\n" + "".join(manifest["requested"])
                + ("\n\n结构库不支持\n" + " ".join(f"{c} (U+{ord(c):04X})" if len(c) == 1 else c for c in missing) if missing else "")
                + ("\n\n原字表完整范围\n" + "".join(requested) if requested != manifest["requested"] else ""))
            layout.addWidget(details)
            if manifest["unsupported"] and manifest["supported"]:
                exclude = QtWidgets.QPushButton(f"排除这 {len(manifest['unsupported'])} 个字")
                exclude.clicked.connect(lambda: self.exclude_unsupported(dialog))
                layout.addWidget(exclude)
            close = QtWidgets.QPushButton("关闭")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            dialog.exec()

        def exclude_unsupported(self, dialog):
            from .generation_targets import target_manifest

            manifest = self.target_manifest
            supported = manifest["supported"]
            source = {**manifest["source"], "complete_requested": manifest["requested"],
                      "unsupported_in_structure_library": manifest["unsupported"]}
            filtered = target_manifest("".join(supported), supported, source=source,
                                       ranges=manifest["source_ranges"], diagnostics=manifest["diagnostics"])
            self.completed({"message": "已按用户选择排除结构库不支持的字。", "target_manifest": filtered})
            dialog.accept()

        def load_targets(self, function):
            def run():
                from .structures import StructureRepository
                manifest = function(StructureRepository(db).characters())
                return {'message': f"已准备字表：{len(manifest['requested'])} 个去重目标。", 'target_manifest': manifest}
            self.submit(run)

        def choose_target_file(self):
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, '导入 UTF-8 自定义字表', '', '字表 (*.txt *.csv)')
            if path:
                def read(supported):
                    from .generation_targets import read_target_file, target_manifest
                    text, origin = read_target_file(path)
                    return target_manifest(text, supported, source=origin)
                self.load_targets(read)

        def choose_builtin_targets(self):
            # Resource/database errors use the same visible diagnostic boundary
            # as other target imports. Do not alter current targets on cancel.
            from .character_sets_ui import CharacterSetsDialog
            from .structures import StructureRepository
            try:
                dialog = CharacterSetsDialog(StructureRepository(db).characters(), self)
                if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                    self.completed({'message': '已确认内置字表及结构库缺口。',
                                    'target_manifest': dialog.result_manifest})
            except Exception as error:
                self.failed(str(error))

        def choose_target_document(self):
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, '从文档提取汉字（不改文档）', '', '文档 (*.md *.markdown *.inkdoc)')
            if path:
                from .generation_targets import extract_file
                self.load_targets(lambda supported: extract_file(path, supported))

        def choose_current_document(self):
            if self.current_document_provider:
                # Capture source and immutable flow on the GUI thread before background parsing.
                source, flow, identity = self.current_document_provider()
                from .generation_targets import extract_document
                self.load_targets(lambda supported: extract_document(source, supported, flow=flow, identity=identity))

        def choose_samples(self):
            from .capture_management import valid_writer

            value = self.samples.text().strip()
            initial = Path(value) if value and Path(value).is_dir() else None
            if initial is None and self.capture_root_provider:
                capture = Path(self.capture_root_provider())
                samples = capture / "samples"
                writer = self.writer.text().strip()
                if valid_writer(writer) and (samples / writer).is_dir():
                    initial = samples / writer
                else:
                    initial = samples if samples.is_dir() else capture
            selected = QtWidgets.QFileDialog.getExistingDirectory(
                self, "选择汉字采集样本目录", str(initial) if initial else ""
            )
            if selected:
                self.samples.setText(selected)

        def submit(self, function, *, cancellable=False):
            if self.busy:
                return
            self.busy = True
            self.sample_revision += 1
            self.refresh()
            self.cancel_button.setEnabled(cancellable)
            self.worker = Worker(function)
            self.worker.signals.finished.connect(self.completed)
            self.worker.signals.failed.connect(self.failed)
            self.pool.start(self.worker)

        def completed(self, value):
            self.busy = False
            if self.generation_active or "output" in value:
                self.generation_active = False
                self.progress_panel.finish(result=value)
                self.status.show()
                self.sample_status = None
            self.log.appendPlainText(value["message"])
            if 'target_manifest' in value:
                self.generation_error = ""
                manifest = value['target_manifest']
                self.target_manifest = manifest
                origin = manifest["source"]
                kind = origin["kind"]
                identity = origin.get("identity") or {}
                title = {"all-supported": "结构库全部汉字",
                         "custom-file": Path(origin.get("path", "")).name or "导入字表",
                         "document": Path(identity["path"]).name if identity.get("path") else "从当前排版提取"}.get(kind, "所选字表")
                missing = origin.get("unsupported_in_structure_library", manifest["unsupported"])
                if kind == "builtin-character-sets":
                    title = "、".join(e["title"] for e in origin["sets"])
                    missing = origin["unsupported_in_structure_library"]
                note = ""
                if missing:
                    note = (f" · {len(missing)} 项不受支持，不能生成" if manifest["unsupported"]
                            else f" · 已确认排除 {len(missing)} 项")
                self.target_summary.setText(f"{title} · 目标 {len(manifest['requested'])} 字{note}")
                self.target_summary.setToolTip(str(origin.get("path") or identity.get("path") or ""))
            if "output" in value:
                scores = value.get("scores", {})
                counts = value.get("categories", {})
                lines = [" · ".join(f"{label} {counts.get(code, 0)} 字" for code, label in
                         (("R","整字回放"),("P","纯部件"),("A","原录含单笔"),("M","混合"),("S","仅参考")))] if counts else []
                if "source_score" in scores:
                    lines.append(f"来源分 {scores['source_score']:.2f} · 整字回放 {scores['replayed_count']} 字")
                if "diversity_score" in scores:
                    covered, total = scores['covered_count'], scores['target_count']
                    lines.append(f"多样性分 {scores['diversity_score']:.2f} · 生成覆盖 {covered}/{total} 字"
                                 f"（{covered / total:.1%}）· 可轮换 {scores['rotatable_count']} 字")
                self.score_summary.setText("\n".join(lines))
                self.score_summary.setVisible(bool(lines))
                if value["completed_count"]:
                    self.last_generated_run = value["output"]
                    self.last_generated_writer = value["writer"]
                    outcome = f"已完成 {value['completed_count']} / {value['requested_count']} 字"
                    if value["failed_count"]:
                        outcome += f" · {value['failed_count']} 字失败"
                    if value.get("status") == "cancelled":
                        outcome = "已取消 · " + outcome + "（已保留）"
                    if value.get("scoring_status") == "cancelled":
                        outcome += " · 评分已取消"
                    self.result_summary.setText(outcome)
                    self.result_summary.setToolTip("结果目录：" + value["output"])
                    self.last_generated_configuration = self.generation_configuration
                    self.previous_batch = False
                    self.generated_failures = tuple(value.get("failed", ()))
                    when = (datetime.fromisoformat(value["started_at"]).astimezone()
                            if "started_at" in value else datetime.now())
                    when = when.strftime("%Y-%m-%d %H:%M")
                    self.last_generated_batch = (f"{value['writer']} · {self.target_summary.text()} · "
                                                 f"{when} · 已完成 {value['completed_count']} 字")
                    preview = value.get("completed_preview", "")
                    partial = value["completed_count"] < value["requested_count"]
                    if partial and preview:
                        self.last_generated_batch += f" · 已完成范围 {' '.join(preview)}"
                        if value["completed_count"] > len(preview):
                            self.last_generated_batch += " …"
                    self.publish_batch_summary.setText(self.last_generated_batch)
                    self.publish_batch_summary.show()
                else:
                    self.show_previous_batch("本次没有完成的字形。")
                self.log.appendPlainText("结果目录：" + value["output"])
                if value.get("status") == "cancelled":
                    self.log.appendPlainText("已取消；已完成字形保留，未完成部分未发布。")
                execution = value.get('execution', {})
                if execution:
                    requested = execution['requested_workers']
                    choice = {'auto': '自动', 'max': '高并行', 1: '串行'}.get(requested, f'{requested} 进程')
                    self.log.appendPlainText(
                        f"计算方式：{choice} · 本次进程数 {execution['workers']}；目标与来源身份见结果 protocol.json。"
                    )
                    if execution.get('fallback'):
                        self.log.appendPlainText('已串行恢复；进程诊断：' + execution['fallback'])
                if value.get("warning_characters"):
                    self.log.appendPlainText("含参考替代：" + "".join(value["warning_characters"]) + "。可继续使用，在字体提示中查看具体缺口。")
                for item in value.get("failed", []):
                    self.log.appendPlainText(f"{item['character']}：{item['reason']}")
            elif value.get("status") == "cancelled":
                self.show_previous_batch(value["message"])
            for key in ("report", "profile"):
                if key in value:
                    self.log.appendPlainText("详细记录：" + value[key])
            self.cancel_button.setEnabled(False)
            if "report" in value or "profile" in value:
                self.sample_status = None
            self.resume_sample_status()

        def failed(self, message):
            self.busy = False
            prefix = "操作未完成"
            if self.generation_active:
                self.generation_active = False
                self.show_previous_batch("本次生成未完成。")
                self.sample_status = None
                prefix = self.generation_stage + "失败"
            self.generation_error = prefix + "：" + message.splitlines()[0]
            self.progress_panel.finish()
            self.status.show()
            self.log.appendPlainText(prefix + "：" + message)
            self.cancel_button.setEnabled(False)
            self.resume_sample_status()

        def show_previous_batch(self, message):
            self.result_summary.setText(message)
            self.result_summary.setToolTip("")
            if self.last_generated_batch:
                self.previous_batch = True
                self.publish_batch_summary.setText(self.last_generated_batch)
                self.publish_batch_summary.show()

        def show_generation_progress(self, value):
            self.progress_panel.record(value)

        def show_generation_preparation(self, stage, detail):
            self.generation_stage = stage
            self.progress_panel.preparation(stage, detail)
            self.log.appendPlainText(f"{stage} · {detail}")

        def cancel_generation(self):
            self.cancel_event.set()
            self.cancel_button.setEnabled(False)
            self.progress_panel.cancelling()
            self.log.appendPlainText("已请求取消；停止投递任务，保留已校验完成结果。串行计算将在当前字结束后停止。")

        def do_generate(self):
            if self.busy or not self.availability()[0]:
                return
            self.generation_configuration = self.configuration()
            values, targets, workers, candidate_limit, source_score, diversity_score = self.generation_configuration
            text = "".join(targets["requested"])
            self.score_summary.hide()
            self.cancel_event.clear()
            self.generation_active = True
            self.generation_error = ""
            self.generation_stage = "核对目标"
            self.progress_panel.start()
            self.submit(lambda: service.generate(*values, text,
                workers=workers, targets=targets, candidate_limit=candidate_limit, same_character=True,
                source_score=source_score, diversity_score=diversity_score,
                progress=self.generation_progress.emit, preparation=self.generation_preparation.emit,
                cancelled=self.cancel_event.is_set), cancellable=True)

    class GeneratorWindow(QtWidgets.QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("InkStruct 墨构 · 字形生成")
            self.resize(900, 620)
            self.setCentralWidget(WorkflowWidget())

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(arguments)
    from .qt_locale import install_zh_cn
    install_zh_cn(app)
    if create_only:
        return GeneratorWindow()
    app.setStyle("Fusion")
    app.setOrganizationName("InkStruct")
    app.setApplicationName("InkStruct Generator")
    window = GeneratorWindow()
    window.show()
    if "--smoke-test" in arguments:
        QtCore.QTimer.singleShot(300, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
