"""Built-in report themes: a palette turned into a complete Power BI theme JSON.

A theme is where most of a report's look lives: page and card backgrounds, rounded borders and
shadows, title and table styles, chart colors. Every visual reads it, so no visual needs its own
colors. The same palette also names the colors a spec can use to highlight values
(``good``, ``neutral``, ``bad``, ``accent``...), turned into DAX color measures.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class Palette:
    page: str  # page background
    surface: str  # visual background
    header: str  # table header and total rows
    stripe: str  # alternate table rows
    border: str
    text: str
    muted: str  # labels, axes, slicer headers
    accent: str  # KPI values, first chart color
    secondary: str
    good: str
    neutral: str
    bad: str
    shadow_transparency: int
    extra_colors: tuple[str, ...]
    series: tuple[str, ...] | None = None  # full list of series colors, given by the spec
    radius: int = 10  # corner radius of visuals
    shadow: bool = True  # drop shadow under visuals
    kpi: str | None = None  # KPI values, if not the accent color
    header_text: str | None = None  # table header text, if not the text color (dark header rows)
    table_outline: str | None = None  # line under table headers, if not the accent color
    gridline: str | None = None  # chart gridlines, if not the border color
    dotted_grid: bool = False

    @property
    def data_colors(self) -> list[str]:
        if self.series:
            return list(self.series)
        return [self.accent, self.secondary, *self.extra_colors]

    def color(self, name: str) -> str:
        """A palette color by name ('good', 'accent'...) or a '#RRGGBB' value."""
        if HEX.match(name):
            return name.upper()
        if name not in COLOR_NAMES:
            raise ValueError(f"Unknown color '{name}', expected one of {', '.join(COLOR_NAMES)} or '#RRGGBB'")
        return getattr(self, name)


COLOR_NAMES = ("good", "neutral", "bad", "accent", "secondary", "muted", "text")

PRESETS = {
    "light": Palette(
        page="#F2F4F7",
        surface="#FFFFFF",
        header="#E8ECF3",
        stripe="#F7F9FC",
        border="#DDE2EA",
        text="#1E2633",
        muted="#677386",
        accent="#3B5BDB",
        secondary="#12B886",
        good="#12B886",
        neutral="#F59F00",
        bad="#E03131",
        shadow_transparency=85,
        extra_colors=("#F59F00", "#AE3EC9", "#1C7ED6", "#E8590C", "#868E96"),
    ),
    "dark": Palette(
        page="#0E1217",
        surface="#171D25",
        header="#212A35",
        stripe="#1B222B",
        border="#2A3441",
        text="#E6E9EF",
        muted="#8B95A5",
        accent="#FF5A5F",
        secondary="#2EC4B6",
        good="#3DDC97",
        neutral="#FFB547",
        bad="#FF5A5F",
        shadow_transparency=40,
        extra_colors=("#FFB547", "#7C83FD", "#3DDC97", "#F78FB3", "#4FC3F7"),
    ),
    # Cream page, white flat cards, navy text: the look of the Velib report (EFREI P1), with its
    # contrast fixed (secondary text 5.2:1 on the page) and one meaning per color. Series colors are
    # Okabe-Ito hues, readable by colour-blind people; good and bad are teal and vermilion, not a
    # green/red pair. The accent blue stays out of the series: it is kept for the page furniture.
    "editorial": Palette(
        page="#F5F2EB",
        surface="#FFFFFF",
        header="#0E2A47",
        stripe="#FAF8F3",
        border="#E2DCCF",
        text="#0E2A47",
        muted="#5E6673",
        accent="#147BBF",
        secondary="#E69F00",
        good="#1B7F79",
        neutral="#E69F00",
        bad="#D55E00",
        shadow_transparency=100,
        extra_colors=(),
        series=("#0E2A47", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#4B3B8F", "#9AA1AB"),
        radius=6,
        shadow=False,
        kpi="#0E2A47",
        header_text="#FFFFFF",
        table_outline="#E2DCCF",
        gridline="#EEEAE1",
        dotted_grid=True,
    ),
}


def contrast_ratio(a: str, b: str) -> float:
    """WCAG contrast ratio between two '#RRGGBB' colors (1 to 21)."""

    def luminance(color: str) -> float:
        def channel(c: int) -> float:
            v = c / 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def palette_for(
    preset: str,
    accent: str | None = None,
    secondary: str | None = None,
    data_colors: list[str] | None = None,
) -> Palette:
    palette = PRESETS[preset]
    if accent:
        palette = replace(palette, accent=accent.upper())
    if secondary:
        palette = replace(palette, secondary=secondary.upper())
    if data_colors:
        palette = replace(palette, series=tuple(c.upper() for c in data_colors))
    return palette


def load_theme_file(path: Path) -> dict[str, Any]:
    """A Power BI theme JSON (the file Desktop exports from View > Themes > Customize)."""
    try:
        theme = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read theme '{path}': {exc}") from exc
    if not isinstance(theme, dict) or "name" not in theme:
        raise ValueError(f"Theme '{path}' must be a JSON object with a 'name'")
    return theme


def merge_theme(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """``override`` applied on ``base``: objects are merged key by key, anything else is replaced."""
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge_theme(out[key], value)
        else:
            out[key] = value
    return out


def palette_from_theme(palette: Palette, theme: dict[str, Any]) -> Palette:
    """Keep the palette in step with a merged theme: its text and visual background colors."""
    changes = {}
    if HEX.match(str(theme.get("foreground", ""))):
        changes["text"] = theme["foreground"].upper()
    if HEX.match(str(theme.get("background", ""))):
        changes["surface"] = theme["background"].upper()
    if isinstance(theme.get("dataColors"), list) and theme["dataColors"]:
        changes["series"] = tuple(str(c).upper() for c in theme["dataColors"])
    return replace(palette, **changes)


def theme_digest(theme: dict[str, Any]) -> str:
    """Short hash of the theme content (its name excluded). Desktop caches a theme by file name,
    so the name changes with the content: an edited color is picked up on the next open."""
    content = {k: v for k, v in theme.items() if k != "name"}
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8]


def _solid(color: str) -> dict[str, Any]:
    return {"solid": {"color": color}}


def build_theme(name: str, p: Palette) -> dict[str, Any]:
    """The theme JSON, as Power BI Desktop imports it (View > Themes > Browse for themes)."""
    title = {"show": True, "fontColor": _solid(p.text), "fontSize": 12, "fontFamily": "Segoe UI Semibold"}
    kpi = p.kpi or p.accent
    shadow: dict[str, Any] = {"show": False}
    if p.shadow:
        shadow = {
            "show": True,
            "color": _solid("#000000"),
            "position": "Outer",
            "preset": "Custom",
            "shadowBlur": 10,
            "shadowDistance": 2,
            "shadowSpread": 0,
            "transparency": p.shadow_transparency,
        }
    value_axis: dict[str, Any] = {
        "labelColor": _solid(p.muted),
        "titleColor": _solid(p.muted),
        "gridlineColor": _solid(p.gridline or p.border),
    }
    if p.dotted_grid:
        value_axis["gridlineStyle"] = "dotted"
    return {
        "name": name,
        "dataColors": p.data_colors,
        "background": p.surface,
        "foreground": p.text,
        "tableAccent": p.accent,
        "good": p.good,
        "neutral": p.neutral,
        "bad": p.bad,
        "maximum": p.good,
        "center": p.neutral,
        "minimum": p.bad,
        "textClasses": {
            "callout": {"fontFace": "Segoe UI Semibold", "fontSize": 28, "color": kpi},
            "title": {"fontFace": "Segoe UI Semibold", "fontSize": 12, "color": p.text},
            "header": {"fontFace": "Segoe UI Semibold", "fontSize": 12, "color": p.text},
            "label": {"fontFace": "Segoe UI", "fontSize": 10, "color": p.muted},
        },
        "visualStyles": {
            "*": {
                "*": {
                    # Every visual is a card on the page: its own background, rounded border, shadow.
                    "background": [{"show": True, "color": _solid(p.surface), "transparency": 0}],
                    "border": [{"show": True, "color": _solid(p.border), "radius": p.radius}],
                    "dropShadow": [shadow],
                    "padding": [{"top": 8, "bottom": 8, "left": 12, "right": 12}],
                    "title": [title],
                    "visualHeader": [{"background": _solid(p.surface), "foreground": _solid(p.muted)}],
                    "categoryAxis": [{"labelColor": _solid(p.muted), "titleColor": _solid(p.muted)}],
                    "valueAxis": [value_axis],
                    "legend": [{"labelColor": _solid(p.muted)}],
                    "labels": [{"color": _solid(p.text)}],
                }
            },
            "page": {
                "*": {
                    "background": [{"color": _solid(p.page), "transparency": 0}],
                    "outspace": [{"color": _solid(p.page), "transparency": 0}],
                }
            },
            "card": {
                "*": {
                    "labels": [{"color": _solid(kpi), "fontSize": 30, "fontFamily": "Segoe UI Semibold"}],
                    "categoryLabels": [{"color": _solid(p.muted)}],
                }
            },
            "tableEx": {
                "*": {
                    "columnHeaders": [
                        {
                            "fontColor": _solid(p.header_text or p.text),
                            "backColor": _solid(p.header),
                            "fontFamily": "Segoe UI Semibold",
                            "fontSize": 10,
                        }
                    ],
                    "values": [
                        {
                            "fontColorPrimary": _solid(p.text),
                            "backColorPrimary": _solid(p.surface),
                            "fontColorSecondary": _solid(p.text),
                            "backColorSecondary": _solid(p.stripe),
                            "fontSize": 10,
                        }
                    ],
                    "grid": [
                        {
                            "gridHorizontal": True,
                            "gridHorizontalColor": _solid(p.border),
                            "outlineColor": _solid(p.table_outline or p.accent),
                            "rowPadding": 4,
                        }
                    ],
                    "total": [{"fontColor": _solid(p.header_text or p.text), "backColor": _solid(p.header)}],
                }
            },
            "slicer": {
                "*": {
                    "header": [{"fontColor": _solid(p.muted), "textSize": 10}],
                    "items": [{"fontColor": _solid(p.text), "background": _solid(p.surface)}],
                }
            },
            # Page titles sit on the page itself, not in a card.
            "textbox": {
                "*": {
                    "background": [{"show": False}],
                    "border": [{"show": False}],
                    "dropShadow": [{"show": False}],
                }
            },
        },
    }
