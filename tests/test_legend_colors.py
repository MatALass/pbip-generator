"""Legend on charts, and fixed colors per value: category_colors (report-wide) and legend_colors."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pbip_generator import SpecError, build_project_from_spec, parse_spec, render_project

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "examples" / "ventes" / "report.yaml").read_text(encoding="utf-8"))
SEGMENTS = {"Particulier": "#56B4E9", "Entreprise": "#D55E00"}


def _spec(**top) -> dict:
    spec = json.loads(json.dumps(SPEC))
    spec.update(top)
    return spec


def _set_visual(spec: dict, page: int, visual: int, **fields) -> dict:
    spec["pages"][page]["visuals"][visual].update(fields)
    return spec


def _two_legend_charts(**top) -> dict:
    """Two charts split by segment, sorted differently: by the measure, then by their axis."""
    spec = _spec(**top)
    _set_visual(spec, 0, 1, legend="Clients[Segment]")  # bars by region, sorted by the measure
    _set_visual(spec, 1, 0, legend="Clients[Segment]", sort_by="Produits[Catégorie]", sort_descending=False)
    return spec


def _visuals(files: dict[str, str], visual_type: str) -> list[dict]:
    return [
        json.loads(v)["visual"]
        for k, v in files.items()
        if k.endswith("visual.json") and json.loads(v)["visual"]["visualType"] == visual_type
    ]


def _colors(visual: dict) -> dict[str, str]:
    """{value: color} from the visual's scopeId data point selectors."""
    out = {}
    for entry in visual.get("objects", {}).get("dataPoint", []):
        comparison = entry["selector"]["data"][0]["scopeId"]["Comparison"]
        assert comparison["ComparisonKind"] == 0  # the only kind Power BI honors
        value = comparison["Right"]["Literal"]["Value"].strip("'")
        out[value] = entry["properties"]["fill"]["solid"]["color"]["expr"]["Literal"]["Value"].strip("'")
    return out


def _build(data: Path, spec: dict) -> dict[str, str]:
    return render_project(build_project_from_spec(data, parse_spec(spec)))


def test_legend_becomes_the_series_role(example_data):
    (bar,) = _visuals(_build(example_data, _two_legend_charts()), "clusteredBarChart")
    (series,) = bar["query"]["queryState"]["Series"]["projections"]
    assert series["field"]["Column"] == {"Expression": {"SourceRef": {"Entity": "Clients"}}, "Property": "Segment"}


def test_category_colors_give_a_value_the_same_color_in_every_visual(example_data):
    files = _build(example_data, _two_legend_charts(category_colors={"Clients[Segment]": SEGMENTS}))
    (bar,) = _visuals(files, "clusteredBarChart")
    (column,) = _visuals(files, "clusteredColumnChart")
    # The two charts are sorted differently, so the series come in a different order...
    assert bar["query"]["sortDefinition"]["sort"][0]["field"] != column["query"]["sortDefinition"]["sort"][0]["field"]
    # ...but each segment is pinned to its color by value, not by position.
    assert _colors(bar)["Particulier"] == _colors(column)["Particulier"] == "#56B4E9"
    assert _colors(bar) == _colors(column) == SEGMENTS


def test_category_colors_also_color_donut_slices(example_data):
    files = _build(example_data, _spec(category_colors={"Clients[Segment]": SEGMENTS}))
    (donut,) = _visuals(files, "donutChart")  # category Clients[Segment], no legend
    assert _colors(donut) == SEGMENTS


def test_visual_legend_colors_override_the_report_table(example_data):
    spec = _two_legend_charts(category_colors={"Clients[Segment]": SEGMENTS})
    _set_visual(spec, 0, 1, legend_colors={"Entreprise": "#000000"})
    files = _build(example_data, spec)
    (bar,) = _visuals(files, "clusteredBarChart")
    (column,) = _visuals(files, "clusteredColumnChart")
    assert _colors(bar) == {"Particulier": "#56B4E9", "Entreprise": "#000000"}
    assert _colors(column) == SEGMENTS


def test_visuals_without_the_column_get_no_fixed_colors(example_data):
    files = _build(example_data, _spec(category_colors={"Clients[Segment]": SEGMENTS}))
    for visual_type in ("clusteredBarChart", "clusteredColumnChart", "lineChart"):
        for visual in _visuals(files, visual_type):
            assert "dataPoint" not in visual.get("objects", {})


def test_values_with_a_quote_are_escaped():
    from pbip_generator.model import FieldRef
    from pbip_generator.pbir import _value_color

    entry = _value_color(FieldRef("T", "C"), "Côte d'Ivoire", "#009E73")
    assert entry["selector"]["data"][0]["scopeId"]["Comparison"]["Right"]["Literal"]["Value"] == "'Côte d''Ivoire'"


@pytest.mark.parametrize(
    "change, message",
    [
        ({"legend": "Clients[Segment]", "values": ["[Total Montant]", "[Nb Ventes]"]}, "single measure"),
        ({"legend": "[Total Montant]"}, "a column is expected"),
        ({"legend": "Clients[Nom client]"}, "a legend stays readable up to 12"),
        ({"legend_colors": {"Particulier": "#111111"}}, "'legend_colors' needs a 'legend'"),
        ({"legend": "Clients[Segment]", "legend_colors": {"Particuliers": "#111111"}}, "did you mean Particulier"),
    ],
)
def test_legend_errors(example_data, change, message):
    spec = _set_visual(_spec(), 0, 1, **change)
    with pytest.raises(SpecError, match=message):
        _build(example_data, spec)


def test_legend_only_on_charts_with_series(example_data):
    spec = _set_visual(_spec(), 0, 2, legend="Clients[Région]")  # the donut
    with pytest.raises(SpecError, match="'legend' applies to"):
        _build(example_data, spec)


@pytest.mark.parametrize(
    "colors, message",
    [
        ({"Clients[Segmant]": {"Particulier": "#111111"}}, "Segmant"),
        ({"Clients[Segment]": {"PME": "#111111"}}, "'PME' is not a value"),
        ({"Ventes[Quantité]": {"1": "#111111"}}, "apply to a text column"),
    ],
)
def test_category_colors_errors(example_data, colors, message):
    with pytest.raises(SpecError, match=message):
        _build(example_data, _spec(category_colors=colors))


def test_category_colors_reject_bad_hex(example_data):
    with pytest.raises(SpecError, match="category_colors"):
        parse_spec(_spec(category_colors={"Clients[Segment]": {"Particulier": "bleu"}}))
