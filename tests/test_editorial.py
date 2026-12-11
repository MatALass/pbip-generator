"""Editorial preset (cream page, flat cards) and the page frame: header band and footer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from pbip_generator import SpecError, build_project_from_spec, parse_spec, render_project
from pbip_generator.checks import check_pages
from pbip_generator.templates import BAND_H, FOOTER_H, PageChrome, compile_page
from pbip_generator.themes import PRESETS, build_theme

ROOT = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((ROOT / "examples" / "ventes" / "report.yaml").read_text(encoding="utf-8"))
SOURCE = "Source : ventes de démonstration"


def _spec(theme: dict, **extra) -> dict:
    return {**json.loads(json.dumps(SPEC)), "theme": theme, **extra}


def _luminance(hex_color: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _visuals(files: dict[str, str]) -> list[dict]:
    return [json.loads(v) for k, v in files.items() if k.endswith("visual.json")]


# --------------------------------------------------------------------------- #
# Preset


def test_editorial_text_is_readable_on_page_and_cards():
    p = PRESETS["editorial"]
    for background in (p.page, p.surface):
        assert contrast(p.text, background) >= 4.5
        assert contrast(p.muted, background) >= 4.5  # axes, subtitles, footer
    assert contrast(p.header_text, p.header) >= 4.5  # table headers, white on navy


def test_editorial_keeps_the_accent_out_of_the_series():
    p = PRESETS["editorial"]
    assert p.accent not in p.data_colors  # the accent blue is for the page furniture only
    assert len(set(p.data_colors)) == len(p.data_colors)
    assert p.good != p.bad and "#E03131" not in (p.good, p.bad)  # no green/red pair


def test_editorial_theme_is_flat():
    theme = build_theme("x", PRESETS["editorial"])
    base = theme["visualStyles"]["*"]["*"]
    assert base["dropShadow"] == [{"show": False}]
    assert base["border"][0]["radius"] == 6
    assert base["valueAxis"][0]["gridlineStyle"] == "dotted"
    assert theme["visualStyles"]["page"]["*"]["background"][0]["color"]["solid"]["color"] == "#F5F2EB"
    headers = theme["visualStyles"]["tableEx"]["*"]["columnHeaders"][0]
    assert headers["fontColor"]["solid"]["color"] == "#FFFFFF"
    assert theme["visualStyles"]["card"]["*"]["labels"][0]["color"]["solid"]["color"] == "#0E2A47"


def test_other_presets_keep_their_shadow_and_radius():
    base = build_theme("x", PRESETS["light"])["visualStyles"]["*"]["*"]
    assert base["dropShadow"][0]["show"] is True and base["border"][0]["radius"] == 10


# --------------------------------------------------------------------------- #
# Header band and footer


def test_band_header_and_footer(example_data, schema_validator):
    spec = parse_spec(_spec({"preset": "editorial", "header": "band"}, source=SOURCE))
    project = build_project_from_spec(example_data, spec)
    assert check_pages(project.pages) == []  # the band may sit under the title and slicers

    pages = project.pages
    for index, page in enumerate(pages, start=1):
        fills = [v for v in page.visuals if v.fill]
        assert [v.fill for v in fills] == ["#FFFFFF", "#147BBF", "#E2DCCF"]  # band, accent line, divider
        assert page.visuals[: len(fills)] == fills  # drawn first: under everything else
        title = page.visuals[len(fills)]
        runs = [r.text for paragraph in title.paragraphs for r in paragraph]
        assert runs[0] == f"CHAPITRE {index:02d}"
        assert runs[1] == page.display_name
        footer = next(v for v in page.visuals if v.text == SOURCE)
        assert footer.paragraphs[0][1].text.strip() == f"{index:02d} / {len(pages):02d}"
        body = [v for v in page.visuals if not v.fill and v.visual_type not in ("textbox", "slicer")]
        assert min(v.y for v in body) >= BAND_H
        assert max(v.y + v.height for v in body) <= footer.y
        assert footer.height == FOOTER_H

    files = render_project(project)
    for visual in _visuals(files):
        schema_validator(visual)
    shapes = [v for v in _visuals(files) if v["visual"]["visualType"] == "shape"]
    assert len(shapes) == 3 * len(pages)
    band = next(v for v in shapes if v["position"]["height"] == BAND_H)
    fill = band["visual"]["objects"]["fill"][0]["properties"]["fillColor"]
    assert fill["solid"]["color"]["expr"]["Literal"]["Value"] == "'#FFFFFF'"
    assert band["visual"]["visualContainerObjects"]["border"][0]["properties"]["show"]["expr"]["Literal"]["Value"] == (
        "false"
    )


def test_english_report_says_chapter(example_data):
    spec = parse_spec(_spec({"preset": "editorial", "header": "band"}))
    project = build_project_from_spec(example_data, spec)
    project.language = "en"
    page = compile_page(project, spec.pages[1], chrome=PageChrome(band=True, index=2, total=3))
    title = next(v for v in page.visuals if v.paragraphs)
    assert title.paragraphs[0][0].text == "CHAPTER 02"


def test_plain_header_is_unchanged_by_default(example_data):
    project = build_project_from_spec(example_data, parse_spec(_spec({"preset": "editorial"})))
    for page in project.pages:
        assert not any(v.fill for v in page.visuals)
        assert page.visuals[0].text == page.display_name and page.visuals[0].text_size == 20


def test_footer_without_band(example_data):
    project = build_project_from_spec(example_data, parse_spec(_spec({"preset": "light"}, source=SOURCE)))
    assert check_pages(project.pages) == []
    assert all(any(v.text == SOURCE for v in page.visuals) for page in project.pages)


def test_unknown_header_is_refused():
    with pytest.raises(SpecError, match="theme.header"):
        parse_spec(_spec({"header": "banner"}))


# --------------------------------------------------------------------------- #
# Found on the first render in Power BI Desktop


def test_shapes_have_no_visible_outline(example_data):
    spec = parse_spec(_spec({"preset": "editorial", "header": "band"}))
    files = render_project(build_project_from_spec(example_data, spec))
    for shape in (v for v in _visuals(files) if v["visual"]["visualType"] == "shape"):
        outline = shape["visual"]["objects"]["outline"][0]["properties"]
        fill = shape["visual"]["objects"]["fill"][0]["properties"]["fillColor"]
        # Desktop draws a default outline even switched off: same color as the fill, no weight.
        assert outline["weight"]["expr"]["Literal"]["Value"] == "0D"
        assert outline["transparency"]["expr"]["Literal"]["Value"] == "100D"
        assert outline["lineColor"] == fill
        # The theme's padding would shrink the band and hide the 5 px accent line.
        padding = shape["visual"]["visualContainerObjects"]["padding"][0]["properties"]
        assert {k: p["expr"]["Literal"]["Value"] for k, p in padding.items()} == dict.fromkeys(
            ("top", "bottom", "left", "right"), "0D"
        )


def test_long_subtitle_is_caught_by_the_layout_checks(example_data):
    raw = _spec({"preset": "editorial", "header": "band"})
    raw["pages"][0]["purpose"] = "Quelles sélections dominent sur l'ensemble de l'histoire ? " * 3
    project = build_project_from_spec(example_data, parse_spec(raw))
    issues = check_pages(project.pages)
    assert any("text wraps" in str(i) and "characters" in str(i) for i in issues)


def test_gradient_too_dark_for_the_cell_text_is_reported(example_data):
    raw = _spec({"preset": "editorial"})
    table = next(v for p in raw["pages"] for v in p["visuals"] if v["type"] in ("tableEx", "pivotTable"))
    measure = next(v for v in table["values"] if v.startswith("["))
    table["gradients"] = [{"field": measure, "min": "#FAF8F3", "max": "#0E2A47"}]
    with pytest.warns(UserWarning, match="leaves the cell text"):
        project = build_project_from_spec(example_data, parse_spec(raw))
        render_project(project)
    issues = check_pages(project.pages)
    assert any("#0E2A47" in str(i) and "4.5:1" in str(i) for i in issues)

    table["gradients"] = [{"field": measure, "min": "#FAF8F3", "max": "#9FB0C7"}]  # light enough
    project = build_project_from_spec(example_data, parse_spec(raw))
    assert not [i for i in check_pages(project.pages) if "gradient" in str(i)]
