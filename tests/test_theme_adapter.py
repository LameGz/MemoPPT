"""Whole-page layouts can outlive the source's background image and color palette."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from adaptive_render import derive_theme_and_safe_area
from inspect_source import inspect_deck
from template_fill import compile_layout

ROOT = Path(__file__).resolve().parents[1]


def background_sample():
    source = ROOT / "samples/genres_suite/genres_6_track_b2.pptx"
    deck = inspect_deck(source.read_bytes(), [4])
    return compile_layout(deck["slides"][0], deck["canvas"])


def test_white_on_removed_wallpaper_is_readable_even_without_mix_genres():
    from theme_adapter import adapt, contrast

    original = background_sample()
    before = deepcopy(original)
    title = next(n for n in original["nodes"] if n.get("role") == "title")
    assert original["background"] == title["runs"][0]["color"] == "#FFFFFF"
    layout, fixes = adapt(original, None)
    assert fixes and before == original
    assert layout["background"] == original["background"]
    for n in layout["nodes"]:
        for r in n.get("runs", []):
            assert contrast(r["color"], n.get("fill") or layout["background"]) >= 4.5
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21)


def test_keep_contrasting_text_on_solid_panel():
    from theme_adapter import adapt

    original = background_sample()
    original["nodes"].insert(0, dict(kind="shape", box=[0, 0, 1280, 720], fill="#000000", line=None))
    fixed, _ = adapt(original, None)
    title = next(n for n in fixed["nodes"] if n.get("role") == "title")
    assert title["runs"][0]["color"] == "#FFFFFF"


@pytest.mark.parametrize("theme_id", ["executive_dark", "executive_light"])
def test_only_theme_changes_preserve_source_hierarchy_and_slots(theme_id):
    from theme_adapter import adapt, contrast

    original = background_sample()
    theme, _ = derive_theme_and_safe_area(theme_id)
    theme["font_major"] = "Arial"
    layout, _ = adapt(original, theme)
    assert layout["background"] == theme["bg"]
    for a, b in zip(layout["nodes"], original["nodes"]):
        assert a["box"] == b["box"] and a.get("slot") == b.get("slot")
        for r, s in zip(a.get("runs", []), b.get("runs", [])):
            assert r["pt"] == s["pt"] and r["bold"] == s["bold"]
            assert contrast(r["color"], a.get("fill") or theme["bg"]) >= 4.5
            if a["role"] == "title":
                assert r["font"] == "Arial" and r["color"] == theme["text"]
