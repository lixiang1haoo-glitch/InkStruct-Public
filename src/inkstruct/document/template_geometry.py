"""Resize every element in paper space together, keeping source-page measurements intact."""

from dataclasses import replace


def resize_paper(template, width, height):
    if (width, height) == (template.width_mm, template.height_mm):
        return template
    if template.kind == "simple":
        return replace(template, width_mm=width, height_mm=height)
    sx, sy = width / template.width_mm, height / template.height_mm

    def point(p):
        return (p[0] * sx, p[1] * sy)

    def mark(m):
        return replace(m, a=point(m.a), b=point(m.b) if m.b else None) if m else None

    def frame(f):
        r = f.region
        g = f.paper_grid
        return replace(
            f,
            region=replace(
                r,
                x_mm=r.x_mm * sx,
                y_mm=r.y_mm * sy,
                width_mm=r.width_mm * sx,
                height_mm=r.height_mm * sy,
            ),
            paper_grid=replace(g, first_mm=g.first_mm * sy, last_mm=g.last_mm * sy) if g else None,
        )

    layouts = tuple(
        replace(
            p,
            frames=tuple(map(frame, p.frames)),
            rules=tuple(
                replace(r, points=tuple(map(point, r.points)), width_mm=r.width_mm * min(sx, sy))
                for r in p.rules
            ),
            plotter_alignment=mark(p.plotter_alignment),
        )
        for p in template.layouts
    )
    return replace(
        template,
        width_mm=width,
        height_mm=height,
        layouts=layouts,
        offset_x_mm=template.offset_x_mm * sx,
        offset_y_mm=template.offset_y_mm * sy,
        margins_mm=tuple(n * s for n, s in zip(template.margins_mm, (sy, sx, sy, sx))),
        paper_origins=tuple((key, mark(m)) for key, m in template.paper_origins),
    )
