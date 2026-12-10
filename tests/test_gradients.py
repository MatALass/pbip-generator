"""Gradient conditional formatting (heat map) on tableEx and pivotTable values."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pbip_generator import SpecError, build_project_from_spec, parse_spec, render_project
from pbip_generator.themes import PRESETS

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "examples" / "ventes" / "report.yaml").read_text(encoding="utf-8"))
MATRIX = (1, 1)  # pages[1].visuals[1]: pivotTable, values ['[Total Montant]']
TABLE = (2, 0)  # pages[2].visuals[0]: tableEx with [Total Montant], [Nb Ventes], [Panier moyen]


def _spec(where: tuple[int, int], **fields) -> dict:
    spec = json.loads(json.dumps(SPEC))
    spec["pages"][where[0]]["visuals"][where[1]].update(fields)
    return spec


def _visual(data: Path, spec: dict, visual_type: str) -> dict:
    files = render_project(build_project_from_spec(data, parse_spec(spec)))
    (visual,) = [
        json.loads(v)["visual"]
        for k, v in files.items()
        if k.endswith("visual.json") and json.loads(v)["visual"]["visualType"] == visual_type
    ]
    return visual


def _rule(entry: dict, prop: str = "backColor") -> dict:
    return entry["properties"][prop]["solid"]["color"]["expr"]["FillRule"]


def test_two_color_gradient_on_a_matrix(example_data):
    spec = _spec(MATRIX, gradients=[{"field": "[Total Montant]", "min": "#2A2F45", "max": "#F5B841"}])
    (entry,) = _visual(example_data, spec, "pivotTable")["objects"]["values"]
    assert entry["selector"] == {
        "data": [{"dataViewWildcard": {"matchingOption": 1}}],
        "metadata": "Ventes.Total Montant",
    }
    rule = _rule(entry)
    assert rule["Input"] == {"SelectRef": {"ExpressionName": "Ventes.Total Montant"}}
    stops = rule["FillRule"]["linearGradient2"]
    # Stop colors are plain literals, not wrapped in expr (PBIR_FILLRULE_STOP_DOUBLE_WRAP).
    assert stops["min"] == {"color": {"Literal": {"Value": "'#2A2F45'"}}}
    assert stops["max"] == {"color": {"Literal": {"Value": "'#F5B841'"}}}
    assert stops["nullColoringStrategy"]["strategy"]["Literal"]["Value"] == "'noColor'"


def test_three_color_gradient_with_values_on_a_table(example_data):
    gradient = {
        "field": "[Panier moyen]",
        "min": "bad",
        "mid": "#FFFFFF",
        "max": "good",
        "min_value": 0,
        "mid_value": 1500.5,
        "max_value": 3000,
        "apply": "font",
    }
    entries = _visual(example_data, _spec(TABLE, gradients=[gradient]), "tableEx")["objects"]["values"]
    (entry,) = [e for e in entries if "fontColor" in e["properties"]]
    stops = _rule(entry, "fontColor")["FillRule"]["linearGradient3"]
    light = PRESETS["light"]
    assert stops["min"]["color"]["Literal"]["Value"] == f"'{light.bad}'"  # palette names are resolved
    assert stops["max"]["color"]["Literal"]["Value"] == f"'{light.good}'"
    assert [stops[k]["value"]["Literal"]["Value"] for k in ("min", "mid", "max")] == ["0D", "1500.5D", "3000D"]


def test_gradient_uses_the_dark_palette_names(example_data):
    spec = _spec(MATRIX, gradients=[{"field": "[Total Montant]", "min": "muted", "max": "accent"}])
    spec["theme"] = {"preset": "dark"}
    stops = _rule(_visual(example_data, spec, "pivotTable")["objects"]["values"][0])["FillRule"]["linearGradient2"]
    assert stops["max"]["color"]["Literal"]["Value"] == f"'{PRESETS['dark'].accent}'"


@pytest.mark.parametrize(
    "where, gradient, message",
    [
        ((0, 1), {"field": "[Total Montant]", "min": "#000000", "max": "#FFFFFF"}, "gradients apply to a tableEx"),
        (MATRIX, {"field": "[Nb Ventes]", "min": "#000000", "max": "#FFFFFF"}, "must be one of the visual's values"),
        (TABLE, {"field": "Clients[Région]", "min": "#000000", "max": "#FFFFFF"}, "a gradient colors a measure"),
        (MATRIX, {"field": "[Total Montant]", "min": "rouge", "max": "#FFFFFF"}, "Unknown color 'rouge'"),
        (MATRIX, {"field": "[Total Montant]", "min": "bad", "mid": "neutral", "max": "good"}, "go together"),
        (
            MATRIX,
            {"field": "[Total Montant]", "min": "bad", "max": "good", "min_value": 10, "max_value": 5},
            "must increase",
        ),
    ],
)
def test_gradient_errors(example_data, where, gradient, message):
    with pytest.raises(SpecError, match=message):
        build_project_from_spec(example_data, parse_spec(_spec(where, gradients=[gradient])))


def test_gradient_and_highlight_on_the_same_measure_are_refused(example_data):
    highlight = {"field": "[Total Montant]", "rules": [{"below": 1, "color": "bad"}], "otherwise": "good"}
    gradient = {"field": "[Total Montant]", "min": "bad", "max": "good"}
    spec = _spec(TABLE, gradients=[gradient], highlights=[highlight])
    with pytest.raises(SpecError, match="highlights or a gradient, not both"):
        build_project_from_spec(example_data, parse_spec(spec))
