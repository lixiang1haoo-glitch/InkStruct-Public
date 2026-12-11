"""Local plotter profiles and physical placement records."""

import json
import math
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from ..resource_catalog import atomic_json, catalog_write
from .grbl import CARTESIAN_REPORT, COREXY_MOTOR_REPORT, DEFAULT_WRITE_FEED, MAX_WRITE_FEED, ControlEvidence, PenDrive, validate_z_feed
from .physical import PaperRegistration, WorkArea, machine_point
from .pressure import PressureHeights


@dataclass(frozen=True)
class DeviceAxes:
    x_scale: float = 1.
    y_scale: float = 1.
    mirror_x: bool = False
    mirror_y: bool = False
    swap: bool = False

    def __post_init__(self):
        if not all(math.isfinite(v) and .0001 <= v <= 10 for v in (self.x_scale, self.y_scale)):
            raise ValueError("X/Y 比例必须在 0.01% 至 1000% 内。")
        if any(type(v) is not bool for v in (self.mirror_x, self.mirror_y, self.swap)):
            raise ValueError("轴向选项无效。")

    def map(self, x, y):
        x *= -self.x_scale if self.mirror_x else self.x_scale
        y *= -self.y_scale if self.mirror_y else self.y_scale
        return (y, x) if self.swap else (x, y)

    def unmap(self, x, y):
        if self.swap:
            x, y = y, x
        return (x / (-self.x_scale if self.mirror_x else self.x_scale),
                y / (-self.y_scale if self.mirror_y else self.y_scale))

    def register(self, paper, measured, *, angle=0., scale=1.):
        return PaperRegistration(machine_point(measured), machine_point(paper), math.cos(angle),
                                 math.sin(angle), scale, self.map(1, 0), self.map(0, 1))

    def measure(self, paper, a, b):
        delta = self.unmap(b[0] - a[0], b[1] - a[1])
        result = PaperRegistration.two_point(paper, ((0., 0.), delta), scale=True)
        return math.atan2(result.sine, result.cosine), result.scale


@dataclass(frozen=True)
class PageAlignment:
    a: tuple[float, float]
    b: tuple[float, float] | None = None
    angle: float = 0.
    scale: float = 1.

    def __post_init__(self):
        object.__setattr__(self, "a", machine_point(self.a))
        if self.b is not None:
            object.__setattr__(self, "b", machine_point(self.b))
            if math.dist(self.a, self.b) < 1.:
                raise ValueError("A、B 两点至少相距 1 mm。")
        if not math.isfinite(self.angle) or not math.isfinite(self.scale) or not .1 <= self.scale <= 10:
            raise ValueError("页面修正数值无效。")

    def validate_size(self, width, height):
        for x, y in (self.a, *((self.b,) if self.b is not None else ())):
            if not (0 <= x <= width and 0 <= y <= height):
                raise ValueError("对位点须位于页面内。")


@dataclass(frozen=True)
class DeviceDatum:
    """A physical reference on one device with one axis calibration.

    Its work-coordinate origin is observed afresh in each connection and is
    deliberately not part of the saved profile.
    """

    id: str
    device_id: str
    axes: DeviceAxes
    label: str
    area: WorkArea | None = None
    checkpoint: tuple[float, float] | None = None

    boot_mode: str = ""  # Empty on legacy paper-corner datums.
    restart_positions: tuple = ()

    @classmethod
    def create(cls, profile, label):
        return cls(uuid4().hex, profile.id, profile.axes, label.strip())

    def __post_init__(self):
        if self.boot_mode not in ("", "zero", "retained", "moving", "manual") or len(self.restart_positions) not in (0, 4):
            raise ValueError("停靠点初始化记录无效。")
        object.__setattr__(self, "restart_positions", tuple(machine_point(p) for p in self.restart_positions))
        if not self.id or not self.device_id or not self.label.strip():
            raise ValueError("请填写纸张限位及基准点名称。")
        if isinstance(self.axes, dict):
            object.__setattr__(self, "axes", DeviceAxes(**self.axes))
        if isinstance(self.area, dict):
            object.__setattr__(self, "area", WorkArea(**self.area))
        if self.checkpoint is not None:
            object.__setattr__(self, "checkpoint", machine_point(self.checkpoint))

    def to_body(self, work_point, origin):
        x, y = machine_point(work_point)
        ox, oy = machine_point(origin)
        return machine_point(self.axes.unmap(x - ox, y - oy))

    def to_work(self, body_point, origin):
        x, y = self.axes.map(*machine_point(body_point))
        ox, oy = machine_point(origin)
        return machine_point((ox + x, oy + y))

    def origin_from_checkpoint(self, work_point):
        if self.checkpoint is None:
            raise ValueError("请先登记备用基准点。")
        x, y = machine_point(work_point)
        dx, dy = self.axes.map(*self.checkpoint)
        return machine_point((x - dx, y - dy))

    @staticmethod
    def _area_between(a, b):
        return WorkArea(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    def to_body_area(self, work_area, origin):
        # Axis swapping and mirroring keep the rectangle axis-aligned.
        ox, oy = machine_point(origin)
        return self._area_between(self.axes.unmap(work_area.left - ox, work_area.top - oy),
                                  self.axes.unmap(work_area.right - ox, work_area.bottom - oy))

    def to_work_area(self, body_area, origin):
        ox, oy = machine_point(origin)
        ax, ay = self.axes.map(body_area.left, body_area.top)
        bx, by = self.axes.map(body_area.right, body_area.bottom)
        return self._area_between((ox + ax, oy + ay), (ox + bx, oy + by))


@dataclass(frozen=True)
class DeviceProfile:
    id: str
    name: str
    port: str
    serial: str = ""
    axes: DeviceAxes = DeviceAxes()
    area: WorkArea | None = None
    offset: tuple[float, float] | None = None
    feed: int = DEFAULT_WRITE_FEED
    datum: DeviceDatum | None = None
    limit_area_enabled: bool = False
    active_pen: str = ""
    pen_heights: tuple = ()
    stop_generation: str = ""
    pen_drive: PenDrive = PenDrive()
    control_evidence: ControlEvidence | None = None
    writing_z_feed: int | None = None
    z_hold_required: bool = False

    @property
    def job_z_feed(self):
        return self.pen_drive.writing_z_feed if self.writing_z_feed is None else self.writing_z_feed

    def accepts_sheet(self, record):
        return bool(self.datum and self.datum.boot_mode and record and record.get("generation") == self.datum.id
                    and record.get("stops", "") == self.stop_generation and record.get("virtual") is not None)

    @property
    def writing_height(self):
        height = dict(self.pen_heights).get(self.active_pen, self.pen_drive.default)
        return height if self.pen_drive.accepts_down(height) else self.pen_drive.default

    @classmethod
    def create(cls, name, port, serial=""):
        return cls(uuid4().hex, name.strip(), port, serial)

    @classmethod
    def from_storage(cls, data):
        profile = cls(**{key: value for key, value in data.items()
                         if key not in {"paper_calibration", "return_after_page"}})
        if "limit_area_enabled" not in data and (profile.area or (profile.datum and profile.datum.area)):
            return replace(profile, limit_area_enabled=True)
        return profile

    def __post_init__(self):
        if not self.id or not self.name.strip() or not self.port:
            raise ValueError("请填写设备名称并选择串口。")
        if isinstance(self.axes, dict):
            object.__setattr__(self, "axes", DeviceAxes(**self.axes))
        if isinstance(self.area, dict):
            object.__setattr__(self, "area", WorkArea(**self.area))
        if isinstance(self.datum, dict):
            object.__setattr__(self, "datum", DeviceDatum(**self.datum))
        if self.datum and (self.datum.device_id != self.id or self.datum.axes != self.axes):
            object.__setattr__(self, "datum", None)
        if self.offset is not None:
            object.__setattr__(self, "offset", machine_point(self.offset))
        if type(self.z_hold_required) is not bool:
            raise ValueError("笔高的电机保持要求无效。")
        if self.writing_z_feed is not None:
            validate_z_feed(self.writing_z_feed)
        if type(self.feed) is not int or not 60 <= self.feed <= MAX_WRITE_FEED:
            raise ValueError(f"XY 运动速度应在 60–{MAX_WRITE_FEED} mm/min 内。")
        if isinstance(self.control_evidence, dict):
            object.__setattr__(self, "control_evidence", ControlEvidence(**self.control_evidence))
        if self.control_evidence is not None and not isinstance(self.control_evidence, ControlEvidence):
            raise ValueError("写字机识别记录无效。")
        if isinstance(self.pen_drive, dict):
            object.__setattr__(self, "pen_drive", PenDrive(**self.pen_drive))
        if not isinstance(self.pen_drive, PenDrive):
            raise ValueError("笔控设置无效")
        heights = tuple((name, float(value)) for name, value in self.pen_heights)
        if (any(not isinstance(name, str) or not name.strip() or not math.isfinite(value)
                for name, value in heights) or len(dict(heights)) != len(heights)
                or (self.active_pen and self.active_pen not in dict(heights))):
            raise ValueError("笔具名称或标定高度无效。")
        object.__setattr__(self, "pen_heights", heights)
        if type(self.limit_area_enabled) is not bool:
            raise ValueError("工作范围开关无效。")


class PlotterProfiles:
    def __init__(self, workspace):
        self.path = Path(workspace) / "plotter-docking.json"
        self.legacy_path = Path(workspace) / "plotter-profiles.json"
        self.lock_path = self.path.with_suffix(".lock")

    def read(self):
        if self.path.exists():
            return json.loads(self.path.read_text("utf-8"))
        data = {"devices": {}, "selected": ""}
        if self.legacy_path.exists():
            previous = json.loads(self.legacy_path.read_text("utf-8"))
            data["selected"] = previous.get("selected", "")
            for key, item in previous["devices"].items():
                # Preserve motor calibration and pen settings. A legacy datum
                # was a user-named paper corner, never a verified parking spot.
                profile = DeviceProfile.from_storage(item)
                self._store_profile(data, replace(profile, datum=None), key)
        return data

    @staticmethod
    def _read_profile(data, key):
        profile = DeviceProfile.from_storage(data["devices"][key])
        supplemental = data.get("corexy_control", {}).get(key)
        if profile.control_evidence is None and supplemental:
            evidence = ControlEvidence(**supplemental)
            if evidence.xy_report == COREXY_MOTOR_REPORT and evidence.drive == profile.pen_drive:
                return replace(profile, control_evidence=evidence)
        return profile

    def devices(self):
        data = self.read()
        return [self._read_profile(data, key) for key in data["devices"]]

    @staticmethod
    def _store_profile(data, profile, key):
        record = asdict(profile)
        evidence = record["control_evidence"]
        supplemental = data.get("corexy_control", {})
        if evidence and evidence["xy_report"] == COREXY_MOTOR_REPORT:
            # Older releases must require commissioning on this device.
            data.setdefault("corexy_control", {})[key] = evidence
            record["control_evidence"] = None
        else:
            supplemental.pop(key, None)
            if evidence and evidence["xy_report"] == CARTESIAN_REPORT:
                evidence.pop("xy_report")
        data["devices"][key] = record

    def stepper_record(self, profile):
        record = self.read().get("stepper_delays", {}).get(profile.id, {})
        # USB identity takes precedence over a port that may have been renumbered.
        if record.get("device") != (profile.serial or profile.port):
            return {}
        return {key: value for key, value in record.items()
                if key in {"pending", "release"} and type(value) is int and 0 <= value < 255}

    @catalog_write
    def save_stepper_record(self, profile, record):
        data = self.read()
        if profile.id not in data["devices"]:
            raise ValueError("写字机档案已移除。")
        records = data.setdefault("stepper_delays", {})
        if record:
            records[profile.id] = {"device": profile.serial or profile.port, **record}
        else:
            records.pop(profile.id, None)
        atomic_json(self.path, data)

    @staticmethod
    def pressure_identity(profile):
        return {"device": profile.serial or profile.port, "drive": asdict(profile.pen_drive),
                "writing_height": profile.writing_height, "hold_required": profile.z_hold_required}

    def pressure_mapping(self, profile, owner):
        data = self.read()
        record = data.get("pressure_mappings", {}).get(profile.id, {}).get(profile.active_pen, {})
        if record.get("owner") != owner or record.get("identity") != self.pressure_identity(profile):
            return None
        try:
            mapping = PressureHeights(**record["heights"])
            mapping.validate(profile.pen_drive)
        except (KeyError, TypeError, ValueError):
            return None
        return mapping

    @catalog_write
    def save_pressure_mapping(self, profile, owner, mapping):
        data = self.read()
        if profile.id not in data["devices"]:
            raise ValueError("写字机档案已移除。")
        current = self._read_profile(data, profile.id)
        identity = self.pressure_identity(profile)
        if current.active_pen != profile.active_pen or self.pressure_identity(current) != identity:
            raise ValueError("当前笔具或笔高已变化，请重新打开设置。")
        mapping.validate(profile.pen_drive)
        pens = data.setdefault("pressure_mappings", {}).setdefault(profile.id, {})
        pens[profile.active_pen] = {"owner": owner, "identity": identity, "heights": asdict(mapping)}
        atomic_json(self.path, data)

    @catalog_write
    def save(self, profile, *, select=True):
        data = self.read()
        self._store_profile(data, profile, profile.id)
        if select:
            data["selected"] = profile.id
        atomic_json(self.path, data)

    @catalog_write
    def rename_device(self, identifier, name):
        data = self.read()
        if identifier not in data["devices"] or not name.strip():
            raise ValueError("请选择已有设备并填写名称。")
        data["devices"][identifier]["name"] = name.strip()
        atomic_json(self.path, data)

    @catalog_write
    def remove_device(self, identifier):
        data = self.read()
        if identifier not in data["devices"]:
            raise ValueError("该写字机档案已移除。")
        del data["devices"][identifier]
        for section in ("paper_marks", "reconnect_positions", "device_jog_steps", "stepper_delays",
                        "corexy_control", "pressure_mappings"):
            data.get(section, {}).pop(identifier, None)
        if data["selected"] == identifier:
            data["selected"] = next(iter(data["devices"]), "")
        atomic_json(self.path, data)

    def device_jog_step(self, identifier):
        return self.read().get("device_jog_steps", {}).get(identifier, 1)

    @catalog_write
    def save_device_jog_step(self, identifier, step):
        data = self.read()
        if identifier not in data["devices"]:
            raise ValueError("该写字机档案已移除。")
        steps = data.setdefault("device_jog_steps", {})
        if steps.get(identifier, 1) != step:
            steps[identifier] = step
            atomic_json(self.path, data)

    @catalog_write
    def import_marks(self, profile, marks):
        data = self.read()
        records = data.setdefault("paper_marks", {}).setdefault(profile.id, {})
        additions = {key: {"mark": machine_point(point)} for key, point in marks.items() if key not in records}
        if additions:
            records.update(additions)
            atomic_json(self.path, data)

    def sheets(self, profile):
        return self.read().get('paper_marks', {}).get(profile.id, {})

    def sheet(self, profile, key):
        return self.sheets(profile).get(key)

    @catalog_write
    def save_sheet(self, profile, key, mark, virtual, source, *, layout=None):
        data = self.read()
        records = data.setdefault("paper_marks", {}).setdefault(profile.id, {})
        entry = {"mark": machine_point(mark)}
        if virtual is not None:
            if not profile.datum or not profile.datum.boot_mode:
                raise ValueError("请先完成停靠点初始化。")
            entry.update(generation=profile.datum.id, stops=profile.stop_generation, virtual=machine_point(virtual), source=source)
        if layout:
            entry["layout"] = layout
        if records.get(key) != entry:
            records[key] = entry
            atomic_json(self.path, data)

    @catalog_write
    def move_dock(self, profile, old_origin, new_origin):
        data = self.read()
        stored = data["devices"].get(profile.id)
        if stored is None or self._read_profile(data, profile.id) != profile:
            raise ValueError("设备档案已变化，请重新读取后再设定停靠点。")
        old_datum = profile.datum
        if old_datum is None or not old_datum.boot_mode:
            raise ValueError("请先确认当前停靠点。")

        def rebase(point):
            return old_datum.to_body(old_datum.to_work(point, old_origin), new_origin)

        area = None
        if old_datum.area is not None:
            work = old_datum.to_work_area(old_datum.area, old_origin)
            if profile.limit_area_enabled:
                work.require(new_origin, "新停靠点")
            area = old_datum.to_body_area(work, new_origin)
        datum = replace(old_datum, id=uuid4().hex, area=area, restart_positions=(),
                        checkpoint=rebase(old_datum.checkpoint) if old_datum.checkpoint is not None else None)
        updated = replace(profile, datum=datum)
        records = data.get("paper_marks", {}).get(profile.id, {})
        count = 0
        for record in records.values():
            if profile.accepts_sheet(record):
                record.update(virtual=rebase(record["virtual"]), generation=datum.id)
                count += 1
        self._store_profile(data, updated, profile.id)
        data.get("reconnect_positions", {}).pop(profile.id, None)
        atomic_json(self.path, data)
        return updated, count

    @catalog_write
    def exchange_checkpoint(self, profile, checkpoint=None):
        data = self.read()
        checkpoints = data.setdefault("reconnect_positions", {})
        previous = checkpoints.pop(profile.id, None)
        if checkpoint:
            checkpoints[profile.id] = checkpoint
        if previous or checkpoint:
            atomic_json(self.path, data)
        return previous
