"""Local validation of cold-start ETA corrections for a specific writer and workload."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import median

_HISTORY_LIMIT = 24
_VALIDATION_RUNS = 3
_TRAINING_RUNS = 3


@dataclass(frozen=True)
class EtaHistory:
    folder: Path
    device_id: str

    def bucket(self, motion, transport, command_seconds, motion_seconds):
        # Speed settings, pen depth and firmware changes start a different history.
        density = command_seconds / max(motion_seconds, .001)
        path_type = "motion" if density < .35 else "mixed" if density < .95 else "commands"
        settings = (self.device_id, transport.firmware, *motion[1:5], asdict(motion[5]), path_type)
        key = sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
        return self.folder / key


@dataclass(frozen=True)
class EtaSample:
    route: str
    base_seconds: float
    actual_seconds: float

    @property
    def deviation(self):
        return self.actual_seconds / self.base_seconds


def limited_scale(samples):
    return min(1.2, max(.8, median(sample.deviation for sample in samples)))


def validated_scale(samples):
    if len(samples) < _TRAINING_RUNS + _VALIDATION_RUNS:
        return 1.
    split = len(samples) - _VALIDATION_RUNS
    checks = samples[split:]
    if len({sample.route for sample in checks}) < 2:
        return 1.
    old_errors, new_errors = [], []
    for i, sample in enumerate(checks, split):
        old_errors.append(abs(sample.base_seconds - sample.actual_seconds))
        predicted = sample.base_seconds * limited_scale(samples[:i])
        new_errors.append(abs(predicted - sample.actual_seconds))
    wins = sum(new < old for old, new in zip(old_errors, new_errors))
    if wins < 2 or sum(new_errors) >= .9 * sum(old_errors):
        return 1.
    return limited_scale(samples)


def history_scale(bucket, *, before=None):
    if bucket is None:
        return 1.
    try:
        paths = sorted((p for p in bucket.glob("*.json") if before is None or p.stem < before),
                       reverse=True)[:_HISTORY_LIMIT]
    except OSError:
        return 1.
    samples = []
    for path in reversed(paths):
        try:
            data = json.loads(path.read_bytes())
            sample = EtaSample(**data)
            if not isinstance(sample.route, str) or not sample.route or any(
                    isinstance(value, bool) or not isfinite(value) or value <= 0
                    for value in (sample.base_seconds, sample.actual_seconds)):
                continue
        except (OSError, OverflowError, ValueError, TypeError):
            continue
        samples.append(sample)
    return validated_scale(samples)
