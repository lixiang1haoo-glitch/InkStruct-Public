"""Native, theme-aware components of the studio's shared writing dock."""

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..app_shell import line_icon
from ..settings_pages import label, section
from .machine_illustrations import PageThumbnail


def row(*widgets, spacing=10):
    bar = W.QWidget()
    layout = W.QHBoxLayout(bar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    return bar


def text(value="", role=""):
    widget = label(value)
    widget.setObjectName(role)
    widget.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
    return widget


def change_tone(widget, tone):
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def separator():
    line = W.QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def dock_colors(palette):
    from ..studio_tokens import DARK, colors

    v = colors(palette)
    return dict(
        base=v["panel"], section=v["card" if v is DARK else "panel"],
        ink=v["text"], soft=v["muted"], line=v["line"], button=v["panel"],
        hover=v["selected"], blue=v["accent"], green=v["success"], amber=v["warning"],
        red=v["danger"], stop=v["dangerBg"], stopped=v["danger"], primary=v["primary"],
        primary_hover=v["hover"], on_primary=v["onPrimary"], outline=v["outline"],
    )


def dock_style(colors):
    return """
        QWidget#machineSurface {{ background: {section}; border: 0; color: {ink}; }}
        QScrollArea#taskScroll, QWidget#taskBody {{
            background: {base}; border: 0; color: {ink};
        }}
        QWidget#machineSurface QLabel, QWidget#machineSurface QCheckBox {{
            background: transparent; color: {ink}; font-size: 14px; padding: 0;
        }}
        QWidget#machineSurface QLabel#note {{ color: {soft}; font-size: 13px; }}
        QWidget#machineSurface QLabel#title {{ font-weight: 600; font-size: 17px; }}
        QWidget#machineSurface QLabel#percent {{ font-weight: 600; font-size: 30px; }}
        QWidget#machineSurface QLabel#clock {{ font-weight: 600; font-size: 24px; }}
        QWidget#machineSurface QLabel#count {{ font-weight: 600; font-size: 14px; }}
        QWidget#machineSurface QLabel#note[tone="blue"] {{ color: {blue}; }}
        QWidget#machineSurface QLabel#note[tone="amber"] {{ color: {amber}; }}
        QWidget#machineSurface QLabel#note[tone="green"] {{ color: {green}; }}
        QWidget#machineSurface QLabel#note[tone="red"] {{ color: {red}; }}
        QWidget#machineSurface QLabel#percent[tone="blue"] {{ color: {blue}; }}
        QWidget#machineSurface QLabel#percent[tone="amber"] {{ color: {amber}; }}
        QWidget#machineSurface QLabel[tone="blue"] {{ color: {blue}; }}
        QWidget#machineSurface QLabel[tone="amber"] {{ color: {amber}; }}
        QWidget#machineSurface QLabel[tone="green"] {{ color: {green}; }}
        QWidget#machineSurface QLabel[tone="red"] {{ color: {red}; }}
        QWidget#machineSurface QCheckBox::indicator:unchecked {{
            border: 1px solid {soft}; background: {base}; border-radius: 3px; width: 13px; height: 13px;
        }}
        QFrame#divider {{ background: {line}; border: 0; }}
        QComboBox#devicePicker, QComboBox#devicePicker:disabled {{
            color: {ink}; font-weight: 600; font-size: 15px; background: transparent;
            border: 1px solid transparent; border-radius: 5px; padding: 0; min-height: 30px;
        }}
        QComboBox#devicePicker::drop-down {{ width: 24px; border: none; }}
        QComboBox#devicePicker::drop-down:disabled {{ width: 0; }}
        QComboBox#devicePicker::down-arrow:disabled {{ image: none; width: 0; height: 0; }}
        QWidget#machineSurface QPushButton, QWidget#machineSurface QToolButton {{
            padding: 0px 5px; min-height: 32px; border: 1px solid {outline}; border-radius: 6px;
            background: {button}; color: {ink}; font-size: 14px;
        }}
        QWidget#machineSurface QPushButton[flat="true"],
        QWidget#machineSurface QToolButton#disclosure {{
            padding: 0; border-color: transparent; background: transparent;
        }}
        QWidget#machineSurface QPushButton#pageChoice {{
            font-size: 16px; font-weight: 600; text-align: left; min-height: 28px;
        }}
        QWidget#machineSurface QPushButton#angle {{ color: {blue}; min-height: 26px; }}
        QWidget#machineSurface QPushButton:hover, QWidget#machineSurface QToolButton:hover,
        QWidget#machineSurface QComboBox#devicePicker:hover:enabled,
        QWidget#machineSurface QPushButton:checked {{ background: {hover}; }}
        QWidget#machineSurface QPushButton[inkRole="primary"] {{
            color: {on_primary}; background: {primary}; border-color: {primary}; font-weight: 600; font-size: 14px;
        }}
        QWidget#machineSurface QPushButton[inkRole="primary"]:hover {{ background: {primary_hover}; }}
        QWidget#machineSurface QPushButton[inkRole="danger"] {{
            color: {red}; background: {stop}; border-color: {stopped};
        }}
        QWidget#machineSurface QPushButton[inkRole="danger"]:hover {{ background: {stopped}; color: {stop}; }}
        QWidget#machineSurface QPushButton:disabled, QWidget#machineSurface QToolButton:disabled {{
            color: {soft}; background: {button}; border-color: {line};
        }}
        QWidget#machineSurface QPushButton[flat="true"]:disabled {{ background: transparent; border: none; }}
        QWidget#machineSurface QPushButton:focus, QWidget#machineSurface QToolButton:focus,
        QWidget#machineSurface QComboBox#devicePicker:focus {{ border: 1px solid {blue}; }}
        QProgressBar#motionBar {{ background: {line}; border-radius: 3px; border: none; min-height: 0; }}
        QProgressBar#motionBar::chunk {{ background: {blue}; border-radius: 3px; }}
        QProgressBar#motionBar[tone="amber"]::chunk {{ background: {amber}; }}
    """.format(**colors)


class DevicePicker(W.QComboBox):
    def initStyleOption(self, option):
        super().initStyleOption(option)
        width = max(0, self.width() - (28 if self.isEnabled() else 4))
        option.currentText = option.fontMetrics.elidedText(option.currentText, C.Qt.ElideRight, width)


class PageHeader(W.QWidget):
    """Click the miniature to inspect; only the page chooser changes the target."""

    def __init__(self, panel):
        super().__init__()
        bar = W.QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(12)
        self.setFixedHeight(96)
        self.expand = panel.button("", panel.open_preparation)
        self.expand.setAccessibleName("展开核对落笔区域")
        self.expand.setToolTip("放大核对本页笔迹、摆放方向和位置标记")
        self.expand.setFlat(True)
        self.expand.setFixedSize(53, 71)
        self.thumbnail = PageThumbnail(self.expand)
        self.thumbnail.move(2, 2)
        self.thumbnail.setAttribute(C.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bar.addWidget(self.expand)
        details = W.QGridLayout()
        details.setVerticalSpacing(3)
        details.setContentsMargins(0, 15, 0, 15)
        details.setColumnStretch(0, 1)
        self.choice = panel.button("", self.toggle_pages)
        self.choice.setCheckable(True)
        self.choice.setFlat(True)
        self.choice.setObjectName("pageChoice")
        # The hidden tab also contributes to QMainWindow's dock minimum width.
        self.choice.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.captions = ()
        self.choice.installEventFilter(self)
        self.choice.setToolTip("选择书写页面")
        self.choice.setAccessibleDescription("展开页面列表，选择本次要书写的页")
        self.status = text("", "note")
        self.angle = W.QLabel()
        self.angle.setObjectName("note")
        self.direction = W.QToolButton()
        self.direction.setPopupMode(W.QToolButton.InstantPopup)
        self.direction.setAccessibleName("本页摆放方向")
        self.reset = panel.orientation_reset
        self.reset.setFlat(True)
        self.reset.setObjectName("angle")
        self.reset.setText("恢复 0°…")
        self.reset.setAccessibleName("恢复本页 0° 摆放")
        details.addWidget(self.choice, 0, 0)
        details.addWidget(self.angle, 0, 1, C.Qt.AlignRight)
        details.addWidget(self.direction, 0, 1, C.Qt.AlignRight)
        details.addWidget(self.status, 1, 0)
        details.addWidget(self.reset, 1, 1)
        bar.addLayout(details, 1)
        self.panel = panel
        panel.page_list.itemActivated.connect(self.close_pages)
        panel.page_list.itemClicked.connect(self.close_pages)
        self.escape = G.QShortcut(G.QKeySequence("Escape"), panel.page_list)
        self.escape.setContext(C.Qt.WidgetShortcut)
        self.escape.activated.connect(self.close_pages)

    def eventFilter(self, obj, event):
        if obj is self.choice and event.type() == C.QEvent.Resize:
            self.fit_number()
        return False

    def fit_number(self):
        if self.captions:
            metrics = self.choice.fontMetrics()
            available = self.choice.contentsRect().width() - 8
            self.choice.setText(next((title for title in self.captions
                                      if metrics.horizontalAdvance(title) <= available), self.captions[-1]))

    def toggle_pages(self):
        panel = self.panel
        panel.page_list.setVisible(self.choice.isChecked())
        if self.choice.isChecked():
            panel.scroll.verticalScrollBar().setValue(0)
            panel.page_list.setFocus()
            panel.page_list.scrollToItem(panel.page_list.currentItem())

    def close_pages(self):
        self.choice.setChecked(False)
        self.panel.page_list.hide()
        self.choice.setFocus()

    def refresh(self):
        panel = self.panel
        page = panel.paper_page or panel.raw_page
        valid = bool(page and (panel.current_page_ready() or panel.is_moving))
        selectable = panel.page_list.isEnabled() and panel.preparation is None and panel.page_list.count() > 0
        self.choice.setEnabled(selectable)
        if not selectable:
            self.choice.setChecked(False)
            panel.page_list.hide()
        self.expand.setEnabled(valid and not panel.closing and panel.preparation is None)
        self.thumbnail.set_page(panel, page.index if valid else None)
        self.angle.setText(("旋转 180°" if panel.page_orientation else "原方向 0°") if valid else "")
        self.direction.setText(self.angle.text())
        change_tone(self.angle, "blue" if panel.page_orientation else "")
        if valid:
            current, total = page.index + 1, panel.page_list.count()
            number = f"第 {current} 页  / {total}"
            self.choice.setAccessibleName(number)
            self.choice.setToolTip("选择书写页面 · " + number)
            self.captions = (number + ("  ﹀" if selectable else ""),
                             f"{current}/{total}" + (" ﹀" if selectable else ""), f"{current}/{total}")
            self.fit_number()
            self.status.setText(f"{page.width_mm:g} × {page.height_mm:g} mm")
        else:
            self.captions = ()
            self.choice.setText("正在准备…" if panel.candidate else "未选择页面")
            self.choice.setAccessibleName(self.choice.text())
            self.choice.setToolTip(self.choice.text())
            self.status.setText("等待本页预检" if panel.candidate else "请先打开文档")


class Measurements(W.QWidget):
    """Keep the same value labels while the device reports progress."""

    def __init__(self, *, wrap=True):
        super().__init__()
        self.wrap = wrap
        self.column = W.QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(6)
        self.items = []

    def show_rows(self, rows):
        while len(self.items) < len(rows):
            name = text("", "note")
            value = label("")
            value.setWordWrap(self.wrap)
            value.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
            bar = row(name, value)
            bar.setMinimumHeight(28)
            if self.wrap:
                bar.layout().setStretch(0, 1)
            else:
                # Reserve the numeric column before the next status packet.
                # A wider reading must fit even before Qt relays out this row.
                bar.layout().setStretch(0, 2)
                bar.layout().setStretch(1, 3)
            self.items.append((bar, name, value))
            self.column.addWidget(bar)
        for i, (bar, name, value) in enumerate(self.items):
            bar.setVisible(i < len(rows))
            if i < len(rows):
                title, detail, *highlight = rows[i]
                name.setText(title)
                value.setText(detail)
                change_tone(value, highlight[0] if highlight else "")
        self.setVisible(bool(rows))


class MotionMetrics(W.QWidget):
    def __init__(self):
        super().__init__()
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.heading = text("", "note")
        self.percent = W.QLabel()
        self.percent.setObjectName("percent")
        self.percent.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
        self.progress_row = row(self.heading, self.percent)
        layout.addWidget(self.progress_row)
        self.bar = W.QProgressBar()
        self.bar.setObjectName("motionBar")
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("当前作业进度")
        self.bar.setFixedHeight(7)
        layout.addWidget(self.bar)
        self.completed = text("", "count")
        self.left = label("")
        self.left.setObjectName("note")
        self.left.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
        self.counts = row(self.completed, self.left)
        layout.addWidget(self.counts)
        self.short_counts = text("", "count")
        layout.addWidget(self.short_counts)
        self.times = W.QWidget()
        grid = W.QGridLayout(self.times)
        grid.setContentsMargins(0, 7, 0, 7)
        grid.addWidget(separator(), 0, 0, 1, 2)
        self.elapsed = text("", "clock")
        self.eta = text("", "clock")
        for i, (title, value) in enumerate((("已用时", self.elapsed), ("预计剩余", self.eta))):
            grid.setColumnStretch(i, 1)
            grid.addWidget(text(title, "note"), 1, i)
            grid.addWidget(value, 2, i)
        grid.addWidget(separator(), 3, 0, 1, 2)
        layout.addWidget(self.times)
        self.short_times = text("", "note")
        layout.addWidget(self.short_times)
        self.distances = Measurements(wrap=False)
        self.details = row(self.distances)
        self.disclosure = section(layout, "距离与速度", self.details)
        self.disclosure.setObjectName("disclosure")
        self.disclosure.setAccessibleName("距离与速度")
        self.disclosure.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
        self.writing = False
        self.fit_height(None)

    def fit_height(self, height):
        self.panel_height = height
        folded = self.writing and height is not None and height < 740
        brief = folded and height < 600
        # The fixed page header already shows the percentage.
        self.progress_row.setVisible(not brief)
        self.short_counts.setVisible(brief)
        self.counts.setVisible(not brief and bool(self.completed.text()))
        self.layout().setSpacing(6 if brief else 10)
        self.times.setVisible(self.writing and not brief)
        self.short_times.setVisible(brief)
        self.disclosure.setVisible(folded)
        self.details.setVisible(not folded or self.disclosure.isChecked())

    def update_values(self, state):
        tone = "amber" if state.paused else "blue"
        self.heading.setText(state.progress_label)
        change_tone(self.percent, tone)
        change_tone(self.bar, tone)
        self.percent.setText(f"{state.percent}%" if state.percent is not None else "—")
        self.bar.setRange(0, 100 if state.percent is not None else 0)
        if state.percent is not None:
            self.bar.setValue(state.percent)
        count = f"{state.done:,} / {state.total:,} 笔" if state.total else ""
        self.completed.setText(count)
        self.short_counts.setText(f"{state.progress_label} · {count}")
        self.left.setText(f"剩余 {state.remaining:,} 笔")
        writing = state.stage == "write"
        if self.writing != writing:
            self.writing = writing
            self.fit_height(self.panel_height)
        self.counts.setVisible(self.short_counts.isHidden() and bool(state.total))
        if writing:
            self.short_times.setText(f"已用 {state.elapsed} · 预计剩余 {state.eta}")
            self.elapsed.setText(state.elapsed)
            self.eta.setText(state.eta)
            self.disclosure.setText(f"已写 {state.written} · {state.feed}")
            self.distances.show_rows((("已书写距离", state.written), ("剩余距离", state.distance_left),
                                      ("书写速度", state.feed)))
        else:
            self.distances.show_rows((("笔尖状态", state.pen_text),))
