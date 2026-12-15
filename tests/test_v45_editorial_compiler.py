"""v4.5 Workstream A: editorial archetype compiler 2.0 contracts and real-pipeline gates."""

from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from archetype_compiler import (  # noqa: E402
    ARCHETYPES, BLUEPRINT_SCHEMA, COMPILER_VERSION, MOTIF_TEMPLATES, _contrast, _ensure_contrast,
    compile_archetype_html, derive_tokens, solve_zones, synthetic_trial_cases,
)

NAMES = ("short_cn_en", "long_stress", "cross_domain_transfer")
LIGHT = {
    "tone": "light", "background": "#F4F8FB", "surface": "#FFFFFF", "primary": "#143A78",
    "accent": "#18B7BE", "accent_2": "#F59E0B", "text": "#0E2240", "muted": "#475569",
    "ladder": ["#16489A", "#18B7BE", "#F58220", "#E24A3B"],
}
DARK = {
    "tone": "dark", "background": "#0B1526", "surface": "#13233B", "primary": "#1D4ED8",
    "accent": "#22D3EE", "accent_2": "#F59E0B", "text": "#E8EEF5", "muted": "#94A3B8",
    "ladder": ["#38BDF8", "#22D3EE", "#F59E0B", "#F472B6"],
}
TONES = {"light": LIGHT, "dark": DARK}
# Compiler 1.0 output for the v4.4 fixture blueprint; profile="classic" must reproduce it exactly.
CLASSIC_SHA = {
    "central_hero_infographic": ("ca045d583be1c9b0cb8d51829eb8b81801ef54993ba0444c98373c76e39c0148",
                                 "693e44c75baeef79f89e3ca78d8ed91225c334979858e82f5709048ef684a320"),
    "split_hero_cards": ("1b611c54224c897cc469f1acbfe260b37ebce2ffd1a5df66e50685c140809b54",
                         "b90b0bb428863fa1df8b44a2850fda2c58f5621bc7124ee8e0ff6a7c9b5b126f"),
    "kpi_dashboard_grid": ("e3024875dbe1466815a1c82f83863278313650878dd7322ec6741a00e327cdd4",
                           "b2a708b329da907c205f019446d63891c8b925fbe0bb0a318ccda5afa7faf123"),
    "process_comparison": ("3327c167539a47dddfd04d39334bd86263da6e851717d1beb7a5ecdc54041034",
                           "280a7defc785d33571397555a48054a74487de08cdaf76da150db51036ff87b8"),
}


def blueprint(kind=ARCHETYPES[0], style=LIGHT, framing=None):
    slots = {}
    if kind in ARCHETYPES[:2] or framing:
        slots["hero_visual_slot"] = {
            "asset_policy": "new_text_free_asset",
            "framing": framing or ("center" if kind == ARCHETYPES[0] else "right"),
        }
    return {
        "schema": BLUEPRINT_SCHEMA, "archetype": kind, "style": deepcopy(style), "slots": slots,
        "regions": [
            {"id": "heading", "role": "title", "box": [0.03, 0.02, 0.94, 0.12]},
            {"id": "main", "role": "evidence", "box": [0.03, 0.17, 0.94, 0.78]},
        ],
        "relations": [{"from": "main", "to": "heading", "kind": "explains"}],
    }


def kv_blueprint(relations=None):
    """Same region/relation structure as the v4.4 KV Cache showcase blueprint."""
    return {
        "schema": BLUEPRINT_SCHEMA, "archetype": "central_hero_infographic",
        "style": {**LIGHT, "background": "#F6FBFD", "primary": "#13438A", "accent": "#19A6B7",
                  "accent_2": "#E75339", "ladder": ["#13438A", "#19A6B7", "#E75339", "#F5892C"]},
        "slots": {"metrics_count": 3, "cards_count": 3, "callout_count": 4, "hero_visual_slot": {
            "box": [0.27, 0.16, 0.38, 0.52], "asset_policy": "new_text_free_asset", "framing": "center",
            "callout_count": 4}},
        "regions": [
            {"id": "header", "role": "title", "box": [0.02, 0.02, 0.96, 0.11]},
            {"id": "left", "role": "explanation", "box": [0.02, 0.15, 0.24, 0.56]},
            {"id": "hero", "role": "hero_visual_slot", "box": [0.28, 0.15, 0.38, 0.56]},
            {"id": "right", "role": "metrics", "box": [0.68, 0.15, 0.30, 0.56]},
            {"id": "bottom", "role": "takeaway", "box": [0.02, 0.74, 0.96, 0.24]},
        ],
        "relations": relations if relations is not None else [
            {"from": "left", "to": "hero", "kind": "explains"},
            {"from": "hero", "to": "right", "kind": "evidence"},
            {"from": "hero", "to": "bottom", "kind": "summarizes"},
        ],
    }


KV_BINDINGS = {
    "title": "大模型推理 KV Cache：为什么对话越长显存越爆？",
    "subtitle": "上下文线性推高缓存体积，显存带宽决定解码吞吐",
    "summary": "模型权重固定不变，但历史键值缓存随窗口长度与并发数成倍膨胀。",
    "callouts": [
        {"title": "模型权重", "body": "加载后固定常驻显存，不随对话变长而增加。"},
        {"title": "系统提示", "body": "每次请求都会携带，长提示词可跨会话复用。"},
        {"title": "历史对话", "body": "每多说一句都要缓存键值对，越聊占得越多。"},
        {"title": "长窗并发", "body": "多路长对话同时推理，很快把单卡显存吃满。"},
    ],
    "metrics": [{"label": "8K 窗口（示例）", "fact": "F1"}, {"label": "32K 窗口（示例）", "fact": "F2"},
                {"label": "128K 窗口（示例）", "fact": "F3"}],
    "cards": [
        {"title": "GQA / MLA 压缩", "body": "共享或低秩压缩键值头，从模型结构源头削减显存占用。"},
        {"title": "PagedAttention 分页", "body": "按固定显存块离散管理缓存，消除连续预分配造成的碎片浪费。"},
        {"title": "前缀缓存复用", "body": "多轮与多用户共享系统提示缓存，显著降低首字延迟与重复计算。"},
    ],
    "takeaway": "工业界通过架构压缩与分页管理双管齐下，把长上下文显存压回可控区间。",
    "hero_subject": "3D isometric HBM memory stack (text-free)",
}
KV_FACTS = {"F1": {"value": 14, "unit": "GB"}, "F2": {"value": 48, "unit": "GB"}, "F3": {"value": 192, "unit": "GB"}}


def styles_of(html):
    return re.findall(r'style="([^"]*)"', html)


# ---------------------------------------------------------------------------
# Fast contracts
# ---------------------------------------------------------------------------

def test_version_signature_and_result_shape():
    assert COMPILER_VERSION == "2.0"
    bp = blueprint()
    case = synthetic_trial_cases(bp)[0]
    result = compile_archetype_html(bp, case["bindings"], trial=True)
    assert result["profile"] == "editorial" and result["compiler_version"] == "2.0"
    assert result["archetype"] == ARCHETYPES[0]
    assert {"html", "fact_ids", "image_request", "slot_summary", "archetype", "compiler_version", "intent",
            "needs_image", "profile", "zones_px", "connectors_px", "quality_metrics", "fit_warnings"} <= set(result)
    assert {"boxed_count", "hero_area_pct", "connector_count", "t3_groups", "layout_iou"} <= set(
        result["quality_metrics"])
    assert result == compile_archetype_html(bp, case["bindings"], trial_mode=True)  # alias
    with pytest.raises(ValueError, match="invalid_profile"):
        compile_archetype_html(bp, case["bindings"], profile="fancy")
    with pytest.raises(ValueError, match="invalid_fact_values"):
        compile_archetype_html(bp, case["bindings"], fact_values=[1, 2])


@pytest.mark.parametrize("style", [LIGHT, DARK, {"background": "#FFFFFF", "text": "#9CA3AF", "muted": "#D1D5DB",
                                                  "primary": "#93C5FD", "accent": "#FDE68A"}])
def test_derive_tokens_enforce_contrast(style):
    t = derive_tokens(style)
    for key in ("ink", "muted"):
        for bg in ("canvas", "surface"):
            assert _contrast(t[key], t[bg]) >= 4.5, (key, bg)
    assert _contrast(t["on_accent"], t["primary"]) >= 4.5
    assert _contrast(t["tint_ink"], t["tint"]) >= 4.5 and _contrast(t["tint_muted"], t["tint"]) >= 4.5
    assert len(t["series"]) >= 3 and all(re.fullmatch("#[0-9A-F]{6}", c) for c in t["series"])
    assert {"canvas", "surface", "ink", "muted", "primary", "accent", "on_accent", "hairline", "tint",
            "series"} <= set(t)
    assert derive_tokens(style) == t
    assert _ensure_contrast("#777777", "#808080", 4.5) in ("#000000", "#FFFFFF") or \
        _contrast(_ensure_contrast("#777777", "#808080", 4.5), "#808080") >= 4.5


def test_solve_zones_maps_regions_and_falls_back():
    zones = solve_zones(kv_blueprint())
    groups, source = zones["groups"], zones["source"]
    for group in ("header", "explain", "hero", "metrics", "takeaway"):
        assert source[group] == "blueprint", group
    assert source["cards"] == "fallback" and zones["fallback"] == ["cards"]
    assert groups["hero"] == [346, 115, 486, 375]  # hero slot box wins over the region box
    assert groups["explain"] == [48, 108, 285, 403]  # clamped into the 48px safe margin
    for box in groups.values():
        x, y, w, h = box
        assert 48 <= x and 24 <= y and x + w <= 1232 and y + h <= 700
    assert {r["id"]: r["group"] for r in zones["regions"]} == {
        "header": "header", "left": "explain", "hero": "hero", "right": "metrics", "bottom": "takeaway"}
    loose = solve_zones({"archetype": "process_comparison",
                         "regions": [{"role": "steps", "box": [0.05, 0.2, 0.9, 0.3]}]})
    assert loose["source"]["steps"] == "blueprint" and "compare" in loose["fallback"]
    with pytest.raises(ValueError):
        solve_zones({"archetype": "nope", "regions": []})


def test_motif_templates_are_text_free():
    assert {"halo", "anchor", "leader", "ribbon", "track", "node", "ratio_bar", "dot", "rule"} <= set(MOTIF_TEMPLATES)
    for name, tpl in MOTIF_TEMPLATES.items():
        assert "<text" not in tpl and "http" not in tpl and "<foreignObject" not in tpl, name
        fields = set(re.findall(r"{(\w+)}", tpl))
        rendered = tpl.format(**{f: "1" for f in fields})
        assert "{" not in rendered


@pytest.mark.parametrize("tone", TONES)
@pytest.mark.parametrize("kind", ARCHETYPES)
def test_editorial_surface_grammar(kind, tone):
    bp = blueprint(kind, TONES[tone])
    for index, case in enumerate(synthetic_trial_cases(bp)):
        facts = case["facts"]["facts"]
        result = compile_archetype_html(bp, case["bindings"], trial_mode=True, fact_values=facts)
        again = compile_archetype_html(bp, case["bindings"], trial_mode=True, fact_values=facts)
        assert result["html"].encode() == again["html"].encode() and result == again
        html, q = result["html"], result["quality_metrics"]
        assert q["boxed_count"] <= 5 and q["t3_groups"] <= 1
        assert q["hero_area_pct"] >= 0.20, (kind, tone, index, q)
        assert q["connector_count"] >= 1 and len(result["connectors_px"]) == q["connector_count"]
        assert not result["fit_warnings"], result["fit_warnings"]
        assert "<text" not in html and 'data-ppt="shape"' not in html  # no grey hero mat
        assert "font-weight:800" not in html and "font-weight:900" not in html
        for style in styles_of(html):
            assert not re.search(r"box-shadow|radial-gradient|(^|;)\s*filter|backdrop-filter|justify|display:\s*flex",
                                 style), style
        assert not re.search(r"<script|https?://", html, re.I)
        assert set(result["fact_ids"]) == facts.keys()
        for value in {str(f["value"]) for f in facts.values()}:
            assert not re.search(rf">[^<]*(?<![\d.]){re.escape(value)}(?![\d.])[^<]*<", html), value
        for conn in result["connectors_px"]:
            for x, y in conn["points_px"]:
                assert 0 <= x <= 1280 and 0 <= y <= 720


@pytest.mark.parametrize("kind", ARCHETYPES)
def test_classic_profile_is_compiler_1_0(kind):
    bp = blueprint(kind)
    cases = synthetic_trial_cases(bp)
    trial = compile_archetype_html(bp, cases[0]["bindings"], trial_mode=True, profile="classic")
    live = compile_archetype_html(bp, cases[1]["bindings"], page_id="p07", profile="classic")
    expected_trial, expected_live = CLASSIC_SHA[kind]
    assert sha256(trial["html"].encode()).hexdigest() == expected_trial
    assert sha256(live["html"].encode()).hexdigest() == expected_live
    assert trial["profile"] == "classic" and trial["connectors_px"] == []
    assert trial["quality_metrics"]["connector_count"] == 0
    editorial = compile_archetype_html(bp, cases[0]["bindings"], trial_mode=True)
    assert editorial["html"] != trial["html"]
    assert editorial["fact_ids"] == trial["fact_ids"] and editorial["slot_summary"] == trial["slot_summary"]


def _bars(html):
    """Return (track_w, fill_w) pairs from text-free ratio bars."""
    pairs = re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="6" rx="3.0" fill="[^"]+"/>'
                       r'<rect x="\1" y="\2" width="([\d.]+)" height="6"', html)
    return [(float(a), float(b)) for _, _, a, b in pairs]


def test_fact_values_draw_ratio_bars_without_printing_numbers():
    bp = blueprint()
    bindings = {"title": "缓存体积", "metrics": [
        {"label": "短窗", "fact": "F1", "unit": "GB"}, {"label": "中窗", "fact": "F2", "unit": "GB"},
        {"label": "长窗", "fact": "F3", "unit": "GB"}]}
    values = {"F1": 12458, "F2": {"value": "24,916", "unit": "GB"}, "F3": {"value": 49832, "unit": "GB"}}
    result = compile_archetype_html(bp, bindings, fact_values=values)
    assert result["quality_metrics"]["bar_mode"] == "ratio"
    bars = _bars(result["html"])
    assert len(bars) == 3
    ratios = [fill / track for track, fill in bars]
    assert ratios == pytest.approx([0.25, 0.5, 1.0], abs=0.01)
    for raw in ("12458", "24916", "24,916", "49832"):
        assert raw not in result["html"]
    # Direct numbers in bindings drive the same bars when no fact values are supplied.
    direct = {"title": "吞吐", "metrics": [{"label": "A", "value": 30}, {"label": "B", "value": 60}]}
    assert compile_archetype_html(bp, direct)["quality_metrics"]["bar_mode"] == "ratio"
    # Without any numbers the stack degrades gracefully to no bars.
    none = compile_archetype_html(bp, {"title": "无数", "metrics": [{"label": "A", "fact": "F1"}]})
    assert none["quality_metrics"]["bar_mode"] == "none" and not _bars(none["html"])


def test_fact_units_are_typeset_smaller_without_printing():
    bindings = {"title": "缓存体积", "metrics": [{"label": "短窗", "fact": "F1"}, {"label": "中窗", "fact": "F2"},
                                               {"label": "长窗", "fact": "F3"}]}
    values = {"F1": {"value": 14, "unit": "GB"}, "F2": {"value": 45, "unit": "%"},
              "F3": {"value": 192, "unit": "GB", "display": "约 192GB"}}
    html = compile_archetype_html(blueprint(), bindings, fact_values=values)["html"]
    # A unit known from fact_values is injected (never printed) and set smaller than the number.
    small = '<span style="font-size:18px;line-height:18px">'
    assert (f'<span data-fact="F1" data-fact-mode="raw"></span>{small} '
            '<span data-fact="F1" data-fact-mode="unit"></span></span>') in html
    assert f'{small}<span data-fact="F2" data-fact-mode="unit"></span></span>' in html
    # A display override keeps the formatted text; without fact_values the display mode is kept too.
    assert '<span data-fact="F3"></span>' in html and 'data-fact="F3" data-fact-mode' not in html
    plain = compile_archetype_html(blueprint(), bindings)["html"]
    assert "data-fact-mode" not in plain and plain.count('<span data-fact="F') == 3
    assert "GB" not in html and "%" not in re.sub(r"<[^>]+>", "", html)


@pytest.mark.parametrize("values,mode", [
    ({"F1": -12, "F2": 3, "F3": 16}, "rank"),
    ({"F1": {"value": 5, "unit": "GB"}, "F2": {"value": 7, "unit": "%"}, "F3": {"value": 9, "unit": "GB"}}, "rank"),
    ({"F1": 0, "F2": 3, "F3": 16}, "rank"),
])
def test_negative_or_mixed_values_degrade_to_rank_ticks(values, mode):
    bp = blueprint()
    bindings = {"title": "热管理", "metrics": [{"label": "低温", "fact": "F1"}, {"label": "常温", "fact": "F2"},
                                               {"label": "高温", "fact": "F3"}]}
    result = compile_archetype_html(bp, bindings, fact_values=values)
    html = result["html"]
    assert result["quality_metrics"]["bar_mode"] == mode
    assert not _bars(html)
    ticks = re.findall(r'<rect x="[\d.]+" y="[\d.]+" width="[\d.]+" height="6" rx="3.0" fill="(#[0-9A-F]{6})"/>', html)
    assert len(ticks) == 9  # three metrics x three rank ticks
    track = derive_tokens(bp["style"])["hairline"]
    filled = [sum(1 for c in ticks[k:k + 3] if c != track) for k in range(0, 9, 3)]
    if all(isinstance(v, (int, float)) for v in values.values()):
        assert filled == [1, 2, 3]  # rank follows value order
    assert sorted(filled) == [1, 2, 3]
    assert "-12" not in re.sub(r"<[^>]+>", "", html)


def test_relations_drive_connectors_and_defaults():
    only_explains = compile_archetype_html(kv_blueprint([{"from": "left", "to": "hero", "kind": "explains"}]),
                                           KV_BINDINGS, fact_values=KV_FACTS)
    kinds = {(c["from"], c["to"]) for c in only_explains["connectors_px"]}
    assert kinds == {("explain", "hero")} and only_explains["quality_metrics"]["connector_count"] == 4
    both = compile_archetype_html(kv_blueprint(), KV_BINDINGS, fact_values=KV_FACTS)
    assert {(c["from"], c["to"]) for c in both["connectors_px"]} == {("explain", "hero"), ("hero", "metrics")}
    defaults = compile_archetype_html(kv_blueprint([]), KV_BINDINGS, fact_values=KV_FACTS)
    assert defaults["quality_metrics"]["connector_count"] == both["quality_metrics"]["connector_count"] == 5
    hero = both["zones_px"]["groups"]["hero"]
    placed = both["quality_metrics"]["placed_px"]["hero"]
    for conn in both["connectors_px"]:
        if conn["to"] == "hero":
            ax, ay = conn["points_px"][-1]
            assert placed[0] < ax < placed[0] + placed[2] and placed[1] < ay < placed[1] + placed[3]
    assert both["quality_metrics"]["layout_iou"] >= 0.6
    assert hero == [346, 115, 486, 375]


def test_kv_layout_is_editorial():
    result = compile_archetype_html(kv_blueprint(), KV_BINDINGS, fact_values=KV_FACTS)
    q, html = result["quality_metrics"], result["html"]
    assert q["boxed_count"] == 4 and q["t3_groups"] == 1  # three hairline cards + one solid ribbon
    assert q["hero_area_pct"] >= 0.20 and q["bar_mode"] == "ratio"
    assert html.count('<section data-ppt="card"') == 3
    assert "border:1px solid" in html and "border-radius:8px" in html
    assert re.search(r'<polygon points="0,0 1184,0 1184,\d+ 0,\d+ 16,\d+" fill="#13438A"/>', html)
    assert 'data-ppt-role="banner"' in html and 'color:#FFFFFF' in html
    assert "<radialGradient" in html and 'stroke-dasharray="3 6"' in html
    assert '<img data-asset-slot="p01" alt=""' in html


def test_image_request_contract():
    result = compile_archetype_html(kv_blueprint(), KV_BINDINGS, page_id="p03", archetype_id="arc_kv")
    req = result["image_request"]
    x, y, w, h = req["box_px"]
    assert req["slot_id"] == req["page_id"] == "p03" and req["archetype_id"] == "arc_kv"
    assert req["subject"] == KV_BINDINGS["hero_subject"] and req["asset_policy"] == "new_text_free_asset"
    assert req["aspect_ratio"] == round(w / h, 4) and req["background_hex"] == "#F6FBFD"
    assert req["transparent_preferred"] is True and "text" in req["composition"]["forbid"]
    assert f'style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;object-fit:contain"' in result["html"]
    kpi = compile_archetype_html(blueprint("kpi_dashboard_grid"), {"title": "T"})
    assert kpi["image_request"] is None and kpi["needs_image"] is False


@pytest.mark.parametrize("kind,framing", [
    (kind, framing) for kind in ARCHETYPES for framing in ("left", "right", "center")
    if not (kind == "split_hero_cards" and framing == "center")  # split framing is left/right only
])
def test_every_framing_keeps_quality_gates(kind, framing):
    bp = blueprint(kind, framing=framing)
    bp["slots"].update({ARCHETYPES[0]: {"cards_count": 3, "metrics_count": 4, "callout_count": 4},
                        ARCHETYPES[1]: {"cards_count": 4},
                        ARCHETYPES[2]: {"cards_count": 3, "metrics_count": 4},
                        ARCHETYPES[3]: {"columns_count": 3, "steps_count": 5}}[kind])
    for case in synthetic_trial_cases(bp):
        result = compile_archetype_html(bp, case["bindings"], fact_values=case["facts"]["facts"])
        q = result["quality_metrics"]
        assert result["html"].count("<img ") == 1 and result["needs_image"]
        assert q["boxed_count"] <= 5 and q["t3_groups"] <= 1 and q["connector_count"] >= 1
        assert not result["fit_warnings"], (case["name"], result["fit_warnings"])


# ---------------------------------------------------------------------------
# Real pipeline: fact injection -> Chromium scene -> deck_lint -> PPTX coverage
# ---------------------------------------------------------------------------

def _pipeline(tmp_path, pages, facts, assets=None):
    from deck_lint import _collect_text_boxes, _overlap_area, lint_scene
    from html_fact_inject import inject_html_dir
    from html_to_scene import extract_deck
    from pptx_text_coverage import check_coverage, load_expectations, load_scene_extras
    from scene_to_pptx import build_pptx

    source = tmp_path / "source"
    source.mkdir()
    for name, html in pages:
        (source / name).write_text(html, encoding="utf-8")
    fp = tmp_path / "facts.json"
    fp.write_text(json.dumps({"facts": facts}, ensure_ascii=False), encoding="utf-8")
    report = inject_html_dir(source, tmp_path / "resolved", facts_path=fp, resolved_assets=assets)
    assert report["status"] == "passed", report["problems"]
    lock = json.loads(Path(report["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    scene = extract_deck(report["metrics"]["html_dir"], tmp_path / "work", scale=1)
    assert scene["status"] == "passed", scene["problems"]
    path = tmp_path / "work" / scene["metrics"]["scene_path"]
    lint = lint_scene(path, fact_lock=lock)
    slides = json.loads(path.read_text(encoding="utf-8"))["slides"]
    for slide in slides:
        assert any(el["kind"] == "diagram" for el in slide["elements"])
        for a, b in combinations(_collect_text_boxes(slide), 2):
            assert _overlap_area(a["bbox"], b["bbox"]) == 0, (slide.get("source_html"), a["id"], b["id"])
        for el in slide["elements"]:
            box = el["bbox"]
            assert box["x"] >= 0 and box["y"] >= 0, el["id"]
            assert box["x"] + box["w"] <= 1280 and box["y"] + box["h"] <= 720, el["id"]
            assert not el.get("diagram_texts"), el["id"]
    deck = tmp_path / "deck.pptx"
    build_pptx(path, deck)
    expected, skipped = load_expectations(Namespace(scene=str(path), src_json=None, src_svg=None, src_html=None))
    charts, diagram_texts, notes = load_scene_extras(path)
    coverage = check_coverage(deck, expected, skipped, track="b2", expected_chart_values=charts,
                              rasterized_diagram_texts=diagram_texts, expected_notes=notes)
    return report, lint, coverage


@pytest.mark.parametrize("index", range(3), ids=NAMES)
@pytest.mark.parametrize("tone", TONES)
def test_real_pipeline_all_archetypes(tmp_path, tone, index):
    from visual_critic import critique_html_dir

    pages, facts = [], {}
    for page, kind in enumerate(ARCHETYPES, 1):
        bp = blueprint(kind, TONES[tone])
        case = synthetic_trial_cases(bp)[index]
        assert case["name"] == NAMES[index]
        # short_cn_en runs without fact_values (bars degrade to none); the others draw ratio / rank bars.
        values = None if index == 0 else case["facts"]["facts"]
        compiled = compile_archetype_html(bp, case["bindings"], page_id=f"p{page:02}", trial_mode=True,
                                          fact_values=values)
        q = compiled["quality_metrics"]
        assert q["bar_mode"] == {0: "none", 1: "ratio", 2: "rank"}[index] or kind in ARCHETYPES[1::2]
        assert q["boxed_count"] <= 5 and q["hero_area_pct"] >= 0.20 and q["connector_count"] >= 1
        pages.append((f"{page:02}.html", compiled["html"]))
        for fid, rec in case["facts"]["facts"].items():
            assert facts.setdefault(fid, rec) == rec
    report, lint, coverage = _pipeline(tmp_path, pages, facts)
    assert report["metrics"]["facts_injected"] >= 4
    assert lint["status"] == "passed" and not lint["problems"] and not lint["warnings"], lint
    assert coverage["status"] == "passed", coverage["problems"]
    assert coverage["metrics"]["native_char_ratio"] == 1.0
    assert coverage["metrics"]["rasterized_diagram_chars"] == 0
    critic = critique_html_dir(report["metrics"]["html_dir"], strict=True)
    assert critic["status"] == "passed", critic["problems"]


def test_kv_live_slide_with_fresh_asset(tmp_path):
    asset = tmp_path / "hero.png"
    image = Image.new("RGBA", (1024, 768), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for i, color in enumerate(("#13438A", "#19A6B7", "#E75339")):
        draw.polygon([(212, 420 - 70 * i), (512, 300 - 70 * i), (812, 420 - 70 * i), (512, 540 - 70 * i)], fill=color)
    image.save(asset)
    compiled = compile_archetype_html(kv_blueprint(), KV_BINDINGS, page_id="p01", fact_values=KV_FACTS)
    # Units written in the bindings take the literal path (no fact_values needed).
    literal = {**KV_BINDINGS, "metrics": [{**m, "unit": "GB"} for m in KV_BINDINGS["metrics"]]}
    second = compile_archetype_html(kv_blueprint(), literal, page_id="p02", trial_mode=True)
    facts = {k: {**v, "source": "kv_demo"} for k, v in KV_FACTS.items()}
    report, lint, coverage = _pipeline(tmp_path, [("p01.html", compiled["html"]), ("p02.html", second["html"])],
                                       facts, assets={"p01": {"path": str(asset), "id": "kv_hero"}})
    # p01 injects each number and, separately, its smaller unit; p02 injects the numbers only.
    assert report["metrics"]["assets_bound"] == 1 and report["metrics"]["facts_injected"] == 9
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    assert coverage["metrics"]["native_char_ratio"] == 1.0
    assert coverage["metrics"]["rasterized_diagram_chars"] == 0
    scene = json.loads(next((tmp_path / "work").rglob("scene.json")).read_text(encoding="utf-8"))
    for slide in scene["slides"]:
        kpis = [el for el in slide["elements"] if el.get("role") == "kpi"]
        assert [el["text"] for el in kpis] == ["14 GB", "48 GB", "192 GB"]
        for el in kpis:
            assert el["text_style"]["font_size_px"] == 40 and el["text_style"]["min_font_size_px"] == 18
            assert el["bbox"]["h"] == 50  # the small unit does not grow the line box
