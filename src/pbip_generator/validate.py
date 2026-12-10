"""Check a ReportSpec against the inferred model, before any file is written.

Each issue says where it is and what is available instead, so that whoever wrote the spec (often
a language model) can fix it in one pass.
"""

from __future__ import annotations

import re
from difflib import get_close_matches

from .inference import quote_dax_table
from .layout import CHART_MAX_CATEGORIES
from .model import DataType, FieldRef, Project
from .spec import CHART_TYPES, TEMPLATE_SLOTS, PageSpec, ReportSpec, VisualSpec

_REF = re.compile(r"^\s*(?:'?(?P<table>[^'\[\]]+?)'?)?\s*\[(?P<name>[^\[\]]+)\]\s*$")
# DAX: strings and comments are removed before references are looked up.
_DAX_NOISE = re.compile(r'"(?:[^"]|"")*"|//[^\n]*|--[^\n]*|/\*.*?\*/', re.S)
_DAX_QUALIFIED = re.compile(r"(?:'((?:[^']|'')+)'|([^\W\d][\w]*))\[([^\]]+)\]")
_DAX_BARE = re.compile(r"(?<![\w'\]])\[([^\]]+)\]")
# Columns a DAX expression creates itself: ADDCOLUMNS(t, "@Prix", ...), SELECTCOLUMNS, SUMMARIZE.
_DAX_STRING = re.compile(r'"((?:[^"]|"")*)"')


def _hint(name: str, candidates: list[str], label: str) -> str:
    close = get_close_matches(name, candidates, n=3, cutoff=0.5)
    if close:
        return f"did you mean {', '.join(close)}?"
    shown = ", ".join(candidates[:15]) + (", ..." if len(candidates) > 15 else "")
    return f"{label}: {shown or 'none'}"


def _measure_names(project: Project) -> list[str]:
    return [m.name for _, m in project.all_measures()]


def resolve(project: Project, text: str) -> tuple[FieldRef | None, str | None]:
    """``Table[Column]``, ``Table[Measure]`` or ``[Measure]`` -> (reference, None) or (None, error)."""
    match = _REF.match(text or "")
    if not match:
        return None, f"'{text}' is not a field reference, expected 'Table[Column]' or '[Measure]'"
    tname, name = match["table"], match["name"].strip()
    if tname is None:
        for t, m in project.all_measures():
            if m.name == name:
                return FieldRef(t.name, m.name, is_measure=True), None
        return None, f"unknown measure [{name}], {_hint(name, _measure_names(project), 'measures')}"
    tname = tname.strip()
    if not project.has_table(tname):
        return None, f"unknown table '{tname}', {_hint(tname, [t.name for t in project.tables], 'tables')}"
    table = project.table(tname)
    if any(m.name == name for m in table.measures):
        return FieldRef(tname, name, is_measure=True), None
    if table.has_column(name):
        return FieldRef(tname, name), None
    names = [c.name for c in table.columns if not c.is_hidden] + [m.name for m in table.measures]
    return None, f"'{tname}' has no column or measure '{name}', {_hint(name, names, 'available')}"


def _check_dax(project: Project, expression: str) -> list[str]:
    code = _DAX_NOISE.sub("", expression)
    errors = []
    for quoted, plain, name in _DAX_QUALIFIED.findall(code):
        tname = quoted.replace("''", "'") if quoted else plain
        if project.has_table(tname):
            if not quoted and quote_dax_table(tname) != tname:
                errors.append(
                    f"write {quote_dax_table(tname)}[{name}]: a table name with accents or spaces is quoted in DAX"
                )
            table = project.table(tname)
            if not table.has_column(name) and not any(m.name == name for m in table.measures):
                errors.append(f"{tname}[{name}] does not exist")
        elif quoted:  # an unquoted word before '[' may be a variable or a function, not a table
            errors.append(f"unknown table '{tname}'")
    known = set(_measure_names(project)) | {c.name for t in project.tables for c in t.columns}
    known |= {text.replace('""', '"') for text in _DAX_STRING.findall(expression)}
    for name in _DAX_BARE.findall(code):
        if name not in known:
            hint = _hint(name, _measure_names(project), "measures")
            errors.append(f"[{name}] is neither a measure nor a column, {hint}")
    return errors


def _check_measures(spec: ReportSpec, project: Project) -> list[str]:
    issues = []
    seen: dict[str, str] = {}
    for t, m in project.all_measures():
        if m.name in seen:
            issues.append(f"measure '{m.name}' is in both '{seen[m.name]}' and '{t.name}', names must be unique")
        seen[m.name] = t.name
        if t.has_column(m.name):
            issues.append(f"measure '{m.name}' has the name of a column of '{t.name}'")
    for m in spec.measures:
        if not project.has_table(m.table):
            continue  # reported by the config step
        issues += [f"measure '{m.name}': {e}" for e in _check_dax(project, m.expression)]
    return issues


def _field(project: Project, where: str, text: str, kind: str | None = None) -> tuple[FieldRef | None, list[str]]:
    """Resolve ``text``; ``kind`` 'measure' or 'column' restricts what is accepted."""
    ref, error = resolve(project, text)
    if ref is None:
        return None, [f"{where}: {error}"]
    if kind == "measure" and not ref.is_measure:
        return ref, [f"{where}: '{text}' is a column, a measure is expected here (add one in 'measures')"]
    if kind == "column" and ref.is_measure:
        return ref, [f"{where}: '{text}' is a measure, a column is expected here"]
    if not ref.is_measure and project.table(ref.table).column(ref.name).is_hidden:
        return ref, [f"{where}: '{text}' is a hidden technical column, use a readable column of the dimension"]
    return ref, []


def _readable_alternative(visual_type: str, count: int) -> str:
    """Charts that still show ``count`` categories, then the fallbacks."""
    charts = [t for t, n in CHART_MAX_CATEGORIES.items() if t != visual_type and n >= count]
    return " or ".join([f"a {t}" for t in charts] + ["a tableEx", "a column with fewer values"])


# Most column headers a matrix shows before it needs a horizontal scroll bar.
MATRIX_MAX_COLUMNS = 12


def _check_matrix(project: Project, where: str, v: VisualSpec) -> list[str]:
    issues: list[str] = []
    if v.category:
        issues.append(f"{where}: a pivotTable takes 'rows' and 'columns', not 'category'")
    if not v.rows:
        issues.append(f"{where}: a pivotTable needs at least one column in 'rows'")
    if len(v.rows) > 3:
        issues.append(f"{where}: a pivotTable reads well with 3 row levels at most, got {len(v.rows)}")
    if len(v.columns) > 1:
        issues.append(f"{where}: a pivotTable takes one column in 'columns', got {len(v.columns)}")
    for i, text in enumerate(v.rows):
        issues += _field(project, f"{where}.rows[{i}]", text, "column")[1]
    for i, text in enumerate(v.columns):
        ref, errors = _field(project, f"{where}.columns[{i}]", text, "column")
        issues += errors
        if ref is not None and not errors:
            count = project.table(ref.table).column(ref.name).distinct_count
            if count > MATRIX_MAX_COLUMNS:
                issues.append(
                    f"{where}: '{text}' has {count} values, too many column headers for a pivotTable "
                    f"(up to {MATRIX_MAX_COLUMNS}): put it in 'rows'"
                )
    return issues


def _check_highlights(project: Project, where: str, v: VisualSpec) -> list[str]:
    from .themes import PRESETS

    issues: list[str] = []
    if v.highlights and v.type not in ("tableEx", "pivotTable", "card"):
        return [f"{where}: highlights apply to a tableEx, a pivotTable or a card, not a {v.type}"]
    if not v.totals and v.type not in ("tableEx", "pivotTable"):
        issues.append(f"{where}: 'totals' applies to a tableEx or a pivotTable only")
    palette = PRESETS["light"]  # color names are the same in every preset
    for i, h in enumerate(v.highlights):
        at = f"{where}.highlights[{i}]"
        if h.field not in v.values:
            issues.append(f"{at}: '{h.field}' must be one of the visual's values")
            continue
        ref, error = resolve(project, h.field)
        if ref is None or not ref.is_measure:
            issues.append(f"{at}: {error or f'{h.field} is a column, highlights color a measure'}")
        thresholds = [r.below for r in h.rules]
        if thresholds != sorted(thresholds):
            issues.append(f"{at}: rules must have increasing 'below' thresholds, got {thresholds}")
        for color in [r.color for r in h.rules] + [h.otherwise]:
            try:
                palette.color(color)
            except ValueError as exc:
                issues.append(f"{at}: {exc}")
    return issues


def _check_gradients(project: Project, where: str, v: VisualSpec) -> list[str]:
    from .themes import PRESETS

    if not v.gradients:
        return []
    if v.type not in ("tableEx", "pivotTable"):
        return [f"{where}: gradients apply to a tableEx or a pivotTable, not a {v.type}"]
    issues: list[str] = []
    palette = PRESETS["light"]  # color names are the same in every preset
    for i, g in enumerate(v.gradients):
        at = f"{where}.gradients[{i}]"
        if g.field not in v.values:
            issues.append(f"{at}: '{g.field}' must be one of the visual's values")
            continue
        ref, error = resolve(project, g.field)
        if ref is None or not ref.is_measure:
            issues.append(f"{at}: {error or f'{g.field} is a column, a gradient colors a measure'}")
        for color in (g.min, g.mid, g.max):
            if color is not None:
                try:
                    palette.color(color)
                except ValueError as exc:
                    issues.append(f"{at}: {exc}")
        if (g.mid is None) != (g.mid_value is None):
            issues.append(f"{at}: 'mid' and 'mid_value' go together (a diverging scale needs its middle value)")
        given = [x for x in (g.min_value, g.mid_value if g.mid else None, g.max_value) if x is not None]
        if given != sorted(given) or len(set(given)) != len(given):
            issues.append(f"{at}: min_value, mid_value and max_value must increase, got {given}")
    if any(h.field in {g.field for g in v.gradients} for h in v.highlights):
        issues.append(f"{where}: a measure takes highlights or a gradient, not both")
    return issues


def _check_filters(project: Project, where: str, v: VisualSpec) -> list[str]:
    issues: list[str] = []
    if v.filters and v.type == "card":
        return [f"{where}: a filter on a card would hide its only value, filter the measure in DAX instead"]
    for i, f in enumerate(v.filters):
        ref, error = resolve(project, f.field)
        if ref is None or not ref.is_measure:
            issues.append(f"{where}.filters[{i}]: {error or f'{f.field} is a column, filters test a measure'}")
    return issues


# Charts that split a measure into one series per value of a legend column.
LEGEND_TYPES = ("clusteredColumnChart", "clusteredBarChart", "lineChart")
# Most series a legend keeps readable.
LEGEND_MAX = 12


def _check_color_values(project: Project, where: str, ref: FieldRef, colors: dict[str, str]) -> list[str]:
    """Colors given per value of a text column: the column must hold those values."""
    column = project.table(ref.table).column(ref.name)
    if column.data_type != DataType.STRING:
        kind = column.data_type.value
        return [f"{where}: colors per value apply to a text column, '{ref.table}[{ref.name}]' is {kind}"]
    if not column.values or project.table(ref.table).sampled:
        return []  # values unknown (too many, or a sampled table): Power BI ignores a missing value
    issues = []
    for value in colors:
        if value not in column.values:
            hint = _hint(value, list(column.values), "values")
            issues.append(f"{where}: '{value}' is not a value of '{ref.table}[{ref.name}]', {hint}")
    return issues


def _check_legend(project: Project, where: str, v: VisualSpec) -> list[str]:
    issues: list[str] = []
    if v.legend:
        if v.type not in LEGEND_TYPES:
            return [f"{where}: 'legend' applies to a {', '.join(LEGEND_TYPES)}, not a {v.type}"]
        if len(v.values) != 1:
            issues.append(f"{where}: a chart with a legend shows a single measure in 'values', got {len(v.values)}")
        ref, errors = _field(project, f"{where}.legend", v.legend, "column")
        issues += errors
        if ref is not None and not errors:
            count = project.table(ref.table).column(ref.name).distinct_count
            if count > LEGEND_MAX:
                issues.append(
                    f"{where}: '{v.legend}' has {count} values, a legend stays readable up to {LEGEND_MAX} series"
                )
            if v.legend_colors:
                issues += _check_color_values(project, f"{where}.legend_colors", ref, v.legend_colors)
    elif v.legend_colors:
        if v.type == "donutChart" and v.category:
            ref, errors = resolve(project, v.category)
            if ref is not None and not ref.is_measure:
                issues += _check_color_values(project, f"{where}.legend_colors", ref, v.legend_colors)
        else:
            issues.append(f"{where}: 'legend_colors' needs a 'legend' (or a donutChart's category)")
    return issues


def _check_category_colors(spec: ReportSpec, project: Project) -> list[str]:
    issues: list[str] = []
    for text, colors in spec.category_colors.items():
        ref, errors = _field(project, f"category_colors['{text}']", text, "column")
        issues += errors
        if ref is not None and not errors:
            issues += _check_color_values(project, f"category_colors['{text}']", ref, colors)
    return issues


def _check_visual(project: Project, where: str, v: VisualSpec) -> list[str]:
    issues: list[str] = []
    if v.type == "textbox":
        if not v.text:
            issues.append(f"{where}: a textbox needs 'text'")
        if v.category or v.values or v.filters:
            issues.append(f"{where}: a textbox takes no field")
        return issues
    if not v.title:
        issues.append(f"{where}: a {v.type} needs a 'title'")
    if not v.values:
        issues.append(f"{where}: a {v.type} needs at least one entry in 'values'")
    fields: list[str] = list(v.values)
    if v.type in CHART_TYPES:
        if not v.category:
            issues.append(f"{where}: a {v.type} needs a 'category' column")
        else:
            fields.append(v.category)
            cat, errors = _field(project, f"{where}.category", v.category, "column")
            issues += errors
            limit = CHART_MAX_CATEGORIES.get(v.type)
            if cat is not None and not errors and limit is not None:
                count = project.table(cat.table).column(cat.name).distinct_count
                if count > limit:
                    issues.append(
                        f"{where}: '{v.category}' has {count} values, a {v.type} stays readable up to {limit}, "
                        f"use {_readable_alternative(v.type, count)}"
                    )
        if v.type == "donutChart" and len(v.values) > 1:
            issues.append(f"{where}: a donutChart shows a single measure")
    elif v.type == "pivotTable":
        issues += _check_matrix(project, where, v)
        fields += v.rows + v.columns
    elif v.type == "scatterChart":
        if not v.category:
            issues.append(f"{where}: a scatterChart needs a 'category' column, one point per value")
        else:
            fields.append(v.category)
            issues += _field(project, f"{where}.category", v.category, "column")[1]
        if v.values and not 2 <= len(v.values) <= 3:
            got = len(v.values)
            issues.append(f"{where}: a scatterChart takes 2 or 3 measures in 'values' (X, Y, size), got {got}")
    elif v.category:
        issues.append(f"{where}: a {v.type} takes no 'category', put every field in 'values'")
    if v.type == "card" and len(v.values) > 1:
        issues.append(f"{where}: a card shows a single measure")
    kind = None if v.type == "tableEx" else "measure"
    for i, text in enumerate(v.values):
        issues += _field(project, f"{where}.values[{i}]", text, kind)[1]
    issues += _check_highlights(project, where, v)
    issues += _check_filters(project, where, v)
    issues += _check_legend(project, where, v)
    issues += _check_gradients(project, where, v)
    if v.sort_by is not None and v.sort_by not in fields:
        issues.append(f"{where}: sort_by '{v.sort_by}' must be one of the visual's fields")
    return issues


def _check_slicer_defaults(project: Project, where: str, page: PageSpec) -> list[str]:
    issues: list[str] = []
    for text, raw in page.slicer_defaults.items():
        at = f"{where}.slicer_defaults['{text}']"
        if text not in page.slicers:
            issues.append(f"{at}: must be one of the page's slicers ({', '.join(page.slicers) or 'none'})")
            continue
        values = raw if isinstance(raw, list) else [raw]
        if not values:
            issues.append(f"{at}: give at least one value, or leave the slicer out of slicer_defaults")
        if text in page.single_select and len(values) > 1:
            issues.append(f"{at}: a single_select slicer opens on one value, got {len(values)}")
        ref, errors = resolve(project, text)
        if ref is None or ref.is_measure:
            continue  # reported with the slicers
        table = project.table(ref.table)
        column = table.column(ref.name)
        if column.data_type == DataType.INT64:
            for value in values:
                if isinstance(value, bool) or not str(value).lstrip("-").isdigit():
                    issues.append(f"{at}: '{text}' holds whole numbers, got '{value}'")
        elif column.data_type == DataType.STRING:
            if column.values and not table.sampled:
                for value in values:
                    if str(value) not in column.values:
                        hint = _hint(str(value), list(column.values), "values")
                        issues.append(f"{at}: '{value}' is not a value of '{text}', {hint}")
        else:
            issues.append(
                f"{at}: default values apply to a text or whole-number column, '{text}' is {column.data_type.value}"
            )
    return issues


def validate_spec(spec: ReportSpec, project: Project) -> list[str]:
    """Every issue of the spec once applied to ``project``; empty when the report can be built."""
    issues = _check_measures(spec, project)
    issues += _check_category_colors(spec, project)
    names = [p.name for p in spec.pages]
    for name in sorted({n for n in names if names.count(n) > 1}):
        issues.append(f"several pages are named '{name}'")
    for p, page in enumerate(spec.pages):
        where = f"pages[{p}] '{page.name}'"
        for i, text in enumerate(page.slicers):
            issues += _field(project, f"{where}.slicers[{i}]", text, "column")[1]
        for text in page.single_select:
            if text not in page.slicers:
                issues.append(f"{where}: single_select '{text}' must be one of the page's slicers")
        issues += _check_slicer_defaults(project, where, page)
        if page.template == "table":
            if page.kpis:
                issues.append(f"{where}: template 'table' has no KPI row, use 'kpis_table' to keep the KPIs")
        elif not page.kpis:
            issues.append(f"{where}: template '{page.template}' needs 1 to 4 'kpis'")
        for i, text in enumerate(page.kpis):
            issues += _field(project, f"{where}.kpis[{i}]", text, "measure")[1]
        expected = TEMPLATE_SLOTS[page.template]
        if len(page.visuals) != expected:
            fits = [t for t, n in TEMPLATE_SLOTS.items() if n == len(page.visuals)]
            hint = f", templates with {len(page.visuals)}: {', '.join(fits)}" if fits else ""
            got = len(page.visuals)
            issues.append(f"{where}: template '{page.template}' holds {expected} visual(s), got {got}{hint}")
        for i, visual in enumerate(page.visuals):
            issues += _check_visual(project, f"{where}.visuals[{i}]", visual)
    return issues
