from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inspect_source import inspect_deck
from template_fill import render

ROOT = Path(__file__).resolve().parents[1]

SOURCE = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"


def test_geometry_and_tokens_from_design_and_current_project():
    from adaptive_render import derive_theme_and_safe_area
    from pattern_render import assemble

    designs = inspect_deck(SOURCE.read_bytes(), [2])["slides"][0]["designs"]
    theme, safe = derive_theme_and_safe_area("executive_light")
    request = {
        "page_id": "p06",
        "title": "New claim",
        "intent": "metrics",
        "modules": [
            {"kind": "metrics", "items": [{"fact": "F1", "label": "New", "note": "This term"}] * 3},
            {"kind": "takeaway", "text": "Confirm a plan."},
        ],
    }
    facts = {"F1": {"value": 42, "unit": "kg"}}
    layout, fields, parts = assemble(theme, safe, request, designs, facts, "ab12")
    assert [p["kind"] for p in parts] == ["metrics", "takeaway"]
    assert all(p["objects"] for p in parts)
    numbers = [n for n in layout["nodes"] if n.get("role") == "value"]
    assert len(numbers) == 3 and len({n["box"][1] for n in numbers}) == 1
    assert all(n["runs"][0]["color"] == theme["accent"] for n in numbers)
    assert all(n["runs"][1]["pt"] < n["runs"][0]["pt"] for n in numbers)
    markup = render(layout, "mix_ab12", "p06", fields, facts, preview=True)
    assert markup.count('class="fact-unit"') == 3
    assert 'data-ppt-name="' in markup and "kg" in markup
    assert all(name in markup for part in parts for name in part["objects"])
    assert "6.4ms" not in markup and "NEBULA" not in markup
    assert min(n["box"][0] for n in layout["nodes"]) >= safe["left"]
    assert max(n["box"][0] + n["box"][2] for n in layout["nodes"]) <= 1280 - safe["right"] + 0.01
    request["modules"][0]["items"][0]["fact"] = "F11"
    with pytest.raises(ValueError, match="fact"):
        assemble(theme, safe, request, designs, facts, "ab12")


def test_sparse_comparison_uses_vertical_space_and_readable_minimums():
    from adaptive_render import derive_theme_and_safe_area
    from pattern_render import assemble

    file = ROOT / "samples/v35_showcase/deck_bp_dark.pptx"
    group = next(
        d for d in inspect_deck(file.read_bytes(), [2])["slides"][0]["designs"] if d["kind"] == "comparison"
    )
    request = dict(
        page_id="p01",
        intent="compare",
        title="Comparison",
        modules=[dict(kind="comparison", items=[dict(heading="Heading", body="Just one sentence.")] * 3)],
    )
    layout, _, _ = assemble(*derive_theme_and_safe_area("executive_light"), request, [group], {}, "ab12")
    bodies = [n for n in layout["nodes"] if n["id"].endswith("_body0")]
    assert bodies[0]["runs"][0]["pt"] >= 14 and 250 < bodies[0]["box"][1] < 420
    assert group["rules"]["body_pt"] == 10.5
