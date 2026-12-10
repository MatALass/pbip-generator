"""ReportSpec: a typed description of the whole report (model overrides + pages).

It is the contract between whoever decides what the report shows (a person, or a language model)
and the deterministic code that writes the files. The spec only names things: tables, columns,
measures, page templates. Pixel positions, TMDL and PBIR are always produced by the code.

Field references are text:

- ``Table[Column]`` for a column, ``Table[Measure]`` or ``[Measure]`` for a measure.

Example (YAML or JSON)::

    name: Ventes
    business_question: Où se fait le chiffre d'affaires et comment évolue-t-il ?
    audience: direction
    measures:
      - table: Ventes
        name: Panier moyen
        expression: DIVIDE([Total Montant], [Nb Ventes])
        format: '#,##0.00 €'
        description: Montant moyen d'une vente
    pages:
      - name: Synthèse
        purpose: Voir en 10 secondes le CA, sa tendance et ses meilleurs segments
        template: kpis_1_2
        slicers: ['Calendrier[Année]', 'Clients[Région]']
        kpis: ['[Total Montant]', '[Panier moyen]']
        visuals:
          - {type: lineChart, title: CA par mois, category: 'Calendrier[Année-Mois]', values: ['[Total Montant]']}
          - ...

Every key of the spec is checked against the inferred model before anything is written, with
error messages that list what is available (see ``validate.py``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from .config import ConfigError, ProjectConfig
from .errors import PbipGeneratorError
from .labels import labels
from .model import FieldRef, Measure, Project
from .themes import build_theme, load_theme_file, merge_theme, palette_for, palette_from_theme

VisualType = Literal[
    "card",
    "lineChart",
    "clusteredColumnChart",
    "clusteredBarChart",
    "donutChart",
    "scatterChart",
    "tableEx",
    "pivotTable",
    "textbox",
]
Template = Literal["kpis_2x2", "kpis_1_2", "kpis_2", "kpis_table", "table"]

# Number of visuals each template holds (KPI cards excluded).
TEMPLATE_SLOTS = {"kpis_2x2": 4, "kpis_1_2": 3, "kpis_2": 2, "kpis_table": 1, "table": 1}
CHART_TYPES = {"lineChart", "clusteredColumnChart", "clusteredBarChart", "donutChart"}


class _Strict(BaseModel):
    # Unknown keys are errors: a typo must not be silently ignored.
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TableOverride(_Strict):
    role: Literal["fact", "dimension", "date"] | None = None
    types: dict[str, Literal["string", "int64", "double", "dateTime", "boolean"]] = {}
    hide: list[str] = []
    key: str | None = Field(None, description="Unique date column, required with role 'date'")


class RelationshipRef(_Strict):
    from_: str = Field(alias="from", description="Many side, 'Table[Column]'")
    to: str = Field(description="One side, 'Table[Column]'")
    active: bool = True


class RelationshipChanges(_Strict):
    add: list[RelationshipRef] = []
    remove: list[RelationshipRef] = []


class MeasureSpec(_Strict):
    table: str = Field(description="Home table of the measure, usually the fact table")
    name: str
    expression: str = Field(description="DAX expression; use DIVIDE for ratios")
    format: str | None = Field(None, description="Format string, e.g. '#,##0 €' or '0.0 %'")
    folder: str = "KPI"
    description: str = Field(min_length=1, description="What the measure means, for a business reader")


class RuleSpec(_Strict):
    below: float = Field(description="Applies when the value is below this threshold (rules are read in order)")
    color: str = Field(description="good | neutral | bad | accent | secondary | muted | text | '#RRGGBB'")


class HighlightSpec(_Strict):
    field: str = Field(description="A measure of the visual's values, '[Measure]'")
    rules: list[RuleSpec] = Field(min_length=1, description="Increasing thresholds; first match wins")
    otherwise: str = Field(description="Color when no rule matches (same names as rules)")
    apply: Literal["background", "font"] = Field("background", description="Cell background or text (tables)")


class GradientSpec(_Strict):
    field: str = Field(description="A measure of the visual's values, '[Measure]'")
    min: str = Field(description="Color of the lowest value: a color name (accent, good...) or '#RRGGBB'")
    max: str = Field(description="Color of the highest value")
    mid: str | None = Field(None, description="Optional middle color, for a scale that diverges around mid_value")
    min_value: float | None = Field(None, description="Value given the min color; default: the lowest value shown")
    mid_value: float | None = Field(None, description="Value given the mid color; required with mid")
    max_value: float | None = Field(None, description="Value given the max color; default: the highest value shown")
    apply: Literal["background", "font"] = Field("background", description="Cell background or text")


class FilterSpec(_Strict):
    field: str = Field(description="A measure, '[Measure]'; rows of the visual that fail the test are hidden")
    operator: Literal[">=", ">", "<=", "<", "="] = ">="
    value: float


HexColor = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class ThemeSpec(_Strict):
    preset: Literal["light", "dark", "editorial"] = Field(
        "light",
        description="light: grey page, white cards with a shadow; dark: night page; editorial: cream page, "
        "flat white cards, navy text, colour-blind safe series (pairs well with header: band)",
    )
    header: Literal["plain", "band"] = Field(
        "plain",
        description="plain: page title alone; band: a header band in the card color with an accent line on "
        "top, a chapter number, the title and the page purpose as subtitle",
    )
    accent: HexColor | None = Field(None, description="Main color: KPI values, first series")
    secondary: HexColor | None = None
    data_colors: list[HexColor] = Field(
        default=[],
        max_length=12,
        description="General series palette replacing the preset's. Power BI hands these colors out in the "
        "order the series appear in each visual, so a value can get a different color from one visual to "
        "another: use category_colors to pin a color to a value",
    )
    file: str | None = Field(
        None,
        description="Power BI theme JSON (View > Themes > Customize > export), applied on top of the built-in "
        "theme: objects merged key by key, other values replaced. Path relative to the spec file",
    )


class VisualSpec(_Strict):
    type: VisualType
    title: str | None = Field(None, description="Required, except for textbox")
    category: str | None = Field(
        None, description="Axis column of a chart, 'Table[Column]'; scatterChart: one point per value"
    )
    values: list[str] = Field(
        default=[],
        description="Measures (charts, cards), columns and measures (tableEx); "
        "scatterChart: X measure, Y measure and an optional size measure",
    )
    rows: list[str] = Field(default=[], description="pivotTable (matrix) only: row columns, outer level first")
    columns: list[str] = Field(default=[], description="pivotTable (matrix) only: column headers, one column")
    sort_by: str | None = Field(None, description="One of the visual's fields")
    sort_descending: bool = True
    text: str | None = Field(None, description="Content of a textbox")
    text_size: int = 14
    highlights: list[HighlightSpec] = Field(
        default=[], description="Color a measure by thresholds: table cells (tableEx) or the value (card)"
    )
    totals: bool = Field(True, description="Totals of a tableEx or pivotTable; turn off when values are ratios")
    gradients: list[GradientSpec] = Field(
        default=[],
        description="Color scale on a measure of a tableEx or pivotTable (heat map): min, optional mid, max",
    )
    filters: list[FilterSpec] = Field(
        default=[],
        description="Visual-level filters on measures, e.g. hide the rows of a table built on too few data points",
    )
    legend: str | None = Field(
        None,
        description="Column splitting a clusteredColumnChart, clusteredBarChart or lineChart into one series "
        "per value, 'Table[Column]'; takes a single measure in 'values'",
    )
    legend_colors: dict[str, HexColor] = Field(
        default={},
        description="Color per value of this visual's legend (or of a donutChart's category), "
        "overriding category_colors: {value: '#RRGGBB'}",
    )


class PageSpec(_Strict):
    name: str
    purpose: str = Field(min_length=1, description="The question this page answers")
    template: Template = Field(
        description="kpis_2x2: KPI row + 4 visuals; kpis_1_2: KPI row + 1 wide + 2 visuals; "
        "kpis_2: KPI row + 2 visuals; kpis_table: KPI row + 1 full-width visual; table: 1 full-page visual"
    )
    slicers: list[str] = Field(default=[], max_length=3, description="Columns, 'Table[Column]'")
    single_select: list[str] = Field(default=[], description="Slicers of this page that take exactly one value")
    slicer_defaults: dict[str, str | int | list[str | int]] = Field(
        default={},
        description="Values selected when the report opens, per slicer of this page: "
        "{'Table[Column]': value or [values]}; one value for a single_select slicer. Text or whole-number columns",
    )
    kpis: list[str] = Field(default=[], max_length=4, description="Measures shown as cards at the top")
    visuals: list[VisualSpec]


class ReportSpec(_Strict):
    name: str | None = None
    business_question: str = Field(min_length=1, description="What the report is for, in one sentence")
    audience: Literal["daf", "direction", "commercial", "operationnel"]
    language: Literal["fr", "en"] = Field(
        "fr", description="Language of generated names: calendar table, automatic measures, color measures"
    )
    culture: str | None = Field(None, description="Number and date formats; default fr-FR (fr) or en-US (en)")
    date_table: bool = True
    auto_measures: bool = True
    auto_relationships: bool = True
    tables: dict[str, TableOverride] = {}
    relationships: RelationshipChanges = RelationshipChanges()
    measures: list[MeasureSpec] = []
    theme: ThemeSpec = Field(default_factory=ThemeSpec, description="Report look: light or dark, main colors")
    category_colors: dict[str, dict[str, HexColor]] = Field(
        default={},
        description="One color per value of a column, set once for the whole report: "
        "{'Table[Column]': {value: '#RRGGBB'}}. Applied to every chart with that column as legend, and to "
        "donutChart slices, so a value keeps its color whatever the order of the series",
    )
    source: str | None = Field(
        None,
        description="Data source shown in a footer on every page, with the page number: "
        "'Kaggle: International football results 1872-2026'",
    )
    pages: list[PageSpec] = Field(min_length=1)

    # Folder of the spec file: relative paths of the spec (theme.file) are read from there.
    _base_dir: Path | None = PrivateAttr(default=None)

    # ------------------------------------------------------------------ #
    def to_config(self) -> ProjectConfig:
        """The model part of the spec, as the YAML config the inference already understands."""
        tables: dict[str, dict[str, Any]] = {
            name: override.model_dump(exclude_defaults=True) for name, override in self.tables.items()
        }
        for m in self.measures:
            tables.setdefault(m.table, {}).setdefault("measures", []).append(
                {
                    "name": m.name,
                    "expression": m.expression,
                    "format": m.format,
                    "folder": m.folder,
                    "description": m.description,
                }
            )
        relationships = {
            kind: [{"from": r.from_, "to": r.to, "active": r.active} for r in getattr(self.relationships, kind)]
            for kind in ("add", "remove")
        }
        return ProjectConfig(
            name=self.name,
            culture=self.culture,
            language=self.language,
            date_table=self.date_table,
            auto_measures=self.auto_measures,
            auto_relationships=self.auto_relationships,
            tables=tables,
            relationships=relationships,
        )


class SpecError(PbipGeneratorError, ValueError):
    """The spec cannot be read, or does not match the data."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = issues
        super().__init__("Report spec issues:\n" + "\n".join(f"  - {i}" for i in issues))


def parse_spec(data: dict[str, Any]) -> ReportSpec:
    try:
        return ReportSpec.model_validate(data)
    except ValidationError as exc:
        raise SpecError([f"{'.'.join(str(p) for p in e['loc']) or 'spec'}: {e['msg']}" for e in exc.errors()]) from exc


def load_spec(path: Path) -> ReportSpec:
    """Read a spec from a YAML or JSON file (YAML is a superset of JSON)."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise SpecError([f"invalid YAML/JSON in {path}: {exc}"]) from exc
    if not isinstance(raw, dict):
        raise SpecError(["spec: the root must be a mapping"])
    spec = parse_spec(raw)
    spec._base_dir = Path(path).resolve().parent
    return spec


def spec_json_schema() -> dict[str, Any]:
    return ReportSpec.model_json_schema(by_alias=True)


def build_project_from_spec(
    data_dir: Path, spec: ReportSpec, name: str | None = None, data_folder: str | None = None
) -> Project:
    """Infer the model from the data, apply the spec, check it, and lay out its pages."""
    from .inference import infer_project
    from .templates import PageChrome, compile_page
    from .validate import validate_spec

    name = name or spec.name or Path(data_dir).resolve().name
    try:
        project = infer_project(Path(data_dir), name, data_folder, spec.to_config())
    except ConfigError as exc:
        raise SpecError([f"{exc} (tables: {', '.join(_table_names(data_dir))})"]) from exc
    issues = validate_spec(spec, project)
    if issues:
        raise SpecError(issues)
    project.palette = palette_for(
        spec.theme.preset, spec.theme.accent, spec.theme.secondary, spec.theme.data_colors or None
    )
    project.theme = build_theme(f"{project.name} {spec.theme.preset}", project.palette)
    if spec.theme.file:
        _apply_theme_file(project, spec)
    colors = _add_color_measures(project, spec)
    category_colors = _category_colors(project, spec)
    total = len(spec.pages)
    project.pages = [
        compile_page(
            project,
            page,
            colors,
            category_colors,
            PageChrome(band=spec.theme.header == "band", source=spec.source, index=i, total=total),
        )
        for i, page in enumerate(spec.pages, start=1)
    ]
    return project


def theme_file_path(spec: ReportSpec) -> Path | None:
    """Where ``theme.file`` points to, relative paths read from the spec's folder."""
    if not spec.theme.file:
        return None
    path = Path(spec.theme.file)
    if not path.is_absolute() and spec._base_dir is not None:
        path = spec._base_dir / path
    return path


def _apply_theme_file(project: Project, spec: ReportSpec) -> None:
    path = theme_file_path(spec)
    assert path is not None and project.theme is not None and project.palette is not None
    try:
        custom = load_theme_file(path)
    except ValueError as exc:
        raise SpecError([f"theme.file: {exc}"]) from exc
    # The built-in theme keeps its name (and so its file name); the file only changes the content.
    custom = {k: v for k, v in custom.items() if k != "name"}
    project.theme = merge_theme(project.theme, custom)
    project.palette = palette_from_theme(project.palette, project.theme)


def _category_colors(project: Project, spec: ReportSpec) -> dict[tuple[str, str], dict[str, str]]:
    """category_colors keyed by the resolved column, whatever way the spec wrote its name."""
    from .validate import resolve

    out: dict[tuple[str, str], dict[str, str]] = {}
    for text, colors in spec.category_colors.items():
        ref, _ = resolve(project, text)
        assert ref is not None  # checked by validate_spec
        out[(ref.table, ref.name)] = dict(colors)
    return out


def _dax_number(value: float) -> str:
    """0.45 -> '0.45', 20000.0 -> '20000' (no exponent, which DAX would not read)."""
    return format(value, "f").rstrip("0").rstrip(".") or "0"


def _add_color_measures(project: Project, spec: ReportSpec) -> dict[int, FieldRef]:
    """One hidden DAX measure per highlight, returning the color of the current value.

    Colors are computed in the model, so they follow every filter and the visual only points at
    the measure. Returns {id(HighlightSpec): measure}.
    """
    from .validate import resolve

    palette = project.palette
    assert palette is not None
    words = labels(project.language)
    out: dict[int, FieldRef] = {}
    defined: dict[str, str] = {}
    for page in spec.pages:
        for visual in page.visuals:
            for h in visual.highlights:
                target, _ = resolve(project, h.field)
                assert target is not None  # checked by validate_spec
                cases = "".join(f'    _v < {_dax_number(r.below)}, "{palette.color(r.color)}",\n' for r in h.rules)
                expression = (
                    f"VAR _v = [{target.name}]\nRETURN SWITCH(\n    TRUE(),\n    ISBLANK(_v), BLANK(),\n"
                    f'{cases}    "{palette.color(h.otherwise)}"\n)'
                )
                name, n = words["color"].format(measure=target.name), 1
                while name in defined and defined[name] != expression:
                    n += 1
                    name = f"{words['color'].format(measure=target.name)} {n}"
                if name not in defined:
                    defined[name] = expression
                    project.table(target.table).measures.append(
                        Measure(
                            name,
                            expression,
                            display_folder=words["folder_colors"],
                            is_hidden=True,
                            description=words["color_description"].format(measure=target.name),
                        )
                    )
                out[id(h)] = FieldRef(target.table, name, is_measure=True)
    return out


def _table_names(data_dir: Path) -> list[str]:
    from .inference import infer_project

    try:
        return [t.name for t in infer_project(Path(data_dir), "probe").tables]
    except (OSError, ValueError):
        return []
