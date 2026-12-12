"""Integrated Widgets shell; page controllers and resource identities stay owned by each module."""

from itertools import pairwise

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

# Small, local line icons share a grid and stroke weight; labels remain authoritative.
_PATHS = {
    'fields': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h10M7 12h5M7 16h5M16 12v4m-2-2h4"/>',
    'printer': '<path d="M6 8V3h12v5M6 17H2V8h20v9h-4M6 14h12v7H6zM18 11h1"/>',
    'modules': '<path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/>',
    'eye': '<path d="M2 12s4-6 10-6 10 6 10 6-4 6-10 6-10-6-10-6z"/><circle cx="12" cy="12" r="2.7"/>',
    'eye_off': '<path d="m4 4 16 16M9 6.5a11 11 0 0 1 3-.5c6 0 10 6 10 6a18 18 0 0 1-2.5 2.8M15 17.5a11 11 0 0 1-3 .5c-6 0-10-6-10-6a18 18 0 0 1 3-3.3"/>',
    'lock': '<rect x="6" y="10" width="12" height="10" rx="2"/><path d="M9 10V7a3 3 0 0 1 6 0v3"/>',
    'unlock': '<rect x="6" y="10" width="12" height="10" rx="2"/><path d="M9 10V7a3 3 0 0 1 5-2.2"/>',
    'pen_off': '<path d="m14 4 6 6M4 20l4-1 12-12-3-3L5 16zM3 3l18 18"/>',
    'link': '<path d="m9 15 6-6m-1 8-3 3a4 4 0 0 1-6-6l3-3m2-4 3-3a4 4 0 0 1 6 6l-3 3"/>',
    'pointer': '<path d="m5 3 15 10-7.3 1.1 3.2 6-2.9 1.5-3.2-6.1-4.8 5z"/>',
    'hand': '<path d="M7.1 12.8V6.7a1.45 1.45 0 0 1 2.9 0v4.1-6a1.45 1.45 0 0 1 2.9 0v6-4.9a1.45 1.45 0 0 1 2.9 0v5.4-3.5a1.45 1.45 0 0 1 2.9 0v6.5c0 4.2-2.3 7-6.1 7h-1.1c-2.1 0-3.7-.9-5-2.8l-3.8-5.6a1.6 1.6 0 0 1 2.5-1.9l1.9 1.8z"/>',
    'cw': '<path d="M19 9a8 8 0 1 0 0 6m0-12v6h-6"/>',
    'ccw': '<path d="M5 9a8 8 0 1 1 0 6M5 3v6h6"/>',
    'add': '<path d="M12 5v14M5 12h14"/>',
    'group': '<path d="M3 8V3h5m8 0h5v5m0 8v5h-5m-8 0H3v-5"/><rect x="9" y="9" width="6" height="6"/>',
    'rename': '<path d="M3 5h6v14H3zM15 5h6v14h-6M12 3v18M10 3h4m-4 18h4"/>',
    'remove': '<path d="M5 6h14M9 6V4h6v2m2 0-1 13H8L7 6m3 3v7m4-7v7"/>',
    'more': '<circle cx="5" cy="12" r=".6"/><circle cx="12" cy="12" r=".6"/><circle cx="19" cy="12" r=".6"/>',
    'drawing': '<path d="M3 17c4-9 4 6 8-1s4-4 6-5m-6-2 6-6 4 4-6 6-5 1z"/>',
    'capture': '<path d="m14 4 6 6M4 20l4-1 12-12a2.1 2.1 0 0 0-3-3L5 16z"/>',
    'generate': '<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5zM20 2v4M18 4h4"/>',
    'layout': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h3v6H8zM14 11h2M14 14h2M14 17h2"/>',
    'library': '<path d="M3 4h7v16H3zM10 4h6v16h-6zM17 5l3-1 3 15-3 1zM6 8h1M12 8h2M6 16h1M12 16h2"/>',
    'samples': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M7 8h10M8 16l3-4 2 2 3-4"/>',
    'templates': '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8v3H8zM8 13h3v5H8zM14 13h2m-2 4h2"/>',
    'settings': '<path d="m9 3-.5 3-2 1.2L4 6l-2 3 2.3 2v2L2 15l2 3 2.5-1.2 2 1.2.5 3h4l.5-3 2-1.2L18 18l2-3-2.3-2v-2L20 9l-2-3-2.5 1.2-2-1.2-.5-3z"/><circle cx="11" cy="12" r="3"/>',
    'plugins': '<path d="M9 3v5m6-5v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4m-3 0h6"/>',
    'import': '<path d="M4 8V4h16v16H4v-4M2 12h11m-4-4 4 4-4 4"/>',
    'export': '<path d="M9 4H4v16h16v-5M12 3h9v9M21 3l-11 11"/>',
    'check': '<path d="M5 12l4 4L19 6"/>',
    'saving': '<path d="M20 12a8 8 0 1 1-8-8M15 4l4 1 1 4"/>',
    'dirty': '<circle cx="12" cy="12" r="4" stroke-width="7"/>',
    'failed': '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v1"/>',
    'default_document': '<path d="M5 3h9l5 5v13H5zM14 3v5h5M8 14l2.5 2.5L16 11"/>',
    'play': '<path d="m8 4 12 8-12 8z"/>',
    'pause': '<path d="M8 5v14m8-14v14" stroke-width="3.5"/>',
    'stop': '<rect x="5" y="5" width="14" height="14" rx="1"/>',
    'undo': '<path d="M8 4 3 9l5 5M3 9h10a7 7 0 0 1 0 14" transform="translate(0 -2)"/>',
    'paste': '<path d="M8 5H5v16h14V5h-3M8 3h8v4H8zM8 12h8M8 16h6"/>',
}


def line_icon(name, color):
    """Render bundled vector paths at multiple pixel ratios without platform emoji."""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="1.7" '
           'stroke-linecap="round" stroke-linejoin="round">' + _PATHS[name] + '</svg>')
    renderer = QtSvg.QSvgRenderer(svg.encode())
    icon = QtGui.QIcon()
    for ratio in (1, 2, 3):
        pixmap = QtGui.QPixmap(20 * ratio, 20 * ratio)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        icon.addPixmap(pixmap)
    return icon


def _on_accent(accent):
    channels = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                for value in accent.getRgbF()[:3]]
    luminance = sum(channel * weight for channel, weight in zip(channels, (.2126, .7152, .0722)))
    return "#000000" if luminance >= .179 else "#ffffff"


class PaletteIcon(QtCore.QObject):
    """Keep a button icon in the same palette as its label."""

    def __init__(self, button, name, *, action=None, dim_disabled=False):
        super().__init__(button)
        self.name = name
        self.action = action
        self.dim_disabled = dim_disabled
        self.color = None
        button.installEventFilter(self)
        if button.property("inkRole") == "navigation":
            button.toggled.connect(self.refresh)
        self.refresh()

    def set_name(self, name):
        if name != self.name:
            self.name = name
            self.color = None
            self.refresh()

    def refresh(self):
        button = self.parent()
        palette = button.palette()
        group = (QtGui.QPalette.ColorGroup.Disabled if self.dim_disabled and not button.isEnabled()
                 else QtGui.QPalette.ColorGroup.Active)
        color = palette.color(group, QtGui.QPalette.ColorRole.ButtonText).name()
        if (button.property("inkRole") == "navigation" and button.isChecked()
                and QtWidgets.QApplication.instance().property("inkstructDesktopStyle") == "windows11"):
            color = _on_accent(palette.color(group, QtGui.QPalette.ColorRole.Accent))
        if color != self.color:
            self.color = color
            target = self.action if self.action is not None else button
            target.setIcon(line_icon(self.name, color) if self.name else QtGui.QIcon())

    def eventFilter(self, watched, event):
        kind = event.type()
        if (kind in (QtCore.QEvent.Type.PaletteChange, QtCore.QEvent.Type.Polish)
                or (self.dim_disabled and kind == QtCore.QEvent.Type.EnabledChange)):
            self.refresh()
        return False


def install_shell(window, about):
    """Use existing module indexes and widgets, with persistent external navigation."""
    shell = QtWidgets.QWidget()
    shell.setObjectName('inkstruct_shell')
    body = QtWidgets.QHBoxLayout(shell)
    body.setContentsMargins(0, 0, 0, 0)
    body.setSpacing(0)
    sidebar = QtWidgets.QFrame()
    sidebar.setObjectName('app_navigation')
    sidebar.setFixedWidth(72)
    navigation = QtWidgets.QVBoxLayout(sidebar)
    navigation.setContentsMargins(10, 16, 10, 16)
    navigation.setSpacing(6)
    group = QtWidgets.QButtonGroup(shell)
    group.setExclusive(True)
    window.navigation_buttons = {}
    for index, title, key, shortcut in (
        (0, '采集', 'capture', 'Alt+1'), (1, '生成', 'generate', 'Alt+2'),
        (3, '排版', 'layout', 'Alt+3'), (6, '绘图', 'drawing', 'Alt+7'), (5, '样本库', 'samples', 'Alt+6'),
        (2, '字体库', 'library', 'Alt+4'),
        (4, '模板库', 'templates', 'Alt+5'),
        (7, '插件库', 'plugins', 'Alt+8'),
    ):
        item = QtWidgets.QToolButton()
        item.setObjectName('navigate_' + key)
        item.setProperty('inkRole', 'navigation')
        item.setText(title)
        item.setCheckable(True)
        item.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        item.setAccessibleName(title)
        item.setToolTip(title + f' ({shortcut})')
        group.addButton(item, index)
        window.navigation_buttons[index] = item
        key_action = QtGui.QShortcut(QtGui.QKeySequence(shortcut), shell)
        key_action.activated.connect(item.click)
    button = window.settings_button
    button.setText('设置')
    button.setProperty('inkRole', 'navigation')
    button.setFont(window.navigation_buttons[0].font())
    button.setMinimumSize(0, 0)
    button.setMaximumSize(16777215, 16777215)
    button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    # The native title bar already displays the app name/version. Keep About
    # reachable after retiring the duplicate brand button, without another row.
    about.setShortcut(QtGui.QKeySequence('F1'))
    window.addAction(about)
    sidebar.addAction(about)
    sidebar.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.ActionsContextMenu)
    button.setToolTip('设置 (Ctrl+,) · 侧栏右键查看关于 InkStruct (F1)')
    group.idClicked.connect(window.tabs.setCurrentIndex)
    window.tabs.currentChanged.connect(lambda index: window.navigation_buttons[index].setChecked(True))
    page_policies = [window.tabs.widget(i).sizePolicy().horizontalPolicy() for i in range(window.tabs.count())]

    def active_page_width(index):
        # An inactive editor dock must not determine the minimum width of generation or capture.
        for i, horizontal in enumerate(page_policies):
            page = window.tabs.widget(i)
            if page is None:  # Qt can emit currentChanged while dismantling the stack.
                continue
            policy = page.sizePolicy()
            policy.setHorizontalPolicy(horizontal if i == index else QtWidgets.QSizePolicy.Policy.Ignored)
            page.setSizePolicy(policy)
        window.tabs.updateGeometry()

    window.tabs.currentChanged.connect(active_page_width)
    active_page_width(window.tabs.currentIndex())
    window.navigation_buttons[window.tabs.currentIndex()].setChecked(True)
    # Keep the tab widget as the module owner and API; only its obsolete top bar is hidden.
    window.tabs.tabBar().hide()
    body.addWidget(sidebar)
    body.addWidget(window.tabs, 1)
    window.setCentralWidget(shell)
    window.menuBar().hide()
    window.navigation = group
    window.shell_sidebar = sidebar
    from .studio_navigation import StudioNavigation
    window.studio_navigation = StudioNavigation(window, navigation)
    for first, second in pairwise(window.studio_navigation.order):
        QtWidgets.QWidget.setTabOrder(first, second)


def style_module_pages(window):
    """Presentation only: retain controls, signals, canvas coordinates, and page ownership."""
    collector = window.collector
    root = QtWidgets.QWidget()
    root.setObjectName('capture_workspace')
    column = QtWidgets.QVBoxLayout(root)
    column.setContentsMargins(16, 12, 16, 12)
    column.setSpacing(10)
    title = QtWidgets.QLabel('采集样本')
    title.setProperty('inkRole', 'title')
    heading = QtWidgets.QHBoxLayout()
    heading.addWidget(title, 1)
    actions = QtWidgets.QStackedWidget()
    for page in (collector.single_widget, collector.symbol_widget):
        workspace = page.capture_workspace
        page.layout().removeItem(workspace.heading)
        workspace.heading.setParent(None)
        workspace.heading_title.hide()
        panel = QtWidgets.QWidget()
        panel.setLayout(workspace.heading)
        actions.addWidget(panel)
    actions.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)
    actions.setCurrentIndex(collector.tabs.currentIndex())
    collector.tabs.currentChanged.connect(actions.setCurrentIndex)
    heading.addWidget(actions)
    column.addLayout(heading)
    column.addWidget(collector.takeCentralWidget(), 1)
    collector.setCentralWidget(root)
    def capture_page_size(index):
        # QStackedLayout otherwise takes the tallest hidden page's minimum height.
        # The active page keeps its full minimum; its existing outer scroll handles overflow.
        for number in range(collector.tabs.count()):
            page = collector.tabs.widget(number)
            policy = page.sizePolicy()
            policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Preferred if number == index
                                     else QtWidgets.QSizePolicy.Policy.Ignored)
            page.setSizePolicy(policy)
        collector.tabs.updateGeometry()
        collector.updateGeometry()
    collector.tabs.currentChanged.connect(capture_page_size)
    capture_page_size(collector.tabs.currentIndex())
    for widget in (collector.single_widget, collector.symbol_widget):
        for control, name in ((widget.import_button, 'import'), (widget.save_button, 'check'),
                              (widget.undo_button, 'undo')):
            PaletteIcon(control, name)
        widget.task_help.setProperty('inkRole', 'hint')
    workflow = window.generator.centralWidget()
    workflow.setObjectName('generation_workspace')
    workflow.layout().setContentsMargins(20, 16, 20, 16)
    workflow.layout().setSpacing(12)
    for section in workflow.findChildren(QtWidgets.QGroupBox):
        section.setProperty('inkRole', 'workflowSection')
    for control, name in ((workflow.generate_button, 'play'), (workflow.publish_button, 'library')):
        PaletteIcon(control, name)
    workflow.target_summary.setProperty('inkRole', 'hint')
    workflow.sample_summary.setProperty('inkRole', 'hint')
    workflow.log.setObjectName('generation_log')
    editor = window.editor
    editor.setObjectName('layout_workspace')
    from .editor.source_colors import SourceColors
    editor.source_colors = SourceColors(editor)
    editor.menuBar().setCornerWidget(None, QtCore.Qt.Corner.TopRightCorner)
    editor.export_button.setProperty('inkRole', 'primary')
    PaletteIcon(editor.export_button, 'export')
    templates = window.template_library
    templates.summary.setObjectName('template_selected_summary')
    templates.info.setObjectName('template_resource_info')
