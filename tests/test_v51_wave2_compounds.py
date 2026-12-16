"""v5.1 Wave 2 Workstream A: compound visual primitives (stacked/combo charts, target line, delta columns,
card bottom strip, flow alert markers, stat sparkline) and compact framed-text vertical centring."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_compiler  # noqa: E402
from block_compiler import compile_block_graph_html, synthetic_block_trial_cases  # noqa: E402
import block_graph  # noqa: E402
from blueprint_audit import audit_blueprint  # noqa: E402

STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#1F3A5F", "accent": "#2A9D8F",
    "accent_2": "#C2410C", "text": "#111827", "muted": "#4B5563",
}


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


_FILLER = {"id": "zz_title", "kind": "text", "box": [0.03, 0.9, 0.3, 0.06], "required": False,
           "props": {"variant": "footer"}}


def _graph(blocks):
    if len(blocks) < 2:
        blocks = [*blocks, dict(_FILLER)]
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": STYLE, "blocks": blocks, "relations": []}


def _svg_text_free(html):
    for svg in re.findall(r"<svg\b.*?</svg>", html, re.S):
        assert not re.search(r"<\s*(text|tspan)\b", svg, re.I)


def _bad(res):
    return [w for w in res["fit_warnings"] if w.startswith(("text_collision", "text_overflow", "header_overflow"))]


def _payload(html, bid):
    m = re.search(rf'<div data-ppt="chart" data-ppt-block-id="{bid}"[^>]*><script type="application/json">(.*?)'
                  r'</script></div>', html)
    assert m
    return json.loads(m.group(1)), m.group(0)


def _left_width(tag):
    m = re.search(r"left:(\d+)px;top:\d+px;width:(\d+)px", tag)
    return int(m.group(1)), int(m.group(2))


CATS = ["华东", "华南", "华北", "西部", "东北"]


def _facts(prefix, n, base=10):
    return {f"{prefix}{i}": {"value": base + 3 * i, "unit": "%"} for i in range(n)}


# ---------------------------------------------------------------------------
# Strict whitelist
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind,props", [
    ("text", {"variant": "prose", "bottom_strip": True, "bottom_strip_role": "accent_2"}),
    ("flow", {"steps": 4, "alert_markers": True, "alert_role": "series_1"}),
    ("stat", {"count": 3, "sparkline": True}),
    ("chart", {"chart_kind": "bar_stacked", "target_line": True, "delta_cols": 2}),
    ("chart", {"chart_kind": "column_stacked", "delta_cols": 1}),
    ("chart", {"chart_kind": "combo_column_line", "line_series_count": 2, "target_line": False}),
])
def test_whitelist_accepts_wave2_props(kind, props):
    g = block_graph.validate_block_graph(_graph([{"id": "b", "kind": kind, "box": px(40, 40, 600, 300),
                                                  "props": props}]))
    assert g["blocks"][0]["props"] == props


@pytest.mark.parametrize("kind,props,err", [
    ("text", {"variant": "prose", "bottom_strip": 1}, "invalid_bottom_strip"),
    ("text", {"variant": "prose", "bottom_strip_role": "red"}, "invalid_bottom_strip_role"),
    ("flow", {"alert_markers": "yes"}, "invalid_alert_markers"),
    ("flow", {"alert_role": "pink"}, "invalid_alert_role"),
    ("stat", {"sparkline": [1, 2, 3]}, "invalid_sparkline"),
    ("chart", {"chart_kind": "bar_stacked", "target_line": 0.5}, "invalid_target_line"),
    ("chart", {"chart_kind": "bar_grouped", "delta_cols": 3}, "invalid_delta_cols"),
    ("chart", {"chart_kind": "bar_grouped", "delta_cols": True}, "invalid_delta_cols"),
    ("chart", {"chart_kind": "combo_column_line", "line_series_count": 0}, "invalid_line_series_count"),
    ("chart", {"chart_kind": "pie_exploded"}, "invalid_chart_kind"),
    ("stat", {"bottom_strip": True}, r"unsupported_block_prop: stat\.bottom_strip"),
    ("text", {"sparkline": True}, r"unsupported_block_prop: text\.sparkline"),
    ("chart", {"alert_markers": True}, r"unsupported_block_prop: chart\.alert_markers"),
    ("flow", {"delta_cols": 1}, r"unsupported_block_prop: flow\.delta_cols"),
])
def test_whitelist_rejects_invalid_wave2_values(kind, props, err):
    with pytest.raises(ValueError, match=err):
        block_graph.validate_block_graph(_graph([{"id": "b", "kind": kind, "box": px(40, 40, 600, 300),
                                                  "props": props}]))


def test_chart_kinds_extended():
    assert {"bar_stacked", "column_stacked", "combo_column_line"} <= set(block_graph.CHART_KINDS)
    for k in ("bar_stacked", "column_stacked", "combo_column_line"):
        assert block_compiler._MULTI_CHARTS[k] == k


# ---------------------------------------------------------------------------
# Native charts: stacked / combo / target line / delta columns
# ---------------------------------------------------------------------------

def _chart_case(kind, nser=2, **props):
    facts = _facts("v", len(CATS) * nser)
    series = [{"name": f"S{k}", "values": [{"fact": f"v{k * len(CATS) + i}"} for i in range(len(CATS))]}
              for k in range(nser)]
    g = _graph([{"id": "ch", "kind": "chart", "box": px(60, 80, 900, 520), "props": {"chart_kind": kind, **props}}])
    return g, {"ch": {"categories": CATS, "series": series}}, facts


@pytest.mark.parametrize("kind", ["bar_stacked", "column_stacked"])
def test_stacked_payload_defaults_overlap_100(kind):
    g, binds, facts = _chart_case(kind)
    res = compile_block_graph_html(g, binds, fact_values=facts)
    payload, _ = _payload(res["html"], "ch")
    assert payload["type"] == kind and payload["overlap"] == 100
    assert res["native_charts"][0]["type"] == kind
    assert not _bad(res)
    g["blocks"][0]["props"]["overlap"] = 50
    payload, _ = _payload(compile_block_graph_html(g, binds, fact_values=facts)["html"], "ch")
    assert payload["overlap"] == 50


def test_combo_payload_line_series_count_and_axes():
    g, binds, facts = _chart_case("combo_column_line", nser=3, line_series_count=2)
    res = compile_block_graph_html(g, binds, fact_values=facts)
    payload, _ = _payload(res["html"], "ch")
    assert payload["type"] == "combo_column_line" and payload["line_series_count"] == 2
    assert payload["value_axis"] is True and payload["gridlines"] is True
    g, binds, facts = _chart_case("combo_column_line", nser=2, line_series_count=2)
    payload, _ = _payload(compile_block_graph_html(g, binds, fact_values=facts)["html"], "ch")
    assert payload["line_series_count"] == 1  # clamped to len(series) - 1


def test_target_line_fact_registered_and_emitted():
    g, binds, facts = _chart_case("bar_stacked", target_line=True)
    binds["ch"]["target_line"] = {"value": {"fact": "tgt"}, "label": "目标"}
    facts["tgt"] = {"value": 30, "unit": "%"}
    res = compile_block_graph_html(g, binds, fact_values=facts)
    payload, _ = _payload(res["html"], "ch")
    assert payload["target_line"] == {"value": {"fact": "tgt"}, "label": "目标"}
    assert "tgt" in res["fact_ids"] and res["native_charts"][0]["target_line"] is True
    binds["ch"]["target_line"] = {"value": 25.5}
    payload, _ = _payload(compile_block_graph_html(g, binds, fact_values=facts)["html"], "ch")
    assert payload["target_line"] == {"value": 25.5}
    binds["ch"]["target_line"] = {"value": "high"}
    res = compile_block_graph_html(g, binds, fact_values=facts)
    assert "target_line" not in _payload(res["html"], "ch")[0] and "target_line_invalid:ch" in res["fit_warnings"]
    del binds["ch"]["target_line"]
    res = compile_block_graph_html(g, binds, fact_values=facts)
    assert "target_line_missing:ch" in res["fit_warnings"]
    trial = compile_block_graph_html(g, binds, fact_values=facts, trial_mode=True)
    tl = _payload(trial["html"], "ch")[0]["target_line"]
    assert isinstance(tl["value"], (int, float)) and tl["label"]


@pytest.mark.parametrize("ncols", [1, 2])
def test_delta_columns_split_box_and_register_facts(ncols):
    g, binds, facts = _chart_case("bar_grouped", delta_cols=ncols)
    dcols = []
    for j in range(ncols):
        dcols.append({"header": ("同比", "环比")[j], "values": [{"fact": f"d{j}_{i}"} for i in range(len(CATS))]})
        facts.update({f"d{j}_{i}": {"value": (-1) ** i * (i + 1), "unit": "%"} for i in range(len(CATS))})
    binds["ch"]["delta_columns"] = dcols
    res = compile_block_graph_html(g, binds, fact_values=facts)
    html = res["html"]
    assert not _bad(res), res["fit_warnings"]
    _svg_text_free(html)
    assert all(f"d{j}_{i}" in res["fact_ids"] for j in range(ncols) for i in range(len(CATS)))
    _, tag = _payload(html, "ch")
    cx, cw = _left_width(tag)
    bx, bw = 60, 900
    dw = min(bw * 0.30, max(96.0, 68.0 * ncols))
    assert cx == bx and abs(cw - (bw - dw - 8)) <= 1
    deltas = re.findall(r'<p data-ppt-block-id="ch" data-ppt-block-kind="chart" data-ppt-block-part="delta"[^>]*>',
                        html)
    heads = re.findall(r'data-ppt-block-part="delta-header"', html)
    assert len(deltas) == ncols * len(CATS) and len(heads) == ncols
    tops = []
    for d in deltas:
        left, _ = _left_width(d)
        assert left >= cx + cw  # zero overlap with the native plot
        tops.append(int(re.search(r"top:(\d+)px", d).group(1)))
    col0 = tops[:len(CATS)]
    assert col0 == sorted(col0) and len(set(col0)) == len(CATS)
    if ncols == 2:
        assert col0 == tops[len(CATS):]  # rows aligned across columns
    assert res["native_charts"][0]["delta_cols"] == ncols


def test_delta_columns_trial_synth_and_missing_warning():
    g, binds, facts = _chart_case("bar_stacked", delta_cols=2)
    res = compile_block_graph_html(g, binds, fact_values=facts)
    assert "delta_columns_missing:ch" in res["fit_warnings"]
    trial = compile_block_graph_html(g, binds, fact_values=facts, trial_mode=True)
    assert len(re.findall(r'<p [^>]*data-ppt-block-part="delta"', trial["html"])) == 2 * len(CATS)
    assert not _bad(trial)


# ---------------------------------------------------------------------------
# Card bottom strip
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("variant", ["prose", "bullets"])
def test_bottom_strip_reserved_without_collision(variant):
    g = _graph([{"id": "card", "kind": "text", "box": px(60, 60, 380, 300), "frame": "hairline",
                 "props": {"variant": variant, "bottom_strip": True, "bottom_strip_role": "primary"}}])
    data = {"heading": "运营结论", "body": "高峰期吞吐提升，库存差异下降。",
            "items": ["高峰期吞吐提升。", "库存差异下降。", "回访及时率提升。"], "bottom_strip": "净效益显著"}
    res = compile_block_graph_html(g, {"card": data})
    html = res["html"]
    assert not _bad(res), res["fit_warnings"]
    _svg_text_free(html)
    strip = re.search(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="30" rx="4" fill="#1F3A5F"/>', html)
    assert strip
    sy = float(strip.group(2))
    assert abs((sy + 30) - (round(360 / 720, 4) * 720 - 14)) <= 1.5  # flush with the padded card bottom
    texts = re.findall(r'<p data-ppt-block-id="card"[^>]*style="[^"]*top:(\d+)px[^"]*line-height:(\d+)px[^>]*>'
                       r'(.*?)</p>', html)
    strip_txt = [t for t in texts if "净效益显著" in t[2]]
    assert len(strip_txt) == 1
    top, lh = int(strip_txt[0][0]), int(strip_txt[0][1])
    assert sy - 1 <= top and top + lh <= sy + 31
    assert abs((top + lh / 2) - (sy + 15)) <= 2  # vertically centred inside the strip
    for t, l, m in texts:
        if "净效益显著" not in m:
            assert int(t) + int(l) <= sy - 6 + 0.5  # prose/bullets end above the strip gap


def test_bottom_strip_trial_placeholder_and_missing():
    g = _graph([{"id": "card", "kind": "text", "box": px(60, 60, 380, 300), "frame": "hairline",
                 "props": {"variant": "prose", "bottom_strip": True}}])
    data = {"heading": "结论", "body": "高峰期吞吐提升。"}
    res = compile_block_graph_html(g, {"card": data})
    assert "bottom_strip_missing:card" in res["fit_warnings"]
    trial = compile_block_graph_html(g, {"card": data}, trial_mode=True)
    assert "Key takeaway" in trial["html"] and not _bad(trial)


# ---------------------------------------------------------------------------
# Flow alert markers
# ---------------------------------------------------------------------------

def test_flow_alert_markers_vector_and_native_labels():
    g = _graph([{"id": "fl", "kind": "flow", "box": px(60, 200, 1100, 260),
                 "props": {"steps": 4, "direction": "row", "alert_markers": True, "alert_role": "accent_2"}}])
    steps = [{"label": f"步骤{i}", "body": "说明文字"} for i in range(4)]
    data = {"steps": steps, "alerts": [{"after_step": 1, "label": "风险"}, {"after_step": 3, "label": "瓶颈"}]}
    res = compile_block_graph_html(g, {"fl": data})
    html = res["html"]
    assert not _bad(res), res["fit_warnings"]
    _svg_text_free(html)
    circles = re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="10" fill="#C2410C"/>', html)
    assert len(circles) == 2
    sw = 1100 / 4
    for (cx, cy), step in zip(circles, (1, 3)):
        assert abs(float(cx) - (60 + step * sw)) <= 1
        assert abs(float(cy) - (200 + 34 - 16)) <= 1
    labels = re.findall(r'data-ppt-block-part="alert"[^>]*font-size:12px[^>]*font-weight:700[^>]*>(.*?)</p>', html)
    assert labels == ["风险", "瓶颈"]
    # nodes start below the reserved headroom
    node_cy = [float(m) for m in re.findall(r'<circle cx="[\d.]+" cy="([\d.]+)" r="(?!10")[\d.]+" fill="#1F3A5F"/>',
                                            html)]
    assert node_cy and min(node_cy) > 200 + 34


def test_flow_alert_markers_trial_and_omitted_data():
    g = _graph([{"id": "fl", "kind": "flow", "box": px(60, 200, 1100, 260),
                 "props": {"steps": 4, "direction": "row", "alert_markers": True}}])
    data = {"steps": [{"label": f"步骤{i}", "body": "说明"} for i in range(4)]}
    plain = compile_block_graph_html(g, {"fl": data})
    assert len(re.findall(r'r="10" fill=', plain["html"])) == 3
    assert "data-ppt-block-part=\"alert\"" not in plain["html"]
    trial = compile_block_graph_html(g, {"fl": data}, trial_mode=True)
    assert len(re.findall(r'data-ppt-block-part="alert"', trial["html"])) == 3 and not _bad(trial)


# ---------------------------------------------------------------------------
# Stat sparkline
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("direction", ["row", "column"])
def test_stat_sparkline_band(direction):
    box = px(60, 100, 900, 200) if direction == "row" else px(60, 100, 320, 560)
    g = _graph([{"id": "st", "kind": "stat", "box": box, "props": {"count": 3, "direction": direction,
                                                                    "sparkline": True}}])
    facts = {f"k{i}": {"value": 20 + i, "unit": "%"} for i in range(3)}
    items = [{"label": f"指标{i}", "fact": f"k{i}", "sparkline": [3, 5, 4, 7, 6, 9]} for i in range(3)]
    res = compile_block_graph_html(g, {"st": {"items": items}}, fact_values=facts)
    html = res["html"]
    assert not _bad(res), res["fit_warnings"]
    _svg_text_free(html)
    lines = re.findall(r'<polyline points="([^"]+)" fill="none" stroke="#[0-9A-F]{6}" stroke-width="2"', html)
    dots = re.findall(r'<circle cx="[\d.]+" cy="[\d.]+" r="3" fill=', html)
    assert len(lines) == 3 and len(dots) == 3
    text_bottoms = [int(t) + int(h) for t, h in re.findall(
        r'<p data-ppt-block-id="st"[^>]*top:(\d+)px[^>]*line-height:(\d+)px', html)]
    for pts in lines:
        ys = [float(p.split(",")[1]) for p in pts.split()]
        assert max(ys) - min(ys) <= 26
    if direction == "row":
        top_curve = min(float(p.split(",")[1]) for pts in lines for p in pts.split())
        assert max(text_bottoms) <= top_curve


def test_stat_sparkline_trial_synthesised():
    g = _graph([{"id": "st", "kind": "stat", "box": px(60, 100, 900, 200), "props": {"count": 3, "sparkline": True}}])
    items = [{"label": "指标", "value": "12%"} for _ in range(3)]
    assert "sparkline_missing:st" in compile_block_graph_html(g, {"st": {"items": items}})["fit_warnings"]
    trial = compile_block_graph_html(g, {"st": {"items": items}}, trial_mode=True)
    assert len(re.findall(r"<polyline ", trial["html"])) == 3 and not _bad(trial)


# ---------------------------------------------------------------------------
# Compact framed text: vertical centring
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("frame", ["solid", "hairline", "tint"])
@pytest.mark.parametrize("h", [32, 40, 44])
@pytest.mark.parametrize("trial", [False, True])
def test_short_framed_text_dead_centre(frame, h, trial):
    g = _graph([{"id": "bar", "kind": "text", "box": px(80, 100, 520, h), "frame": frame,
                 "props": {"variant": "note"}}])
    res = compile_block_graph_html(g, {"bar": {"body": "关键约束：峰值负载"}}, trial_mode=trial)
    assert not _bad(res), res["fit_warnings"]
    _svg_text_free(res["html"])
    top, lh = (int(v) for v in re.search(r'<p data-ppt-block-id="bar"[^>]*top:(\d+)px[^>]*line-height:(\d+)px',
                                          res["html"]).groups())
    y0 = round(100 / 720, 4) * 720
    hh = round(h / 720, 4) * 720
    assert abs((top + lh / 2) - (y0 + hh / 2)) <= 2


def test_short_frame_explicit_valign_wins_and_pads():
    g = _graph([{"id": "bar", "kind": "text", "box": px(80, 100, 520, 40), "frame": "hairline",
                 "props": {"variant": "prose", "valign": "top"}}])
    plan = block_compiler._Plan(block_graph.validate_block_graph(g))
    assert plan.pads("bar")[1] == 4.0 and plan.short_frame("bar")
    tall = _graph([{"id": "bar", "kind": "text", "box": px(80, 100, 520, 120), "frame": "hairline",
                    "props": {"variant": "prose"}}])
    assert block_compiler._Plan(block_graph.validate_block_graph(tall)).pads("bar")[1] == 14
    res = compile_block_graph_html(g, {"bar": {"body": "置顶"}})
    top = int(re.search(r'<p data-ppt-block-id="bar"[^>]*top:(\d+)px', res["html"]).group(1))
    assert top == round(round(100 / 720, 4) * 720 + 4)


# ---------------------------------------------------------------------------
# Synthetic 3-case trial: every Wave 2 primitive compiles cleanly
# ---------------------------------------------------------------------------

def test_three_case_trial_all_wave2_primitives():
    g = _graph([
        {"id": "title", "kind": "text", "box": px(40, 16, 1200, 60), "props": {"variant": "title"}},
        {"id": "stack", "kind": "chart", "box": px(40, 90, 600, 260),
         "props": {"chart_kind": "bar_stacked", "count": 4, "series_count": 2, "delta_cols": 2, "target_line": True}},
        {"id": "cstack", "kind": "chart", "box": px(660, 90, 580, 260),
         "props": {"chart_kind": "column_stacked", "count": 4, "series_count": 2}},
        {"id": "combo", "kind": "chart", "box": px(40, 370, 400, 200),
         "props": {"chart_kind": "combo_column_line", "count": 4, "series_count": 2, "line_series_count": 1,
                   "target_line": True}},
        {"id": "card", "kind": "text", "box": px(460, 370, 360, 200), "frame": "hairline",
         "props": {"variant": "prose", "bottom_strip": True}},
        {"id": "stat", "kind": "stat", "box": px(840, 370, 400, 200),
         "props": {"count": 2, "direction": "column", "sparkline": True}},
        {"id": "flow", "kind": "flow", "box": px(40, 584, 1200, 124),
         "props": {"steps": 4, "direction": "row", "alert_markers": True}},
    ])
    cases = synthetic_block_trial_cases(g)
    assert len(cases) == 3
    for case in cases:
        assert not [w for w in case["fit_warnings"] if w.startswith(("text_collision", "binding_missing"))], \
            case["fit_warnings"]
        res = compile_block_graph_html(g, case["bindings"], trial_mode=True, fact_values=case["facts"]["facts"])
        assert res["fit_warnings"] == case["fit_warnings"]
        html = res["html"]
        _svg_text_free(html)
        b = case["bindings"]["blocks"]
        assert len(b["stack"]["delta_columns"]) == 2 and "fact" in b["stack"]["target_line"]["value"]
        assert b["card"]["bottom_strip"] and len(b["flow"]["alerts"]) == 3
        assert all(len(it["sparkline"]) >= 3 for it in b["stat"]["items"])
        delta_facts = [v["fact"] for col in b["stack"]["delta_columns"] for v in col["values"]]
        assert set(delta_facts) <= set(res["fact_ids"]) and b["stack"]["target_line"]["value"]["fact"] in res["fact_ids"]
        types = {c["block_id"]: c for c in res["native_charts"]}
        assert types["stack"]["type"] == "bar_stacked" and types["stack"]["delta_cols"] == 2
        assert types["stack"]["target_line"] and types["combo"]["target_line"]
        assert types["cstack"]["type"] == "column_stacked" and types["combo"]["type"] == "combo_column_line"
        assert 'data-ppt-block-part="strip"' in html and 'data-ppt-block-part="alert"' in html
        assert len(re.findall(r'<p data-ppt-block-id="stack"[^>]*data-ppt-block-part="delta"', html)) == 8
        assert "<polyline " in html


# ---------------------------------------------------------------------------
# blueprint_audit suppression once the primitive is declared
# ---------------------------------------------------------------------------

SIZE = (800, 450)
RED, BLUE = "#DC2626", "#1546BA"


def bx(x, y, w, h):
    return [x / 800, y / 450, w / 800, h / 450]


@pytest.fixture
def slide(tmp_path):
    image = Image.new("RGB", SIZE, "white")
    path = tmp_path / "ref.png"

    def audit(*blocks):
        image.save(path)
        return audit_blueprint(path, {"blocks": list(blocks), "omitted_elements": []})

    return ImageDraw.Draw(image), audit


def _detectors(report):
    return [f["detector"] for f in report["findings"] if f["scope"] == "intra"]


def test_audit_card_bottom_strip_suppressed(slide):
    draw, audit = slide
    draw.rectangle((115, 200, 384, 219), fill=RED)
    card = {"id": "b01", "kind": "text", "box": bx(100, 50, 300, 180), "props": {"variant": "prose"}}
    assert _detectors(audit(card)) == ["card_bottom_strip_and_bands"]
    card["props"]["bottom_strip"] = True
    assert _detectors(audit(card)) == []


def test_audit_flow_alert_markers_suppressed(slide):
    draw, audit = slide
    for x in (150, 340, 550):
        draw.rectangle((x, 107, x + 21, 128), fill=RED)
    flow = {"id": "b01", "kind": "flow", "box": bx(60, 120, 660, 140), "props": {}}
    assert _detectors(audit(flow)) == ["flow_alert_markers"]
    flow["props"]["alert_markers"] = True
    assert _detectors(audit(flow)) == []


def test_audit_stat_sparkline_suppressed(slide):
    draw, audit = slide
    draw.line([(70, 190), (130, 170), (180, 187), (215, 177), (310, 193)], fill=BLUE, width=2)
    stat = {"id": "b01", "kind": "stat", "box": bx(40, 80, 300, 140), "props": {}}
    assert _detectors(audit(stat)) == ["stat_mini_sparkline"]
    stat["props"]["sparkline"] = True
    assert _detectors(audit(stat)) == []


def test_audit_delta_columns_suppressed(slide):
    draw, audit = slide
    for i in range(6):
        y = 115 + i * 38
        draw.rectangle((120, y, 260 + i * 25, y + 16), fill=BLUE)
        for x in (515, 590):
            draw.rectangle((x, y, x + 28, y + 10), fill="black")
    chart = {"id": "b01", "kind": "chart", "box": bx(50, 50, 600, 320), "props": {"chart_kind": "bar_grouped"}}
    assert _detectors(audit(chart)) == ["chart_adjacent_delta_columns"]
    chart["props"]["delta_cols"] = 2
    assert _detectors(audit(chart)) == []


def test_audit_combo_never_triggers_line_bars(slide):
    draw, audit = slide
    draw.line([(90, 140), (170, 110), (230, 130), (430, 80)], fill=RED, width=3)
    for i in range(6):
        x = 100 + i * 85
        draw.rectangle((x, 200 - i * 8, x + 23, 330), fill=BLUE)
    chart = {"id": "b01", "kind": "chart", "box": bx(50, 50, 600, 320), "props": {"chart_kind": "line_series"}}
    assert _detectors(audit(chart)) == ["line_chart_has_bars"]
    chart["props"]["chart_kind"] = "combo_column_line"
    assert _detectors(audit(chart)) == []
