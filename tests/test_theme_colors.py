"""Spec theme: full series palette (data_colors) and a Power BI theme file applied on top."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pbip_generator import SpecError, build_project_from_spec, parse_spec, render_project
from pbip_generator.spec import load_spec
from pbip_generator.themes import merge_theme

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "examples" / "ventes" / "report.yaml").read_text(encoding="utf-8"))
CONFEDERATIONS = ["#56B4E9", "#F0E442", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#8A8F98"]


def _spec(theme: dict) -> dict:
    return {**json.loads(json.dumps(SPEC)), "theme": theme}


def _theme_files(files: dict[str, str]) -> dict[str, dict]:
    return {k: json.loads(v) for k, v in files.items() if "RegisteredResources/" in k}


def _report_json(files: dict[str, str]) -> dict:
    return json.loads(next(v for k, v in files.items() if k.endswith("definition/report.json")))


def test_data_colors_replace_the_series_palette(example_data):
    spec = parse_spec(_spec({"preset": "dark", "accent": "#9aa5ff", "data_colors": CONFEDERATIONS}))
    project = build_project_from_spec(example_data, spec)
    assert project.theme["dataColors"] == CONFEDERATIONS
    assert project.palette.accent == "#9AA5FF"  # the accent keeps its role for KPI values
    assert project.theme["visualStyles"]["card"]["*"]["labels"][0]["color"]["solid"]["color"] == "#9AA5FF"


def test_without_data_colors_the_preset_palette_is_kept(example_data):
    project = build_project_from_spec(example_data, parse_spec(_spec({"preset": "dark", "accent": "#9AA5FF"})))
    assert project.theme["dataColors"][0] == "#9AA5FF" and len(project.theme["dataColors"]) == 7


@pytest.mark.parametrize("colors", [["blue"], ["#12345"], ["#GGGGGG"], ["#000000"] * 13])
def test_invalid_data_colors_are_refused(colors):
    with pytest.raises(SpecError, match="theme.data_colors"):
        parse_spec(_spec({"data_colors": colors}))


def test_theme_file_is_merged_key_by_key(example_data, tmp_path):
    custom = {
        "name": "Mon thème",
        "dataColors": ["#111111", "#222222"],
        "visualStyles": {"tableEx": {"*": {"grid": [{"rowPadding": 9}]}}},
    }
    (tmp_path / "themes").mkdir()
    (tmp_path / "themes" / "football.json").write_text(json.dumps(custom), encoding="utf-8")
    spec_path = tmp_path / "report.yaml"
    spec_path.write_text(yaml.safe_dump(_spec({"preset": "dark", "file": "themes/football.json"})), encoding="utf-8")

    project = build_project_from_spec(example_data, load_spec(spec_path))
    theme = project.theme
    assert theme["dataColors"] == ["#111111", "#222222"]  # lists are replaced
    assert theme["visualStyles"]["tableEx"]["*"]["grid"] == [{"rowPadding": 9}]
    # Everything the file does not mention stays from the built-in theme.
    assert "columnHeaders" in theme["visualStyles"]["tableEx"]["*"]
    assert theme["visualStyles"]["page"]["*"]["background"][0]["color"]["solid"]["color"] == "#0E1217"
    assert theme["name"] == "Ventes dark"  # the file's name does not rename the report theme
    assert project.palette.data_colors == ["#111111", "#222222"]


def test_theme_file_foreground_drives_the_title_text(example_data, tmp_path):
    (tmp_path / "t.json").write_text(json.dumps({"name": "x", "foreground": "#fafafa"}), encoding="utf-8")
    spec = parse_spec(_spec({"preset": "dark", "file": str(tmp_path / "t.json")}))
    files = render_project(build_project_from_spec(example_data, spec))
    title = next(
        json.loads(v)["visual"]
        for k, v in files.items()
        if k.endswith("visual.json") and json.loads(v)["visual"]["visualType"] == "textbox"
    )
    run = title["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]
    assert run["textStyle"]["color"] == "#FAFAFA"


@pytest.mark.parametrize(
    "content, message",
    [(None, "Cannot read theme"), ("{not json", "Cannot read theme"), ("[]", "must be a JSON object")],
)
def test_bad_theme_file_is_a_spec_error(example_data, tmp_path, content, message):
    path = tmp_path / "theme.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(SpecError, match=f"theme.file: .*{message}"):
        build_project_from_spec(example_data, parse_spec(_spec({"file": str(path)})))


def test_theme_file_name_follows_the_content(example_data):
    def theme_name(theme: dict) -> str:
        files = render_project(build_project_from_spec(example_data, parse_spec(_spec(theme))))
        (path,) = _theme_files(files)
        return path.rsplit("/", 1)[1]

    base = theme_name({"preset": "dark"})
    assert base == theme_name({"preset": "dark"})  # deterministic
    assert base.startswith("Ventes_dark-") and base.endswith(".json")
    assert theme_name({"preset": "dark", "data_colors": CONFEDERATIONS}) != base


def test_report_json_and_theme_name_agree(example_data):
    project = build_project_from_spec(example_data, parse_spec(_spec({"preset": "dark", "data_colors": ["#123456"]})))
    files = render_project(project)
    ((path, theme),) = _theme_files(files).items()
    file_name = path.rsplit("/", 1)[1]
    report = _report_json(files)
    assert theme["name"] == file_name
    assert report["themeCollection"]["customTheme"]["name"] == file_name
    assert report["resourcePackages"][0]["items"][0] == {"name": file_name, "path": file_name, "type": "CustomTheme"}


def test_slicer_header_uses_text_size(example_data):
    # 'fontSize' is not a property of the slicer header (powerbi-report-author formatting).
    project = build_project_from_spec(example_data, parse_spec(_spec({"preset": "light"})))
    header = project.theme["visualStyles"]["slicer"]["*"]["header"][0]
    assert "textSize" in header and "fontSize" not in header


def test_merge_theme_does_not_change_its_inputs():
    base = {"a": {"b": 1, "c": [1]}, "d": 1}
    override = {"a": {"c": [2]}, "e": 2}
    assert merge_theme(base, override) == {"a": {"b": 1, "c": [2]}, "d": 1, "e": 2}
    assert base == {"a": {"b": 1, "c": [1]}, "d": 1}


def test_mcp_reads_the_theme_file_only_inside_allowed_roots(example_data, tmp_path, monkeypatch):
    from pbip_generator.mcp_server import AccessError, validate_spec

    data = example_data  # a copy inside tmp_path
    (data / "theme.json").write_text(json.dumps({"name": "t", "dataColors": ["#ABCDEF"]}), encoding="utf-8")
    monkeypatch.setenv("PBIP_ALLOWED_ROOTS", str(tmp_path))
    assert validate_spec(str(data), _spec({"file": "theme.json"}))["valid"]

    outside = tmp_path.parent / f"{tmp_path.name}-outside.json"
    outside.write_text(json.dumps({"name": "t"}), encoding="utf-8")
    with pytest.raises(AccessError, match="theme file"):
        validate_spec(str(data), _spec({"file": str(outside)}))
