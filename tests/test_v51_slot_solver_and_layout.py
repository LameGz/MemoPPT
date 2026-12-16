"""v5.1 Phase 1 Workstream 1: parametric slot solver, slot-driven layout and P0 production fixes."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_graph  # noqa: E402
from block_compiler import compile_block_graph_html  # noqa: E402
import slot_solver  # noqa: E402
from slot_solver import (  # noqa: E402
    LADDER_PX, SOLVER_VERSION, audit_bindings_budget, format_slot_brief, solve_block_slots,
)


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


def _graph(blocks, style=None, relations=()):
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": style or STYLE, "blocks": blocks, "relations": list(relations)}


STYLE = {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#E82603", "accent": "#17191B",
         "accent_2": "#595B5B", "text": "#17191B", "muted": "#595B5B"}
DARK = {"tone": "dark", "background": "#0B1526", "surface": "#13233B", "primary": "#1D4ED8", "accent": "#22D3EE",
        "accent_2": "#F59E0B", "text": "#E8EEF5", "muted": "#94A3B8"}
TITLE = {"id": "t", "kind": "text", "box": px(40, 16, 1200, 72), "props": {"variant": "title"}}


def _payload(html):
    return json.loads(re.search(r'<script type="application/json">(.*?)</script>', html).group(1))


# ---------------------------------------------------------------------------
# Solver: per-kind geometry
# ---------------------------------------------------------------------------

def p4_graph():
    return _graph([TITLE, {"id": "tb", "kind": "table", "box": px(40, 120, 1200, 392),
                           "props": {"rows": 3, "cols": 2}}])


def test_api_surface_and_slot_shape():
    assert SOLVER_VERSION == "slot_solver/1"
    assert LADDER_PX == (12, 13, 14, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 56)
    slots = solve_block_slots(p4_graph())
    assert set(slots) == {"t", "tb"}
    for slot in slots.values():
        assert {"solver", "align_group", "sparse_ok", "type", "grid", "budget", "source"} <= set(slot)
        assert slot["solver"] == SOLVER_VERSION
    assert slots == solve_block_slots(p4_graph())  # deterministic
    # Solved slots round-trip through block_graph validation (structured slots are accepted).
    g = p4_graph()
    for b in g["blocks"]:
        b["slots"] = slots[b["id"]]
    assert block_graph.validate_block_graph(g)["blocks"][1]["slots"]["grid"]["row_h_px"] == \
        slots["tb"]["grid"]["row_h_px"]


def test_p4_table_rows_stretch_with_large_cells_and_label_value_ratios():
    s = solve_block_slots(p4_graph())["tb"]
    assert s["grid"]["row_h_px"] >= 100 and s["type"]["cell_px"] >= 20
    assert s["grid"]["col_ratios"] == [0.38, 0.62] and s["grid"]["row_fill"] == "stretch"
    assert s["grid"]["header_rows"] == 1 and s["grid"]["body_rows"] == 3 and s["grid"]["valign"] == "middle"
    assert 13 <= s["type"]["header_px"] <= 22 and s["type"]["header_px"] in LADDER_PX
    cols = s["budget"]["cols"]
    assert len(cols) == 2 and cols[1]["chars"][2] > cols[0]["chars"][2]
    assert all(c["chars"][0] < c["chars"][1] < c["chars"][2] for c in cols)


def test_p7_dense_table_keeps_clean_14px():
    g = _graph([TITLE, {"id": "tb", "kind": "table", "box": px(40, 440, 1200, 242), "props": {"rows": 5, "cols": 6}}])
    s = solve_block_slots(g)["tb"]
    assert s["type"]["cell_px"] == 14 and s["grid"]["header_h_px"] == 32
    assert s["grid"]["col_ratios"] == [round(1 / 6, 4)] * 6


def test_explicit_and_ooxml_priors_are_preserved():
    g = p4_graph()
    g["blocks"][1]["props"]["col_ratios"] = [1, 3]
    assert solve_block_slots(g)["tb"]["grid"]["col_ratios"] == [0.25, 0.75]
    g = p4_graph()
    g["blocks"][1]["slots"] = {"source": "ooxml_measured", "grid": {"col_ratios": [0.3, 0.7], "row_h_px": 90}}
    s = solve_block_slots(g)["tb"]
    assert s["source"] == "ooxml_measured" and s["grid"]["col_ratios"] == [0.3, 0.7]
    assert s["grid"]["row_h_px"] == 90 and s["grid"]["ratios_explicit"] is True
    assert "cell_px" in s["type"] and "cols" in s["budget"]  # missing fields filled in


def test_p3_shallow_footer_is_one_inline_line_with_left_icon():
    g = _graph([TITLE, {"id": "ft", "kind": "text", "box": px(40, 640, 1203, 65),
                        "props": {"variant": "note", "icon_kind": "target"}}])
    s = solve_block_slots(g)["ft"]
    assert s["grid"]["inline_label"] is True and s["grid"]["lines_max"] == 1
    assert 16 <= s["type"]["body_px"] <= 18
    lo, tgt, hi = s["budget"]["chars"]
    assert lo < tgt < hi and hi * s["type"]["body_px"] <= 1203 - 34
    binds = {"t": {"title": "标题"}, "ft": {"heading": "结论", "body": "交付节奏稳定，下一阶段聚焦成本与质量协同提升。"}}
    out = compile_block_graph_html(g, binds)
    html = out["html"]
    assert out["fit_warnings"] == []
    paras = re.findall(r'<p data-ppt-block-id="ft"[^>]*style="[^"]*left:(\d+)px;top:(\d+)px[^"]*font-size:(\d+)px'
                       r'[^>]*>(.*?)</p>', html)
    assert len(paras) == 1 and "<strong>结论：</strong>" in paras[0][3] and 16 <= int(paras[0][2]) <= 18
    icon = re.search(r'<svg data-ppt="diagram" data-ppt-block-id="ft"[^>]*part="icon" style="position:absolute;'
                     r'left:(\d+)px;top:(\d+)px;width:(\d+)px;height:(\d+)px', html)
    assert icon and int(icon.group(3)) <= 26 and int(icon.group(4)) <= 26
    box_top = 640
    assert box_top <= int(icon.group(2)) and int(icon.group(2)) + int(icon.group(4)) <= box_top + 65
    assert int(paras[0][0]) >= int(icon.group(1)) + 24  # text sits right of the icon, not below it


def test_p5_two_bullets_in_wide_band_step_up_to_18px():
    g = _graph([TITLE, {"id": "bl", "kind": "text", "box": px(40, 560, 1203, 115),
                        "props": {"variant": "bullets", "count": 2}}])
    s = solve_block_slots(g)["bl"]
    assert s["type"]["body_px"] >= 18 and s["type"]["body_px"] <= 0.6 * 36
    out = compile_block_graph_html(g, {"t": {"title": "标题"}, "bl": {"items": ["本周产能利用率回升。", "良率保持稳定。"]}})
    assert out["fit_warnings"] == []
    sizes = {int(v) for v in re.findall(r'<p data-ppt-block-id="bl"[^>]*font-size:(\d+)px', out["html"])}
    assert sizes == {18}
    # A narrow / crowded bullet list keeps the clean 14px consulting size.
    g2 = _graph([TITLE, {"id": "bl", "kind": "text", "box": px(40, 400, 400, 200),
                         "props": {"variant": "bullets", "count": 4}}])
    assert solve_block_slots(g2)["bl"]["type"]["body_px"] == 14


def test_sibling_align_group_locks_minimum_sizes():
    cards = [{"id": f"k{i}", "kind": "stat", "box": px(40 + i * 300, 160, 280, 150 if i else 110),
              "props": {"direction": "column"}} for i in range(4)]
    g = _graph([TITLE, *cards])
    slots = solve_block_slots(g)
    groups = {slots[f"k{i}"]["align_group"] for i in range(4)}
    assert len(groups) == 1 and None not in groups and next(iter(groups)).startswith("ag_stat_")
    nums = {slots[f"k{i}"]["type"]["num_px"] for i in range(4)}
    assert len(nums) == 1
    alone = solve_block_slots(_graph([TITLE, {**cards[1], "id": "solo"}]))["solo"]
    assert alone["align_group"] is None and alone["type"]["num_px"] >= next(iter(nums))
    # Column siblings group too; different text variants never group.
    col = [{"id": f"c{i}", "kind": "text", "box": px(40, 120 + i * 180, 500, 160), "props": {"variant": "prose"}}
           for i in range(3)]
    other = {"id": "n", "kind": "text", "box": px(600, 120, 500, 160), "props": {"variant": "bullets"}}
    s2 = solve_block_slots(_graph([TITLE, *col, other]))
    assert s2["c0"]["align_group"] == s2["c1"]["align_group"] == s2["c2"]["align_group"] is not None
    assert s2["n"]["align_group"] is None and s2["t"]["align_group"] is None


def test_stat_chart_flow_slots():
    g = _graph([TITLE,
                {"id": "s", "kind": "stat", "box": px(40, 120, 600, 160), "props": {"direction": "row", "count": 3}},
                {"id": "ch", "kind": "chart", "box": px(40, 300, 600, 300),
                 "props": {"chart_kind": "column_grouped", "count": 5, "series_count": 2}},
                {"id": "f", "kind": "flow", "box": px(680, 120, 560, 300), "props": {"steps": 4}}])
    s = solve_block_slots(g)
    assert 24 <= s["s"]["type"]["num_px"] <= 56 and s["s"]["sparse_ok"] is True
    assert s["s"]["budget"]["label_chars"] == [4, 10, 20]
    assert s["ch"]["type"]["axis_px"] == 12 and s["ch"]["grid"]["data_label_pt"] == 8.5
    assert s["ch"]["grid"]["series_count"] == 2 and s["ch"]["budget"]["cat_max_chars"] >= 2
    assert s["f"]["grid"]["steps"] == 4 and s["f"]["type"]["heading_px"] in (16, 18)
    assert s["f"]["type"]["body_px"] in (13, 14) and len(s["f"]["budget"]["step_body_chars"]) == 3


# ---------------------------------------------------------------------------
# block_graph slots validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"solver": "../etc"}, {"sparse_ok": "yes"}, {"align_group": "bad id"}, {"type": []},
    {"grid": {"col_ratios": [float("nan")]}}, {"budget": {"x": "free prose sentence"}},
    {"type": {"body": 14}}, {"grid": {"href": "x"}}, {"override": {"type": {"note": "https://x.y"}}},
])
def test_structured_slots_validation_rejects_leaks_and_bad_types(bad):
    g = p4_graph()
    g["blocks"][1]["slots"] = bad
    with pytest.raises(ValueError):
        block_graph.validate_block_graph(g)


def test_legacy_empty_and_custom_slots_still_accepted():
    g = p4_graph()
    g["blocks"][1]["slots"] = {}
    assert block_graph.validate_block_graph(g)["blocks"][1]["slots"] == {}
    g["blocks"][1]["slots"] = {"hero_visual_slot": True, "override": {"type": {"cell_px": 18}}}
    out = block_graph.validate_block_graph(g)
    assert out["blocks"][1]["slots"]["hero_visual_slot"] is True
    assert solve_block_slots(out)["tb"]["type"]["cell_px"] == 18


# ---------------------------------------------------------------------------
# Compiler: table stretch through the real PPTX pipeline
# ---------------------------------------------------------------------------

P4_BINDS = {"t": {"title": "核心发现"}, "tb": {"columns": ["维度", "发现"], "rows": [
    ["产能", "新产线爬坡顺利，月度产出连续三个月提升"],
    ["良率", "关键工序良率稳定在目标区间之内"],
    ["成本", "单位成本下降，主要来自材料与能耗优化"]]}}


def test_table_html_fills_box_with_weighted_columns():
    out = compile_block_graph_html(p4_graph(), P4_BINDS)
    html = out["html"]
    assert out["fit_warnings"] == []
    table = re.search(r'<table [^>]*style="[^"]*top:(\d+)px;width:(\d+)px;height:(\d+)px[^"]*font-size:(\d+)px', html)
    assert table and int(table.group(3)) >= 0.9 * 392 and int(table.group(4)) >= 20
    widths = [float(w) for w in re.findall(r'<col style="width:([\d.]+)%"/>', html)]
    assert len(widths) == 2 and abs(sum(widths) - 100) < 0.1 and widths[0] < widths[1] and widths[0] >= 12
    rows = [int(h) for h in re.findall(r'<tr style="height:(\d+)px">', html)]
    assert len(rows) == 4 and min(rows[1:]) >= 90
    assert 'vertical-align:middle' in html
    assert out["slots"]["tb"]["grid"]["row_h_px"] >= 100 and out["budget_audit"]["checked_blocks"] == 2
    # Four bound rows on a 3-row slot: rows are re-solved and still fill the box.
    binds = json.loads(json.dumps(P4_BINDS))
    binds["tb"]["rows"].append(["交付", "按期交付率保持高位"])
    out4 = compile_block_graph_html(p4_graph(), binds)
    assert out4["fit_warnings"] == []
    rows4 = [int(h) for h in re.findall(r'<tr style="height:(\d+)px">', out4["html"])]
    assert len(rows4) == 5 and sum(rows4) >= 0.9 * 392


def test_table_native_pptx_height_and_columns(tmp_path):
    from pptx import Presentation
    from html_to_scene import extract_deck
    from scene_to_pptx import build_pptx

    out = compile_block_graph_html(p4_graph(), P4_BINDS)
    src = tmp_path / "src"
    src.mkdir()
    (src / "p01.html").write_text(out["html"], encoding="utf-8")
    scene = extract_deck(src, tmp_path / "work", scale=1)
    assert scene["status"] == "passed", scene["problems"]
    path = tmp_path / "work" / scene["metrics"]["scene_path"]
    deck = tmp_path / "deck.pptx"
    build_pptx(path, deck)
    prs = Presentation(str(deck))
    emu_px = prs.slide_width / 1280
    frames = [s for s in prs.slides[0].shapes if s.has_table]
    assert len(frames) == 1
    frame = frames[0]
    assert frame.height / emu_px >= 0.9 * 392
    widths = [col.width for col in frame.table.columns]
    assert len(widths) == 2 and widths[0] < widths[1]
    assert sum(r.height for r in frame.table.rows) / emu_px >= 0.9 * 392


# ---------------------------------------------------------------------------
# Compiler: P0 fixes
# ---------------------------------------------------------------------------

def _rgb(hex_color):
    return tuple(bytes.fromhex(hex_color[1:]))


def test_p7_single_item_stats_follow_accent_role():
    stats = [{"id": f"k{i}", "kind": "stat", "box": px(40 + i * 300, 160, 280, 150),
              "accent_role": "primary" if i == 3 else "accent", "props": {"direction": "column"}} for i in range(4)]
    g = _graph([TITLE, *stats])
    binds = {"t": {"title": "关键指标"}, **{f"k{i}": {"items": [{"label": f"指标{'甲乙丙丁'[i]}", "fact": f"F{i + 1}"}]}
                                         for i in range(4)}}
    facts = {f"F{i + 1}": {"value": v, "unit": "%"} for i, v in enumerate([12, 34, 56, 78])}
    out = compile_block_graph_html(g, binds, fact_values=facts)
    html = out["html"]
    assert out["fit_warnings"] == []
    colors, sizes = [], []
    for i in range(4):
        m = re.search(rf'<p data-ppt-block-id="k{i}"[^>]*data-ppt-role="kpi"[^>]*font-size:(\d+)px[^>]*'
                      rf'color:(#[0-9A-F]+)', html)
        assert m, i
        sizes.append(int(m.group(1)))
        colors.append(m.group(2))
    assert colors[:3] == ["#17191B"] * 3
    r, gch, bch = _rgb(colors[3])
    assert r > 150 and gch < 80 and bch < 80  # brand red (contrast-nudged), not charcoal
    assert len(set(sizes)) == 1  # align_group locks sibling KPI sizes
    assert len({out["slots"][f"k{i}"]["align_group"] for i in range(4)}) == 1


def test_multi_item_stat_emphasis_and_item_roles():
    g = _graph([TITLE, {"id": "s", "kind": "stat", "box": px(40, 160, 1200, 180), "accent_role": "primary",
                        "props": {"direction": "row", "emphasis_index": 1}}])
    items = [{"label": "营收", "fact": "F1"}, {"label": "利润", "fact": "F2"}, {"label": "客户", "fact": "F3"}]
    facts = {"F1": 42, "F2": 18, "F3": 7}
    html = compile_block_graph_html(g, {"t": {"title": "标题"}, "s": {"items": items}}, fact_values=facts)["html"]
    cols = re.findall(r'<p data-ppt-block-id="s"[^>]*data-ppt-role="kpi"[^>]*color:(#[0-9A-F]+)', html)
    assert len(cols) == 3 and cols[0] == cols[2] == "#17191B" and cols[1] != "#17191B"
    items[2] = {**items[2], "accent_role": "primary"}
    g["blocks"][1]["props"].pop("emphasis_index")
    html = compile_block_graph_html(g, {"t": {"title": "标题"}, "s": {"items": items}}, fact_values=facts)["html"]
    cols = re.findall(r'<p data-ppt-block-id="s"[^>]*data-ppt-role="kpi"[^>]*color:(#[0-9A-F]+)', html)
    assert _rgb(cols[2])[0] > 150 and _rgb(cols[2])[1] < 80


def _chart_graph(style=STYLE, **props):
    return _graph([TITLE, {"id": "ch", "kind": "chart", "box": px(40, 120, 1200, 460), "editable": "native_chart",
                           "props": {"chart_kind": "column_grouped", **props}}], style=style)


def _chart_binds(n_ser, n_cat=4):
    return {"t": {"title": "标题"}, "ch": {"categories": ["甲", "乙", "丙", "丁", "戊"][:n_cat], "series": [
        {"name": n, "values": [{"fact": f"F{s * n_cat + c + 1}"} for c in range(n_cat)]}
        for s, n in enumerate(["本周", "上周", "目标"][:n_ser])]}}


FACTS = {f"F{i + 1}": {"value": 10 + i, "unit": "%"} for i in range(15)}


def test_p5_single_series_chart_has_no_legend():
    p = _payload(compile_block_graph_html(_chart_graph(), _chart_binds(1), fact_values=FACTS)["html"])
    assert p["legend"] == "none" and len(p["series"]) == 1
    p = _payload(compile_block_graph_html(_chart_graph(legend="bottom"), _chart_binds(1), fact_values=FACTS)["html"])
    assert p["legend"] == "bottom"


def test_dense_labelled_column_chart_gets_consulting_defaults_automatically():
    p = _payload(compile_block_graph_html(_chart_graph(), _chart_binds(3), fact_values=FACTS)["html"])
    assert p["gridlines"] is False and p["value_axis"] is False and p["gap_width"] == 65
    assert p["legend"] == "right"
    p = _payload(compile_block_graph_html(_chart_graph(), _chart_binds(2), fact_values=FACTS)["html"])
    assert p["gap_width"] == 100
    p = _payload(compile_block_graph_html(_chart_graph(gridlines=True, value_axis=True, gap_width=150),
                                          _chart_binds(3), fact_values=FACTS)["html"])
    assert p["gridlines"] is True and p["value_axis"] is True and p["gap_width"] == 150  # explicit wins
    p = _payload(compile_block_graph_html(_chart_graph(chart_kind="line_series"), _chart_binds(3),
                                          fact_values=FACTS)["html"])
    assert p["gridlines"] is True and p["value_axis"] is True  # line charts keep their reading aids
    p = _payload(compile_block_graph_html(_chart_graph(), _chart_binds(1, 3), fact_values=FACTS)["html"])
    assert p["gridlines"] is True and p["gap_width"] == 120  # sparse 3x1 chart keeps the classic defaults


def test_dark_slide_gridlines_are_subtle():
    p = _payload(compile_block_graph_html(_chart_graph(DARK, gridlines=True), _chart_binds(3),
                                          fact_values=FACTS)["html"])
    r, g, b = _rgb(p["gridline_color"])
    assert max(r, g, b) < 0x50 and p["gridline_color"] != "#595B5B"


# ---------------------------------------------------------------------------
# Brief and budget audit
# ---------------------------------------------------------------------------

def brief_graph():
    return _graph([TITLE,
                   {"id": "b02", "kind": "table", "box": px(40, 120, 1200, 392), "props": {"rows": 3, "cols": 2}},
                   {"id": "card", "kind": "text", "box": px(40, 530, 600, 120), "frame": "hairline",
                    "props": {"variant": "prose"}},
                   {"id": "kpi", "kind": "stat", "box": px(680, 530, 280, 120), "props": {"direction": "column"}},
                   {"id": "foot", "kind": "text", "box": px(40, 668, 1200, 32), "props": {"variant": "footer"}}])


def test_format_slot_brief_lines():
    brief = format_slot_brief(brief_graph(), archetype_id="arch_x")
    assert brief["solver"] == SOLVER_VERSION and brief["archetype_id"] == "arch_x"
    assert set(brief["slots_by_id"]) == {"t", "b02", "card", "kpi", "foot"}
    line = next(ln for ln in brief["summary_lines"] if ln.startswith("b02 "))
    assert re.match(r"b02 \[table\] 3行×2列 \| cell=\d+px row_h=\d+px \(38:62\) \| 列1: \d+-\d+字, 列2: \d+-\d+字$",
                    line), line
    assert brief["text_brief"] == "\n".join(brief["summary_lines"]) and len(brief["summary_lines"]) == 5


def test_audit_bindings_budget_over_under_and_sparse():
    g = brief_graph()
    slots = solve_block_slots(g)
    hi = slots["card"]["budget"]["body_chars"][2]
    good = {"t": {"title": "标题"}, "card": {"heading": "要点", "body": "说" * slots["card"]["budget"]["body_chars"][1]},
            "foot": {"body": "源"}, "kpi": {"items": [{"label": "营", "fact": "F1"}]}}
    rep = audit_bindings_budget(g, good)
    assert rep["status"] == "passed" and rep["checked_blocks"] == 4
    assert rep["over_budget"] == [] and rep["under_budget"] == []  # sparse footer/stat/title never "under"
    long = {**good, "card": {"heading": "要点", "body": "长" * (hi * 2)}}
    rep = audit_bindings_budget(g, {"blocks": long})
    (issue,) = rep["over_budget"]
    assert rep["status"] == "failed" and issue["block_id"] == "card" and issue["field"] == "body"
    assert issue["delta"] < 0 and issue["units"] == hi * 2 and issue["max"] == hi and "shorten" in issue["hint"]
    short = {**good, "card": {"heading": "要点", "body": "短"}}
    rep = audit_bindings_budget(g, short)
    (issue,) = rep["under_budget"]
    assert rep["status"] == "warn" and issue["delta"] > 0 and "expand" in issue["hint"]
    rows = {"b02": {"columns": ["维度", "发现"], "rows": [["甲", "乙"], ["丙", "丁"]]}}
    rep = audit_bindings_budget(g, rows)
    assert rep["items_mismatch"][0]["field"] == "rows" and rep["items_mismatch"][0]["delta"] == 1


def test_table_cell_helpers_match_spec():
    assert slot_solver.table_cell_px(115, 3) == 22
    assert slot_solver.table_cell_px(42, 5) == 14
    assert slot_solver.table_cell_px(30, 8, "dense") == 13
    assert slot_solver.table_row_h(392, 47, 3) == 115
