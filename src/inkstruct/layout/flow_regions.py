"""Forward-only region cursor; physical pages keep their continuous numbering."""

from dataclasses import replace
from math import ceil

from ..document.schema import SourceSpan


class GridBands:
    """Bind template-relative baselines to the physical frame."""

    def __init__(self, frame, offset):
        grid = frame.paper_grid
        _, top, _, bottom = frame.region.bounds
        self.first = top + offset + grid.first_mm
        self.last = top + offset + grid.last_mm
        self.line_bottom = bottom + offset
        self.pitch = grid.pitch
        self.cell_width = frame.region.width_mm / grid.columns if grid.columns else 0
        if self.cell_width:
            self.cell_height = grid.cell_height(frame.region.height_mm)
            self.top = self.first - self.cell_height / 2
            self.bottom = self.last + self.cell_height / 2
            self.line_bottom = self.bottom
            self.tail = self.cell_height / 2
        elif self.pitch:
            self.tail = min(self.pitch / 4, max(0, self.line_bottom - self.last))
            self.top = max(top + offset, self.first + self.tail - self.pitch)
            self.bottom = self.last + self.tail
        else:
            self.top = top + offset
            self.bottom = bottom + offset

    def block_end(self, required):
        if not self.pitch:
            return max(self.bottom, required)
        first_end = self.first + self.tail
        return first_end + max(0, ceil((required - first_end - 1e-9) / self.pitch)) * self.pitch

    def next_baseline(self, required):
        index = max(0, ceil((required - self.first - 1e-9) / self.pitch))
        return self.first + index * self.pitch

    def line(self, start, ascent, descent, *, previous=None):
        if self.cell_width:
            pitch = self.pitch or self.cell_height
            row = max(0, ceil((start - self.top - 1e-8) / pitch))
            bands = 1 + max(0, ceil((ascent + descent - self.cell_height - 1e-8) / pitch))
            center = self.first + (row + (bands - 1) / 2) * pitch
            end = self.first + (row + bands - 1) * pitch + self.tail
            return center, end
        required = start + ascent
        if previous is not None:
            required = max(required, previous + self.pitch)
        baseline = self.next_baseline(required) if self.pitch else self.first
        end = baseline + descent
        if baseline < required - 1e-9 or baseline > self.last + 1e-9:
            end = float('inf')
        return baseline, end


class NoRegionProgress(ValueError):
    def __init__(self, span, message):
        self.span = span
        self.pages = ()
        self.diagnostics = ()
        super().__init__(message)


def free_body_bounds(bounds, margins, page, pen, label="正文"):
    if not any(margins):
        return bounds
    x, y, right, bottom = bounds
    top_margin, right_margin, bottom_margin, left_margin = margins
    x, y, right, bottom = x + left_margin, y + top_margin, right - right_margin, bottom - bottom_margin
    if min(right - x, bottom - y) <= pen:
        raise ValueError(f"「{label}」应用边距后空间不足，请减小内收边距。")
    if x < -1e-8 or y < -1e-8 or right > page.width_mm + 1e-8 or bottom > page.height_mm + 1e-8:
        raise ValueError(f"「{label}」应用边距后超出纸张，请减小外扩边距。")
    return x, y, right, bottom


def ordinary_body_bounds(template, page, index, margins, pen):
    m = page.margin_mm
    bounds = template.bounds(index) if template else (m, m, page.width_mm - m, page.height_mm - m)
    return free_body_bounds(bounds, margins, page, pen)


def body_regions(flow, page, index, pen):
    if not flow.named_fields:
        return (ordinary_body_bounds(flow.template, page, index, flow.body_margins, pen),)
    cursor = RegionCursor(flow.template, flow.body_margins, pen)
    cursor.page_index = index
    layout = flow.template.layout(index)
    result = []
    for i in range(len(cursor.frames[layout.layout_id])):
        cursor.frame_index = i
        result.append(cursor.bounds())
    return tuple(result)


class RegionCursor:
    def __init__(self, template, margins=(0, 0, 0, 0), pen=0):
        self.template = template
        # Keep physical template geometry intact for fields, paper origins and overlays.
        self.frames = {}
        active = set(template.start_pages + template.effective_loop)
        dx, dy = template.offset_x_mm, template.offset_y_mm
        for layout in template.effective_layouts:
            if any(margins) and layout.layout_id not in active:
                continue
            frames = []
            for frame in layout.body_frames:
                if any(margins) and frame.paper_grid is None:
                    a, b, c, d = frame.region.bounds
                    x, y, right, bottom = free_body_bounds(
                        (a + dx, b + dy, c + dx, d + dy), margins, template.page, pen, frame.label
                    )
                    region = replace(frame.region, x_mm=x - dx, y_mm=y - dy,
                                     width_mm=right - x, height_mm=bottom - y)
                    frame = replace(frame, region=region)
                frames.append(frame)
            self.frames[layout.layout_id] = tuple(frames)
        self.page_index = 0
        self.frame_index = 0
        self.span = SourceSpan(0, 0)
        self.capture_partial = None
        if not template.layout(0).body_frames:
            found = self.candidates(include_current=False)
            if found:
                self.page_index, self.frame_index = found[0]

    def candidates(self, *, include_current=True):
        result = []
        # The remaining one-time layouts and a full loop are a finite fit probe.
        end = (
            max(self.page_index, len(self.template.start_pages))
            + len(self.template.effective_loop)
            + 1
        )
        if not self.template.effective_loop:
            end = len(self.template.start_pages)
        for page in range(self.page_index, end):
            for i, _ in enumerate(self.template.layout(page).body_frames):
                if page == self.page_index and (
                    i < self.frame_index or (i == self.frame_index and not include_current)
                ):
                    continue
                result.append((page, i))
        return result

    @property
    def frame(self):
        frames = self.frames[self.template.layout(self.page_index).layout_id]
        return frames[self.frame_index] if frames else None

    def bounds(self, index=None):
        frame = self.frame
        if frame is None:
            self.stop("正文没有可用正文框；请在循环页组中配置正文框。")
        a, b, c, d = frame.region.bounds
        t = self.template
        grid = self.grid
        return (a + t.offset_x_mm, grid.top if grid else b + t.offset_y_mm,
                c + t.offset_x_mm, grid.bottom if grid else d + t.offset_y_mm)

    @property
    def grid(self):
        return self._grid(self.frame)

    def _grid(self, frame):
        return GridBands(frame, self.template.offset_y_mm) if frame and frame.paper_grid else None

    def next(self):
        found = self.candidates(include_current=False)
        if not found:
            self.stop("后续布局没有正文框，未排完内容无法继续；请修正循环页组。")
        self.page_index, self.frame_index = found[0]

    def next_page(self):
        found = [(p, i) for p, i in self.candidates(include_current=False) if p > self.page_index]
        if not found:
            self.stop("后续页面没有正文框，未排完内容无法继续；请修正循环页组。")
        self.page_index, self.frame_index = found[0]

    def fits_later(self, width, height, *, line=None, grid_height=None, fits_frame=None):
        for page, index in self.candidates(include_current=False):
            frame = self.frames[self.template.layout(page).layout_id][index]
            if width > frame.region.width_mm + 1e-8:
                continue
            grid = self._grid(frame)
            if fits_frame:
                fits = fits_frame(frame, grid)
            elif grid:
                end = (grid.line(grid.top, *line[:2])[1] if line else
                       grid.block_end(grid.top + (height if grid_height is None else grid_height)))
                fits = end <= (grid.line_bottom if line else grid.bottom) + 1e-8
            else:
                fits = height <= frame.region.height_mm + 1e-8
            if fits:
                return page, index
        required = (height if grid_height is None else grid_height)
        self.stop(
            f"对象需要 {width:.2f} × {required:.2f} mm；完整循环页组仍无法容纳，排版已停止。"
            "请增大正文框、调整对象尺寸或在源码中拆分公式。"
        )

    def stop(self, message):
        if not self.template.effective_loop:
            message = f"正文超出第 {len(self.template.start_pages)} 页或剩余正文框无法容纳当前内容。请调整内容、正文框或页序。"
        if self.frame:
            label = self.template.layout(self.page_index).label
            message = f"第 {self.page_index + 1} 页「{label}」的「{self.frame.label}」：{message}"
        error = NoRegionProgress(
            self.span, message + " 已保留此前排版；此处及后续正文尚未排版，成品导出不可用。"
        )
        if self.capture_partial is not None:
            error.pages, error.diagnostics = self.capture_partial()
        raise error
