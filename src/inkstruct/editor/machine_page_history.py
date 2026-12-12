"""Presentation-only receipts for pages confirmed back at the dock this session."""

from dataclasses import dataclass
from time import monotonic
from weakref import ref

from ..plotter.write_session import lengths


@dataclass(frozen=True)
class CompletedPage:
    index: int
    strokes: int
    distance_mm: float
    elapsed_seconds: float
    orientation: int
    partial_time: bool


@dataclass(frozen=True)
class PageSummary:
    pages: tuple[CompletedPage, ...] = ()
    current: CompletedPage | None = None
    next_index: int | None = None

    @property
    def total_strokes(self):
        return sum(page.strokes for page in self.pages)

    @property
    def distance_mm(self):
        return sum(page.distance_mm for page in self.pages)

    @property
    def elapsed_seconds(self):
        return sum(page.elapsed_seconds for page in self.pages)

    @property
    def partial_time(self):
        return any(page.partial_time for page in self.pages)


def _context(panel, snapshot):
    return (panel.store.path, panel.profile.id if panel.profile else None,
            hasattr(panel, "layout_document"), snapshot.document_id,
            snapshot.page_profile.width_mm, snapshot.page_profile.height_mm)


class PageHistory:
    """Keep only receipts belonging to the open layout and drawing, never motion authority."""

    def __init__(self):
        self._records = {}
        self._run = None

    def bind(self, panel, snapshot):
        """Keep unchanged pages across reflow without retaining a closed document's ink."""
        key = _context(panel, snapshot)
        for context, records in list(self._records.items()):
            for index, (page_ref, result) in list(records.items()):
                page = page_ref()
                if page is None:
                    del records[index]
                elif key == context:
                    updated = snapshot.pages[index] if index < len(snapshot.pages) else None
                    if (updated is None or updated.source_layout != page.source_layout or
                            updated.background != page.background or updated.paint_ops != page.paint_ops):
                        del records[index]
                    else:
                        records[index] = ref(updated), result
            if not records:
                del self._records[context]
        return set(self._records.get(key, ()))

    def begin(self, panel):
        # A rewrite supersedes the earlier receipt only when submission succeeded.
        key = _context(panel, panel.snapshot)
        previous = self._records.get(key, {}).pop(panel.paper_page.index, None)
        self._run = (key, ref(panel.paper_page), panel.connection_id, monotonic(),
                     previous[1] if previous else None)

    def returned(self, panel):
        if not self._run:
            return
        key, page_ref, connection, started, previous = self._run
        self._run = None
        page = page_ref()
        if (page is None or page is not panel.paper_page or connection != panel.connection_id or
                key != _context(panel, panel.snapshot) or page.index not in panel.completed_pages):
            return
        journal = panel.journal
        prefix = journal.skipped_prefix if journal else 0
        timing = panel.page_timing
        distance = (timing.remaining_ink[prefix] if timing else lengths(page.strokes[prefix:])[1])
        elapsed = journal.elapsed() if journal else monotonic() - started
        partial = bool(journal and journal.partial_time)
        strokes = len(page.strokes) - prefix
        if previous:
            # Repeated ink takes real time and distance but appears once in page coverage.
            strokes = max(previous.strokes, strokes)
            distance += previous.distance_mm
            elapsed += previous.elapsed_seconds
            partial = previous.partial_time or partial
        result = CompletedPage(page.index, strokes, distance, elapsed, panel.page_orientation or 0, partial)
        self._records.setdefault(key, {})[page.index] = ref(panel.snapshot.pages[page.index]), result

    def summary(self, panel):
        if not panel.snapshot:
            return PageSummary()
        records = self._records.get(_context(panel, panel.snapshot))
        if not records:
            return PageSummary()
        pages = tuple(result for _, (_, result) in sorted(records.items()) if result is not None)
        index = panel.page_list.currentRow()
        current = records[index][1] if index in records else None
        following = None
        if current and not panel.busy:
            following = next((i for i in range(index + 1, len(panel.snapshot.pages))
                              if i not in panel.completed_pages and panel.snapshot.pages[i].paint_ops), None)
        return PageSummary(pages, current, following)

    def finish(self, panel):
        if panel.snapshot and not panel.busy:
            # Keep the page markers during subsequent reflows. Closing a summary
            # never removes an on-disk journal or authorizes an automatic rewrite.
            records = self._records.get(_context(panel, panel.snapshot), {})
            for index, (page_ref, _) in records.items():
                records[index] = page_ref, None
            panel.update_page_states()
