"""v5.0 Stream 1: composable multi-panel Block-Graph compiler contracts, counterfactuals and real-pipeline gates."""

from __future__ import annotations

from argparse import Namespace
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

from block_compiler import (  # noqa: E402
    BLOCK_COMPILER_VERSION, compile_block_graph_html, sanitize_free_svg, synthetic_block_trial_cases,
)
import block_graph  # noqa: E402

NAMES = ("short_cn_en", "long_stress", "cross_domain_transfer")


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


def _graph(style, blocks, relations):
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": style, "blocks": blocks, "relations": relations}


# 1. Dense 18-block composite infographic (every panel type of the reference image).
DENSE_STYLE = {
    "tone": "light", "background": "#F6FBFD", "surface": "#FFFFFF", "primary": "#13438A", "accent": "#19A6B7",
    "accent_2": "#E75339", "text": "#0E2240", "muted": "#475569", "texture": "circuit", "density": "dense",
    "ladder": ["#13438A", "#19A6B7", "#E75339", "#F5892C"], "pill_headers": 4,
}


def dense_graph():
    return _graph(DENSE_STYLE, [
        {"id": "title", "kind": "text", "box": px(32, 12, 1216, 68), "props": {"variant": "title"}},
        {"id": "bubble", "kind": "text", "box": px(32, 100, 300, 110), "frame": "bubble", "tail": "bottom_right",
         "props": {"variant": "prose"}},
        {"id": "bubble_pill", "kind": "text", "box": px(48, 92, 150, 26), "frame": "solid", "accent_role": "accent_2",
         "overlay_of": "bubble", "straddle": "top", "z": 2, "props": {"variant": "note", "shape": "pill"}},
        {"id": "layers", "kind": "text", "box": px(32, 224, 300, 162), "header": "pill",
         "props": {"variant": "bullets", "bullet_style": "inset", "count": 2}},
        {"id": "lone_pill", "kind": "text", "box": px(32, 396, 190, 28), "frame": "solid", "accent_role": "accent",
         "props": {"variant": "note", "shape": "pill"}},
        {"id": "hbar", "kind": "chart", "box": px(32, 432, 300, 112), "props": {"chart_kind": "hbar_compare"}},
        {"id": "hero", "kind": "media", "box": px(348, 84, 544, 352),
         "props": {"pedestal": "glow", "overlay_tags": 4}},
        {"id": "stats", "kind": "stat", "box": px(348, 446, 544, 112), "header": "pill", "accent_role": "primary",
         "props": {"direction": "row", "count": 3}},
        {"id": "trend", "kind": "chart", "box": px(908, 84, 340, 214), "frame": "hairline", "header": "rule",
         "props": {"chart_kind": "vbar_trend", "count": 5}},
        {"id": "formula", "kind": "text", "box": px(924, 140, 180, 72), "frame": "hairline", "overlay_of": "trend",
         "straddle": "inside", "z": 3, "props": {"variant": "formula", "size": 20}},
        {"id": "flow", "kind": "flow", "box": px(908, 312, 340, 236), "frame": "tint",
         "props": {"lanes": 2, "steps": 3}},
        {"id": "bottom", "kind": "group", "box": px(24, 564, 1232, 150), "props": {"combinator": "grid"}},
        {"id": "card1", "kind": "text", "box": px(32, 568, 280, 140), "parent": "bottom", "frame": "hairline",
         "header": "tab", "accent_role": "series_0", "props": {"variant": "prose"}},
        {"id": "card2", "kind": "text", "box": px(324, 568, 280, 140), "parent": "bottom", "frame": "hairline",
         "header": "tab", "accent_role": "series_1", "props": {"variant": "prose"}},
        {"id": "card3", "kind": "text", "box": px(616, 568, 280, 140), "parent": "bottom", "frame": "hairline",
         "header": "tab", "accent_role": "series_2", "props": {"variant": "prose"}},
        {"id": "takeaway", "kind": "text", "box": px(908, 568, 340, 50), "parent": "bottom", "frame": "chevron",
         "props": {"variant": "note"}},
        {"id": "balance", "kind": "icon", "box": px(908, 626, 112, 84), "parent": "bottom",
         "props": {"icon_kind": "balance", "layout": "stack"}},
        {"id": "boundary", "kind": "text", "box": px(1032, 626, 216, 84), "parent": "bottom", "frame": "tint",
         "accent_role": "accent_2", "props": {"variant": "prose"}},
    ], [
        {"from": "bubble", "to": "hero", "kind": "explains", "route": "elbow", "head": "arrow"},
        {"from": "layers", "to": "hero", "kind": "explains", "route": "curve", "head": "arrow"},
        {"from": "hero", "to": "trend", "kind": "evidence", "route": "elbow", "head": "arrow"},
        {"from": "stats", "to": "flow", "kind": "evidence", "route": "elbow", "head": "dot"},
        {"from": "flow", "to": "takeaway", "kind": "summarizes", "route": "straight", "head": "arrow"},
    ])


# 2. Minimal asymmetric consulting report: no hero, native table + trend chart.
CONSULT_STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#1F3A5F", "accent": "#2A9D8F",
    "accent_2": "#C2410C", "text": "#111827", "muted": "#4B5563", "texture": "none", "density": "sparse",
}


def consult_graph():
    return _graph(CONSULT_STYLE, [
        {"id": "heading", "kind": "text", "box": px(48, 24, 1184, 116), "header": "rule",
         "props": {"variant": "title", "size": 32}},
        {"id": "table", "kind": "table", "box": px(48, 164, 640, 380), "header": "text",
         "props": {"rows": 5, "cols": 3, "col_weights": [1.2, 2.2, 1.0]}},
        {"id": "trend", "kind": "chart", "box": px(724, 164, 508, 380), "frame": "tint", "header": "pill",
         "accent_role": "accent", "props": {"chart_kind": "vbar_trend", "count": 6}},
        {"id": "conclusion", "kind": "text", "box": px(48, 572, 1100, 100), "props": {"variant": "note"}},
        {"id": "mark", "kind": "free_svg", "box": px(1168, 588, 64, 64), "accent_role": "accent",
         "props": {"motif": "rings"}},
    ], [
        {"from": "table", "to": "trend", "kind": "evidence", "route": "straight", "head": "arrow"},
        {"from": "trend", "to": "conclusion", "kind": "summarizes", "route": "elbow", "head": "dot"},
    ])


# 3. Dark horizontal roadmap + metric board with side icon notes.
DARK_STYLE = {
    "tone": "dark", "background": "#0B1526", "surface": "#13233B", "primary": "#1D4ED8", "accent": "#22D3EE",
    "accent_2": "#F59E0B", "text": "#E8EEF5", "muted": "#94A3B8", "texture": "grid",
    "ladder": ["#38BDF8", "#22D3EE", "#F59E0B", "#F472B6"],
}


def dark_graph():
    return _graph(DARK_STYLE, [
        {"id": "title", "kind": "text", "box": px(48, 24, 1184, 88), "props": {"variant": "title"}},
        {"id": "roadmap", "kind": "flow", "box": px(48, 132, 880, 236), "frame": "hairline", "header": "text",
         "accent_role": "accent", "props": {"steps": 4}},
        {"id": "board", "kind": "stat", "box": px(48, 388, 880, 160), "header": "rule", "accent_role": "accent",
         "props": {"direction": "row", "count": 4, "bars": "ratio"}},
        {"id": "note1", "kind": "icon", "box": px(960, 132, 272, 124), "accent_role": "accent",
         "props": {"icon_kind": "shield"}},
        {"id": "note2", "kind": "icon", "box": px(960, 272, 272, 124), "accent_role": "accent_2",
         "props": {"icon_kind": "bolt"}},
        {"id": "note3", "kind": "icon", "box": px(960, 412, 272, 136), "accent_role": "series_3",
         "props": {"icon_kind": "clock"}},
        {"id": "takeaway", "kind": "text", "box": px(48, 576, 1184, 60), "frame": "chevron",
         "props": {"variant": "note"}},
    ], [
        {"from": "roadmap", "to": "board", "kind": "leads_to", "route": "straight", "head": "arrow"},
        {"from": "note1", "to": "roadmap", "kind": "annotates", "route": "elbow", "head": "dot"},
        {"from": "note3", "to": "board", "kind": "annotates", "route": "curve", "head": "arrow"},
    ])


GRAPHS = {"dense": dense_graph, "consult": consult_graph, "dark": dark_graph}

# 4. Primitive sweep: the variants the three reference graphs do not exercise.
SWEEP_STYLE = {
    "tone": "light", "background": "#FFFBF5", "surface": "#FFFFFF", "primary": "#7C2D12", "accent": "#0F766E",
    "accent_2": "#B45309", "text": "#1C1917", "muted": "#57534E", "texture": "dot",
}


def sweep_graph():
    return _graph(SWEEP_STYLE, [
        {"id": "title", "kind": "text", "box": px(40, 18, 1200, 70), "props": {"variant": "title"}},
        {"id": "visual", "kind": "media", "box": px(40, 112, 400, 330),
         "props": {"pedestal": "orbit", "overlay_tags": 3, "tag_positions": [[0.25, 0.25], [0.7, 0.5], [0.3, 0.8]]}},
        {"id": "speech", "kind": "text", "box": px(470, 116, 360, 120), "frame": "bubble", "tail": "left",
         "header": "pill", "accent_role": "accent", "props": {"variant": "prose", "header_straddle": True}},
        {"id": "points", "kind": "text", "box": px(470, 252, 360, 190), "header": "text",
         "props": {"variant": "bullets", "bullet_style": "dot", "count": 3}},
        {"id": "kpis", "kind": "stat", "box": px(860, 112, 380, 330), "frame": "hairline", "header": "rule",
         "props": {"direction": "column", "count": 3, "bars": "ratio"}},
        {"id": "progress", "kind": "chart", "box": px(40, 466, 400, 156), "header": "text",
         "props": {"chart_kind": "progress", "count": 3}},
        {"id": "versus", "kind": "group", "box": px(470, 466, 480, 156), "frame": "hairline", "header": "tab",
         "props": {"combinator": "split", "divider": "vs", "count": 2, "cols": 2}},
        {"id": "hint", "kind": "icon", "box": px(980, 466, 260, 74), "accent_role": "accent_2",
         "props": {"icon_kind": "target", "layout": "inline"}},
        {"id": "ornament", "kind": "free_svg", "box": px(980, 556, 64, 64), "accent_role": "accent",
         "props": {"motif": "wave"}},
        {"id": "badge", "kind": "text", "box": px(1060, 560, 180, 56), "frame": "solid", "props": {"variant": "note"}},
        {"id": "footer", "kind": "text", "box": px(40, 640, 1200, 60), "props": {"variant": "note"}},
    ], [
        {"from": "visual", "to": "speech", "kind": "explains", "route": "curve", "head": "arrow"},
        {"from": "points", "to": "kpis", "kind": "evidence", "route": "straight", "head": "dot"},
        {"from": "progress", "to": "versus", "kind": "contrasts", "route": "elbow", "head": "none"},
        {"from": "hint", "to": "kpis", "kind": "annotates", "route": "elbow", "head": "arrow"},
        {"from": "versus", "to": "badge", "kind": "summarizes", "route": "curve", "head": "arrow"},
    ])


ALL_GRAPHS = {**GRAPHS, "sweep": sweep_graph}


def compile_case(graph, index=0, **kw):
    case = synthetic_block_trial_cases(graph)[index]
    kw.setdefault("trial_mode", True)
    kw.setdefault("fact_values", case["facts"]["facts"])
    return case, compile_block_graph_html(graph, case["bindings"], **kw)


def by_id(graph, bid):
    return next(b for b in graph["blocks"] if b["id"] == bid)


def styles_of(html):
    return re.findall(r'style="([^"]*)"', html)


def block_elements(html, bid):
    return re.findall(rf'<(\w+)[^>]*data-ppt-block-id="{re.escape(bid)}"[^>]*>', html)


def block_coords(html, bid):
    return sorted(re.findall(rf'data-ppt-block-id="{re.escape(bid)}"[^>]*?left:(-?\d+)px;top:(-?\d+)px', html))


def visible_text(html):
    body = html.split("<body", 1)[1]
    body = re.sub(r"<svg\b.*?</svg>", "", body, flags=re.S)
    return re.findall(r">([^<>]+)<", body)


# ---------------------------------------------------------------------------
# Fast contracts
# ---------------------------------------------------------------------------

def test_version_signature_and_result_shape():
    assert BLOCK_COMPILER_VERSION == "2.0"
    graph = dense_graph()
    case, result = compile_case(graph)
    assert {"html", "fact_ids", "image_requests", "rendered_blocks", "rendered_relations", "block_count",
            "compiler_version", "fit_warnings"} <= set(result)
    assert result["compiler_version"] == "2.0"
    assert isinstance(result["rendered_blocks"], list) and all(isinstance(b, str) for b in result["rendered_blocks"])
    assert result["block_count"] == len(result["rendered_blocks"])
    again = compile_block_graph_html(graph, case["bindings"], trial_mode=True, fact_values=case["facts"]["facts"])
    assert again == result  # deterministic
    with pytest.raises(ValueError, match="unknown_binding_block"):
        compile_block_graph_html(graph, {"blocks": {"nope": {"body": "x"}}})
    with pytest.raises(ValueError, match="invalid_slide_id"):
        compile_block_graph_html(graph, case["bindings"], page_id="bad id")
    with pytest.raises(ValueError, match="invalid_fact_values"):
        compile_block_graph_html(graph, case["bindings"], fact_values=[1])
    with pytest.raises(ValueError):
        compile_block_graph_html({**graph, "schema": "memoppt.blueprint/1"}, case["bindings"])


@pytest.mark.parametrize("name", ALL_GRAPHS)
def test_every_block_and_relation_is_rendered_and_tagged(name):
    graph = ALL_GRAPHS[name]()
    g = block_graph.validate_block_graph(graph)
    for index, case in enumerate(synthetic_block_trial_cases(graph)):
        assert case["name"] == NAMES[index]
        result = compile_block_graph_html(graph, case["bindings"], trial_mode=True,
                                          fact_values=case["facts"]["facts"])
        html = result["html"]
        assert result["fit_warnings"] == [], (name, case["name"], result["fit_warnings"])
        structural = result["structural_blocks"]
        assert all(by_id(g, s)["kind"] == "group" and by_id(g, s)["frame"] == "none" for s in structural)
        assert result["rendered_blocks"] == [b["id"] for b in g["blocks"] if b["id"] not in structural]
        for b in g["blocks"]:
            if b["id"] in structural:
                continue
            tags = block_elements(html, b["id"])
            assert tags, b["id"]
            assert all(f'data-ppt-block-kind="{b["kind"]}"' in m for m in
                       re.findall(rf'<\w+[^>]*data-ppt-block-id="{b["id"]}"[^>]*>', html))
        # Every top-level element is a tagged block part, a relation or the texture.
        body = html.split("<body data-ppt-slide>", 1)[1].rsplit("</body>", 1)[0]
        for top in body.split("\n"):
            assert re.match(r'<(p|svg|table|img) ', top), top[:80]
            assert ("data-ppt-block-id=" in top) or ("data-ppt-relation=" in top) or ("data-ppt-texture=" in top)
        rels = re.findall(r'<svg data-ppt="diagram" data-ppt-relation="([^"]+)"', html)
        assert rels == [f'{r["from"]}->{r["to"]}' for r in g["relations"]]
        assert len(result["rendered_relations"]) == len(g["relations"])
        assert [(r["from"], r["to"]) for r in result["rendered_relations"]] == [(r["from"], r["to"]) for r in g["relations"]]
        # Surface grammar.
        assert "<text" not in html and "<foreignObject" not in html and "<image" not in html
        for style in styles_of(html):
            assert not re.search(r"box-shadow|radial-gradient|justify|filter", style), style
        assert not re.search(r"radialGradient|<script|https?://", html)
        assert result["min_text_contrast"] >= 4.5
        # No decorative numbers: every digit on the slide comes from a fact slot.
        for text in visible_text(html):
            assert not re.search(r"\d", text), text
        assert set(result["fact_ids"]) == set(case["facts"]["facts"])


def test_dense_graph_reference_panels():
    graph = dense_graph()
    _, result = compile_case(graph)
    html, boxes = result["html"], result["blocks_px"]
    # Straddling pill sits centred on the bubble's top edge; the bubble text starts below it.
    pill, bubble = boxes["bubble_pill"], boxes["bubble"]
    assert pill[1] + pill[3] / 2 == pytest.approx(bubble[1], abs=0.2)
    text_tops = [int(t) for t in re.findall(r'<p data-ppt-block-id="bubble"[^>]*top:(\d+)px', html)]
    assert text_tops and min(text_tops) >= pill[1] + pill[3]
    # Inside overlay keeps its declared position within the chart and is painted later.
    f, t = boxes["formula"], boxes["trend"]
    assert t[0] <= f[0] and f[0] + f[2] <= t[0] + t[2] and t[1] <= f[1] and f[1] + f[3] <= t[1] + t[3]
    assert html.index('data-ppt-block-id="formula" data-ppt-block-kind="text" data-ppt-block-part="frame"') > \
        html.index('data-ppt-block-id="trend" data-ppt-block-kind="chart" data-ppt-block-part="plot"')
    # Bubble tail, chevron, pills, tabs, VS divider, 4 overlay tags, balance icon, gradient bars + trend arrow.
    assert html.count('data-ppt-block-part="tag"') == 4
    assert 'data-ppt-block-id="flow" data-ppt-block-kind="flow" data-ppt-block-part="divider"' in html
    assert re.search(r'data-ppt-block-id="takeaway"[^>]*part="frame"[^>]*>.*?<polygon points="[^"]+" fill=', html)
    assert html.count('data-ppt-block-part="header"') >= 2 * 3 + 2  # 3 tabs + 2 pills (svg + p each)
    assert "linearGradient" in html and 'stroke-linecap="round"/><polygon' in html
    assert re.search(r'data-ppt-block-id="hbar"[^>]*part="bar-label"[^>]*color:#FFFFFF', html)
    assert re.search(r'data-ppt-texture="circuit"', html)
    # Parent nesting: every child of the bottom group stays inside the group box.
    g = boxes["bottom"]
    for cid in ("card1", "card2", "card3", "takeaway", "balance", "boundary"):
        c = boxes[cid]
        assert g[0] <= c[0] and c[0] + c[2] <= g[0] + g[2] + 0.2 and g[1] <= c[1] and c[1] + c[3] <= g[1] + g[3] + 0.2


def test_image_requests_per_media_block():
    graph = dense_graph()
    case = synthetic_block_trial_cases(graph)[0]
    live = compile_block_graph_html(graph, case["bindings"], page_id="p03", graph_id="bg_dense")
    (req,) = live["image_requests"]
    x, y, w, h = req["box_px"]
    assert req["block_id"] == "hero" and req["slot_id"] == "p03_hero" and req["graph_id"] == "bg_dense"
    assert req["aspect_ratio"] == round(w / h, 4) and req["background_hex"] == "#F6FBFD"
    assert req["transparent_preferred"] is True and "text" in req["composition"]["forbid"]
    assert req["overlay_tags"] == 4 and req["pedestal"] == "glow"
    assert (f'<img data-asset-slot="p03_hero" data-ppt-block-id="hero" data-ppt-block-kind="media" '
            f'data-ppt-block-part="media" alt="" style="position:absolute;left:{x}px;top:{y}px;width:{w}px;'
            f'height:{h}px;object-fit:contain"/>') in live["html"]
    assert 'data-ppt="shape"' not in live["html"] and "background:#" not in live["html"].split("<body")[1].split(
        "<table")[0]
    assert compile_case(consult_graph())[1]["image_requests"] == []


def test_free_svg_is_strictly_text_free():
    ok = '<g><circle cx="5" cy="5" r="3" fill="#123456"/><path d="M0 0L10 10"/></g>'
    assert sanitize_free_svg(ok) == ok
    for bad in ('<text x="1">A</text>', '<image href="x.png"/>', '<path d="M0 0" onload="x()"/>',
                '<use href="#a"/>', '<g>label</g>', '<rect fill="url(http://x)"/>', '<foreignObject/>'):
        with pytest.raises(ValueError, match="unsafe_free_svg"):
            sanitize_free_svg(bad)
    graph = consult_graph()
    graph["blocks"][-1]["props"] = {"svg": ok, "viewbox": "0 0 10 10"}
    _, result = compile_case(graph)
    assert '<circle cx="5" cy="5" r="3" fill="#123456"/>' in result["html"]
    with pytest.raises(ValueError, match="unsafe_free_svg"):
        compile_block_graph_html(graph, {"blocks": {"mark": {"svg": "<g>VS</g>"}}})


def test_fact_values_drive_bars_without_printing_numbers():
    graph = dense_graph()
    case, result = compile_case(graph, 1)
    facts = case["facts"]["facts"]
    html = result["html"]
    for rec in facts.values():
        assert not re.search(rf">[^<]*(?<![\d.]){re.escape(str(rec['value']))}(?![\d.])[^<]*<", html)
    hbar_ids = [i["fact"] for i in case["bindings"]["blocks"]["hbar"]["items"]]
    bars_svg = html.split('data-ppt-block-id="hbar" data-ppt-block-kind="chart" data-ppt-block-part="bars"')[1]
    fills = re.findall(r'<rect x="[\d.]+" y="[\d.]+" width="([\d.]+)"', bars_svg.split("</svg>")[0])[1::2]
    a, b = (facts[f]["value"] for f in hbar_ids)
    assert float(fills[1]) / float(fills[0]) == pytest.approx(b / a, abs=0.02)
    # The units are injected separately and set smaller than the number.
    assert re.search(r'<span data-fact="F\d+" data-fact-mode="raw"></span><span style="font-size:\d+px;'
                     r'line-height:\d+px"> ?<span data-fact="F\d+" data-fact-mode="unit"></span></span>', html)


# ---------------------------------------------------------------------------
# Counterfactual mutations: the output must follow the graph, not a template.
# ---------------------------------------------------------------------------

def _drop_block(graph, bid):
    g = deepcopy(graph)
    g["blocks"] = [b for b in g["blocks"] if b["id"] != bid]
    g["relations"] = [r for r in g["relations"] if bid not in (r["from"], r["to"])]
    return g


def _leaf_ids(graph):
    g = block_graph.validate_block_graph(graph)
    refs = {b.get("parent") for b in g["blocks"]} | {b.get("overlay_of") for b in g["blocks"]}
    return [b["id"] for b in g["blocks"] if b["id"] not in refs]


@pytest.mark.parametrize("name", ALL_GRAPHS)
def test_counterfactual_delete_any_block(name):
    graph = ALL_GRAPHS[name]()
    case, base = compile_case(graph)
    for bid in _leaf_ids(graph):
        mutated = _drop_block(graph, bid)
        bindings = {"blocks": {k: v for k, v in case["bindings"]["blocks"].items() if k != bid}}
        out = compile_block_graph_html(mutated, bindings, trial_mode=True, fact_values=case["facts"]["facts"])
        assert out["html"] != base["html"], bid
        assert len(out["rendered_blocks"]) == len(base["rendered_blocks"]) - 1, bid
        assert bid not in out["rendered_blocks"] and f'data-ppt-block-id="{bid}"' not in out["html"]
        dropped = sum(1 for r in graph["relations"] if bid in (r["from"], r["to"]))
        assert len(out["rendered_relations"]) == len(base["rendered_relations"]) - dropped


@pytest.mark.parametrize("name", ALL_GRAPHS)
def test_counterfactual_reverse_any_relation(name):
    graph = ALL_GRAPHS[name]()
    case, base = compile_case(graph)
    for i, rel in enumerate(graph["relations"]):
        mutated = deepcopy(graph)
        mutated["relations"][i] = {**rel, "from": rel["to"], "to": rel["from"]}
        out = compile_block_graph_html(mutated, case["bindings"], trial_mode=True, fact_values=case["facts"]["facts"])
        before, after = base["rendered_relations"][i], out["rendered_relations"][i]
        assert (after["from"], after["to"]) == (rel["to"], rel["from"])
        assert after["head_px"] != before["head_px"], rel
        assert after["points_px"][0] != before["points_px"][0]
        if rel["head"] == "arrow":
            assert after["direction"] != before["direction"]
        assert f'data-ppt-relation="{rel["to"]}->{rel["from"]}"' in out["html"]
        assert out["html"] != base["html"]
        # Same nodes, opposite ends: the old head is now near the new start.
        assert abs(after["points_px"][0][0] - before["head_px"][0]) + \
            abs(after["points_px"][0][1] - before["head_px"][1]) < 60


@pytest.mark.parametrize("name", ALL_GRAPHS)
def test_counterfactual_move_and_resize_any_block(name):
    graph = ALL_GRAPHS[name]()
    case, base = compile_case(graph)
    g = block_graph.validate_block_graph(graph)
    overlaid = {b["id"] for b in g["blocks"] if b.get("straddle") in ("top", "bottom")}
    for i, b in enumerate(graph["blocks"]):
        if b["kind"] == "group":
            continue
        for mutation in ("move", "resize"):
            mutated = deepcopy(graph)
            x, y, w, h = mutated["blocks"][i]["box"]
            if mutation == "move":
                dx = -0.006 if x + w > 0.99 else 0.006
                mutated["blocks"][i]["box"] = [round(x + dx, 4), y, w, h]
            else:
                mutated["blocks"][i]["box"] = [x, y, round(w * 0.94, 4), h]
            try:
                out = compile_block_graph_html(mutated, case["bindings"], trial_mode=True,
                                               fact_values=case["facts"]["facts"])
            except ValueError:
                continue
            assert out["blocks_px"][b["id"]] != base["blocks_px"][b["id"]], (b["id"], mutation)
            assert out["html"] != base["html"], (b["id"], mutation)
            if b["id"] not in overlaid:
                assert block_coords(out["html"], b["id"]) != block_coords(base["html"], b["id"]) or \
                    re.findall(rf'data-ppt-block-id="{b["id"]}"[^>]*width:(\d+)px', out["html"]) != \
                    re.findall(rf'data-ppt-block-id="{b["id"]}"[^>]*width:(\d+)px', base["html"]), (b["id"], mutation)


def test_moving_a_relation_endpoint_moves_its_arrow():
    graph = consult_graph()
    case, base = compile_case(graph)
    moved = deepcopy(graph)
    moved["blocks"][2]["box"] = px(744, 180, 488, 360)
    out = compile_block_graph_html(moved, case["bindings"], trial_mode=True, fact_values=case["facts"]["facts"])
    assert out["rendered_relations"][0]["head_px"] != base["rendered_relations"][0]["head_px"]
    assert out["rendered_relations"][0]["head_px"][0] == pytest.approx(744 - 2, abs=1.5)


def test_trial_cases_scale_to_any_graph_size():
    small = _graph(CONSULT_STYLE, [
        {"id": "a", "kind": "text", "box": [0.05, 0.05, 0.9, 0.2], "props": {"variant": "title"}},
        {"id": "b", "kind": "group", "box": [0.05, 0.3, 0.9, 0.6], "frame": "hairline", "header": "pill",
         "props": {"combinator": "split", "divider": "vs", "count": 2}},
    ], [{"from": "a", "to": "b", "kind": "leads_to"}])
    for case in synthetic_block_trial_cases(small):
        out = compile_block_graph_html(small, case["bindings"], trial_mode=True)
        assert out["fit_warnings"] == [] and out["rendered_blocks"] == ["a", "b"]
        assert 'data-ppt-block-part="divider"' in out["html"]


@pytest.mark.parametrize("icon", block_graph.ICON_KINDS)
def test_every_icon_kind_is_a_text_free_glyph(icon):
    graph = _graph(CONSULT_STYLE, [
        {"id": "head", "kind": "text", "box": [0.05, 0.05, 0.9, 0.2], "props": {"variant": "title"}},
        {"id": "ico", "kind": "icon", "box": [0.3, 0.35, 0.4, 0.5], "props": {"icon_kind": icon}},
    ], [])
    for case in synthetic_block_trial_cases(graph):
        out = compile_block_graph_html(graph, case["bindings"], trial_mode=True)
        assert out["fit_warnings"] == [] and out["rendered_blocks"] == ["head", "ico"]
        glyph = re.search(r'data-ppt-block-id="ico"[^>]*part="icon".*?</svg>', out["html"]).group(0)
        assert "<text" not in glyph and re.search(r"<(path|circle|rect)", glyph)
        assert '<p data-ppt-block-id="ico"' in out["html"]


def test_split_group_with_vs_divider_between_two_flows():
    graph = _graph(DENSE_STYLE, [
        {"id": "head", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "pair", "kind": "group", "box": px(40, 120, 1200, 420), "frame": "tint", "header": "pill",
         "props": {"combinator": "split", "divider": "vs"}},
        {"id": "left", "kind": "flow", "box": px(56, 176, 540, 340), "parent": "pair", "props": {"steps": 3}},
        {"id": "right", "kind": "flow", "box": px(684, 176, 540, 340), "parent": "pair", "accent_role": "accent_2",
         "props": {"steps": 3}},
    ], [{"from": "left", "to": "right", "kind": "contrasts", "route": "straight", "head": "arrow"}])
    for case in synthetic_block_trial_cases(graph):
        out = compile_block_graph_html(graph, case["bindings"], trial_mode=True)
        assert out["fit_warnings"] == [] and out["rendered_blocks"] == ["head", "pair", "left", "right"]
        divider = re.search(r'data-ppt-block-id="pair"[^>]*part="divider"[^>]*viewBox="[^"]+"><rect x="([\d.]+)"',
                            out["html"])
        assert divider and 596 < float(divider.group(1)) < 684  # between the two child flows
        assert re.search(r'<p data-ppt-block-id="pair"[^>]*part="divider"[^>]*>VS</p>', out["html"])
        rel = out["rendered_relations"][0]
        assert rel["points_px"][0][0] < rel["head_px"][0] and rel["direction"] == [1.0, 0.0]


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
    overlaps = 0
    for slide in slides:
        for a, b in combinations(_collect_text_boxes(slide), 2):
            if not (a.get("is_table_cell") or b.get("is_table_cell")) and _overlap_area(a["bbox"], b["bbox"]) > 0:
                overlaps += 1
                print("overlap", slide.get("source_html"), a["id"], a.get("text"), b["id"], b.get("text"))
        for el in slide["elements"]:
            box = el["bbox"]
            assert box["x"] >= 0 and box["y"] >= 0, el["id"]
            assert box["x"] + box["w"] <= 1280.5 and box["y"] + box["h"] <= 720.5, (el["id"], box)
            assert not el.get("diagram_texts"), el["id"]
    deck = tmp_path / "deck.pptx"
    build_pptx(path, deck)
    expected, skipped = load_expectations(Namespace(scene=str(path), src_json=None, src_svg=None, src_html=None))
    charts, diagram_texts, notes = load_scene_extras(path)
    coverage = check_coverage(deck, expected, skipped, track="b2", expected_chart_values=charts,
                              rasterized_diagram_texts=diagram_texts, expected_notes=notes)
    return report, lint, coverage, overlaps, slides


@pytest.mark.parametrize("index", range(3), ids=NAMES)
def test_real_pipeline_three_heterogeneous_graphs(tmp_path, index):
    pages, facts, compiled = [], {}, {}
    for page, (name, make) in enumerate(GRAPHS.items(), 1):
        graph = make()
        case = synthetic_block_trial_cases(graph)[index]
        # Fact ids are page-local; prefix them so one deck can carry all three graphs.
        raw = json.dumps(case["bindings"], ensure_ascii=False)
        raw = re.sub(r'"fact": "F(\d+)"', rf'"fact": "P{page}F\1"', raw)
        page_facts = {f"P{page}{k}": v for k, v in case["facts"]["facts"].items()}
        result = compile_block_graph_html(graph, json.loads(raw), page_id=f"p{page:02}", trial_mode=True,
                                          fact_values=page_facts)
        assert result["fit_warnings"] == [], (name, result["fit_warnings"])
        compiled[name] = result
        pages.append((f"{page:02}_{name}.html", result["html"]))
        facts.update(page_facts)
    report, lint, coverage, overlaps, slides = _pipeline(tmp_path, pages, facts)
    assert report["metrics"]["facts_injected"] >= len(facts)
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    assert not lint["warnings"], lint["warnings"]
    assert overlaps == 0
    assert coverage["status"] == "passed", coverage["problems"]
    assert coverage["metrics"]["native_char_ratio"] == 1.0
    assert coverage["metrics"]["rasterized_diagram_chars"] == 0
    assert len(slides) == 3
    for slide in slides:
        assert sum(1 for el in slide["elements"] if el["kind"] == "diagram") >= 3
    assert any(el["kind"] == "table" for el in slides[1]["elements"])


def test_real_pipeline_live_media_asset(tmp_path):
    asset = tmp_path / "hero.png"
    image = Image.new("RGBA", (1024, 768), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for i, color in enumerate(("#13438A", "#19A6B7", "#E75339")):
        draw.polygon([(212, 420 - 70 * i), (512, 300 - 70 * i), (812, 420 - 70 * i), (512, 540 - 70 * i)], fill=color)
    image.save(asset)
    graph = dense_graph()
    case = synthetic_block_trial_cases(graph)[0]
    result = compile_block_graph_html(graph, case["bindings"], page_id="p01", fact_values=case["facts"]["facts"])
    report, lint, coverage, overlaps, slides = _pipeline(
        tmp_path, [("p01.html", result["html"])], case["facts"]["facts"],
        assets={"p01_hero": {"path": str(asset), "id": "dense_hero"}})
    assert report["metrics"]["assets_bound"] == 1
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    assert overlaps == 0 and coverage["metrics"]["native_char_ratio"] == 1.0
    images = [el for el in slides[0]["elements"] if el["kind"] == "image"]
    assert len(images) == 1 and images[0]["bbox"]["w"] == result["image_requests"][0]["box_px"][2]


def test_real_pipeline_primitive_sweep(tmp_path):
    graph = sweep_graph()
    pages, facts = [], {}
    for index, case in enumerate(synthetic_block_trial_cases(graph)):
        raw = re.sub(r'"fact": "F(\d+)"', rf'"fact": "C{index}F\1"', json.dumps(case["bindings"], ensure_ascii=False))
        case_facts = {f"C{index}{k}": v for k, v in case["facts"]["facts"].items()}
        result = compile_block_graph_html(graph, json.loads(raw), page_id=f"p{index + 1:02}", trial_mode=True,
                                          fact_values=case_facts)
        assert result["fit_warnings"] == [], (case["name"], result["fit_warnings"])
        pages.append((f"{index + 1:02}_{case['name']}.html", result["html"]))
        facts.update(case_facts)
    report, lint, coverage, overlaps, slides = _pipeline(tmp_path, pages, facts)
    assert lint["status"] == "passed" and not lint["problems"] and not lint["warnings"], lint
    assert overlaps == 0 and coverage["status"] == "passed", coverage["problems"]
    assert coverage["metrics"]["native_char_ratio"] == 1.0 and coverage["metrics"]["rasterized_diagram_chars"] == 0
    kpis = [el for el in slides[0]["elements"] if el.get("role") == "kpi"]
    assert len(kpis) == 3 and all(el["text_style"]["font_size_px"] >= 38 for el in kpis)
