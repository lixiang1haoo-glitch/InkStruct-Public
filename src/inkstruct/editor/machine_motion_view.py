"""Read-only presentation of a single in-flight plotter operation."""

from dataclasses import dataclass
from math import isfinite
from time import monotonic

from ..plotter.grbl import Z_TOLERANCE_MM


@dataclass(frozen=True)
class MotionView:
    stage: str
    title: str
    description: str
    primary_text: str
    primary_enabled: bool
    stop_enabled: bool
    paused: bool
    pending: bool
    complete_page: bool
    done: int
    total: int
    remaining: int
    percent: int | None
    elapsed: str
    eta: str
    written: str
    distance_left: str
    feed: str
    progress_label: str
    pen_text: str


def clock_text(seconds):
    if seconds is None or not isfinite(seconds) or seconds < 0:
        return "—"
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes:02d}:{seconds:02d}"


def distance_text(mm):
    return f"{mm:,.1f}".removesuffix(".0") + " mm"


def trial_pen_text(panel, control):
    # An idle device snapshot taken before this trial can report the opposite height.
    report = control.preview_report
    if (not report or monotonic() - report[0] > 1 or control.stop_requested.is_set()
            or control.manual_reference_lost or panel.pen_height_uncertain or not panel.device):
        return "待确认"
    status = report[1]
    if not status.position or status.offset != panel.device.offset or status.state not in {"Idle", "Run"}:
        return "待确认"
    height = status.position[2]
    if abs(height - control.drive.up) <= Z_TOLERANCE_MM:
        return "已抬笔"
    if abs(height - panel.profile.writing_height) <= Z_TOLERANCE_MM:
        return "已落笔"
    return "待确认"


def motion_view(panel) -> MotionView | None:
    if not panel.is_moving or (control := getattr(panel.worker, "control", None)) is None:
        return None
    recovering = panel.busy in {"write", "dry"} and (
        control.returning_after_stop or bool(getattr(panel.worker, "page_failure", None)))
    if recovering:
        stage = "return" if control.recovery_docking else "other"
    elif panel.busy in {"return", "page-return"}:
        stage = "return"
    elif panel.busy in {"write", "dry"}:
        stage = panel.busy
    else:
        stage = "other"
    stopping = control.stop_requested.is_set()
    finishing = stage == "write" and control.finish_stroke.is_set()
    requested = control.pause_at_idle.is_set()
    # The worker acknowledges pause after the controller queue has drained.
    # A cleared request with the old paused acknowledgement means resume is in flight.
    acknowledged = panel.motion_phase == "paused"
    paused = requested and acknowledged and not stopping
    pending = stopping or finishing or requested != acknowledged or panel.motion_phase == "pausing"
    can_toggle = (not panel.closing and not pending and control.accepting_manual
                  and control.requested_height is None)
    action = {"write": "书写", "dry": "试走", "return": "回停", "other": "操作"}[stage]
    primary = ("继续" if paused else "暂停") + action
    page = panel.job if panel.busy in {"write", "dry", "page-return"} else None
    count = len(page.strokes) if page else 0
    journal = panel.journal if page and panel.busy != "dry" else None
    skipped = journal.skipped_prefix if journal else 0
    cursor = panel.progress.value() if panel.busy == "dry" else panel.done
    total = count - skipped
    done = min(total, max(0, cursor - skipped))
    complete_page = (panel.busy == "page-return" and not panel.interrupted_return
                     and not skipped and count > 0 and done == count)
    percent = None
    if total:
        percent = 100 if done == total else min(99, round(done * 100 / total))

    if stopping:
        title, description, primary = "正在停止", "已请求停止，正在等待设备停稳。", "正在停止…"
    elif finishing:
        title, description, primary = "正在写完当前笔", "抬笔后将保留本页进度。", "正在收尾…"
    elif pending:
        if requested or panel.motion_phase == "pausing":
            title, description, primary = "正在等待设备暂停", "请等待已发送的行程停稳。", "正在暂停…"
        else:
            title, description, primary = f"正在继续{action}", "正在等待设备响应。", "正在继续…"
    elif paused:
        title = action + "已暂停"
        description = "请确认回停路径畅通。" if stage == "return" else "设备已停稳，请保持纸张位置不变。"
        if stage == "write":
            description = "请保持纸张位置不变。继续书写后更新剩余时间。"
    elif recovering and stage != "return":
        title = "书写中断" if panel.busy == "write" else "试走中断"
        description = "正在核对停机位置并抬笔，请等待设备反馈。"
    elif stage == "return":
        title = "正在回停靠点"
        description = "本页已写完，笔架回停后再取纸。" if complete_page else "请等待笔架回到停靠点。"
    elif total and done == total:
        title, description = f"正在结束{action}", "正在等待设备确认抬笔和停稳。"
    elif stage == "dry":
        title, description = "正在抬笔试走", "检查笔尖是否始终在纸张范围内。"
    elif stage == "write":
        title = "正在书写"
        order = "原笔序" if panel.original_order.isChecked() else "优化后的笔序"
        description = f"正在按{order}书写，请勿移动纸张。"
    else:
        title, description = "正在执行设备操作", "请等待设备停稳。"

    written = left = elapsed = eta = feed = "—"
    if journal:
        elapsed = clock_text(journal.elapsed())
        if journal.partial_time and not skipped:
            elapsed = "≥ " + elapsed if journal.elapsed() else "—"
    if stage == "write":
        if not paused and not pending:
            eta = clock_text(panel.remaining_seconds)
        if panel.active_write_feed:
            feed = f"{panel.active_write_feed[0]:,} mm/min"
        timing = panel.page_timing
        if timing and len(timing.remaining_ink) == count + 1:
            ink = timing.remaining_ink
            left = distance_text(ink[done + skipped])
            written = distance_text(ink[skipped] - ink[done + skipped])
    label = "试走进度" if stage == "dry" else "本次续写" if skipped else "本页进度"
    pen = trial_pen_text(panel, control) if stage == "dry" else "—"
    return MotionView(stage, title, description, primary, can_toggle, not panel.closing and not stopping,
                      paused, pending, complete_page, done, total, total - done, percent, elapsed,
                      eta, written, left, feed, label, pen)
