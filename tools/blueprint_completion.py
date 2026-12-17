"""Conservative, file-only completion of a bound v2 blueprint against its reference.

Only geometry and colour are read from pixels. Text and numbers come from the host bindings and
fact dictionary. Candidates are compiled independently before they are accepted.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from block_compiler import compile_block_graph_html
from block_graph import validate_block_graph
from blueprint_audit import audit_blueprint
from image_inspect import border_background, connected_components, load_rgb_image


_PERIODS = (("本周", "上周"), ("本月", "上月"), ("本季", "上季"), ("本期", "上期"),
            ("今年", "去年"), ("当前", "上期"), ("实际", "目标"), ("实际", "计划"))


def _num(ref, facts):
    rec = facts.get(ref.get("fact")) if isinstance(ref, dict) else None
    value = rec.get("value") if isinstance(rec, dict) else rec
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _unit(ref, facts):
    rec = facts.get(ref.get("fact"))
    return str(rec.get("unit") or "").strip().replace("％", "%") if isinstance(rec, dict) else ""


def _chart_unit(data, facts):
    refs = [v for s in data["series"] for v in s.get("values", [])]
    if not refs or any(_num(v, facts) is None for v in refs):
        return None
    units = {_unit(v, facts) for v in refs}
    header = str(data.get("header", "")).replace("％", "%")
    if re.search(r"[（(]\s*%\s*[）)]", header):
        return "%" if units <= {"", "%"} else None
    return next(iter(units)) if len(units) == 1 else None


def _new_fact(facts, record):
    i = len(facts) + 1
    while f"Auto{i}" in facts:
        i += 1
    fid = f"Auto{i}"
    facts[fid] = record
    return {"fact": fid}


def _delta(data, facts):
    cats, series = data.get("categories", []), data.get("series", [])
    if (len(series) != 2 or not cats or not all(isinstance(c, str) and c.strip() for c in cats)
            or len(set(cats)) != len(cats) or any(len(s.get("values", [])) != len(cats) for s in series)):
        return
    by_name = {s.get("name"): s["values"] for s in series}
    pair = next((p for p in _PERIODS if set(p) == by_name.keys()), None)
    unit = _chart_unit(data, facts)
    if not pair or not unit:
        return
    current, prior = pair
    values = {}
    for category, a, b in zip(cats, by_name[current], by_name[prior]):
        result = Decimal(str(_num(a, facts))) - Decimal(str(_num(b, facts)))
        values[category] = _new_fact(facts, {
            "value": int(result) if result == int(result) else float(result),
            "unit": "", "source": f"{a['fact']} − {b['fact']}",
            "derivation": {"producer": "memoppt.completion/1", "operation": "subtract",
                           "inputs": [a["fact"], b["fact"]],
                           "unit": "百分点" if unit == "%" else unit},
        })
    head = {"本周": "周差", "本月": "月差", "本季": "季差"}.get(current, "差值")
    data["delta_columns"] = [{"header": f"{head}（{'百分点' if unit == '%' else unit}）", "values": values}]
    return {"operation": "subtract", "sources": [current, prior], "categories": len(cats), "unit": unit}


def _refresh_deltas(data, facts):
    """Refresh only our own outputs. A changed binding must still agree with the category keys."""
    for bid, d in data.items():
        if not isinstance(d, dict) or not d.get("delta_columns"):
            continue
        col = d["delta_columns"][0]
        values = col.get("values") if isinstance(col, dict) else None
        if not isinstance(values, dict):
            continue
        generated = {}
        for cat, v in values.items():
            fid = v.get("fact") if isinstance(v, dict) else None
            rec = facts.get(fid)
            if isinstance(rec, dict) and rec.get("derivation", {}).get("producer") == "memoppt.completion/1":
                generated[cat] = fid
        if not generated:
            continue
        copy, products = deepcopy(d), dict(facts)
        if not _delta(copy, products):
            raise ValueError(f"cannot_recalculate_delta:{bid}")
        computed = copy["delta_columns"][0]
        if set(computed["values"]) != set(values) or len(set(generated.values())) != len(generated):
            raise ValueError(f"delta_category_mismatch:{bid}")
        changed = []
        for cat, fid in generated.items():
            product = products[computed["values"][cat]["fact"]]
            if facts[fid]["derivation"]["unit"] != product["derivation"]["unit"]:
                raise ValueError(f"delta_unit_changed:{bid}")
            if facts[fid] != product:
                facts[fid] = product
                changed.append(fid)
        if changed:
            yield dict(feature="refresh_delta", block_id=bid, facts=changed)


def _markers(finding, block, data):
    """Project horizontal reference badges to unique 1-based gaps. Never guess the business labels."""
    boxes = finding.get("badge_boxes", [])
    steps = data.get("steps", [])
    if not boxes or not steps or data.get("lanes") or block["props"].get("direction", "row") != "row":
        return
    x, _, w, _ = block["box"]
    offsets = [(r[0] + r[2] / 2 - x) * len(steps) / w for r in boxes]
    gaps = [round(v) for v in offsets]
    if (any(abs(a - b) > .4 for a, b in zip(offsets, gaps)) or gaps != sorted(set(gaps))
            or min(gaps) < 1 or max(gaps) >= len(steps)):
        return
    return [{"after_step": i} for i in gaps]


def _line_annotations(p):
    """Look for small coloured glyph clusters on several rows inside the plot, excluding a bottom key."""
    h, w = p.shape[:2]
    ink = (np.ptp(p, axis=2) > 20) & (np.abs(p-border_background(p)).max(axis=2) > 60)
    rows = [y for x, y, a, b, _ in connected_components(ink)
            if .25*w < x and .12*h < y < .82*h and 3 <= a <= .06*w and 5 <= b <= .08*h]
    return len(rows) >= 8 and max(rows)-min(rows) >= .12*h


def _numbered_flow(p, count):
    """One horizontal connector with a group of short index marks above each node."""
    h, w = p.shape[:2]
    ink = np.abs(p-border_background(p)).max(axis=2) > 55
    marks = [int((x+a/2)*count/w) for x, y, a, b, _ in connected_components(ink)
             if y < .2*h and .04*h <= b <= .2*h and 3 <= a <= .14*w/count]
    return len(set(marks)) == count and ink.mean(axis=1).max() >= .5


def _stacked_bands(p):
    """Repeated adjacent solid fills are evidence to request additivity, never permission to sum."""
    h, w = p.shape[:2]
    hits = []
    for y in range(h // 5, h, 3):
        row = p[y]
        cuts = np.flatnonzero(np.max(np.abs(np.diff(row, axis=0)), axis=1) > 18) + 1
        edges = [0, *cuts, w]
        spans = [(a, b, row[(a+b)//2]) for a, b in zip(edges, edges[1:]) if b-a >= .045*w]
        if any(0 <= b[0]-a[1] <= 6 and np.ptp(a[2]) >= 40 and np.ptp(b[2]) >= 40
               and np.max(abs(a[2]-b[2])) > 55 for a, b in zip(spans, spans[1:])):
            hits.append(y)
    return len(hits) >= 5 and sum(b-a > 6 for a, b in zip(hits, hits[1:])) >= 1


def _group(graph, members, **props):
    name = f"group{len(graph['blocks']) + 1}"
    while any(b["id"] == name for b in graph["blocks"]):
        name += "_"
    x, y = (min(b["box"][i] for b in members) for i in (0, 1))
    w, h = (max(b["box"][i]+b["box"][i+2] for b in members) - v for i, v in enumerate((x, y)))
    for member in members:
        member["parent"] = name
    graph["blocks"].append({"id": name, "kind": "group", "box": [round(v, 6) for v in (x, y, w, h)],
                            "editable": "native_shape", "frame": "tint" if props.get("translucent") else "none",
                            "props": props})


def _table_phases(steps, table):
    cols = table.get("columns", [])[1:]
    if (len(steps) < 2 or len(cols) != len(steps) or not all(isinstance(c, str) and len(c) >= 2 for c in cols)
            or len({c[:2] for c in cols}) != len(cols)):
        return
    if all(isinstance(s, dict) and str(s.get("label", "")).startswith(c[:2])
           and "phase" not in s and "ordinal" not in s for s, c in zip(steps, cols)):
        return cols


class _Completion:
    def __init__(self, image, blueprint, bindings, facts, prior_bindings=None):
        self.graph = validate_block_graph(deepcopy(blueprint))
        self.bindings = deepcopy(bindings)
        self.data = self.bindings.get("blocks", self.bindings)
        prior = prior_bindings if prior_bindings is not None else {}
        self.prior = prior.get("blocks", prior)
        if not isinstance(self.data, dict) or not isinstance(self.prior, dict):
            raise ValueError("invalid_block_bindings")
        self.doc = deepcopy(facts) if facts is not None else {"facts": {}}
        self.facts = self.doc.get("facts", self.doc)
        if not isinstance(self.facts, dict):
            raise ValueError("expected_fact_dictionary")
        self.before = audit_blueprint(image, self.graph)
        self.applied, self.needs, self.review = [], [], []
        self.applied.extend(_refresh_deltas(self.data, self.facts))
        self.current = self.compile()
        missing = sorted(set(self.current["fact_ids"]) - self.facts.keys())
        if missing:
            raise ValueError("missing_facts:" + ",".join(missing))
        self.pixels = np.asarray(load_rgb_image(image)[0], dtype=np.int16)

    def compile(self):
        return compile_block_graph_html(self.graph, self.bindings, fact_values=self.facts,
                                        page_id=self.bindings.get("page_id", "p01"))

    def apply(self, feature, bid, mutate, **detail):
        # Work on a copy of the complete triple so a failed candidate cannot leave orphan facts.
        saved = self.graph, self.bindings, self.doc
        self.graph, self.bindings, self.doc = deepcopy(saved)
        self.data, self.facts = self.bindings.get("blocks", self.bindings), self.doc.get("facts", self.doc)
        try:
            b = next(b for b in self.graph["blocks"] if b["id"] == bid)
            mutate(b, self.data.get(bid, {}))
            compiled = self.compile()
            new_warnings = sorted(set(compiled["fit_warnings"]) - set(self.current["fit_warnings"]))
            if new_warnings:
                raise ValueError(",".join(new_warnings))
        except ValueError as exc:
            self.graph, self.bindings, self.doc = saved
            self.data, self.facts = self.bindings.get("blocks", self.bindings), self.doc.get("facts", self.doc)
            self.review.append(dict(feature=feature, block_id=bid, reason=str(exc)))
            return False
        self.current = compiled
        self.applied.append(dict(feature=feature, block_id=bid, **detail))
        return True

    def crop(self, box):
        x, y, w, h = box
        height, width = self.pixels.shape[:2]
        return self.pixels[round(y*height):round((y+h)*height), round(x*width):round((x+w)*width)]

    def need(self, bid, feature, field, reason, **detail):
        self.needs.append(dict(block_id=bid, feature=feature, field=f"blocks.{bid}.{field}",
                               reason=reason, **detail))

    def supplied(self, bid, key):
        """A matching ID alone cannot transfer a decision. Require the entire bound block to match."""
        current, prior = self.data[bid], self.prior.get(bid)
        if key in current:
            return current[key], "bindings." + key
        if isinstance(prior, dict) and key in prior:
            if current and current == {k: v for k, v in prior.items() if k != key}:
                return deepcopy(prior[key]), "prior_bindings." + key
            self.review.append(dict(block_id=bid, feature=key, reason="prior_content_mismatch"))
        return None, None

    def detected(self, item):
        bid, kind = item["block_id"], item["detector"]
        block = next(b for b in self.graph["blocks"] if b["id"] == bid)
        props, data = block["props"], self.data.get(bid)
        if not isinstance(data, dict):
            return
        evidence = {"finding": item["id"]}
        if kind == "card_bottom_strip_and_bands" and item["severity"] == "high":
            if "bottom_strip" in props:
                return
            parts = re.split(r"[，；]", data["body"]) if isinstance(data.get("body"), str) else []
            supplied, source = self.supplied(bid, "bottom_strip")
            if source and (not isinstance(supplied, str) or not supplied.strip()):
                self.need(bid, "bottom_strip", "bottom_strip", "需要非空底栏文案")
                return
            if not source and (len(parts) != 2 or not all(p.strip() for p in parts)
                               or re.match(r"^(如果|若|除非|仅当|如未|一旦|只有|当)", parts[0].strip())):
                self.need(bid, "bottom_strip", "bottom_strip", "需要正文结论或已确认的行动文案")
                return
            def strip(b, d):
                if source:
                    d["bottom_strip"] = supplied
                else:
                    d["body"], d["bottom_strip"] = parts
                b["props"]["bottom_strip"] = True
                b["props"].setdefault("valign", "center")
            self.apply("bottom_strip", bid, strip, source=source or "body.last_clause", **evidence)
        elif kind == "chart_adjacent_delta_columns":
            if "delta_cols" in props or "delta_columns" in data:
                if len(data.get("delta_columns") or []) < item.get("columns", 1):
                    self.need(bid, "additional_delta", "delta_columns", "其他差值列需要独立基准")
                return
            info = _delta(deepcopy(data), dict(self.facts))
            if not info:
                self.need(bid, "delta_columns", "delta_columns", "需要成对、同单位的事实或按分类绑定的差值列")
                return
            def delta(b, d):
                _delta(d, self.facts)
                b["props"]["delta_cols"] = 1
                if info["unit"] == "%":
                    b["props"].setdefault("number_format", '0"%"')
            if self.apply("delta_columns", bid, delta, **info, **evidence) and item.get("columns", 1) > 1:
                self.need(bid, "additional_delta", "delta_columns", "只存在一组可比数据，其他差值列需要独立基准")
        elif kind == "line_chart_has_bars":
            series = data.get("series", [])
            if (len(series) != 2 or item["count"] != len(data.get("categories", []))
                    or not all(s.get("name") for s in series) or not _chart_unit(data, self.facts)
                    or "line_series_count" in props):
                self.need(bid, "combo_column_line", "series", "需明确柱、线系列及同口径分类")
                return
            def combo(b, d):
                b["props"].update(chart_kind="combo_column_line", line_series_count=1)
                if _chart_unit(d, self.facts) == "%":
                    b["props"].setdefault("number_format", '0"%"')
            self.apply("combo_column_line", bid, combo, columns=[0], lines=[1], **evidence)
        elif kind == "flow_alert_markers":
            if "alert_markers" in props:
                return
            alerts, source = self.supplied(bid, "alerts")
            if source is None:
                alerts = _markers(item, block, data)
            if (not isinstance(alerts, list) or len(alerts) != item["count"]
                    or not all(isinstance(a, dict) and type(a.get("after_step")) is int
                               and 0 < a["after_step"] < len(data.get("steps", [])) for a in alerts)
                    or len({a["after_step"] for a in alerts}) != len(alerts)):
                self.need(bid, "alert_markers", "alerts", "需要每个断点前的步骤序号 after_step")
                return
            def markers(b, d):
                d["alerts"] = alerts
                b["props"]["alert_markers"] = True
                if "alert_role" not in props and "alert_color" not in props and item.get("badge_boxes"):
                    samples = np.vstack([self.crop(r).reshape(-1, 3) for r in item["badge_boxes"]])
                    reds = samples[samples[:, 0] - samples[:, 1:].max(axis=1) >= 45]
                    if len(reds):
                        b["props"]["alert_color"] = "#" + "".join(f"{round(v):02X}" for v in np.median(reds, axis=0))
            self.apply("alert_markers", bid, markers, source=source or "reference_geometry",
                       gaps=[a["after_step"] for a in alerts], **evidence)
        elif kind == "stat_mini_sparkline" and "sparkline" not in props:
            items = data.get("items", [])
            def valid_history(it):
                vals = it.get("sparkline", [])
                if not isinstance(vals, list) or len(vals) < 3:
                    return False
                return (all(type(v) in (int, float) and math.isfinite(v) for v in vals)
                        or all(_num(v, self.facts) is not None and _unit(v, self.facts) == _unit(it, self.facts)
                               for v in vals))
            if not items or not all(valid_history(it) for it in items):
                self.need(bid, "sparkline", "items[].sparkline", "按时间从早到晚提供至少三个同口径观测值",
                          current_facts=[it.get("fact") for it in items])
                return
            self.apply("sparkline", bid, lambda b, d: b["props"].update(sparkline=True), **evidence)
        elif kind == "chart_bar_count_mismatch":
            count = item["observed_count"]
            if (len(data.get("categories", [])) == count and data.get("series")
                    and all(len(s.get("values", [])) == count for s in data["series"])
                    and _chart_unit(data, self.facts) is not None):
                self.apply("category_count", bid, lambda b, d: b["props"].update(count=count),
                           count=count, **evidence)
            else:
                self.need(bid, "category_count", "categories", "核对类别和各系列数值，不按参考图数量补造",
                          observed=count, declared=item["declared_count"])
        elif kind == "table_grid_count_mismatch":
            grid = item["observed_grid"]
            if (len(data.get("columns", [])) == grid["cols"] and len(data.get("rows", [])) == grid["rows"]
                    and all(len(r) == grid["cols"] for r in data["rows"])):
                self.apply("table_grid", bid, lambda b, d: b["props"].update(grid), **grid, **evidence)
            else:
                self.review.append(dict(block_id=bid, feature="table_grid", reason="verify_bound_rows_and_columns",
                                        observed=grid, declared=item["declared_grid"], **evidence))

    def charts(self):
        for b in list(self.graph["blocks"]):
            if b["kind"] != "chart":
                continue
            bid, p = b["id"], b["props"]
            d = self.data.get(bid)
            if not isinstance(d, dict):
                continue
            series = d.get("series", [])
            if (p.get("chart_kind") == "bar_grouped" and "number_format" not in p
                    and series and d.get("header") and _chart_unit(d, self.facts) == ""):
                self.count_unit(bid, d)
            if (p.get("chart_kind") == "line_series" and len(series) >= 3 and not p.get("data_labels", True)
                    and p.get("value_axis", True) and "end_labels" not in p and "legend" not in p
                    and len({s.get("name") for s in series if s.get("name")}) == len(series)
                    and _chart_unit(d, self.facts) is not None and _line_annotations(self.crop(b["box"]))):
                self.apply("end_labels", bid, lambda b, d: b["props"].update(end_labels=True),
                           source="series.last", count=len(series))
            if (p.get("chart_kind") != "bar_grouped" or len(series) < 2 or "delta_cols" in p
                    or not _stacked_bands(self.crop(b["box"]))):
                continue
            names = {s.get("name") for s in series}
            if (d.get("stackable") is True and not any(set(pair) <= names for pair in _PERIODS)
                    and _chart_unit(d, self.facts)):
                self.apply("bar_stacked", bid, lambda b, d: b["props"].update(chart_kind="bar_stacked"),
                           source="bindings.stackable")
            else:
                self.need(bid, "bar_stacked", "series", "需要同一期间、可相加的分项并明确 stackable，跨期值保持分组")
            if not d.get("target_line"):
                self.need(bid, "target_line", "target_line.value", "如需目标线，请绑定同口径的目标事实")

    def count_unit(self, bid, data):
        """An exact metric name and a reconciled total identify an otherwise unitless count series."""
        series = [[_num(v, self.facts) for v in s["values"]] for s in data["series"]]
        if not all(row and all(type(n) is int and n >= 0 for n in row) for row in series):
            return
        totals = [sum(row) for row in series]
        matches = []
        for b in self.graph["blocks"]:
            if b["kind"] != "stat":
                continue
            for it in self.data.get(b["id"], {}).get("items", []):
                if not isinstance(it, dict):
                    continue
                label, value, unit = it.get("label"), _num(it, self.facts), _unit(it, self.facts)
                if (isinstance(label, str) and len(label) >= 3 and str(data["header"]).endswith(label)
                        and value and totals.count(value) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{1,4}", unit)):
                    matches.append((it["fact"], unit, totals.index(value)))
        if len(matches) == 1:
            fid, unit, index = matches[0]
            self.apply("count_unit", bid, lambda b, d: b["props"].update(number_format=f'0"{unit}"'),
                       source=fid, series=index, unit=unit)

    def flow_span(self, block, table_x, table_w):
        """Retain flanking caption and arrow space when both extend beyond a numbered flow."""
        x, y, width, height = block["box"]
        sides = [item["box"] for item in self.before["findings"]
                 if item["scope"] == "outer" and not item.get("accounted_by")
                 and y + .12*height < item["box"][1] + item["box"][3]/2 < y + .72*height]
        left = [l for l, _, w, h in sides if .015 <= l < table_x and 0 <= x - l - w < .05]
        right = [l+w for l, _, w, h in sides if 0 <= l-x-width < .035 and table_x + table_w < l+w <= .985]
        if len(left) == len(right) == 1 and abs(left[0]+right[0]-1) < .035:
            return left[0], round(right[0]-left[0], 6)
        return table_x, table_w

    def flow_table(self):
        tables = [b for b in self.graph["blocks"] if b["kind"] == "table"]
        if len(tables) != 1:
            return
        table = tables[0]
        tid, (x, y, w, _) = table["id"], table["box"]
        for b in self.graph["blocks"]:
            bid, p = b["id"], b["props"]
            if (b["kind"] != "flow" or b.get("parent") or table.get("parent")
                    or p.get("direction", "row") != "row" or "phase_labels" in p or p.get("alert_markers")
                    or b["box"][1]+b["box"][3] > y or set(table["props"]) & {"col_weights", "col_ratios"}):
                continue
            steps = self.data.get(bid, {}).get("steps", [])
            phases = _table_phases(steps, self.data.get(tid, {}))
            if not phases or not _numbered_flow(self.crop(b["box"]), len(steps)):
                continue
            count = len(steps) + 1
            left, width = self.flow_span(b, x, w)
            def add_phases(flow, data):
                for i, (st, label) in enumerate(zip(data["steps"], phases), 1):
                    st["phase"] = label
                    st["ordinal"] = _new_fact(self.facts, {"value": i, "display": f"{i:02d}", "unit": "",
                                                          "source": f"{bid}.steps[{i-1}]"})
                flow["props"]["phase_labels"] = True
                flow["box"][0], flow["box"][2] = left, width
                data.setdefault("phase_heading", "流程步骤")
                target = next(t for t in self.graph["blocks"] if t["id"] == tid)
                target["box"][0], target["box"][2] = left, width
                target["props"]["col_ratios"] = [1/count] * count
                target["props"].setdefault("align", "center")
            self.apply("phase_labels", bid, add_phases, source=f"{tid}.columns[1:]", count=count-1)
            return

    def panels(self):
        charts = sorted((b for b in self.graph["blocks"] if b["kind"] == "chart"), key=lambda c: c["box"][0])
        stats = [b for b in self.graph["blocks"] if b["kind"] == "stat"]
        if len(charts) != len(stats) or len(charts) < 3 or len(charts) % 2 == 0:
            return
        if any(b.get("parent") or b["frame"] != "none" or b.get("overlay_of") for b in charts + stats):
            return
        pairs, signatures = [], []
        for chart in charts:
            x, y, w, h = chart["box"]
            if (chart["props"].get("chart_kind") != "column_grouped"
                    or set(chart["props"]) & {"legend", "shared_legend"}
                    or any(abs(chart["box"][i]-charts[0]["box"][i]) > .01 for i in (1, 2, 3))):
                return
            candidates = [s for s in stats if abs(s["box"][0]-x) < .01 and abs(s["box"][2]-w) < .01
                          and 0 <= y - s["box"][1] - s["box"][3] < .06]
            if len(candidates) != 1:
                return
            # A sustained vertical change near both panel edges, as opposed to a short bar or label.
            top = candidates[0]["box"][1]
            for edge in (x, x+w):
                region = self.crop([max(0, edge-.03), top, .06, y+h-top])
                if (region.shape[1] < 8 or
                        np.median(np.abs(region[:, 6:] - region[:, :-6]).max(axis=2), axis=0).max() < 12):
                    return
            data = self.data.get(chart["id"], {})
            series = data.get("series", [])
            if (len(series) < 2 or len(data.get("categories", [])) != 1
                    or len({s.get("name") for s in series if s.get("name")}) != len(series)):
                return
            signatures.append(([(s["name"], s.get("color")) for s in series], _chart_unit(data, self.facts)))
            pairs.append((candidates[0]["id"], chart["id"]))
        if signatures[0][1] is None or any(sig != signatures[0] for sig in signatures):
            return
        def shared(b, d):
            for stat_id, chart_id in pairs:
                members = [k for k in self.graph["blocks"] if k["id"] in (stat_id, chart_id)]
                _group(self.graph, members, combinator="stack", translucent=True)
                next(k for k in members if k["id"] == stat_id)["props"].setdefault("align", "center")
                next(k for k in members if k["id"] == chart_id)["props"]["shared_legend"] = True
        self.apply("shared_legend_panels", charts[len(charts)//2]["id"], shared, source="matching_series", pairs=pairs)

    def divider(self):
        leaves = [b for b in self.graph["blocks"] if b["kind"] in ("chart", "table")]
        if len(leaves) != 2 or any(b.get("parent") or b.get("overlay_of") for b in leaves):
            return
        table, chart = sorted(leaves, key=lambda b: b["box"][0])
        if table["kind"] != "table" or chart["kind"] != "chart":
            return
        categories = self.data.get(chart["id"], {}).get("categories", [])
        rows = self.data.get(table["id"], {}).get("rows", [])
        if not categories or [r[0] for r in rows if r] != categories:
            return
        x, y, w, h = table["box"]
        gap = chart["box"][0] - x - w
        if not .01 < gap < .12 or abs(chart["box"][1]-y) > .01 or abs(chart["box"][3]-h) > .01:
            return
        band = self.crop([x+w, y, gap, h]).astype(float)
        if band.shape[1] < 7:
            return
        contrast = np.abs(band[:, 2:-2] - (band[:, 4:]+band[:, :-4])/2).max(axis=2)
        if not np.any((contrast > 25).mean(axis=0) > .65):
            return
        def split(b, d):
            other = next(k for k in self.graph["blocks"] if k["id"] == chart["id"])
            _group(self.graph, [b, other], combinator="split", divider="line")
        self.apply("table_chart_divider", table["id"], split, source="reference_vertical_rule", peer=chart["id"])


def complete_blueprint(image: str | Path, blueprint: dict[str, Any], bindings: dict[str, Any],
                       facts: dict[str, Any] | None = None, *,
                       prior_bindings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a new blueprint, bindings, facts and audit report. Never open a library or change the input."""
    if not isinstance(bindings, dict) or any(v is not None and not isinstance(v, dict) for v in (facts, prior_bindings)):
        raise ValueError("invalid_completion_input")
    work = _Completion(image, blueprint, bindings, facts, prior_bindings)
    for item in work.before["findings"]:
        if item["scope"] == "intra" and not item.get("accounted_by"):
            work.detected(item)
    work.charts()
    work.flow_table()
    work.panels()
    work.divider()
    graph = validate_block_graph(work.graph)
    after = audit_blueprint(image, graph)
    status = "needs_input" if work.needs else (
        "needs_review" if work.review or work.current["fit_warnings"] else after["completeness_status"])
    report = dict(schema="memoppt.completion/1", status=status, applied=work.applied, needs_input=work.needs,
                  review=work.review, before=work.before, after=after,
                  fit_warnings=work.current["fit_warnings"], budget_audit=work.current["budget_audit"])
    return dict(blueprint=graph, bindings=work.bindings, facts=work.doc, report=report)


def complete_files(image, blueprint, bindings, facts=None, out_dir=None, *, prior_bindings=None):
    from html_fact_inject import inject_html_dir

    def read(path):
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    result = complete_blueprint(image, read(blueprint), read(bindings), read(facts) if facts else None,
                                prior_bindings=read(prior_bindings) if prior_bindings else None)
    output = Path(out_dir) if out_dir else None
    if output:
        if output.exists():
            raise FileExistsError(f"completion_output_exists:{output}")
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as temp:
            dest = Path(temp) / "completed"
            dest.mkdir()
            for name, obj in result.items():
                with (dest / f"{name}.json").open("x", encoding="utf-8") as stream:
                    json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
            values = result["facts"].get("facts", result["facts"])
            compiled = compile_block_graph_html(result["blueprint"], result["bindings"], fact_values=values,
                                                page_id=result["bindings"].get("page_id", "p01"))
            source = dest / "page.html"
            source.write_text(compiled["html"], encoding="utf-8")
            injected = inject_html_dir(source, dest, facts_path=dest / "facts.json")
            if injected["status"] != "passed":
                raise ValueError("completion_injection_failed:" + str(injected["problems"]))
            dest.rename(output)
    return {**result["report"], "out_dir": str(output) if output else None}
