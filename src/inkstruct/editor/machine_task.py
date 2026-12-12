"""Read only the controller's decisions. Displaying a task never starts an operation."""

from dataclasses import dataclass
from math import dist

from ..plotter.docking import idle_xy
from ..plotter.grbl import XY_TOLERANCE_MM


@dataclass(frozen=True)
class Task:
    title: str
    detail: str
    picture: str = ""
    tone: str = "blue"
    action: str = ""
    rows: tuple = ()
    page_action: bool = False


def minutes(seconds):
    if seconds is None:
        return "—"
    minute, second = divmod(round(seconds), 60)
    hour, minute = divmod(minute, 60)
    return (f"{hour} 时 " if hour else "") + f"{minute} 分 {second:02d} 秒"


def disconnected(panel, retained):
    if not panel.profile:
        return Task("添加写字机", "选择要使用的设备和串口。已登记的设备可直接连接。", "connect",
                    action="添加设备…")
    port = panel.available_port()
    rows = (("连接方式", "串口"), ("端口", port or panel.profile.port or "未找到"))
    if retained or panel.done or panel.uncertain:
        total = len(panel.paper_page.strokes) if panel.paper_page else 0
        if total:
            rows = (("已确认完成", f"{panel.done:,} / {total:,} 笔"),)
        if retained:
            return Task("设备状态待核对", "串口已保留。请保持纸张和笔架位置，重新读取设备状态。",
                        tone="red", action=panel.link_button.text(), rows=rows)
        return Task("需要重新连接", "请保持原稿和笔架位置，连接后核对位置与书写记录。",
                    tone="amber", action="重新连接" if port else "设备管理…", rows=rows)
    if not port:
        return Task("未找到设备串口", "请检查连接，在设备管理中刷新串口或切换设备。",
                    "connect", "amber", "设备管理…", rows)
    if getattr(panel, "report_error", False) and panel.report.text():
        return Task("连接前请检查设备", panel.report.text(), "connect", "red", "重新连接", rows)
    return Task("等待连接", "可直接连接已登记的写字机。添加或切换设备请打开设备管理。",
                "connect", action="连接写字机", rows=rows)


def stationary_task(panel, blocker, ready, retained, history, summary):
    if panel.busy or panel.closing:
        title = {"connect": "正在连接", "disconnect": "正在断开", "startup-rest": "正在读取位置"}.get(
            panel.busy, "正在关闭" if panel.closing else "正在等待设备")
        return Task(title, "请等待设备响应。" if panel.busy == "connect" else blocker)
    if not panel.device:
        return disconnected(panel, retained)
    if panel.startup_pending or panel.stepper_motion_blocker:
        return Task("请核对设备状态", blocker, tone="amber", action="设备管理…")
    if not panel.datum_located:
        if panel.needs_control_probe or not panel.has_dock:
            return Task("初始化写字机", "请先核对运动方向和笔高，再设置停靠点并校准轴线。",
                        "connect", action=panel.initialize_button.text())
        hint = ("笔尖已在原停靠点时可直接确认。否则请在设备管理中抬笔点动到原停靠点，或使用已实测的纸面原点恢复。"
                if panel.pen_raised else "请先展开手动控制并抬笔，再确认笔尖位于原停靠点。")
        return Task("恢复停靠点", hint, "recover", "amber", panel.initialize_button.text())
    if panel.progress_error:
        return Task("本页准备失败" if not panel.paper_page else "无法读取本页记录",
                    panel.progress_error, tone="red")
    if not ready:
        return Task("正在准备本页" if panel.candidate else "等待排版结果", blocker)
    # A successful return releases a temporary registration. This must not
    # replace the completion receipt with a request to align the finished sheet.
    if history.current and panel.done == len(panel.paper_page.strokes) and not panel.uncertain and not panel.outdated_progress:
        return completed_task(panel, history, summary)
    if panel.help_target is panel.align_button:
        turned = panel.page_orientation is not None
        hint = (f"本页按 {panel.page_orientation}° 摆放，请重新确认纸面原点。" if turned
                else "选择纸面原点，再把笔尖移到纸上对应的位置。")
        return Task("重新对位" if turned else "设置纸面原点", hint, "align",
                    "amber" if turned else "blue", panel.align_button.text(),
                    (("设备停靠点", "已确认", "green"), ("纸面原点", "待设置", "blue")))
    if panel.help_target is panel.pen_button:
        return Task("请先抬笔", blocker, tone="amber", action="抬笔")
    if panel.help_target is panel.dry_button:
        return Task("请先抬笔试走", "纸面原点已记录。试走时笔架沿本页路径移动，全程保持抬笔。",
                    "trial", action=panel.dry_button.text(),
                    rows=(("纸面原点", "已确认", "green"), ("当前方向试走", "待检查", "blue")))
    if blocker:
        error = panel.plan_error or panel.placement_error or panel.area_problem or not panel.paper_page.strokes
        return Task("本页暂时无法书写" if error else "准备书写", blocker, tone="red" if error else "blue")
    if panel.outdated_progress:
        return Task("旧作业无法续写", "请检查原稿。更换空白纸后才能从第一笔重新书写。", tone="amber")
    if panel.done and panel.done == len(panel.paper_page.strokes):
        return Task("本页已有书写记录", "请核对原稿和笔架位置。如需重写，请先更换空白纸。",
                    tone="amber", rows=(("已确认笔序", f"第 {panel.done:,} 笔"),))
    if panel.uncertain or panel.done:
        return Task("核对断点" if panel.uncertain else "核对续写位置",
                    panel.confirmed_stroke_text(panel.done) + "。请核对原稿上的笔迹与当前对位。", tone="amber",
                    rows=(("待核对" if panel.uncertain else "下一笔", f"第 {panel.done + 1:,} 笔", "blue"),))
    rows = (("停靠点与纸面原点", "已确认", "green"),)
    if panel.job and panel.orientation_trial_job is panel.job:
        rows += (("抬笔试走", f"{panel.page_orientation or 0}° 已通过", "green"),)
    return Task("可以开始书写", "请核对纸张的位置和方向，确认纸面固定。", tone="green", rows=rows)


def completed_task(panel, history, summary):
    current = history.current
    if summary:
        rows = tuple((f"第 {item.index + 1} 页", f"{item.strokes:,} 笔", "green") for item in history.pages)
        return Task("本次书写汇总", "以下各页均已完成。可返回本页核对书写结果。", "complete", "green",
                    "完成作业", rows + (("合计", f"{history.total_strokes:,} 笔"),
                    ("已记录用时" if history.partial_time else "总用时", minutes(history.elapsed_seconds)),
                    ("累计距离", f"{history.distance_mm:,.1f} mm")), page_action=True)
    try:
        parked = dist(idle_xy(panel.device, panel.profile.pen_drive.up), panel.frame) <= XY_TOLERANCE_MM
    except (TypeError, ValueError):
        parked = False
    if history.next_index is not None:
        number = history.next_index + 1
        angle = panel.orientation_for(panel.snapshot, history.next_index, panel.template) or 0
        hint = "笔架已回停靠点。" if parked else "换纸前请先核对笔架位置。"
        return Task("请更换纸张", f"{hint}请按 {angle}° 摆放第 {number} 页。",
                    "change", "amber", "已换纸，核对方向",
                    ((f"第 {current.index + 1} 页", "已完成", "green"),
                     (f"第 {number} 页", "待换纸", "blue")), page_action=True)
    detail = "笔架已回停靠点，可以取下纸张。" if parked else "请先核对笔架位置，再取下纸张。"
    return Task("本页已写完", detail, tone="green", action="查看作业汇总", page_action=True,
                rows=((f"第 {current.index + 1} 页", f"{current.strokes:,} 笔已完成", "green"),
                      ("笔架", "已回停靠点" if parked else "请核对位置", "green" if parked else "amber"),
                      ("已记录用时" if current.partial_time else "本页用时", minutes(current.elapsed_seconds)),
                      ("书写距离", f"{current.distance_mm:,.1f} mm")))
