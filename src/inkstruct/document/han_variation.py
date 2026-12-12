"""Versioned document-owned variation; font resources remain immutable."""
import math
from dataclasses import asdict, dataclass

LEGACY = "inkstruct_han_variation_v1"
NATURAL = "inkstruct_han_variation_v2"


def _in_range(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


@dataclass(frozen=True)
class BaselineCurve:
    """Vertical distances are fractions of the row's ink height; positive is down."""
    preset: str = "natural"
    amplitude: float = 0.05
    span: float = 3.5
    tilt: float = 0.38
    ruled_tilt: float = 0.04
    direction: str = "auto"
    protect: bool = True
    points: tuple[tuple[float, float], ...] = ()

    def __post_init__(self):
        if self.preset not in ("natural", "wave", "bold") or self.direction not in ("auto", "up", "down"):
            raise ValueError("未知的自然书写曲线或方向。")
        if (not _in_range(self.amplitude, 0, .16) or not _in_range(self.span, 2, 9)
                or not _in_range(self.tilt, 0, 1) or not _in_range(self.ruled_tilt, 0, 1)
                or type(self.protect) is not bool):
            raise ValueError("自然书写曲线参数超出范围。")
        if not isinstance(self.points, (tuple, list)) or len(self.points) > 128:
            raise ValueError("无效的曲线控制点。")
        points = []
        for point in self.points:
            if (not isinstance(point, (tuple, list)) or len(point) != 2
                    or not _in_range(point[0], 0, 1) or not _in_range(point[1], -2, 2)
                    or (points and point[0] <= points[-1][0])):
                raise ValueError("控制点须按从左到右的顺序排列。")
            points.append(tuple(point))
        if points and (points[0][0] != 0 or points[-1][0] != 1):
            raise ValueError("自定义曲线需包含首尾两个控制点。")
        object.__setattr__(self, "points", tuple(points))


@dataclass(frozen=True)
class HanVariation:
    enabled: bool = False
    seed: int = 0
    strength: float = 0.55
    schema_version: str = NATURAL
    size_strength: float = 0.3
    spacing_strength: float = 0.35
    baseline_strength: float = 0.2
    baseline_curve: BaselineCurve | None = None

    def __post_init__(self):
        if isinstance(self.baseline_curve, dict):
            object.__setattr__(self, "baseline_curve", BaselineCurve(**self.baseline_curve))
        if self.baseline_curve is not None and (
                not isinstance(self.baseline_curve, BaselineCurve) or self.schema_version != NATURAL):
            raise ValueError("自然书写版本与曲线配置不匹配。")
        if self.schema_version not in {LEGACY, NATURAL}:
            raise ValueError("Unknown Han variation version")
        if type(self.enabled) is not bool or type(self.seed) is not int or not 0 <= self.seed <= 2147483647:
            raise ValueError("Chinese variation requires a boolean switch and a seed within 0–2147483647")
        for value in (self.strength, self.size_strength, self.spacing_strength, self.baseline_strength):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError("Chinese variation strengths must be within 0–1")


def variation_record(config):
    record = asdict(config)
    if config.baseline_curve is None:
        record.pop("baseline_curve")
    if config.schema_version == LEGACY:
        for key in ("size_strength", "spacing_strength", "baseline_strength"):
            record.pop(key)
    return record
