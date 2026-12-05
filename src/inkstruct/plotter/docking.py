"""Evidence used to bind a physical docking point to a controller session."""

from dataclasses import asdict, dataclass
from math import dist

from ..document.schema import digest
from .grbl import PEN_UP, STATIONARY_TOLERANCE_MM, Z_TOLERANCE_MM
from .physical import WorkArea, machine_point


def idle_xy(status, up=PEN_UP):
    if (status is None or status.state != "Idle" or not status.position
            or abs(status.position[2] - up) > Z_TOLERANCE_MM):
        raise ValueError("请抬笔、停稳并重新读取位置。")
    return machine_point(status.position[:2])


def at_zero(point):
    return dist(point, (0., 0.)) <= STATIONARY_TOLERANCE_MM


@dataclass
class DockTrial:
    connection: str
    origin: tuple
    trial_axes: object = None
    area: WorkArea | None = None


def reconnect_key(profile):
    parts = [profile.id, profile.serial, asdict(profile.axes), profile.datum.id]
    if profile.pen_drive.positive or profile.pen_drive.last_axis:
        parts.append({"positive": profile.pen_drive.positive, "last_axis": profile.pen_drive.last_axis})
    return digest(parts)


def idle_checkpoint(profile, frame, status):
    if frame is None or not profile.serial or not profile.datum or profile.datum.boot_mode not in ("zero", "retained"):
        return None
    xy = idle_xy(status, profile.pen_drive.up)
    if status.offset is None or at_zero(xy):
        return None
    return dict(schema="dock-idle-v1", identity=reconnect_key(profile), xy=xy,
                offset=status.offset, frame=machine_point(frame))


def restored_frame(profile, saved, status):
    xy = idle_xy(status, profile.pen_drive.up)
    if (at_zero(xy) or status.offset is None or not profile.serial or not profile.datum
            or profile.datum.boot_mode not in ("zero", "retained") or not saved or saved.get("schema") != "dock-idle-v1"
            or saved.get("identity") != reconnect_key(profile)
            or tuple(saved["offset"]) != tuple(status.offset)
            or dist(xy, machine_point(saved["xy"])) > STATIONARY_TOLERANCE_MM):
        return None
    return machine_point(saved["frame"])


def dock_from_mark(axes, virtual, work):
    dx, dy = axes.map(*machine_point(virtual))
    x, y = machine_point(work)
    return machine_point((x - dx, y - dy))
