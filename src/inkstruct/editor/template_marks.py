"""Stage device-local paper marks until the edited template has its final identity."""

from dataclasses import dataclass

from PySide6 import QtGui, QtWidgets as W

from .machine_alignment import AlignmentCanvas, page_context, template_family


@dataclass(frozen=True)
class PendingMark:
    geometry: str
    profile: object
    store: object
    point: tuple
    virtual: tuple | None


def machine_panel(owner):
    widget = owner.editor_context or owner
    while widget is not None:
        panel = getattr(widget, "machine_panel", None)
        if panel is not None:
            return panel
        widget = widget.parentWidget()
    return None


def choose_mark(owner):
    panel = machine_panel(owner)
    if panel is None or not panel.profile:
        owner.error.setText("请先在写字机设备管理中选择本机设备。")
        return
    page = owner.current_layout()
    profile = panel.profile
    session = panel.connection_id
    key, size, _, _ = page_context(owner.template, layout=page)
    stored = panel.store.sheet(profile, key) or {}
    pending = owner.pending_marks.get((profile.id, page.layout_id))
    point = pending.point if pending and pending.geometry == key else stored.get("mark")
    virtual = pending.virtual if pending and pending.geometry == key else None
    dialog = W.QDialog(owner)
    dialog.setWindowTitle(f"纸面原点 · {page.label} · {profile.name}")
    dialog.resize(590, 620)
    box = W.QVBoxLayout(dialog)
    image = (
        QtGui.QImage.fromData(page.background.png_bytes()) if page.background else QtGui.QImage()
    )
    canvas = AlignmentCanvas(size, image)
    canvas.editable = True
    box.addWidget(canvas, 1)
    info = W.QLabel("点击纸面上的印刷标记。需要实测时，将抬起的笔尖移到该标记。")
    box.addWidget(info)
    pad = panel.motion_controls(panel.jog)
    box.addWidget(pad)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel)
    measure = buttons.addButton("读取笔尖位置", W.QDialogButtonBox.ActionRole)
    save = buttons.addButton("采用此原点", W.QDialogButtonBox.AcceptRole)
    box.addWidget(buttons)

    def refresh():
        connected = bool(
            panel.device
            and panel.profile == profile
            and panel.connection_id == session
            and panel.datum_located
            and not panel.busy
        )
        panel.refresh_motion_controls(pad, connected)
        measure.setEnabled(bool(connected and point and panel.pen_raised))
        save.setEnabled(bool(point))
        canvas.points = [("纸面原点", point)] if point else []
        canvas.update()

    def pick(x, y):
        nonlocal point, virtual
        point, virtual = (round(x, 3), round(y, 3)), None
        info.setText("已选标记。可采用此点，或将笔尖移到标记后读取位置。")
        refresh()

    def read():
        target = point

        def confirmed(status):
            nonlocal virtual
            if (
                not dialog.isVisible()
                or panel.profile != profile
                or panel.connection_id != session
                or not panel.datum_located
                or target != point
            ):
                return
            physical = panel._require_datum_reading(status)
            virtual = profile.datum.to_body(physical, panel.frame)
            info.setText("已读取笔尖位置。保存模板后生效。")

        panel.capture_position(confirmed, datum=True)

    measure.clicked.connect(read)
    save.clicked.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    canvas.picked.connect(pick)
    panel.machine_state.connect(refresh)
    refresh()
    try:
        if dialog.exec() == W.QDialog.Accepted and point:
            owner.pending_marks[(profile.id, page.layout_id)] = PendingMark(
                key, profile, panel.store, tuple(point), virtual
            )
    finally:
        panel.machine_state.disconnect(refresh)
        dialog.deleteLater()


def save_marks(owner, saved):
    for (device, layout_id), item in owner.pending_marks.items():
        original = next((p for p in owner.template.layouts if p.layout_id == layout_id), None)
        if not original or page_context(owner.template, layout=original)[0] != item.geometry:
            continue
        page = next((p for p in saved.layouts if p.layout_id == layout_id), None)
        profile = next((p for p in item.store.devices() if p.id == device), None)
        if not page or not profile:
            continue
        key, size, _, title = page_context(saved, layout=page)
        virtual = (
            item.virtual
            if (
                profile.datum == item.profile.datum
                and profile.stop_generation == item.profile.stop_generation
            )
            else None
        )
        old = item.store.sheet(profile, key) or {}
        if virtual is None and tuple(old.get("mark", ())) == item.point:
            continue
        item.store.save_sheet(
            profile,
            key,
            item.point,
            virtual,
            page.source_page or 1,
            layout={
                "family": template_family(saved, None),
                "size": list(size),
                "title": f"{saved.name} · {title}",
            },
        )
    if owner.pending_marks and getattr(owner, "editor_context", None) is not None:
        panel = machine_panel(owner)
        if panel is not None:
            panel.marker_context_changed.emit()
