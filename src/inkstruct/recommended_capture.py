"""The three issued research recording stages and their writer-specific queues."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

SOURCE_PREFIX = 'builtin:research-v1:'
CUMULATIVE_PREFIX = SOURCE_PREFIX + 'cumulative:'
STAGES = {
    'components150': ('起步 · 150 字', 150),
    'components450': ('推荐 · 450 字', 450),
    'components950': ('扩展 · 950 字', 950),
}
LEGACY_STAGE_SIZES = {'starter32': 32, 'add68': 68, 'add300': 300}
LEGACY_TOTALS = {'starter32': 32, 'add68': 100, 'add300': 400}


@dataclass(frozen=True)
class RecordingStage:
    key: str
    entries: tuple[tuple[str, int, int], ...]

    @property
    def title(self):
        return STAGES[self.key][0]

    @property
    def source(self):
        return CUMULATIVE_PREFIX + self.key


def stage_key(source):
    prefix = CUMULATIVE_PREFIX if source.startswith(CUMULATIVE_PREFIX) else SOURCE_PREFIX
    key = source.removeprefix(prefix)
    return key if source.startswith(prefix) and (key in STAGES or key in LEGACY_TOTALS) else None


def stage_size(source):
    key = stage_key(source)
    if key is None:
        return None
    if key in STAGES:
        return STAGES[key][1]
    return LEGACY_TOTALS[key] if source.startswith(CUMULATIVE_PREFIX) else LEGACY_STAGE_SIZES[key]


@lru_cache(maxsize=1)
def recording_stages():
    from .v634.recommend import recorded_order

    order = recorded_order()
    return {key: RecordingStage(key, tuple((c, 1, i) for i, c in enumerate(order[:size])))
            for key, (_, size) in STAGES.items()}


def qualifies(sample, graph):
    return any(any((p.x, p.y) != (stroke.points[0].x, stroke.points[0].y) for p in stroke.points[1:])
               for stroke in sample.strokes)



def remaining_entries(catalog, writer, stage, structures, cancelled=lambda: False):
    """Check current local Han samples, including attributed imports and legacy tasks."""
    from .capture_management import valid_writer
    from .sample_library import read_file
    from .samples import parse_raw_sample

    if not valid_writer(writer):
        raise ValueError('请选择书写者')
    root = catalog.task_root('han') / 'samples' / writer
    missing = {char for char, _, _ in stage.entries}
    codepoints = {f'U+{ord(char):04X}': char for char in missing}
    graphs = {}
    for folder in root.iterdir() if root.is_dir() else ():
        if cancelled() or not missing:
            break
        codepoint = folder.name.upper()
        folder_char = codepoints.get(codepoint)
        if codepoint.startswith('U+') and folder_char not in missing:
            continue
        for path in folder.glob('*.json'):
            if cancelled() or not missing or (folder_char and folder_char not in missing):
                break
            try:
                sample = parse_raw_sample(read_file(path), path, expected_writer=writer)
                char = sample.character
                if char not in missing or (folder_char and folder_char != char):
                    continue
                if char not in graphs:
                    graphs[char] = structures.get(char)
                if qualifies(sample, graphs[char]):
                    missing.remove(char)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                continue
    return tuple(entry for entry in stage.entries if entry[0] in missing)
