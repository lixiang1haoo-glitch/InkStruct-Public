"""Map font pressure samples onto the configured device's Z coordinates."""

from bisect import bisect_left
from dataclasses import dataclass
from itertools import accumulate, pairwise
from math import dist


@dataclass(frozen=True)
class PressureHeights:
    light: float
    heavy: float

    def validate(self, drive):
        if not all(type(z) in (int, float) and drive.accepts_down(z) for z in (self.light, self.heavy)):
            raise ValueError("轻笔和重笔高度都必须位于触纸方向，且距抬笔位置至少 0.1 mm。")
        depth = (self.heavy - self.light) * (1 if drive.positive else -1)
        if round(depth, 3) < 0.001:
            raise ValueError("请将重笔设在轻笔往触纸方向再深入的位置。")

    def height(self, value):
        return round(self.light + value * (self.heavy - self.light), 3)

    def for_stroke(self, stroke):
        values = stroke.pressures
        known = [(i, value) for i, value in enumerate(values) if value is not None]
        if not known:
            return ()
        positions = tuple(accumulate((dist(a, b) for a, b in pairwise(stroke.points)), initial=0.))
        indices, samples = zip(*known)
        heights = []
        for index, value in enumerate(values):
            if value is None:
                after = bisect_left(indices, index)
                if after == 0:
                    value = samples[0]
                elif after == len(indices):
                    value = samples[-1]
                else:
                    a, b = indices[after - 1], indices[after]
                    length = positions[b] - positions[a]
                    fraction = (positions[index] - positions[a]) / length if length else (index - a) / (b - a)
                    value = samples[after - 1] + fraction * (samples[after] - samples[after - 1])
            heights.append(self.height(value))
        return tuple(heights)
