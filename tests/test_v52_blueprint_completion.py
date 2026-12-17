"""Bound blueprint completion using small, generated references. No library or Office required."""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import agent_harness
from block_compiler import compile_block_graph_html
from blueprint_completion import complete_blueprint, complete_files


def box(x, y, w, h):
    return [x/800, y/450, w/800, h/450]


def block(bid, kind, rect, **props):
    return {"id": bid, "kind": kind, "box": box(*rect), "props": props}


def graph(*blocks):
    title = block("title", "text", (10, 408, 700, 36), variant="footer")
    title["required"] = False
    return {"schema": "memoppt.blueprint/2", "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "blocks": [*blocks, title], "relations": [],
            "style": {"tone": "light", "background": "#FFFFFF", "surface": "#F7F7F7", "primary": "#1E3A5F",
                      "accent": "#187752", "text": "#111827", "muted": "#4B5563", "accent_2": "#C2410C"}}


@pytest.fixture
def ref(tmp_path):
    def draw(paint=lambda d: None):
        img = Image.new("RGB", (800, 450), "white")
        paint(ImageDraw.Draw(img))
        dest = tmp_path / f"ref{len(list(tmp_path.glob('ref*.png')))}.png"
        img.save(dest)
        return dest
    return draw


def chart(names=("上周", "本周"), count=6, unit="%"):
    facts, series = {}, []
    for j, name in enumerate(names):
        values = []
        for i in range(count):
            fid = f"u{j}_{i}"
            values.append({"fact": fid})
            facts[fid] = {"value": 80 + i + j*(i-2), "unit": unit, "source": "fixture"}
        series.append({"name": name, "values": values})
    return {"categories": [f"X{i}" for i in range(count)], "series": series}, facts


def compile_result(result):
    doc = result["facts"]
    return compile_block_graph_html(result["blueprint"], result["bindings"], fact_values=doc.get("facts", doc))


def features(result):
    return [a["feature"] for a in result["report"]["applied"]]


def comparisons(draw):
    for i in range(6):
        y = 115 + 38*i
        for x in (515, 590):
            draw.rectangle((x, y, x+28, y+10), fill="black")


def test_delta_uses_named_periods_facts_and_category_keys_and_recalculates(ref):
    image = ref(comparisons)
    bp = graph(block("rates", "chart", (50, 50, 600, 320), chart_kind="bar_grouped", series_count=2))
    data, facts = chart(unit="")
    data["header"] = "通过率（%）"
    facts["u1_1"]["value"] = 80.1
    facts["Auto14"] = {"value": 10}
    inputs = bp, {"blocks": {"rates": data}}, {"facts": facts}
    snapshot = deepcopy(inputs)
    out = complete_blueprint(image, *inputs)
    assert inputs == snapshot and features(out) == ["delta_columns"]
    col = out["bindings"]["blocks"]["rates"]["delta_columns"][0]
    val = out["facts"]["facts"]
    assert "百分点" in col["header"] and val["Auto14"] == facts["Auto14"]
    assert [val[v["fact"]]["value"] for v in col["values"].values()] == [-2, -.9, 0, 1, 2, 3]
    fid = col["values"]["X4"]["fact"]
    assert val[fid]["derivation"]["inputs"] == ["u1_4", "u0_4"]
    assert out["report"]["needs_input"][0]["feature"] == "additional_delta"
    assert out["report"]["after"]["metrics"]["unaccounted_intra_count"] == 1
    args = out["blueprint"], out["bindings"], out["facts"]
    same = complete_blueprint(image, *args)
    assert features(same) == [] and all(same[k] == out[k] for k in ("blueprint", "bindings", "facts"))
    val["u1_4"]["value"] = 79
    again = complete_blueprint(image, *args)
    assert features(again) == ["refresh_delta"] and again["facts"]["facts"][fid]["value"] == -5
    assert val[fid]["value"] == 2


@pytest.mark.parametrize("problem", ["mixed_units", "unnamed", "duplicate_categories", "unknown_pair", "literal"])
def test_no_ambiguous_delta(ref, problem):
    d, f = chart()
    if problem == "mixed_units":
        f["u1_3"]["unit"] = "秒"
    elif problem == "unnamed":
        d["series"][1].pop("name")
    elif problem == "duplicate_categories":
        d["categories"][1] = "X0"
    elif problem == "unknown_pair":
        d["series"][1]["name"] = "另一组"
    else:
        d["series"][1]["values"][1] = 47
    bp = graph(block("plot", "chart", (50, 50, 600, 320), chart_kind="bar_grouped"))
    out = complete_blueprint(ref(comparisons), bp, {"plot": d}, f)
    assert not features(out) and out["facts"] == f and "delta_columns" not in out["bindings"]["plot"]
    assert out["report"]["status"] == "needs_input"


def test_manual_delta_and_explicit_opt_out_survive(ref):
    bp = graph(block("plot", "chart", (50, 50, 600, 320), chart_kind="bar_grouped", delta_cols=1))
    d, f = chart()
    d["delta_columns"] = [{"header": "对照", "values": dict(zip(d["categories"], d["series"][0]["values"]))}]
    result = complete_blueprint(ref(comparisons), bp, {"plot": d}, f)
    assert result["bindings"]["plot"] == d and result["facts"] == f and not features(result)


def test_combo_does_not_reorder_or_change_units(ref):
    def bars(draw):
        for i in range(6):
            x = 100 + i*85
            draw.rectangle((x, 200-i*8, x+16, 330), fill="#1546BA")
    image = ref(bars)
    bp = graph(block("q", "chart", (50, 50, 600, 320), chart_kind="line_series", data_labels=False))
    d, f = chart(("样本甲", "样本乙"))
    out = complete_blueprint(image, bp, {"q": d}, f)
    assert features(out) == ["combo_column_line"] and out["bindings"]["q"] == d and out["facts"] == f
    assert compile_result(out)["native_charts"][0]["type"] == "combo_column_line"
    f["u0_0"]["unit"] = "个"
    assert not features(complete_blueprint(image, bp, {"q": d}, f))


def test_periods_are_not_additive_even_with_equal_units(ref):
    def stacks(draw):
        for y in (105, 175, 245):
            draw.rectangle((90, y, 220, y+24), fill="#1546BA")
            draw.rectangle((221, y, 310, y+24), fill="#C2410C")
    image = ref(stacks)
    bp = graph(block("bars", "chart", (50, 50, 600, 320), chart_kind="bar_grouped"))
    d, f = chart(count=3, unit="件")
    d["stackable"] = True
    out = complete_blueprint(image, bp, {"bars": d}, f)
    assert not features(out) and out["facts"] == f
    assert {n["feature"] for n in out["report"]["needs_input"]} == {"bar_stacked", "target_line"}
    d["series"][0]["name"], d["series"][1]["name"] = "合格", "返修"
    d["target_line"] = {"value": {"fact": "goal"}, "label": "目标"}
    f["goal"] = {"value": 180, "unit": "件"}
    out = complete_blueprint(image, bp, {"bars": d}, f)
    assert features(out) == ["bar_stacked"]
    assert compile_result(out)["native_charts"][0]["target_line"]


def test_strips_move_existing_copy_only_and_respect_omissions(ref):
    image = ref(lambda d: d.rectangle((115, 200, 384, 219), fill="#DC2626"))
    card = block("why", "text", (100, 50, 300, 180), variant="prose", icon_kind="clock")
    card["frame"] = "accent_left"
    bp = graph(card)
    d = {"why": {"heading": "核对", "body": "同步最新清单，等待负责人复核。"}}
    out = complete_blueprint(image, bp, d)
    assert features(out) == ["bottom_strip"] and not out["report"]["fit_warnings"]
    assert out["bindings"]["why"]["bottom_strip"] == "等待负责人复核。"
    assert "批准" not in compile_result(out)["html"]
    d["why"]["body"] = "尚无结论"
    assert complete_blueprint(image, bp, d)["report"]["status"] == "needs_input"
    bp["omitted_elements"] = [{"id": "optout", "kind": "strip", "box": box(115, 200, 270, 20),
                               "status": "ignored", "importance": "decorative", "reason": "decorative"}]
    d["why"]["body"] = "核对表格，清点行数"
    out = complete_blueprint(image, bp, d)
    assert not features(out) and out["bindings"] == d


def test_flow_markers_preserve_gaps_and_do_not_guess_copy(ref):
    def flags(draw):
        for x in (320, 450, 580):
            draw.rectangle((x-10, 123, x+10, 144), fill="#DC2626")
    bp = graph(block("flow", "flow", (60, 110, 650, 160), steps=5))
    d = {"flow": {"steps": [{"label": label} for label in "甲乙丙丁戊"]}}
    out = complete_blueprint(ref(flags), bp, d)
    assert out["bindings"]["flow"]["alerts"] == [{"after_step": i} for i in (2, 3, 4)]
    assert out["blueprint"]["blocks"][0]["props"]["alert_color"] == "#DC2626"
    assert out["report"]["after"]["metrics"]["unaccounted_intra_count"] == 0


def test_snapshot_waits_for_real_history(ref):
    image = ref(lambda d: d.line([(70, 190), (130, 170), (180, 187), (215, 177), (310, 193)],
                                 fill="#1546BA", width=2))
    bp = graph(block("orders", "stat", (40, 80, 300, 140), count=1))
    it = {"label": "待检", "fact": "now"}
    d, f = {"orders": {"items": [it]}}, {"now": {"value": 8, "unit": "批"}}
    out = complete_blueprint(image, bp, d, f)
    assert out["report"]["status"] == "needs_input" and not features(out)
    assert out["bindings"] == d and out["facts"] == f
    it["sparkline"] = [{"fact": k} for k in ("a", "b", "now")]
    for k, v in [("a", 3), ("b", 6)]:
        f[k] = {"value": v, "unit": "批"}
    filled = complete_blueprint(image, bp, d, f)
    assert features(filled) == ["sparkline"] and not filled["report"]["needs_input"]
    assert set(compile_result(filled)["fact_ids"]) == {"a", "b", "now"}
    f["a"]["unit"] = "人"
    assert not features(complete_blueprint(image, bp, d, f))

def test_line_end_labels_avoid_collisions_and_require_reference_evidence(ref):
    def annotations(draw):
        for j in range(3):
            for x in range(470, 550, 12):
                draw.rectangle((x, 116+j*42, x+4, 125+j*42), fill="#1546BA")
    d, f = chart(("东部", "北部", "西部"))
    for j in range(3):
        f[f"u{j}_5"]["value"] = 18
    bp = graph(block("line", "chart", (50, 50, 600, 320), chart_kind="line_series", data_labels=False))
    assert not features(complete_blueprint(ref(), bp, {"line": d}, f))
    result = complete_blueprint(ref(annotations), bp, {"line": d}, f)
    assert features(result) == ["end_labels"]
    page = compile_result(result)["html"]
    ys = [int(v) for v in re.findall(r'part="end-label"[^>]+top:(\d+)px', page)]
    assert len(ys) == 3 and all(b-a >= 22 for a, b in zip(ys, ys[1:]))
    assert all(page.count(f'data-fact="u{i}_5"') == 1 for i in range(3))


def test_grouping_requires_reference_and_matching_series(ref):
    bp, d = [], {}
    def panels(draw):
        for x in (20, 280, 540):
            draw.rectangle((x, 70, x+230, 340), fill="#DFE6ED")
    for i, x in enumerate((20, 280, 540)):
        bp += [block(f"s{i}", "stat", (x, 70, 230, 95), count=1),
               block(f"c{i}", "chart", (x, 175, 230, 165), chart_kind="column_grouped")]
        d[f"c{i}"], f = chart(("前", "后"), count=1)
        d[f"s{i}"] = {"items": [{"label": "数量", "fact": "u0_0"}]}
    bp, image = graph(*bp), ref(panels)
    assert not features(complete_blueprint(ref(), bp, d, f))
    out = complete_blueprint(image, bp, d, f)
    assert features(out) == ["shared_legend_panels"]
    page = compile_result(out)["html"]
    assert page.count('part="legend-label"') == 2 and page.count("background:rgba(") == 3
    assert page.count('"legend":"none"') == 3
    out["bindings"]["c2"]["series"][0]["name"] = "另一种方案"
    assert 'part="legend-label"' not in compile_result(out)["html"]
    assert not features(complete_blueprint(image, bp, out["bindings"], f))


def test_numbered_flow_needs_a_matching_ordered_table(ref):
    def timeline(draw):
        draw.line((70, 128, 730, 128), fill="black", width=3)
        for x in (180, 400, 620):
            draw.rectangle((x, 65, x+9, 80), fill="black")
    bp = graph(block("timeline", "flow", (70, 50, 660, 152), steps=3),
               block("table", "table", (40, 232, 720, 145), rows=1, cols=4))
    d = {"timeline": {"steps": [{"label": x} for x in ("接单核对", "排程确认", "交班签收")]},
         "table": {"columns": ["岗位", "接单前", "排程确认", "交班时"], "rows": [["主管", "甲", "乙", "丙"]]}}
    image = ref(timeline)
    assert not features(complete_blueprint(ref(), bp, d))
    out = complete_blueprint(image, bp, d)
    assert features(out) == ["phase_labels"]
    steps = out["bindings"]["timeline"]["steps"]
    assert [st["phase"] for st in steps] == d["table"]["columns"][1:]
    assert [out["facts"]["facts"][st["ordinal"]["fact"]]["display"] for st in steps] == ["01", "02", "03"]
    assert out["blueprint"]["blocks"][0]["box"][0] == pytest.approx(.05)
    compiled = compile_result(out)
    assert 'part="phase-heading"' in compiled["html"]
    assert compiled["slots"]["timeline"]["grid"]["step_w_px"] == pytest.approx(288)
    d["table"]["columns"][1:3] = ["排程确认", "接单前"]
    assert not features(complete_blueprint(image, bp, d))


def test_table_divider_is_backed_by_a_vertical_rule(ref):
    bp = graph(block("table", "table", (30, 35, 330, 310), cols=2, rows=2),
               block("plot", "chart", (400, 35, 355, 310), chart_kind="column_grouped"))
    series, facts = chart(count=2)
    d = {"table": {"columns": ["列头", "项目"], "rows": [["X0", "上"], ["X1", "下"]]}, "plot": series}
    assert not features(complete_blueprint(ref(), bp, d, facts))
    rule = ref(lambda draw: draw.line((380, 40, 380, 345), fill="#333333", width=2))
    out = complete_blueprint(rule, bp, d, facts)
    assert features(out) == ["table_chart_divider"]
    assert 'part="divider"' in compile_result(out)["html"] and out["bindings"] == d


def test_hermes_cli_dry_run_and_non_overwrite(ref, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMOPPT_HOST", "hermes")
    image = ref(comparisons)
    data, facts = chart()
    params = {"image": str(image)}
    for name, obj in (("blueprint", graph(block("a", "chart", (50, 50, 600, 320), chart_kind="bar_grouped"))),
                      ("bindings", {"blocks": {"a": data}}), ("facts", facts)):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        params[name] = str(path)

    def run(action, parameters):
        return agent_harness._execute(json.dumps({"schema": agent_harness.SCHEMA, "action": action,
                                                 "parameters": parameters}))[1:]
    caps, status = run("capabilities", {})
    assert status == 0 and "complete-blueprint" in caps["metrics"]["actions"]
    result, status = run("complete-blueprint", params)
    assert status == 0 and result["metrics"]["out_dir"] is None
    dest = tmp_path / "新副本"
    params["out_dir"] = str(dest)
    written, status = run("complete-blueprint", params)
    assert status == 0 and written["metrics"]["schema"] == "memoppt.completion/1"
    html = (dest / "html/page.html").read_text(encoding="utf-8")
    assert "百分点" in html and 'data-ppt-auto-chart="1"' in html and (dest / "fact_lock.json").is_file()
    assert not list(tmp_path.rglob("*.sqlite"))
    error, status = run("complete-blueprint", params)
    assert status != 0 and "completion_output_exists" in str(error)
    assert (dest / "html/page.html").read_text(encoding="utf-8") == html
    with pytest.raises(ValueError, match="missing_facts"):
        complete_files(image, params["blueprint"], params["bindings"], out_dir=tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_prior_requires_identical_content_and_never_overrides_current(ref):
    image = ref(lambda d: d.rectangle((115, 200, 384, 219), fill="#DC2626"))
    bp = graph(block("card", "text", (100, 50, 300, 180), variant="prose"))
    d = {"card": {"heading": "试运行", "body": "复核进度"}}
    old = {"blocks": {"card": {**d["card"], "bottom_strip": "安排交接"}, "other": {"fact": "outdated"}}}
    out = complete_blueprint(image, bp, d, prior_bindings=old)
    assert out["report"]["applied"][0]["source"] == "prior_bindings.bottom_strip"
    assert out["bindings"] == {"card": old["blocks"]["card"]} and not out["facts"]["facts"]
    d["card"]["body"] = "如果进度正常，安排交付"
    stale = complete_blueprint(image, bp, d, prior_bindings=old)
    assert not features(stale) and stale["bindings"] == d
    assert stale["report"]["review"][0]["reason"] == "prior_content_mismatch"
    d["card"]["bottom_strip"] = "当前安排"
    assert complete_blueprint(image, bp, d, prior_bindings=old)["bindings"] == d


def test_prior_alerts_only_on_same_step_sequence(ref):
    def flags(draw):
        for x in (320, 450, 580):
            draw.rectangle((x-10, 123, x+10, 144), fill="#DC2626")
    image = ref(flags)
    bp = graph(block("line", "flow", (60, 110, 650, 160), steps=5))
    d = {"line": {"steps": [{"label": x} for x in "甲乙丙丁戊"]}}
    alerts = [{"after_step": i+1, "label": label} for i, label in enumerate("一二三")]
    prior = deepcopy(d)
    prior["line"]["alerts"] = alerts
    out = complete_blueprint(image, bp, d, prior_bindings=prior)
    assert out["bindings"]["line"]["alerts"] == alerts
    assert out["report"]["applied"][0]["source"] == "prior_bindings.alerts"
    d["line"]["steps"].reverse()
    out = complete_blueprint(image, bp, d, prior_bindings=prior)
    assert out["bindings"]["line"]["alerts"] == [{"after_step": i} for i in (2, 3, 4)]


def test_restore_category_count_only_when_facts_available(ref):
    def bars(draw):
        for i in range(6):
            y = 115+i*38
            draw.rectangle((120, y, 260+i*25, y+16), fill="#1546BA")
    bp = graph(block("plot", "chart", (50, 50, 600, 320), chart_kind="bar_grouped", count=5))
    image = ref(bars)
    d, f = chart(("A",), count=5)
    result = complete_blueprint(image, bp, {"plot": d}, f)
    assert not features(result) and result["report"]["needs_input"][0]["observed"] == 6
    d, f = chart(("A",), count=6)
    result = complete_blueprint(image, bp, {"plot": d}, f)
    assert features(result) == ["category_count"] and result["blueprint"]["blocks"][0]["props"]["count"] == 6
    assert result["facts"] == f


def test_table_counts_require_all_cells(ref):
    def grid(draw):
        for x in range(100, 501, 100):
            draw.line((x, 60, x, 310), fill="black", width=2)
        for y in range(60, 311, 50):
            draw.line((100, y, 500, y), fill="black", width=2)
    image = ref(grid)
    bp = graph(block("t", "table", (100, 60, 400, 247), rows=2, cols=3))
    d = {"t": {"columns": list("甲乙丙丁"), "rows": [list("子丑寅卯") for _ in range(4)]}}
    result = complete_blueprint(image, bp, d)
    assert features(result) == ["table_grid"] and result["bindings"] == d
    d["t"]["rows"][-1].pop()
    incomplete = complete_blueprint(image, bp, d)
    assert not features(incomplete) and incomplete["report"]["review"][0]["feature"] == "table_grid"


def test_unfit_candidate_is_rolled_back(ref):
    image = ref(lambda d: d.rectangle((115, 200, 384, 219), fill="#DC2626"))
    bp = graph(block("a", "text", (100, 50, 300, 180), variant="prose"))
    d = {"a": {"body": "留在正文，" + "需要很长篇幅的复核说明" * 20}}
    out = complete_blueprint(image, bp, d)
    assert not features(out) and out["bindings"] == d and not out["facts"]["facts"]
    assert "bottom_strip" not in out["blueprint"]["blocks"][0]["props"]
    assert out["report"]["review"][0]["feature"] == "bottom_strip"


def test_unit_needs_exact_label_and_reconciled_sum(ref):
    bp = graph(block("stat", "stat", (40, 10, 380, 92), count=1),
               block("plot", "chart", (40, 120, 650, 225), chart_kind="bar_grouped"))
    plot, facts = chart(unit="", count=3)
    plot["header"] = "各站未完件数"
    facts["total"] = {"value": 243, "unit": "件"}
    data = {"stat": {"items": [{"label": "未完件数", "fact": "total"}]}, "plot": plot}
    image = ref()
    out = complete_blueprint(image, bp, data, facts)
    assert features(out) == ["count_unit"] and out["facts"] == facts
    assert out["blueprint"]["blocks"][1]["props"]["number_format"] == '0"件"'
    facts["total"]["value"] = 199
    assert not features(complete_blueprint(image, bp, data, facts))
    facts["total"]["value"] = 243
    plot["header"] = "各站交付件数"
    assert not features(complete_blueprint(image, bp, data, facts))


def test_budget_matches_side_icon_and_takeaway_area():
    card = block("takeaway", "text", (70, 160, 240, 90), variant="prose", icon_kind="clock", bottom_strip=True)
    card["frame"] = "accent_left"
    data = {"takeaway": {"heading": "现场检查", "body": "开班前逐项核实设备情况，当班负责人填写交接记录。",
                         "bottom_strip": "确认当日安排"}}
    res = compile_block_graph_html(graph(card), data)
    assert res["slots"]["takeaway"]["grid"]["lines_max"] == 2
    assert not res["budget_audit"]["over_budget"] and not res["fit_warnings"]
    assert 'part="strip"' in res["html"] and 'part="icon"' in res["html"]
