"""Slicer values selected when the report opens (spec slicer_defaults)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pbip_generator import SpecError, build_project_from_spec, parse_spec, render_project

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "examples" / "ventes" / "report.yaml").read_text(encoding="utf-8"))


def _spec(page: int = 0, **fields) -> dict:
    spec = json.loads(json.dumps(SPEC))
    spec["pages"][page].update(fields)
    return spec


def _slicers(data: Path, spec: dict) -> dict[str, dict]:
    """{column name: slicer visual}, keeping the slicer with a default when a column has several."""
    project = build_project_from_spec(data, parse_spec(spec))
    files = render_project(project)
    out = {}
    for path, text in files.items():
        visual = json.loads(text).get("visual", {}) if path.endswith("visual.json") else {}
        if visual.get("visualType") == "slicer":
            projection = visual["query"]["queryState"]["Values"]["projections"][0]
            name = projection["field"]["Column"]["Property"]
            if name not in out or "general" in visual["objects"]:
                out[name] = visual
    return out


def _condition(slicer: dict) -> dict:
    flt = slicer["objects"]["general"][0]["properties"]["filter"]["filter"]
    assert flt["Version"] == 2
    (source,) = flt["From"]
    (where,) = flt["Where"]
    condition = where["Condition"]["In"]
    (column,) = condition["Expressions"]
    assert column["Column"]["Expression"]["SourceRef"]["Source"] == source["Name"]
    return {"entity": source["Entity"], "column": column["Column"]["Property"], "values": condition["Values"]}


def test_single_select_slicer_opens_on_its_default(example_data):
    spec = _spec(single_select=["Clients[Région]"], slicer_defaults={"Clients[Région]": "Bretagne"})
    slicer = _slicers(example_data, spec)["Région"]
    assert _condition(slicer) == {
        "entity": "Clients",
        "column": "Région",
        "values": [[{"Literal": {"Value": "'Bretagne'"}}]],
    }
    assert slicer["objects"]["selection"][0]["properties"]["singleSelect"]["expr"]["Literal"]["Value"] == "true"


def test_several_values_and_whole_numbers(example_data):
    spec = _spec(slicer_defaults={"Clients[Région]": ["Bretagne", "Occitanie"], "Calendrier[Année]": 2025})
    slicers = _slicers(example_data, spec)
    assert _condition(slicers["Région"])["values"] == [
        [{"Literal": {"Value": "'Bretagne'"}}],
        [{"Literal": {"Value": "'Occitanie'"}}],
    ]
    assert _condition(slicers["Année"])["values"] == [[{"Literal": {"Value": "2025L"}}]]


def test_slicers_without_default_open_on_all(example_data):
    slicers = _slicers(example_data, _spec(slicer_defaults={"Clients[Région]": "Bretagne"}))
    assert "general" not in slicers["Année"]["objects"]


def test_quote_in_a_default_value_is_escaped():
    from pbip_generator.model import FieldRef, Visual
    from pbip_generator.pbir import _selection_filter

    slicer = Visual("slicer", {"Values": [FieldRef("T", "Pays")]}, 0, 0, 10, 10, selected=["Côte d'Ivoire"])
    values = _selection_filter(slicer)["Where"][0]["Condition"]["In"]["Values"]
    assert values == [[{"Literal": {"Value": "'Côte d''Ivoire'"}}]]


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"slicer_defaults": {"Clients[Segment]": "Particulier"}}, "must be one of the page's slicers"),
        ({"slicer_defaults": {"Clients[Région]": "Bretange"}}, "did you mean Bretagne"),
        ({"slicer_defaults": {"Calendrier[Année]": "deux mille"}}, "holds whole numbers"),
        ({"slicer_defaults": {"Clients[Région]": []}}, "at least one value"),
        (
            {"single_select": ["Clients[Région]"], "slicer_defaults": {"Clients[Région]": ["Bretagne", "Occitanie"]}},
            "opens on one value",
        ),
    ],
)
def test_slicer_default_errors(example_data, fields, message):
    with pytest.raises(SpecError, match=message):
        build_project_from_spec(example_data, parse_spec(_spec(**fields)))
