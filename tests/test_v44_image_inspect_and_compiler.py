"""Image-to-layout contracts, including real fact injection and Chromium measurements."""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from archetype_compiler import (
    ARCHETYPES, BLUEPRINT_SCHEMA, compile_archetype_html, synthetic_trial_cases, validate_blueprint,
)
from image_inspect import (
    OBSERVATION_SCHEMA, SUPPORTED_ARCHETYPES, check_blueprint_pixel_support, inspect_image,
)

SOURCE = ROOT / "docs/assets/transfer_01_source.png"
NAMES = ("short_cn_en", "long_stress", "cross_domain_transfer")


def blueprint(kind=ARCHETYPES[0]):
    slots = {}
    if kind in ARCHETYPES[:2]:
        slots["hero_visual_slot"] = {
            "asset_policy": "new_text_free_asset",
            "framing": "center" if kind == ARCHETYPES[0] else "right",
        }
    return {
        "schema": BLUEPRINT_SCHEMA, "archetype": kind,
        "style": {
            "tone": "light", "background": "#F4F8FB", "surface": "#FFFFFF",
            "primary": "#143A78", "accent": "#18B7BE", "accent_2": "#F59E0B",
            "text": "#0E2240", "muted": "#475569",
            "ladder": ["#16489a", "#18B7BE", "#F58220", "#E24A3B"],
        },
        "slots": slots,
        "regions": [
            {"id": "heading", "role": "title", "box": [0.03, 0.02, 0.94, 0.12]},
            {"id": "main", "role": "evidence", "box": [0.03, 0.17, 0.94, 0.78]},
        ],
        "relations": [{"from": "main", "to": "heading", "kind": "explains"}],
    }


@pytest.mark.parametrize("size,aspect", [
    ((1280, 720), "16:9"), ((800, 500), "16:10"), ((640, 480), "4:3"),
    ((600, 1600), "tall_poster"), ((400, 500), "portrait"), ((450, 450), "square"),
    ((900, 300), "ultrawide"),
])
@pytest.mark.parametrize("tone,bg", [("light", "#F4F8FB"), ("dark", "#061327")])
def test_pixel_measurement_and_grid(tmp_path, size, aspect, tone, bg):
    source = tmp_path / "图像.png"
    grid = tmp_path / "预览/grid.png"
    rgb = Image.new("RGB", size, bg)
    draw = ImageDraw.Draw(rgb)
    w, h = size
    for i, color in enumerate(("#16489A", "#18B7BE", "#F58220", "#E24A3B")):
        x = w*(1 + i*2)//10
        draw.rectangle((x, h//5, x+w//7, h//2), fill=color)
    rgb.save(source)
    obs = inspect_image(source, grid_out=grid)
    assert obs["schema"] == OBSERVATION_SCHEMA
    assert obs["supported_archetypes"] == list(ARCHETYPES) == list(SUPPORTED_ARCHETYPES)
    assert obs["dimensions"] == {
        "width": w, "height": h, "aspect_ratio": round(w/h, 4), "aspect_class": aspect,
        "whole_slide_eligible": aspect in ("16:9", "16:10", "4:3"),
    }
    assert obs["tone"] == tone and obs["has_alpha"] is False
    assert obs["palette"]["background"] == bg
    assert len(obs["palette"]["ladder"]) >= 3
    assert obs["provenance"] == {"geometry_basis": "pixel_measured", "vision_required": True, "source_stored": False}
    hints = obs["layout_hints"]
    assert .8 < hints["whitespace_ratio"] < .85
    assert len(hints["candidate_regions"]) == 4 and len(hints["vertical_columns"]) == 4
    assert len(hints["horizontal_bands"]) == 1
    assert all(0 <= v <= 1 for region in hints["candidate_regions"] for v in region["box"])
    assert 0 < max(max(row) for row in hints["edge_density_grid"]) <= 1
    assert obs["grid_preview"] == str(grid.resolve())
    with Image.open(grid) as result:
        assert result.format == "PNG" and result.size == size
        assert result.getpixel((0, 0)) != rgb.getpixel((0, 0))
    assert inspect_image(source) == {**obs, "grid_preview": None}
    json.dumps(obs, allow_nan=False)


def test_reference_colors_and_support():
    obs = inspect_image(SOURCE)
    palette = obs["palette"]
    colors = [palette[k] for k in ("background", "surface", "primary", "accent", "accent_2")]
    colors.extend(palette["ladder"])
    colors.extend(s["hex"] for s in palette["swatches"])
    assert all(re.fullmatch("#[A-F0-9]{6}", color) for color in colors)
    assert len(set(palette["ladder"])) == 4
    assert all(0 < s["share"] <= 1 for s in palette["swatches"])
    # This reference has a pale canvas, deep blue ink and turquoise, orange and red details.
    assert obs["tone"] == "light" and obs["dimensions"]["aspect_class"] == "4:3"
    sup = check_blueprint_pixel_support(blueprint(), obs)
    assert sup["supported"] is True
    assert sup["blocking_reasons"] == []
    assert sup["warnings"] == []
    assert sup["measured_palette_overlap"] == 1.0
    assert sup["reference_alignment_score"] >= 0.70


def test_tall_poster_and_color_distance(tmp_path):
    path = tmp_path / "poster.png"
    Image.new("RGBA", (600, 1600), (0, 0, 0, 0)).save(path)
    obs = inspect_image(path)
    assert obs["has_alpha"] and obs["tone"] == "light"
    bp = blueprint()
    bp["style"].update(tone="dark", background="#B4FFFF", accent="#B3FFFF")
    result = check_blueprint_pixel_support(bp, obs)
    assert result["supported"] is False and result["blocking_reasons"] == ["aspect_not_slide_eligible"]
    assert "tone_mismatch" in result["warnings"]
    assert result["measured_palette_overlap"] == pytest.approx(1/3)


@pytest.mark.parametrize("ext", ["jpg", "jpeg", "webp"])
def test_exif_orientation_and_grid_safety(tmp_path, ext):
    path = tmp_path / ("turned." + ext)
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (180, 320), "black").save(path, exif=exif)
    assert inspect_image(path)["dimensions"]["aspect_class"] == "16:9"
    with pytest.raises(ValueError, match="overwrites"):
        inspect_image(path, grid_out=path)


@pytest.mark.parametrize("name", ["missing.png", "tiny.png", "short.jpg", "bad.webp", "unsupported.bmp", "fake.png"])
def test_reject_invalid_source(tmp_path, name):
    path = tmp_path / name
    if name == "bad.webp":
        path.write_bytes(b"broken")
    elif name != "missing.png":
        size = {"tiny.png": (199, 300), "short.jpg": (400, 119)}.get(name, (640, 480))
        Image.new("RGB", size).save(path, format="BMP" if name == "fake.png" else None)
    with pytest.raises(ValueError):
        inspect_image(path)


@pytest.mark.parametrize("kind", ARCHETYPES)
def test_canonicalization(kind):
    bp = blueprint(kind)
    bp.update(origin="other", geometry_basis="other", source_content="other")
    original = deepcopy(bp)
    clean = validate_blueprint(bp)
    assert clean["canvas"] == {"aspect": "16:9", "width_px": 1280, "height_px": 720}
    assert clean["origin"] == "image_host_inferred" and clean["geometry_basis"] == "host_estimated"
    assert clean["source_content"] == "excluded" and clean["style"]["ladder"][0] == "#16489A"
    assert validate_blueprint(clean) == clean
    clean["regions"][0]["box"][0] = 0
    assert bp == original


@pytest.mark.parametrize("bad_key", [
    "text", "content", "body", "title", "subtitle", "OCR", "source_image", "base64",
    "html", "css", "script", "url", "href", "src",
])
def test_nested_leakage(bad_key):
    bp = blueprint()
    bp["regions"][0]["box"] = [[{bad_key: "secret"}]]
    with pytest.raises(ValueError, match="forbidden_blueprint_key"):
        validate_blueprint(bp)


@pytest.mark.parametrize("value", ["http://x", "HTTPS://x", "data:image", "<SCRIPT", "<iframe", "<div", "javascript:"])
def test_forbidden_value_even_in_replaced_provenance(value):
    with pytest.raises(ValueError, match="forbidden_blueprint_value"):
        validate_blueprint({**blueprint(), "origin": value})


@pytest.mark.parametrize("path,value,code", [
    (("schema",), "v2", "schema"), (("unexpected",), None, "unknown_blueprint_key"),
    (("archetype",), "custom", "unsupported_archetype"),
    (("canvas",), {"aspect": "4:3", "width_px": 1280, "height_px": 720}, "canvas"),
    (("style", "text"), "#FFF", "color"), (("style", "tone"), "neutral", "style"),
    (("style", "ladder"), ["#FFFFFF"], "ladder"),
    (("style", "surface"), "#111111", "low_contrast_style"),
    (("style", "background"), "#111111", "low_contrast_style"),
    (("style", "primary"), "#EEEEEE", "low_contrast_style"),
    (("slots",), {}, "missing_hero_visual_slot"),
    (("slots", "hero_visual_slot", "asset_policy"), "reuse", "invalid_asset_policy"),
    (("slots", "hero_visual_slot", "framing"), "bottom", "framing"),
    (("slots", "metrics_count"), True, "capacity"), (("slots", "callout_count"), 5, "capacity"),
    (("regions",), [], "regions"), (("regions", 0, "role"), "anything", "role"),
    (("regions", 1, "id"), "heading", "region_id"),
    (("regions", 0, "box"), [0, 0, 1, .9], "overlapping_blueprint_regions"),
    (("regions", 0, "box"), [0, 0, 0, 1], "box"),
    (("regions", 0, "box"), [0, 0, float("nan"), 1], "box"),
    (("regions", 0, "box"), [.5, 0, .6, .12], "box"),
    (("relations", 0, "from"), "heading", "relation"),
    (("relations", 0, "to"), "absent", "relation"),
    (("relations", 0, "kind"), "unknown", "relation"),
])
def test_invalid_blueprints(path, value, code):
    bp = blueprint()
    node = bp
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(ValueError, match=code):
        validate_blueprint(bp)


@pytest.mark.parametrize("kind,group,n", [
    (ARCHETYPES[0], "metrics", 7), (ARCHETYPES[0], "callouts", 5),
    (ARCHETYPES[1], "cards", 4), (ARCHETYPES[2], "cards", 3),
    (ARCHETYPES[3], "steps", 5), (ARCHETYPES[3], "columns", 3),
    (ARCHETYPES[3], "metrics", 1),
])
def test_capacity(kind, group, n):
    with pytest.raises(ValueError, match=f"^capacity_exceeded: {group}$"):
        compile_archetype_html(blueprint(kind), {"title": "T", group: [{}]*n})


def test_binding_rules_and_fact_unit():
    bp = blueprint()
    with pytest.raises(ValueError, match="missing_title"):
        compile_archetype_html(bp, {"title": "   "})
    with pytest.raises(ValueError, match="low_contrast_style"):
        compile_archetype_html(bp, {"title": "T"}, theme_override={"primary": "#FFFFFF"})
    result = compile_archetype_html(bp, {
        "title": "A & B", "metrics": [{"fact": "F1", "unit": "ms", "value": 12458}],
    }, page_id="p07")
    html = result["html"]
    assert "12458" not in html and "A &amp; B" in html
    assert 'data-fact="F1" data-fact-mode="raw"' in html and "ms</span>" in html
    assert '<img data-asset-slot="p07"' in html and "object-fit:contain" in html
    assert result["slot_summary"]["metrics"] == 1 and result["needs_image"]


@pytest.mark.parametrize("kind", ARCHETYPES)
def test_compile_trials(kind):
    bp = blueprint(kind)
    cases = synthetic_trial_cases(bp)
    assert [c["name"] for c in cases] == list(NAMES)
    assert synthetic_trial_cases(bp) == cases
    assert "新能源汽车电池热管理" in cases[2]["bindings"]["title"]
    assert cases[0]["facts"] != cases[2]["facts"]
    for case in cases:
        bindings = case["bindings"]
        result = compile_archetype_html(bp, bindings, trial_mode=True)
        assert result == compile_archetype_html(bp, bindings, trial_mode=True)
        html = result["html"]
        assert '<meta name="ppt-archetype-id" content="arc_preview"/>' in html
        assert '<meta name="ppt-page-id" content="p01"/>' in html
        assert '<meta name="ppt-intent"' in html and '<span data-fact="' in html
        assert set(result["fact_ids"]) == case["facts"]["facts"].keys()
        assert '<svg data-ppt="diagram"' in html and "<text" not in html
        assert not re.search(r"<script|https?://|<img|justify|display:\s*flex", html, re.I)
        assert ('<img data-asset-slot=' in compile_archetype_html(bp, bindings)["html"]) == (kind in ARCHETYPES[:2])


@pytest.mark.parametrize("index", range(3), ids=NAMES)
def test_real_pipeline(tmp_path, index):
    from deck_lint import _collect_text_boxes, _overlap_area, lint_scene
    from html_fact_inject import inject_html_dir
    from html_to_scene import extract_deck
    from visual_critic import critique_html_dir

    source = tmp_path / "source"
    source.mkdir()
    facts = {}
    for page, kind in enumerate(ARCHETYPES, 1):
        bp = blueprint(kind)
        case = synthetic_trial_cases(bp)[index]
        compiled = compile_archetype_html(bp, case["bindings"], page_id=f"p{page:02}", trial_mode=True)
        (source / f"{page:02}.html").write_text(compiled["html"], encoding="utf-8")
        for fid, rec in case["facts"]["facts"].items():
            assert facts.setdefault(fid, rec) == rec

    fp = tmp_path / "facts.json"
    fp.write_text(json.dumps({"facts": facts}, ensure_ascii=False), encoding="utf-8")
    report = inject_html_dir(source, tmp_path / "resolved", facts_path=fp)
    assert report["status"] == "passed" and report["metrics"]["facts_injected"] >= 4, report["problems"]
    slides = report["metrics"]["html_dir"]
    lock = json.loads(Path(report["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    scene = extract_deck(slides, tmp_path / "work", scale=1)
    assert scene["status"] == "passed" and scene["metrics"]["slides_extracted"] == 4, scene["problems"]
    path = tmp_path / "work" / scene["metrics"]["scene_path"]
    lint = lint_scene(path, fact_lock=lock)
    assert lint["status"] == "passed" and not lint["problems"] and not lint["warnings"], lint
    for slide in json.loads(path.read_text(encoding="utf-8"))["slides"]:
        assert any(el["kind"] == "diagram" for el in slide["elements"])
        # Even a one-pixel collision below the normal lint tolerance is a regression.
        for a, b in combinations(_collect_text_boxes(slide), 2):
            assert _overlap_area(a["bbox"], b["bbox"]) == 0, (a["id"], b["id"])
        for el in slide["elements"]:
            box = el["bbox"]
            assert box["x"] >= 0 and box["y"] >= 0
            assert box["x"] + box["w"] <= 1280 and box["y"] + box["h"] <= 720
            assert not el.get("diagram_texts")
    critic = critique_html_dir(slides, strict=True)
    assert critic["status"] == "passed" and not critic["problems"], critic["problems"]


@pytest.mark.parametrize("kind", ARCHETYPES)
def test_maximum_capacity_with_fresh_asset(kind):
    bp = blueprint(kind)
    bp["slots"] = {
        ARCHETYPES[0]: {"cards_count": 3, "metrics_count": 4, "callout_count": 4},
        ARCHETYPES[1]: {"cards_count": 4},
        ARCHETYPES[2]: {"cards_count": 3, "metrics_count": 4},
        ARCHETYPES[3]: {"columns_count": 3, "steps_count": 5},
    }[kind]
    bp["slots"]["hero_visual_slot"] = {"asset_policy": "new_text_free_asset", "framing": "left"}
    case = synthetic_trial_cases(bp)[1]
    live = compile_archetype_html(bp, case["bindings"])
    trial = compile_archetype_html(bp, case["bindings"], trial_mode=True)
    assert live["needs_image"] and live["html"].count("<img ") == 1
    assert live["slot_summary"] == {k: len(v) for k, v in case["bindings"].items() if isinstance(v, list)}
    geometry = re.search(r'<img [^>]*style="([^"]+)object-fit:contain"', live["html"])[1]
    assert f'<svg data-ppt="diagram" style="{geometry}"' in trial["html"]


def test_production_image_is_editable_and_bound_by_page_id(tmp_path):
    from html_fact_inject import inject_html_dir
    from html_to_scene import extract_deck
    from deck_lint import lint_scene

    bp = blueprint()
    case = synthetic_trial_cases(bp)[2]
    html = compile_archetype_html(bp, case["bindings"], page_id="p08")["html"]
    page = tmp_path / "08.html"
    page.write_text(html, encoding="utf-8")
    asset = tmp_path / "fresh.png"
    Image.new("RGB", (640, 480), "#18B7BE").save(asset)
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps(case["facts"]), encoding="utf-8")
    report = inject_html_dir(page, tmp_path / "resolved", facts_path=facts,
                             resolved_assets={"p08": {"path": str(asset), "id": "thermal"}})
    assert report["status"] == "passed" and report["metrics"]["assets_bound"] == 1
    scene = extract_deck(report["metrics"]["html_dir"], tmp_path / "work", scale=1)
    assert scene["status"] == "passed", scene["problems"]
    path = tmp_path / "work" / scene["metrics"]["scene_path"]
    elements = json.loads(path.read_text(encoding="utf-8"))["slides"][0]["elements"]
    assert len([el for el in elements if el["kind"] == "image" and el["image_path"]]) == 1
    lock = json.loads(Path(report["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    assert not lint_scene(path, fact_lock=lock)["problems"]
