"""Page templates: turn a PageSpec into a Page with computed positions.

Every page has the same frame, so a report reads the same way from page to page:

    +-----------------------------------------------------------+
    | Page title                      [slicer] [slicer] [slicer] |   header, 80 px
    | [KPI]        [KPI]        [KPI]        [KPI]               |   KPI row, 96 px (kpis_* templates)
    | body: the template's slots                                 |
    | source                                           01 / 03  |   footer, 20 px (report source set)
    +-----------------------------------------------------------+

With the band header, the header sits on a band in the card color, under an accent line, and
shows a chapter number above the title and the page purpose under it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .layout import GAP, MARGIN, PAGE_H, PAGE_W, SLICER_H
from .model import (
    DataType,
    FieldRef,
    Gradient,
    Highlight,
    MeasureFilter,
    Page,
    Project,
    TableRole,
    TextRun,
    Visual,
)
from .spec import CHART_TYPES, PageSpec, VisualSpec
from .validate import resolve

HEADER_H, KPI_H, SLICER_W = SLICER_H, 96, 220  # the header band is as tall as a slicer
BAND_H = MARGIN + HEADER_H + GAP // 2  # header band, from the top of the page
RULE_H = 5  # accent line on top of the band
FOOTER_H = 20
WORDS = {"fr": "CHAPITRE", "en": "CHAPTER"}


@dataclass(frozen=True)
class PageChrome:
    """What frames every page: header style, footer source, page number."""

    band: bool = False
    source: str | None = None
    index: int = 1
    total: int = 1


Rect = tuple[float, float, float, float]


def _row(n: int, y: float, h: float) -> list[Rect]:
    w = (PAGE_W - 2 * MARGIN - (n - 1) * GAP) / n
    return [(MARGIN + i * (w + GAP), y, w, h) for i in range(n)]


def body_slots(template: str, top: float, bottom: float = PAGE_H - MARGIN) -> list[Rect]:
    """Positions of the template's visuals, in the area between ``top`` and ``bottom``."""
    height = bottom - top
    half = (height - GAP) / 2
    if template == "kpis_2x2":
        return _row(2, top, half) + _row(2, top + half + GAP, half)
    if template == "kpis_1_2":
        return _row(1, top, half) + _row(2, top + half + GAP, half)
    if template == "kpis_2":
        return _row(2, top, height)
    return _row(1, top, height)


def _ref(project: Project, text: str) -> FieldRef:
    ref, error = resolve(project, text)
    if ref is None:  # validate_spec runs first, so this is a programming error
        raise ValueError(error)
    return ref


CategoryColors = dict[tuple[str, str], dict[str, str]]  # (table, column) -> {value: '#RRGGBB'}


def _visual(
    project: Project,
    spec: VisualSpec,
    rect: Rect,
    colors: dict[int, FieldRef],
    category_colors: CategoryColors | None = None,
) -> Visual:
    x, y, w, h = rect
    if spec.type == "textbox":
        return Visual("textbox", {}, x, y, w, h, text=spec.text, text_size=spec.text_size)
    values = [_ref(project, v) for v in spec.values]
    sort_by, descending = None, spec.sort_descending
    if spec.type in CHART_TYPES:
        category = _ref(project, spec.category or "")
        roles = {"Category": [category], "Y": values}
        if spec.legend:
            roles["Series"] = [_ref(project, spec.legend)]
        sort_by = values[0]
        if project.table(category.table).role == TableRole.DATE:
            # A time axis reads left to right, whatever the measure does.
            sort_by, descending = category, False
    elif spec.type == "scatterChart":
        roles = {"Category": [_ref(project, spec.category or "")], "X": values[:1], "Y": values[1:2]}
        if len(values) > 2:
            roles["Size"] = values[2:3]
    elif spec.type == "pivotTable":
        rows = [_ref(project, r) for r in spec.rows]
        roles = {"Rows": rows, "Columns": [_ref(project, c) for c in spec.columns], "Values": values}
        if not roles["Columns"]:
            del roles["Columns"]
        # Ranked by the first measure, unless the rows are a time axis.
        time_rows = project.table(rows[0].table).role == TableRole.DATE
        sort_by, descending = (rows[0], False) if time_rows else (values[0], True)
    else:
        roles = {"Values": values}
        sort_by = next((v for v in values if v.is_measure), None)
    if spec.sort_by:
        sort_by, descending = _ref(project, spec.sort_by), spec.sort_descending
    highlights = [
        Highlight(_ref(project, hl.field), colors[id(hl)], hl.apply) for hl in spec.highlights if id(hl) in colors
    ]
    palette = project.palette
    gradients = [
        Gradient(
            _ref(project, g.field),
            [
                (palette.color(c) if palette else c.upper(), value)
                for c, value in ((g.min, g.min_value), (g.mid, g.mid_value), (g.max, g.max_value))
                if c is not None
            ],
            g.apply,
        )
        for g in spec.gradients
    ]
    # Fixed colors per value: the legend's, or the slices of a donut. The report-wide table first,
    # then the visual's own colors on top.
    colors_field = roles["Series"][0] if "Series" in roles else None
    if colors_field is None and spec.type == "donutChart":
        colors_field = roles["Category"][0]
    fixed: dict[str, str] = {}
    if colors_field is not None:
        fixed = {**(category_colors or {}).get((colors_field.table, colors_field.name), {})}
        fixed.update(spec.legend_colors)
    return Visual(
        spec.type,
        roles,
        x,
        y,
        w,
        h,
        title=spec.title,
        sort_by=sort_by,
        sort_descending=descending,
        highlights=highlights,
        gradients=gradients,
        totals=spec.totals,
        filters=[MeasureFilter(_ref(project, f.field), f.operator, f.value) for f in spec.filters],
        colors_field=colors_field if fixed else None,
        colors={value: color.upper() for value, color in fixed.items()},
        text_color=palette.text if palette else None,
    )


def compile_page(
    project: Project,
    spec: PageSpec,
    colors: dict[int, FieldRef] | None = None,
    category_colors: CategoryColors | None = None,
    chrome: PageChrome | None = None,
) -> Page:
    chrome = chrome or PageChrome()
    palette = project.palette
    page = Page(spec.name)
    slicers = [_ref(project, s) for s in spec.slicers]
    slicers_w = len(slicers) * (SLICER_W + GAP)
    title_w = PAGE_W - 2 * MARGIN - slicers_w
    if chrome.band and palette is not None:
        page.visuals += [
            Visual("shape", {}, 0, 0, PAGE_W, BAND_H, fill=palette.surface),
            Visual("shape", {}, 0, 0, PAGE_W, RULE_H, fill=palette.accent),
            Visual("shape", {}, 0, BAND_H, PAGE_W, 1, fill=palette.border),
        ]
        eyebrow = f"{WORDS.get(project.language, WORDS['en'])} {chrome.index:02d}"
        title = Visual(
            "textbox",
            {},
            MARGIN,
            MARGIN,
            title_w,
            HEADER_H,
            text=spec.name,
            paragraphs=[
                [TextRun(eyebrow, 8, palette.accent, bold=True)],
                [TextRun(spec.name, 16, palette.text, bold=True)],
                [TextRun(spec.purpose, 10, palette.muted)],
            ],
        )
        page.visuals.append(title)
    else:
        page.visuals.append(Visual("textbox", {}, MARGIN, MARGIN, title_w, HEADER_H, text=spec.name, text_size=20))
    for i, ref in enumerate(slicers):
        x = PAGE_W - MARGIN - (len(slicers) - i) * (SLICER_W + GAP) + GAP
        single = spec.slicers[i] in spec.single_select
        raw = spec.slicer_defaults.get(spec.slicers[i], [])
        selected = raw if isinstance(raw, list) else [raw]
        if project.table(ref.table).column(ref.name).data_type == DataType.INT64:
            selected = [int(v) for v in selected]
        else:
            selected = [str(v) for v in selected]
        page.visuals.append(
            Visual(
                "slicer",
                {"Values": [ref]},
                x,
                MARGIN,
                SLICER_W,
                HEADER_H,
                title=ref.name,
                single_select=single,
                selected=selected,
            )
        )
    top = (BAND_H if chrome.band and palette is not None else MARGIN + HEADER_H) + GAP
    bottom = PAGE_H - MARGIN
    if chrome.source:
        footer_y = PAGE_H - MARGIN // 2 - FOOTER_H
        muted = palette.muted if palette else None
        accent = palette.accent if palette else None
        page.visuals.append(
            Visual(
                "textbox",
                {},
                MARGIN,
                footer_y,
                PAGE_W - 2 * MARGIN,
                FOOTER_H,
                text=chrome.source,
                paragraphs=[
                    [
                        TextRun(chrome.source, 8, muted),
                        TextRun(f"     {chrome.index:02d} / {chrome.total:02d}", 8, accent, bold=True),
                    ]
                ],
            )
        )
        bottom = footer_y - GAP // 2
    if spec.template != "table":
        for text, (x, y, w, h) in zip(spec.kpis, _row(len(spec.kpis), top, KPI_H), strict=True):
            ref = _ref(project, text)
            page.visuals.append(Visual("card", {"Values": [ref]}, x, y, w, h, title=ref.name))
        top += KPI_H + GAP
    for visual, rect in zip(spec.visuals, body_slots(spec.template, top, bottom), strict=True):
        page.visuals.append(_visual(project, visual, rect, colors or {}, category_colors))
    return page
