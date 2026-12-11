"""Versioned extension IDs and their narrowly scoped host permissions."""

HOOK_TITLES = {
    "generation.provider": "生成字形",
    "layout.paginate": "调整分页",
    "layout.decorate": "添加装饰笔迹",
    "plotter.suggest": "调整书写进给",
    "plotter.start_at": "选择续写起笔",
    "document.import": "从文件导入内容",
    "document.export": "导出文档内容",
    "ui.render": "打开插件面板",
}

HOOK_PERMISSIONS = {
    "generation.provider": frozenset({"generation.samples.read", "generation.candidates.propose"}),
    "layout.paginate": frozenset({"layout.blocks.read", "layout.pagination.propose"}),
    "layout.decorate": frozenset({"layout.geometry.read", "layout.decoration.propose"}),
    "plotter.suggest": frozenset({"plotter.job.read", "plotter.settings.propose"}),
    "plotter.start_at": frozenset({"plotter.plan.read", "plotter.start_at.propose"}),
    "document.import": frozenset({"document.input.read", "document.content.propose"}),
    "document.export": frozenset({"document.snapshot.read", "document.output.propose"}),
    "ui.render": frozenset({"ui.contribute", "ui.view.propose"}),
}

PERMISSION_TEXT = {
    "ui.contribute": "在宿主界面添加操作和弹窗",
    "ui.view.propose": "提供自定义面板的显示内容",
    "plotter.plan.read": "查看本页的笔画和执行顺序",
    "plotter.start_at.propose": "在你确认后提交所选起笔位置",
    "plotter.pressure.propose": "在你操作时试调笔高并保存轻笔与重笔标定",
    "plotter.orientation.propose": "为当前页选择摆放方向，并要求重新对位",
    "drawing.document.create": "把生成的横线保存为新绘图并打开",
    "generation.samples.read": "查看你为本次生成提供的笔迹样本",
    "generation.candidates.propose": "提供可核对的字形候选",
    "layout.blocks.read": "查看当前文档的内容块和顺序",
    "layout.pagination.propose": "提出分页和连排建议",
    "layout.geometry.read": "查看当前页的可写区域与字形边界",
    "layout.decoration.propose": "提出可预览的装饰笔迹",
    "plotter.job.read": "查看当前作业的笔画数量、距离和进给参数",
    "plotter.settings.propose": "提出本次作业的书写参数建议",
    "document.input.read": "读取你为本次导入选择的文件副本",
    "document.content.propose": "提供可预览的文档内容",
    "document.snapshot.read": "查看本次选中的文档快照",
    "document.output.propose": "提供待保存的导出文件内容",
}
