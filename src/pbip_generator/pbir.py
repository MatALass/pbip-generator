"""Render the report in the PBIR format and the PBIP wrapper files."""

from __future__ import annotations

import json
import re
from typing import Any

from .ids import stable_name, stable_uuid
from .model import FieldRef, Gradient, MeasureFilter, Page, Project, Visual
from .themes import theme_digest

_BASE = "https://developer.microsoft.com/json-schemas/fabric"
SCHEMAS = {
    "pbip": f"{_BASE}/pbip/pbipProperties/1.0.0/schema.json",
    "pbir": f"{_BASE}/item/report/definitionProperties/2.0.0/schema.json",
    "pbism": f"{_BASE}/item/semanticModel/definitionProperties/1.0.0/schema.json",
    "platform": f"{_BASE}/gitIntegration/platformProperties/2.0.0/schema.json",
    "version": f"{_BASE}/item/report/definition/versionMetadata/1.0.0/schema.json",
    "report": f"{_BASE}/item/report/definition/report/2.0.0/schema.json",
    "pages": f"{_BASE}/item/report/definition/pagesMetadata/1.0.0/schema.json",
    "page": f"{_BASE}/item/report/definition/page/2.0.0/schema.json",
    "visual": f"{_BASE}/item/report/definition/visualContainer/2.0.0/schema.json",
}


def dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _literal(value: str | bool | int | float) -> dict:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, (int, float)):
        text = f"{value}D"
    else:
        text = "'" + value.replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": text}}}


# --------------------------------------------------------------------------- #
# Wrapper files
# --------------------------------------------------------------------------- #
def render_pbip(project: Project) -> str:
    return dumps(
        {
            "$schema": SCHEMAS["pbip"],
            "version": "1.0",
            "artifacts": [{"report": {"path": f"{project.name}.Report"}}],
            "settings": {"enableAutoRecovery": True},
        }
    )


def render_platform(project: Project, item_type: str) -> str:
    return dumps(
        {
            "$schema": SCHEMAS["platform"],
            "metadata": {"type": item_type, "displayName": project.name},
            "config": {"version": "2.0", "logicalId": stable_uuid(project.name, item_type)},
        }
    )


def render_pbir(project: Project) -> str:
    return dumps(
        {
            "$schema": SCHEMAS["pbir"],
            "version": "4.0",
            "datasetReference": {"byPath": {"path": f"../{project.name}.SemanticModel"}},
        }
    )


def render_pbism() -> str:
    return dumps({"$schema": SCHEMAS["pbism"], "version": "4.0", "settings": {}})


# --------------------------------------------------------------------------- #
# Report definition
# --------------------------------------------------------------------------- #
def _field(ref: FieldRef) -> dict:
    kind = "Measure" if ref.is_measure else "Column"
    return {kind: {"Expression": {"SourceRef": {"Entity": ref.table}}, "Property": ref.name}}


def _projection(ref: FieldRef) -> dict:
    return {
        "field": _field(ref),
        "queryRef": f"{ref.table}.{ref.name}",
        "nativeQueryRef": ref.name,
    }


# Version of Power BI Desktop recorded with an imported theme. Desktop only uses it to
# migrate very old themes, any recent value works.
THEME_REPORT_VERSION = "5.55"


def theme_stem(project: Project) -> str:
    """``<Name>-<hash of the content>``, the theme's file name without ``.json``.

    The hash changes with the content, so Desktop does not reuse a cached older version.
    """
    theme = project.theme or {}
    raw = str(theme.get("name") or project.name)
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_") or "Theme"
    return f"{base}-{theme_digest(theme)}"


def theme_file_name(project: Project) -> str:
    return theme_stem(project) + ".json"


def render_static_resources(project: Project) -> dict[str, str]:
    """Files of ``<Name>.Report/StaticResources`` (the custom theme, if any)."""
    if not project.theme:
        return {}
    # The ``name`` inside the theme must be the file name referenced by report.json, ``.json``
    # included (powerbi-report-author: PBIR_THEME_FILE_NAME_MISMATCH).
    theme = {**project.theme, "name": theme_file_name(project)}
    return {f"RegisteredResources/{theme_file_name(project)}": dumps(theme)}


def _run(project: Project, text: str, size: float, color: str | None, bold: bool) -> dict[str, Any]:
    style: dict[str, Any] = {"fontWeight": "bold"} if bold else {}
    style["fontSize"] = f"{size:g}pt"
    color = color or (project.palette.text if project.palette is not None else None)
    if color:
        style["color"] = color  # text runs ignore the theme: black on a dark page otherwise
    return {"value": text, "textStyle": style}


def _textbox(project: Project, v: Visual) -> dict[str, Any]:
    if v.paragraphs:
        paragraphs = [
            {"textRuns": [_run(project, r.text, r.size, r.color, r.bold) for r in runs]} for runs in v.paragraphs
        ]
    else:
        paragraphs = [{"textRuns": [_run(project, v.text or "", v.text_size, None, True)]}]
    general = [{"properties": {"paragraphs": paragraphs}}]
    visual: dict[str, Any] = {"visualType": "textbox", "objects": {"general": general}}
    if v.paragraphs:
        # Rich text (page header, footer) is laid out to the pixel: no padding around it.
        zero = _literal(0)
        padding = {"top": zero, "bottom": zero, "left": zero, "right": zero}
        visual["visualContainerObjects"] = {"padding": [{"properties": padding}]}
    return visual


def _shape(v: Visual) -> dict[str, Any]:
    """Page furniture: a flat rectangle of one color, without the card look the theme gives visuals."""
    off = [{"properties": {"show": _literal(False)}}]
    return {
        "visualType": "shape",
        "objects": {
            "shape": [{"properties": {"tileShape": _literal("rectangle")}, "selector": {"id": "default"}}],
            "fill": [
                {
                    "properties": {
                        "show": _literal(True),
                        "fillColor": _solid_color(v.fill or "#FFFFFF"),
                        "transparency": _literal(0),
                    },
                    "selector": {"id": "default"},
                }
            ],
            # Desktop still draws a default outline when it is only switched off: make it invisible
            # too (no weight, the fill color, fully transparent).
            "outline": [
                {
                    "properties": {
                        "show": _literal(False),
                        "lineColor": _solid_color(v.fill or "#FFFFFF"),
                        "weight": _literal(0),
                        "transparency": _literal(100),
                    },
                    "selector": {"id": "default"},
                }
            ],
        },
        # No padding either: the theme gives every visual one, which shrinks the band away from the
        # page edges and swallows a 5 px line entirely.
        "visualContainerObjects": {
            "title": off,
            "background": off,
            "border": off,
            "dropShadow": off,
            "padding": [{"properties": {k: _literal(0) for k in ("top", "bottom", "left", "right")}}],
        },
    }


def _solid_color(color: str) -> dict[str, Any]:
    return {"solid": {"color": _literal(color)}}


def render_visual(project: Project, page_id: str, index: int, v: Visual) -> tuple[str, str]:
    name = stable_name(project.name, page_id, str(index), v.visual_type)
    if v.visual_type == "textbox":
        return name, dumps(_container(name, index, v, _textbox(project, v)))
    if v.visual_type == "shape":
        return name, dumps(_container(name, index, v, _shape(v)))
    query: dict[str, Any] = {
        "queryState": {role: {"projections": [_projection(r) for r in refs]} for role, refs in v.roles.items()}
    }
    if v.sort_by is not None:
        query["sortDefinition"] = {
            "sort": [
                {
                    "field": _field(v.sort_by),
                    "direction": "Descending" if v.sort_descending else "Ascending",
                }
            ],
            "isDefaultSort": True,
        }
    visual: dict[str, Any] = {"visualType": v.visual_type, "query": query}
    if v.visual_type == "slicer":
        visual["objects"] = _slicer_objects(v)
        # The label lives in the slicer header (see _slicer_objects). A container title on top
        # of it, which themes often switch on for every visual, would push the dropdown box out
        # of a short slicer: only the title and the column name would be drawn.
        visual["visualContainerObjects"] = {"title": [{"properties": {"show": _literal(False)}}]}
        return name, dumps(_container(name, index, v, visual))
    visual["drillFilterOtherVisuals"] = True
    objects: dict[str, Any] = {}
    if v.visual_type == "card" and v.title:
        # The title already names the measure: the category label under the value would repeat
        # it and squeeze the value in a short card.
        objects["categoryLabels"] = [{"properties": {"show": _literal(False)}}]
    if v.visual_type == "tableEx":
        objects["columnWidth"] = _column_widths(v)
        if not v.totals:
            objects["total"] = [{"properties": {"totals": _literal(False)}}]
    if v.visual_type == "pivotTable" and not v.totals:
        objects["subTotals"] = [{"properties": {"rowSubtotals": _literal(False), "columnSubtotals": _literal(False)}}]
    if v.visual_type in ("donutChart", "pieChart"):
        # A donut is read in shares: label each slice with its category and percentage, which
        # makes the legend redundant.
        objects["labels"] = [
            {"properties": {"show": _literal(True), "labelStyle": _literal("Category, percent of total")}}
        ]
        objects["legend"] = [{"properties": {"show": _literal(False)}}]
    if v.colors and v.colors_field is not None:
        objects["dataPoint"] = [_value_color(v.colors_field, value, color) for value, color in v.colors.items()]
    for h in v.highlights:
        color = {"solid": {"color": {"expr": _field(h.color)}}}
        if v.visual_type == "card":
            objects["labels"] = [{"properties": {"color": color}}]
        else:
            prop = "backColor" if h.apply == "background" else "fontColor"
            objects.setdefault("values", []).append(
                {
                    "properties": {prop: color},
                    "selector": {
                        "data": [{"dataViewWildcard": {"matchingOption": 1}}],
                        "metadata": f"{h.target.table}.{h.target.name}",
                    },
                }
            )
    for g in v.gradients:
        prop = "backColor" if g.apply == "background" else "fontColor"
        objects.setdefault("values", []).append(
            {
                "properties": {prop: {"solid": {"color": {"expr": _fill_rule(g)}}}},
                "selector": {
                    "data": [{"dataViewWildcard": {"matchingOption": 1}}],
                    "metadata": f"{g.target.table}.{g.target.name}",
                },
            }
        )
    if objects:
        visual["objects"] = objects
    if v.title:
        title: dict[str, Any] = {"show": _literal(True), "text": _literal(v.title)}
        if project.theme is None:
            # The default theme draws titles in light grey, too pale to read at a glance.
            title["fontColor"] = {"solid": {"color": _literal(TITLE_COLOR)}}
            title["fontSize"] = _literal(TITLE_SIZE)
        visual["visualContainerObjects"] = {"title": [{"properties": title}]}
    return name, dumps(_container(name, index, v, visual))


def _number_literal(value: float) -> dict[str, Any]:
    return {"Literal": {"Value": f"{value!r}D" if not float(value).is_integer() else f"{int(value)}D"}}


def _fill_rule(g: Gradient) -> dict[str, Any]:
    """A color scale, as Desktop writes it from Conditional formatting > Gradient. The stop colors
    are plain literals: wrapped in ``expr`` they break the report (PBIR_FILLRULE_STOP_DOUBLE_WRAP)."""
    names = ("min", "max") if len(g.stops) == 2 else ("min", "mid", "max")
    rule: dict[str, Any] = {}
    for name, (color, value) in zip(names, g.stops, strict=True):
        stop: dict[str, Any] = {"color": {"Literal": {"Value": f"'{color}'"}}}
        if value is not None:
            stop["value"] = _number_literal(value)
        rule[name] = stop
    rule["nullColoringStrategy"] = {"strategy": {"Literal": {"Value": "'noColor'"}}}
    return {
        "FillRule": {
            "Input": {"SelectRef": {"ExpressionName": f"{g.target.table}.{g.target.name}"}},
            "FillRule": {f"linearGradient{len(g.stops)}": rule},
        }
    }


def _text_literal(value: str) -> dict[str, Any]:
    escaped = value.replace("'", "''")
    return {"Literal": {"Value": f"'{escaped}'"}}


def _value_color(ref: FieldRef, value: str, color: str) -> dict[str, Any]:
    """The color of one value of a legend (or of a donut's category): a ``scopeId`` selector, the
    one Desktop writes when a single series color is changed. Only ComparisonKind 0 (equal) is honored."""
    return {
        "properties": {"fill": {"solid": {"color": _literal(color)}}},
        "selector": {
            "data": [
                {
                    "scopeId": {
                        "Comparison": {
                            "ComparisonKind": 0,
                            "Left": _field(ref),
                            "Right": _text_literal(value),
                        }
                    }
                }
            ]
        },
    }


TITLE_COLOR, TITLE_SIZE = "#252423", 12
# Room taken by the table's borders and vertical scrollbar, not available to the columns.
TABLE_CHROME = 40


def _column_widths(v: Visual) -> list[dict[str, Any]]:
    """Share the table's width between its columns, so it fills its slot instead of leaving it
    mostly empty (Power BI sizes columns to their content by default)."""
    refs = [r for refs in v.roles.values() for r in refs]
    width = max(v.width - TABLE_CHROME, 0) / max(len(refs), 1)
    return [
        {"properties": {"value": _literal(round(width, 1))}, "selector": {"metadata": f"{r.table}.{r.name}"}}
        for r in refs
    ]


def _slicer_objects(v: Visual) -> dict[str, Any]:
    header: dict[str, Any] = {"show": _literal(True)}
    if v.title:
        header["text"] = _literal(v.title)
    objects: dict[str, Any] = {
        "data": [{"properties": {"mode": _literal("Dropdown")}}],
        "header": [{"properties": header}],
    }
    if v.single_select:
        objects["selection"] = [{"properties": {"singleSelect": _literal(True), "strictSingleSelect": _literal(True)}}]
    if v.selected:
        objects["general"] = [{"properties": {"filter": {"filter": _selection_filter(v)}}}]
    return objects


def _selection_filter(v: Visual) -> dict[str, Any]:
    """The values a slicer opens on: an ``In`` condition, as Desktop saves a selection."""
    (ref,) = v.roles["Values"]
    alias = "s"
    values = [
        [{"Literal": {"Value": f"{value}L"}}] if isinstance(value, int) else [_text_literal(value)]
        for value in v.selected
    ]
    column = {"Column": {"Expression": {"SourceRef": {"Source": alias}}, "Property": ref.name}}
    return {
        "Version": 2,
        "From": [{"Name": alias, "Entity": ref.table, "Type": 0}],
        "Where": [{"Condition": {"In": {"Expressions": [column], "Values": values}}}],
    }


# ComparisonKind of the semantic query language.
_COMPARISON = {"=": 0, ">": 1, ">=": 2, "<": 3, "<=": 4}


def _measure_filter(visual_name: str, index: int, f: MeasureFilter) -> dict[str, Any]:
    """An 'Advanced' visual-level filter, written as Power BI Desktop writes one ('is greater than or
    equal to 5' in the filter pane). Evaluated per row of the visual, like any visual filter."""
    value = f"{int(f.value)}L" if float(f.value).is_integer() else f"{f.value}D"
    alias = "t"
    return {
        "name": stable_name(visual_name, "filter", str(index)),
        "field": _field(f.measure),
        "type": "Advanced",
        "filter": {
            "Version": 2,
            "From": [{"Name": alias, "Entity": f.measure.table, "Type": 0}],
            "Where": [
                {
                    "Condition": {
                        "Comparison": {
                            "ComparisonKind": _COMPARISON[f.operator],
                            "Left": {
                                "Measure": {"Expression": {"SourceRef": {"Source": alias}}, "Property": f.measure.name}
                            },
                            "Right": {"Literal": {"Value": value}},
                        }
                    }
                }
            ],
        },
        "howCreated": "User",
    }


def _container(name: str, index: int, v: Visual, visual: dict[str, Any]) -> dict[str, Any]:
    container: dict[str, Any] = {
        "$schema": SCHEMAS["visual"],
        "name": name,
        "position": {
            "x": round(v.x, 2),
            "y": round(v.y, 2),
            "z": index * 1000,
            "width": round(v.width, 2),
            "height": round(v.height, 2),
            "tabOrder": index * 1000,
        },
        "visual": visual,
    }
    if v.filters:
        container["filterConfig"] = {"filters": [_measure_filter(name, i, f) for i, f in enumerate(v.filters)]}
    return container


def render_report_json(project: Project) -> dict[str, Any]:
    report: dict[str, Any] = {"$schema": SCHEMAS["report"], "themeCollection": {}}
    if project.theme:
        file_name = theme_file_name(project)
        report["themeCollection"]["customTheme"] = {
            "name": file_name,
            "reportVersionAtImport": THEME_REPORT_VERSION,
            "type": "RegisteredResources",
        }
        report["resourcePackages"] = [
            {
                "name": "RegisteredResources",
                "type": "RegisteredResources",
                "items": [{"name": file_name, "path": file_name, "type": "CustomTheme"}],
            }
        ]
    report["settings"] = {
        "useStylableVisualContainerHeader": True,
        "defaultDrillFilterOtherVisuals": True,
        # Clicking a row filters the other visuals instead of highlighting them: a highlighted
        # chart draws nothing when its measure is blank without the selection (rates per item).
        "defaultFilterActionIsDataFilter": True,
        "allowChangeFilterTypes": True,
        "useEnhancedTooltips": True,
    }
    return report


def render_report_definition(project: Project, pages: list[Page]) -> dict[str, str]:
    files = {
        "version.json": dumps({"$schema": SCHEMAS["version"], "version": "2.0.0"}),
        "report.json": dumps(render_report_json(project)),
    }
    page_ids = []
    for page_index, page in enumerate(pages):
        page_id = stable_name(project.name, "page", str(page_index), page.display_name)
        page_ids.append(page_id)
        files[f"pages/{page_id}/page.json"] = dumps(
            {
                "$schema": SCHEMAS["page"],
                "name": page_id,
                "displayName": page.display_name,
                "displayOption": "FitToPage",
                "height": page.height,
                "width": page.width,
            }
        )
        for i, visual in enumerate(page.visuals):
            vid, content = render_visual(project, page_id, i, visual)
            files[f"pages/{page_id}/visuals/{vid}/visual.json"] = content
    files["pages/pages.json"] = dumps(
        {
            "$schema": SCHEMAS["pages"],
            "pageOrder": page_ids,
            "activePageName": page_ids[0] if page_ids else "",
        }
    )
    return files
