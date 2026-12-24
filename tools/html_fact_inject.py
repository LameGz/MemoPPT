#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-hallucination fact & verified-asset injector for LLM-authored HTML+SVG slides (v3.6 P2/P3).

Allows the primary LLM HTML+SVG authoring engine to enjoy the exact same
zero-number-hallucination and asset-provenance guarantees as adaptive_render:
  - `<span data-fact="F12"></span>` (or any element with `data-fact="F12"`) is
    populated deterministically from `facts.json` (formatted display+unit, or
    raw value when `data-fact-mode="raw"`, or value+unit split into
    `<span class="num">...</span><span class="unit">...</span>` when
    `data-fact-mode="split"`!).
  - `<script type="application/json">` chart blocks inside `[data-ppt="chart"]`
    resolve `{"fact": "F12"}` into real floats and forbid ungrounded literal
    chart values when `--facts` is active (and safely escape `</script>`).
  - `<img data-asset-slot="p03">` (or `src="{{asset:p03}}"`) binds verified
    snapshot paths from `hermes_ppt resolve` / `selections.json`.
  - Auto-emits `fact_lock.json` whenever `--facts` is supplied so downstream
    `deck_lint.py` catches any stray hand-typed numbers anywhere on the slide.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import html
from html.parser import HTMLParser
import json
import re
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)

_CHART_SCRIPT_RE = re.compile(
    r'(<script\b[^>]*\stype\s*=\s*["\']application/json["\'][^>]*>)(.*?)(</script\s*>)',
    re.DOTALL | re.IGNORECASE,
)


class _SlotParser(HTMLParser):
    """Edit only slot spans. Re-serializing the whole HTML can damage SVG attributes."""

    def __init__(self, text, name, facts, assets, used, errors, *, strict_assets=False):
        super().__init__()
        self.lines = [0] + [m.end() for m in re.finditer("\n", text)]
        self.name, self.facts, self.assets = name, facts, assets
        self.used, self.errors = used, errors
        self.strict_assets = bool(strict_assets)
        self.changes = []
        self.fact_count = self.asset_count = 0
        self.slide_root = self.body_root = None
        self.page_ids = []
        self.active = None
        self.depth = 0

    def _source_offset(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        start = self._source_offset()
        end = start + len(self.get_starttag_text())
        if "data-ppt-slide" in attr and self.slide_root is None:
            self.slide_root = end
        if tag == "body":
            self.body_root = end
        if tag == "meta" and attr.get("name") == "ppt-page-id":
            self.page_ids.append(attr.get("content"))
        if self.active:
            if "data-fact" in attr or "data-asset-slot" in attr:
                self.errors.append(f"{self.name}: nested slot inside data-fact")
            if tag == self.active[0]:
                self.depth += 1
            return
        if tag == "p" and attr.get("data-asset-credit"):
            info = self.assets.get(attr["data-asset-credit"]) or {}
            credit = info.get("credit")
            if credit:
                self.changes.append((end, end, html.escape(str(credit))))
            return
        if "data-fact" in attr:
            fid = (attr["data-fact"] or "").strip()
            if fid not in self.facts:
                self.errors.append(f"{self.name}: unknown data-fact={fid!r}")
                return
            mode = (attr.get("data-fact-mode") or "display").strip().lower()
            self.active = tag, end, _format_fact(fid, self.facts[fid], mode, self.used)
            self.depth = 1
        elif tag == "img":
            slot = (attr.get("data-asset-slot") or "").strip()
            if not slot:
                return
            if slot not in self.assets:
                if self.strict_assets:
                    self.errors.append(f"{self.name}: unbound data-asset-slot={slot!r}")
                return
            info = self.assets[slot]
            path = str(info["path"])
            attr["src"] = path if path.startswith(("file://", "data:")) else Path(path).resolve().as_uri()
            attr["data-asset-id"] = info["id"]
            fit = info.get("fit_mode")
            focal = info.get("focal")
            if fit in ("contain", "cover") or (isinstance(focal, list) and len(focal) == 2):
                style = str(attr.get("style") or "")
                decls = [d.strip() for d in style.split(";") if d.strip()]
                if fit in ("contain", "cover"):
                    decls = [d for d in decls if not d.lower().startswith("object-fit:")]
                    decls.append(f"object-fit:{fit}")
                if isinstance(focal, list) and len(focal) == 2:
                    decls = [d for d in decls if not d.lower().startswith("object-position:")]
                    decls.append(f"object-position:{round(float(focal[0]) * 100, 1)}% {round(float(focal[1]) * 100, 1)}%")
                attr["style"] = ";".join(decls)
            attr.pop("srcset", None)
            markup = " ".join(k if v is None else f'{k}="{html.escape(v, quote=True)}"' for k, v in attr.items())
            self.changes.append((start, end, f"<img {markup} />"))
            self.asset_count += 1

    def handle_startendtag(self, tag, attrs):
        if "data-fact" in dict(attrs):
            self.errors.append(f"{self.name}: data-fact requires a closing tag")
        elif tag in ("img", "meta"):
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.active and tag == self.active[0]:
            self.depth -= 1
            if not self.depth:
                _, start, value = self.active
                self.changes.append((start, self._source_offset(), value))
                self.fact_count += 1
                self.active = None

    def inject(self, text, instructor_notes=None):
        self.feed(text)
        self.close()
        if instructor_notes is not None:
            page_id = self.page_ids[0] if len(self.page_ids) == 1 else None
            notes = instructor_notes.get(page_id)
            if not notes:
                self.errors.append(f"{self.name}: missing training notes or page identity")
            else:
                offset = self.slide_root or self.body_root or len(text)
                aside = f'<aside data-ppt="notes" hidden style="display:none">{html.escape(notes)}</aside>'
                self.changes.append((offset, offset, aside))
                self.changes.sort(key=lambda c: c[0])
        if self.active:
            self.errors.append(f"{self.name}: unclosed data-fact element")
        for start, end, replacement in reversed(self.changes):
            text = text[:start] + replacement + text[end:]
        return text


def _normalize_facts(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        if "facts" in raw:
            return _normalize_facts(raw["facts"])
        return dict(raw)
    if isinstance(raw, list):
        return {str(it["id"]): it for it in raw if isinstance(it, dict) and it.get("id")}
    return {}


def _format_fact(fid: str, rec: Any, mode: str, used: set[str]) -> str:
    if isinstance(rec, dict):
        disp_raw = rec.get("display")
        val_raw = rec.get("value")
        unit = str(rec.get("unit") or "")
        val_str = "" if val_raw is None else str(val_raw).strip()
        if val_str != "":
            used.add(val_str)
        if disp_raw is not None and str(disp_raw) != "":
            full_text = str(disp_raw)
        elif val_str != "":
            full_text = f"{val_str}{unit}" if (unit and not val_str.endswith(unit)) else val_str
        else:
            full_text = ""
        if full_text:
            used.add(full_text)
        if mode == "raw":
            return html.escape(val_str, quote=True)
        if mode == "unit":
            return html.escape(unit, quote=True)
        if mode == "split" and unit and val_str != "":
            return f'<span class="fact-num">{html.escape(val_str, quote=True)}</span><span class="fact-unit">{html.escape(unit, quote=True)}</span>'
        return html.escape(full_text, quote=True)
    txt = "" if rec is None else str(rec)
    if txt:
        used.add(txt)
    return html.escape(txt, quote=True)


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")


_CHART_CONTAINER_OPEN_RE = re.compile(
    r'<(?P<tag>[a-zA-Z][a-zA-Z0-9_-]*)(?P<attrs>[^>]*\sdata-ppt\s*=\s*["\']chart["\'][^>]*)>',
    re.IGNORECASE,
)
_AUTO_SVG_RE = re.compile(
    r'<svg\b[^>]*\bdata-ppt-auto-chart=["\']1["\'][^>]*>.*?</svg>',
    re.DOTALL | re.IGNORECASE,
)
_HTML_COMMENT_RE = re.compile(r'<!--.*?-->', re.DOTALL)
_DEFAULT_CHART_COLORS = ("#2563EB", "#0EA5E9", "#10B981", "#F59E0B", "#6366F1", "#64748B")


def _fmt_chart_num(val: Any) -> str:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return str(val)
    if f.is_integer():
        return str(int(f))
    return f"{f:.2f}".rstrip("0").rstrip(".")


def _nice_axis_max(max_val: float, pad_top: bool = True) -> float:
    if max_val <= 0:
        return 100.0
    target = max_val * (1.18 if pad_top else 1.05)
    import math
    exp = 10.0 ** math.floor(math.log10(target))
    frac = target / exp
    if frac <= 1.0:
        nice = 1.0
    elif frac <= 1.2:
        nice = 1.2
    elif frac <= 1.5:
        nice = 1.5
    elif frac <= 2.0:
        nice = 2.0
    elif frac <= 2.5:
        nice = 2.5
    elif frac <= 3.0:
        nice = 3.0
    elif frac <= 4.0:
        nice = 4.0
    elif frac <= 5.0:
        nice = 5.0
    elif frac <= 6.0:
        nice = 6.0
    elif frac <= 8.0:
        nice = 8.0
    else:
        nice = 10.0
    return nice * exp


def combo_axes(series, count):
    split = max(1, len(series) - max(1, int(count)))
    def peak(group):
        return max((abs(float(v)) for item in group for v in item["values"] if v is not None), default=0)
    a, b = peak(series[:split]), peak(series[split:])
    distinct = any(len({str(item[k]) for item in series if item.get(k) is not None}) > 1
                   for k in ("scale", "unit"))
    return split, distinct or max(a, b) > 3 * min(a, b)


def _line_plot(obj):
    """Share the scale and inner rectangle for lines and single-axis percentage combos."""
    series = obj["series"]
    combo = obj.get("type") == "combo_column_line"
    if (obj.get("type") not in ("line", "combo_column_line") or not obj.get("plot_size")
            or obj.get("legend") not in ("bottom", "none")):
        return None
    values = [v for s in series for v in s.get("values", [])]
    if not values or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
        return None
    peak = max(values)
    if not peak or (combo and (len(series) < 2 or peak > 100 or any(s.get("unit") != "%" for s in series)
                              or combo_axes(series, obj.get("line_series_count", 1))[1])):
        return None
    width, height = obj["plot_size"]
    top = 42 if obj.get("title") else 16
    bottom = height - (64 if obj["legend"] == "bottom" else 32)
    if width < 130 or bottom - top < 60:
        return None
    # At most five intervals with round labels, using the same ceiling in both renderers.
    magnitude = 10 ** math.floor(math.log10(peak / 5))
    major = next(magnitude * k for k in (1, 2, 2.5, 5, 10) if magnitude * k >= peak / 5)
    intervals = math.ceil(peak / major)
    return dict(width=width, height=height, left=42, right=width-16, top=top, bottom=bottom,
                maximum=major * intervals, intervals=intervals)


def bar_bounds(series, stacked, target):
    rows = [item["values"] for item in series]
    pos, neg = [0], [0]
    for i in range(max(map(len, rows), default=0)):
        vals = [float(row[i] or 0) for row in rows if i < len(row)]
        if stacked:
            pos.append(sum(v for v in vals if v > 0))
            neg.append(sum(v for v in vals if v < 0))
        else:
            pos.extend(vals)
            neg.extend(vals)
    value = target.get("value") if isinstance(target, dict) else None
    if type(value) not in (int, float) or not math.isfinite(value):
        value = None
    else:
        pos.append(value)
        neg.append(value)
    return min(neg) * 1.1, max(pos) * 1.1 or 1.0, value


def _chart_unit(obj):
    fmt = str(obj.get("number_format") or "")
    suffix = re.search(r'"([^"]*)"\s*(?:;|$)', fmt)
    return suffix.group(1) if suffix else "%" if "%" in fmt else ""


def stacked_label_offsets(obj):
    """Horizontal shifts in chart pixels for a narrow outer stack next to a target."""
    plot = obj.get("bar_plot")
    series = obj.get("series", [])
    if not plot or not obj.get("target_line") or not obj.get("data_labels") or len(series) < 2:
        return []
    count = len(obj.get("categories") or series[-1]["values"])
    if not count or any(len(s["values"]) != count for s in series):
        # A missing fact is reported by the resolver. Never shift a partial row.
        return []
    low, high, target = bar_bounds(series, True, obj["target_line"])
    if target is None or low < 0:
        return []
    px = (plot["right"] - plot["left"]) / high
    font = float(obj.get("data_label_size_pt") or 8.5) * 4 / 3
    labels = [_fmt_chart_num(v) + _chart_unit(obj) for v in series[-1]["values"]]
    half = max(sum(.62 if c.isascii() else 1 for c in t) for t in labels) * font / 2
    shifts = []
    needs_space = False
    for row in zip(*(s["values"] for s in series)):
        end = sum(row) * px
        center = end - row[-1] * px / 2
        needs_space |= end - center < half + 4 or abs(target * px - center) < half + 4
        # Keep the entire series aligned when totals agree. Clear a nearby target too.
        anchor = target * px if 0 < target * px - end < 2 * half + 12 else end
        shifts.append(anchor + half + 10 - center)
    return shifts if needs_space else []


_LABEL_POS_MAP = {
    "above": "t", "top": "t", "t": "t",
    "below": "b", "bottom": "b", "b": "b",
    "left": "l", "l": "l",
    "right": "r", "r": "r",
    "center": "ctr", "ctr": "ctr",
}


def compute_chart_label_layout(
    obj: dict[str, Any],
    *,
    plot_h: float,
    y_min: float,
    y_max: float,
    label_size: float = 10.5,
    start_series: int = 0,
) -> tuple[dict[int, str], dict[tuple[int, int], dict[str, Any]]]:
    """Compute per-series positions and per-point (dx, dy, pos) offsets for native chart data labels.

    1. Automatically separates vertically colliding labels on multi-series line/area/combo charts
       (e.g. adjacent endpoints 674 vs 675 at the same category) unless ``auto_decollide_labels`` is False.
    2. Applies explicit per-series ``label_pos`` and explicit ``label_offsets`` (``[{series, point, dx, dy, pos?}]``).
    """
    series = obj.get("series") or []
    categories = obj.get("categories") or []
    ctype = str(obj.get("type") or obj.get("chart_type") or "").lower()
    series_pos: dict[int, str] = {}
    default_pos = _LABEL_POS_MAP.get(str(obj.get("data_label_position") or "").lower())
    for s_idx, ser in enumerate(series):
        if not isinstance(ser, dict):
            continue
        sp = _LABEL_POS_MAP.get(str(ser.get("label_pos") or "").lower()) or default_pos
        if sp:
            series_pos[s_idx] = sp

    point_adjust: dict[tuple[int, int], dict[str, Any]] = {}
    auto_decollide = obj.get("auto_decollide_labels", True) is not False
    is_line_family = ctype in ("line", "area", "combo_column_line")
    active_line_indices = [i for i in range(start_series, len(series)) if isinstance(series[i], dict)]
    span = max(1e-9, float(y_max) - float(y_min))

    if auto_decollide and is_line_family and len(active_line_indices) >= 2 and categories and plot_h > 0:
        min_gap = max(14.0, float(label_size) * 1.45)
        for c_idx in range(len(categories)):
            pts: list[list[Any]] = []
            for s_idx in active_line_indices:
                vals = series[s_idx].get("values") or []
                if c_idx >= len(vals) or not isinstance(vals[c_idx], (int, float)):
                    continue
                v = float(vals[c_idx])
                py = plot_h - ((v - float(y_min)) / span) * plot_h
                pts.append([py, py, -v, s_idx])
            if len(pts) < 2:
                continue
            pts.sort(key=lambda item: (item[0], item[2], item[3]))
            collided = False
            for _ in range(3):
                moved = False
                for k in range(len(pts) - 1):
                    gap = pts[k + 1][1] - pts[k][1]
                    if gap < min_gap:
                        push = (min_gap - gap) / 2.0
                        pts[k][1] -= push
                        pts[k + 1][1] += push
                        moved = True
                        collided = True
                if not moved:
                    break
            if collided:
                for rank, (orig_y, adj_y, _, s_idx) in enumerate(pts):
                    dy = round(adj_y - orig_y, 2)
                    if abs(dy) < 0.5:
                        continue
                    pos_code = "t" if dy < 0 else "b"
                    point_adjust[(s_idx, c_idx)] = {"dx": 0.0, "dy": dy, "pos": pos_code}

    raw_offsets = obj.get("label_offsets")
    if isinstance(raw_offsets, list):
        for item in raw_offsets:
            if not isinstance(item, dict):
                continue
            s_idx, p_idx = item.get("series"), item.get("point")
            if type(s_idx) is not int or type(p_idx) is not int or s_idx < 0 or p_idx < 0:
                continue
            dx = float(item.get("dx", 0.0)) if isinstance(item.get("dx", 0), (int, float)) else 0.0
            dy = float(item.get("dy", 0.0)) if isinstance(item.get("dy", 0), (int, float)) else 0.0
            pos_override = _LABEL_POS_MAP.get(str(item.get("pos") or "").lower())
            prev = point_adjust.get((s_idx, p_idx), {})
            point_adjust[(s_idx, p_idx)] = {
                "dx": round(dx, 2),
                "dy": round(dy, 2),
                "pos": pos_override or prev.get("pos"),
            }
    return series_pos, point_adjust


def _render_chart_preview_svg(obj: dict[str, Any], *, stretch_plot: bool = False) -> str:
    """Render a deterministic inline SVG preview from the exact same chart JSON used by scene_to_pptx."""
    ctype = str(obj.get("type") or "column").lower()
    title = str(obj.get("title") or "").strip()
    categories = [str(c) for c in (obj.get("categories") or [])]
    series = [s for s in (obj.get("series") or []) if isinstance(s, dict)]
    if not categories or not series:
        return ""

    top_point_colors = obj.get("point_colors") if isinstance(obj.get("point_colors"), list) else None
    show_labels = bool(obj.get("data_labels", False))
    show_grid = bool(obj.get("gridlines", True))
    show_val_axis = bool(obj.get("value_axis", True))
    gap_width = int(obj["gap_width"]) if isinstance(obj.get("gap_width"), (int, float)) else 150

    aspect = 'preserveAspectRatio="none"' if stretch_plot and ctype not in ("pie", "doughnut") else ""
    # Delta text is outside the SVG. A fixed 460x250 viewBox letterboxes
    # tall charts, so size this viewBox to the actual CSS chart rectangle.
    line_plot = obj.get("line_plot") if ctype in ("line", "combo_column_line") else None
    plot = obj.get("bar_plot") if ctype in ("bar", "bar_stacked") else line_plot
    W, H = (plot["width"], plot["height"]) if plot else (460.0, 250.0)
    parts: list[str] = [
        f'<svg data-ppt-auto-chart="1" viewBox="0 0 {int(W)} {int(H)}" {aspect} width="100%" height="100%" '
        f'style="display:block;flex:1;min-height:0;" xmlns="http://www.w3.org/2000/svg">'
    ]
    if title:
        parts.append(
            f'<text x="{W / 2:.1f}" y="22" text-anchor="middle" font-size="14" font-weight="700" '
            f'fill="currentColor">{html.escape(title)}</text>'
        )

    all_vals: list[float] = []
    for s in series:
        for v in s.get("values") or []:
            try:
                all_vals.append(float(v))
            except (TypeError, ValueError):
                all_vals.append(0.0)
    max_val = max(all_vals) if all_vals else 100.0
    y_max = _nice_axis_max(max_val, pad_top=show_labels)
    stacked = ctype.endswith("_stacked")
    combo = ctype == "combo_column_line"
    split, secondary = combo_axes(series, obj.get("line_series_count", 1)) if combo else (len(series), False)
    y_min, target = 0, None
    if line_plot:
        y_min, y_max = 0, line_plot["maximum"]
    elif plot or stacked or combo or (ctype in ("column", "bar") and obj.get("target_line")):
        y_min, y_max, target = bar_bounds(series[:split] if secondary else series, stacked,
                                           None if combo else obj.get("target_line"))
    line_min, line_max = bar_bounds(series[split:], False, None)[:2] if secondary else (y_min, y_max)
    span = y_max - y_min
    circular = ctype in ("pie", "doughnut")
    legend = obj.get("legend") or ("bottom" if len(series) > 1 else "none")
    if len(series) == 1 and (not circular or legend not in ("right", "bottom")):
        legend = "none"
    names = categories if circular else [str(s.get("name") or f"S{i+1}") for i, s in enumerate(series)]
    legend_w = min(170, max(72, 26 + 10 * max(map(len, names)))) if legend == "right" else 0
    unit = _chart_unit(obj)
    weight = 700 if obj.get("data_label_bold") else 400
    label_size = 9 if len(categories) * len(series) >= 12 else 11
    if plot:
        label_size = float(obj.get("data_label_size_pt") or 8.5) * 4 / 3

    def _label(value: float) -> str:
        return _fmt_chart_num(value) + html.escape(unit)

    def _stroke(key: str, opacity: float) -> str:
        if obj.get(key):
            return f'stroke="{html.escape(str(obj[key]))}"'
        return f'stroke="currentColor" stroke-opacity="{opacity}"'

    grid_stroke = _stroke("gridline_color", 0.18)
    axis_stroke = _stroke("axis_color", 0.35)

    # OOXML gapWidth and overlap are percentages of one bar's width.
    overlap = obj.get("overlap")
    step = 1 - overlap / 100 if type(overlap) is int and -100 <= overlap <= 100 else 1
    if stacked:
        step = 0
    cluster = 1 + (split - 1) * step
    slot_units = cluster + max(0, gap_width) / 100

    def _color_for(s_idx: int, pt_idx: int) -> str:
        s = series[s_idx]
        s_pts = s.get("point_colors") if isinstance(s.get("point_colors"), list) else None
        if s_pts and pt_idx < len(s_pts) and s_pts[pt_idx]:
            return str(s_pts[pt_idx])
        if s_idx == 0 and top_point_colors and pt_idx < len(top_point_colors) and top_point_colors[pt_idx]:
            return str(top_point_colors[pt_idx])
        if s.get("color"):
            return str(s["color"])
        if ctype in ("pie", "doughnut"):
            return _DEFAULT_CHART_COLORS[pt_idx % len(_DEFAULT_CHART_COLORS)]
        return _DEFAULT_CHART_COLORS[s_idx % len(_DEFAULT_CHART_COLORS)]

    def _legend() -> None:
        if legend == "none":
            return
        right = legend == "right"
        lx = W - legend_w if right else 18.0
        if plot and not right:
            lx = max(4, (W - sum(24 + len(n) * 9 for n in names)) / 2)
        pitch = min(22, (H - 50) / len(names))
        ly = (H + (24 if title else 0) - pitch * (len(names) - 1)) / 2 + 4 if right else H - 12
        parts.append(f'<g data-legend="{legend if right else "bottom"}">')
        for idx, name in enumerate(names):
            col = _color_for(0, idx) if circular else _color_for(idx, 0)
            parts.append(f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{html.escape(col)}" />')
            parts.append(f'<text x="{lx + 14:.1f}" y="{ly:.1f}" font-size="10" fill="currentColor">{html.escape(name)}</text>')
            if right:
                ly += pitch
            else:
                lx += 24 + len(name) * 9
        parts.append("</g>")

    if circular:
        vals = [max(0.0, float(v)) for v in (series[0].get("values") or [])]
        total = sum(vals) or 1.0
        pie_h = H - (24 if legend == "bottom" else 0)
        cx, cy = (W - legend_w) / 2, (pie_h + (24.0 if title else 0.0)) / 2.0
        r_out = min(W * 0.28, (pie_h - (44.0 if title else 20.0)) * 0.44)
        r_in = r_out * 0.52 if ctype == "doughnut" else 0.0
        ang = -math.pi / 2.0
        for idx, v in enumerate(vals):
            sweep = (v / total) * 2.0 * math.pi
            a1, a2 = ang, ang + sweep
            ang = a2
            large = 1 if sweep > math.pi else 0
            x1, y1 = cx + r_out * math.cos(a1), cy + r_out * math.sin(a1)
            x2, y2 = cx + r_out * math.cos(a2), cy + r_out * math.sin(a2)
            col = _color_for(0, idx)
            if r_in > 0:
                ix1, iy1 = cx + r_in * math.cos(a2), cy + r_in * math.sin(a2)
                ix2, iy2 = cx + r_in * math.cos(a1), cy + r_in * math.sin(a1)
                d = (
                    f"M {x1:.1f} {y1:.1f} A {r_out:.1f} {r_out:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} "
                    f"L {ix1:.1f} {iy1:.1f} A {r_in:.1f} {r_in:.1f} 0 {large} 0 {ix2:.1f} {iy2:.1f} Z"
                )
            else:
                d = f"M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} A {r_out:.1f} {r_out:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z"
            parts.append(f'<path d="{d}" fill="{html.escape(col)}" />')
        if show_labels:
            ang = -math.pi / 2
            for v in vals:
                half = math.pi * v / total
                x = cx + r_out * 0.76 * math.cos(ang + half)
                y = cy + r_out * 0.76 * math.sin(ang + half)
                ang += 2 * half
                if v:
                    parts.append(f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="middle" font-size="{label_size}" font-weight="{weight}" fill="currentColor">{_label(v)}</text>')
        _legend()
        parts.append("</svg>")
        return "".join(parts)

    plot_l = 42.0 if show_val_axis else 18.0
    plot_r = W - 18.0 - legend_w - (35 if secondary and show_val_axis else 0)
    plot_t = 44.0 if title else 22.0
    plot_b = H - (44.0 if legend == "bottom" else 28.0)
    if line_plot:
        plot_l, plot_t, plot_r, plot_b = (plot[k] for k in ("left", "top", "right", "bottom"))
    plot_w = max(40.0, plot_r - plot_l)
    plot_h = max(40.0, plot_b - plot_t)

    if ctype in ("bar", "bar_stacked"):
        # Horizontal bar chart
        label_dx = stacked_label_offsets(obj) if stacked else []
        if plot:
            bar_l, plot_t, plot_b = plot["left"], plot["top"], plot["bottom"]
            bar_w_max, plot_h = plot["right"] - bar_l, plot_b - plot_t
        else:
            bar_l = 76.0
            bar_w_max = max(40.0, plot_r - bar_l)
        n_cats = len(categories)
        slot_h = plot_h / max(1, n_cats)
        bar_h = slot_h / slot_units
        cluster_h = bar_h * cluster
        for ti in range(5):
            gx = bar_l + bar_w_max * (ti / 4.0)
            if show_grid and ti:
                parts.append(f'<line x1="{gx:.1f}" y1="{plot_t:.1f}" x2="{gx:.1f}" y2="{plot_b:.1f}" {grid_stroke} stroke-width="1" />')
            if show_val_axis:
                parts.append(f'<text data-axis-tick="1" x="{gx:.1f}" y="{plot_b + 14:.1f}" text-anchor="middle" font-size="10" fill="currentColor" opacity="0.7">{_fmt_chart_num(y_min + span * ti / 4.0)}</text>')
        parts.append(f'<line x1="{bar_l:.1f}" y1="{plot_t:.1f}" x2="{bar_l:.1f}" y2="{plot_b:.1f}" {axis_stroke} stroke-width="1" />')
        for c_idx, cat in enumerate(categories):
            cy_top = plot_t + c_idx * slot_h + (slot_h - cluster_h) / 2.0
            parts.append(
                f'<text x="{bar_l - 8:.1f}" y="{plot_t + (c_idx + 0.5) * slot_h + 4:.1f}" text-anchor="end" font-size="11" fill="currentColor">{html.escape(cat)}</text>'
            )
            offsets = [0.0, 0.0]
            for s_idx, ser in enumerate(series):
                vals = ser.get("values") or []
                v = float(vals[c_idx]) if c_idx < len(vals) else 0.0
                start = offsets[v < 0]
                if stacked:
                    offsets[v < 0] += v
                bx = bar_l + (start + min(v, 0) - y_min) / span * bar_w_max
                bw = abs(v) / span * bar_w_max
                by = cy_top + s_idx * bar_h * step
                col = _color_for(s_idx, c_idx)
                parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bar_h:.1f}" fill="{html.escape(col)}" />')
                if show_labels and stacked and (bw or label_dx):
                    outside = bool(label_dx) and s_idx == len(series) - 1
                    dx = label_dx[c_idx] if outside else 0
                    ink = "currentColor" if outside else "white"
                    parts.append(f'<text x="{bx+bw/2+dx}" y="{by+bar_h/2+label_size*.34}" font-size="{label_size}" text-anchor="middle" fill="{ink}">{_label(v)}</text>')
                elif show_labels and not stacked:
                    parts.append(
                        f'<text x="{bx + bw + 5:.1f}" y="{by + bar_h * 0.65:.1f}" font-size="{min(label_size, bar_h):.1f}" font-weight="{weight}" fill="currentColor">{_label(v)}</text>'
                    )
    else:
        # Column / Line / Area
        n_ticks = plot["intervals"] + 1 if plot else 5
        for ti in range(n_ticks):
            frac = ti / (n_ticks - 1)
            gy = plot_b - frac * plot_h
            if show_grid and ti > 0:
                parts.append(
                    f'<line x1="{plot_l:.1f}" y1="{gy:.1f}" x2="{plot_r:.1f}" y2="{gy:.1f}" '
                    f'{grid_stroke} stroke-width="1" />'
                )
            if show_val_axis:
                parts.append(
                    f'<text data-axis-tick="1" x="{plot_l - 6:.1f}" y="{gy + 3.5:.1f}" text-anchor="end" font-size="10" '
                    f'fill="currentColor" opacity="0.75">{_fmt_chart_num(y_min + span * frac)}</text>'
                )
            if secondary and show_val_axis:
                tick = line_min + (line_max - line_min) * frac
                parts.append(f'<text data-axis-tick="1" x="{plot_r+5}" y="{gy+3}" font-size="10" fill="currentColor">{_fmt_chart_num(tick)}</text>')
        # Category axis baseline
        parts.append(
            f'<line x1="{plot_l:.1f}" y1="{plot_b:.1f}" x2="{plot_r:.1f}" y2="{plot_b:.1f}" '
            f'{axis_stroke} stroke-width="1" />'
        )
        n_cats = len(categories)
        slot_w = plot_w / max(1, n_cats)

        if ctype not in ("line", "area"):
            _, bar_point_adj = compute_chart_label_layout(
                obj, plot_h=plot_h, y_min=y_min, y_max=y_max, label_size=label_size, start_series=0
            )
            bar_w = slot_w / slot_units
            cluster_w = bar_w * cluster
            if show_labels and len(series) > 1 and step > 0:
                widest = max((len(_label(v)) for v in all_vals), default=1)
                label_size = min(label_size, bar_w * step / (0.63 * widest))
            for c_idx in range(n_cats):
                cx_left = plot_l + c_idx * slot_w + (slot_w - cluster_w) / 2.0
                offsets = [0.0, 0.0]
                for s_idx, ser in enumerate(series[:split]):
                    vals = ser.get("values") or []
                    v = float(vals[c_idx]) if c_idx < len(vals) else 0.0
                    bh = abs(v) / span * plot_h
                    start = offsets[v < 0]
                    if stacked:
                        offsets[v < 0] += v
                    bx = cx_left + s_idx * bar_w * step
                    by = plot_b - (start + max(v, 0) - y_min) / span * plot_h
                    col = _color_for(s_idx, c_idx)
                    parts.append(
                        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{max(2.0, bar_w):.1f}" height="{bh:.1f}" '
                        f'fill="{html.escape(col)}" />'
                    )
                    if show_labels and stacked and bh:
                        parts.append(f'<text x="{bx+bar_w/2}" y="{by+bh/2+3}" font-size="{label_size}" text-anchor="middle" fill="white">{_label(v)}</text>')
                    elif show_labels and not stacked:
                        adj = bar_point_adj.get((s_idx, c_idx), {})
                        lx = bx + bar_w / 2.0 + float(adj.get("dx", 0.0))
                        ly = max(plot_t - 4.0, by - 6.0) + float(adj.get("dy", 0.0))
                        parts.append(
                            f'<text x="{lx:.1f}" y="{ly:.1f}" '
                            f'text-anchor="middle" font-size="{label_size:.1f}" font-weight="{weight}" fill="currentColor">{_label(v)}</text>'
                        )

        if combo or ctype in ("line", "area"):
            line_ser_pos, line_point_adj = compute_chart_label_layout(
                obj,
                plot_h=plot_h,
                y_min=line_min,
                y_max=line_max,
                label_size=label_size,
                start_series=split if combo else 0,
            )
            for s_idx, ser in enumerate(series):
                if combo and s_idx < split:
                    continue
                vals = ser.get("values") or []
                col = _color_for(s_idx, 0)
                pts: list[tuple[float, float, float]] = []
                for c_idx in range(n_cats):
                    v = float(vals[c_idx]) if c_idx < len(vals) else 0.0
                    px = plot_l + (c_idx + 0.5) * slot_w
                    py = plot_b - ((v - line_min) / (line_max - line_min)) * plot_h
                    pts.append((px, py, v))
                poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts)
                if ctype == "area" and pts:
                    area_pts = f"{pts[0][0]:.1f},{plot_b:.1f} " + poly + f" {pts[-1][0]:.1f},{plot_b:.1f}"
                    parts.append(f'<polygon points="{area_pts}" fill="{html.escape(col)}" fill-opacity="0.22" />')
                parts.append(f'<polyline points="{poly}" fill="none" stroke="{html.escape(col)}" stroke-width="2.4" />')
                for c_idx, (px, py, v) in enumerate(pts):
                    parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{html.escape(col)}" />')
                    if show_labels:
                        adj = line_point_adj.get((s_idx, c_idx), {})
                        pos_code = adj.get("pos") or line_ser_pos.get(s_idx, "t")
                        dx = float(adj.get("dx", 0.0))
                        dy = float(adj.get("dy", 0.0))
                        anchor = "middle"
                        if pos_code == "b":
                            lx, ly = px + dx, py + label_size + 5.0 + max(0.0, dy)
                        elif pos_code == "l":
                            lx, ly, anchor = px - 8.0 + dx, py + 3.5 + dy, "end"
                        elif pos_code == "r":
                            lx, ly, anchor = px + 8.0 + dx, py + 3.5 + dy, "start"
                        elif pos_code == "ctr":
                            lx, ly = px + dx, py + 3.5 + dy
                        else:
                            lx, ly = px + dx, py - 7.0 + min(0.0, dy)
                        ly = max(12.0, min(H - 6.0, ly))
                        parts.append(
                            f'<text data-label-series="{s_idx}" data-label-point="{c_idx}" x="{lx:.1f}" y="{ly:.1f}" '
                            f'text-anchor="{anchor}" font-size="{label_size}" font-weight="{weight}" fill="currentColor">{_label(v)}</text>'
                        )
        # Category axis labels
        for c_idx, cat in enumerate(categories):
            lx = plot_l + (c_idx + 0.5) * slot_w
            parts.append(
                f'<text x="{lx:.1f}" y="{plot_b + 16:.1f}" text-anchor="middle" font-size="11" fill="currentColor">{html.escape(cat)}</text>'
            )

    if target is not None:
        frac = (target - y_min) / span
        if ctype.startswith("bar"):
            x1 = x2 = bar_l + frac * bar_w_max
            y1, y2 = plot_t, plot_b
        else:
            y1 = y2 = plot_b - frac * plot_h
            x1, x2 = plot_l, plot_r
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#BE123C" stroke-width="1.5" stroke-dasharray="6 4"/>')
        label = html.escape(str(obj["target_line"].get("label") or ""))
        if label:
            parts.append(f'<text x="{x2}" y="{y1-4}" text-anchor="end" font-size="11" fill="#BE123C">{label}</text>')
    _legend()

    parts.append("</svg>")
    return "".join(parts)


def _find_balanced_element_end(text: str, tag: str, content_start: int) -> int:
    """Return index right after the matching </tag> starting from content_start, or -1."""
    tok_re = re.compile(rf'<(/?){re.escape(tag)}\b[^>]*?(/?)>', re.IGNORECASE)
    depth = 1
    for m in tok_re.finditer(text, content_start):
        is_close = bool(m.group(1))
        is_self = bool(m.group(2))
        if is_self:
            continue
        if is_close:
            depth -= 1
            if depth == 0:
                return m.end()
        else:
            depth += 1
    return -1


def _resolve_chart_json_obj(
    obj: Any,
    hf_name: str,
    facts: dict[str, Any],
    facts_supplied: bool,
    used_fact_numbers: set[str],
    errors: list[str],
) -> tuple[Any, bool]:
    """Resolve {'fact': 'Fxx'} inside chart JSON; returns (obj, resolved_flag)."""
    if not (isinstance(obj, dict) and isinstance(obj.get("series"), list)):
        return obj, False
    units: set[str] = set()
    target = obj.get("target_line")
    if isinstance(target, dict) and isinstance(target.get("value"), dict):
        ref = target["value"]
        fid = str(ref.get("fact"))
        if fid not in facts:
            errors.append(f"{hf_name}: chart target_line unknown fact {fid!r}")
        else:
            _format_fact(fid, facts[fid], "display", used_fact_numbers)
            rec = facts[fid]
            raw = rec.get("value") if isinstance(rec, dict) else rec
            try:
                num = float(str(raw).strip().replace(",", "").rstrip("%％"))
                if not math.isfinite(num):
                    raise ValueError
                target["value"] = num
            except (TypeError, ValueError):
                errors.append(f"{hf_name}: chart target_line fact {fid!r} has invalid value {raw!r}")
    for s_idx, ser in enumerate(obj["series"]):
        if not isinstance(ser, dict) or not isinstance(ser.get("values"), list):
            continue
        series_units: set[str] = set()
        new_vals: list[Any] = []
        for v in ser["values"]:
            if isinstance(v, dict) and "fact" in v:
                fid = str(v["fact"])
                if fid not in facts:
                    errors.append(f"{hf_name}: chart series[{s_idx}] unknown fact {fid!r}")
                    continue
                _format_fact(fid, facts[fid], "display", used_fact_numbers)
                rec = facts[fid]
                raw_num = rec.get("value") if isinstance(rec, dict) else rec
                try:
                    new_vals.append(float(str(raw_num).strip().replace(",", "").rstrip("%％")))
                    unit = str(rec.get("unit") or "") if isinstance(rec, dict) else ""
                    series_units.add(unit.replace('"', "").strip().replace("％", "%"))
                except (TypeError, ValueError):
                    errors.append(f"{hf_name}: chart fact {fid!r} has non-numeric value {raw_num!r}")
            else:
                if facts_supplied:
                    errors.append(
                        f"{hf_name}: chart series[{s_idx}] literal value {v!r} forbidden when --facts active; use {{\"fact\": \"Fxx\"}}"
                    )
                new_vals.append(v)
        units.update(series_units)
        if obj.get("type") == "combo_column_line" and len(series_units - {""}) == 1:
            ser.setdefault("unit", next(iter(series_units - {""})))
        elif (obj.get("type") == "combo_column_line" and series_units == {""}
              and obj.get("number_format") == '0"%"'):
            # Older bindings often specify the percentage scale in the chart header alone.
            ser.setdefault("unit", "%")
        ser["values"] = new_vals
    if "number_format" not in obj:
        # Preserve percentage-point inference for legacy partially annotated facts.
        if "%" in units and units <= {"%", ""}:
            obj["number_format"] = '0"%"'
        elif len(units) == 1:
            unit = next(iter(units))
            if 0 < len(unit) <= 4:
                obj["number_format"] = f'0"{unit}"'
    layout = _line_plot(obj)
    if layout:
        obj["line_plot"] = layout
    return obj, True


def inject_html_dir(
    html_dir: str | Path,
    out_dir: str | Path,
    *,
    facts_path: str | Path | None = None,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
    tokens_css_path: str | Path | None = None,
    keep_sources: bool = False,
    ordered_files: list[Path] | None = None,
    strict_assets: bool = False,
    instructor_notes: dict[str, str] | None = None,
) -> dict[str, Any]:
    src = Path(html_dir)
    if src.is_file():
        files = [src]
        src_root = src.parent
    elif src.is_dir():
        default_files = sorted(p for p in src.glob("*.html") if p.is_file())
        files = list(ordered_files) if ordered_files else default_files
        src_root = src
    else:
        return make_report("html_fact_inject", "error", problems=[f"HTML input not found: {src}"])
    reordered = bool(ordered_files and src.is_dir() and [p.name for p in files] != sorted(p.name for p in files))

    if not files:
        return make_report("html_fact_inject", "failed", problems=[f"no .html files found in {src}"])

    facts: dict[str, Any] = {}
    facts_supplied = False
    if facts_path is not None:
        if not Path(facts_path).is_file():
            return make_report("html_fact_inject", "error", problems=[f"facts file not found: {facts_path}"])
        facts_supplied = True
        facts = _normalize_facts(json.loads(Path(facts_path).read_text(encoding="utf-8")))

    out = Path(out_dir)
    out_html_dir = out / "html"
    out_html_dir.mkdir(parents=True, exist_ok=True)
    if keep_sources:
        (out / "source").mkdir(exist_ok=True)
    # Copy tokens.css alongside output HTMLs if provided so <link rel="stylesheet" href="tokens.css"> resolves cleanly
    if tokens_css_path and Path(tokens_css_path).is_file():
        (out_html_dir / "tokens.css").write_text(Path(tokens_css_path).read_text(encoding="utf-8"), encoding="utf-8")
    elif (src_root / "tokens.css").is_file():
        (out_html_dir / "tokens.css").write_text((src_root / "tokens.css").read_text(encoding="utf-8"), encoding="utf-8")

    errors: list[str] = []
    warnings: list[dict[str, Any]] = []
    page_numbers: dict[str, list[str]] = {}
    facts_injected = 0
    charts_resolved = 0
    assets_bound = 0
    resolved_assets = resolved_assets or {}

    source_map: dict[str, str] = {}
    for idx, hf in enumerate(files, 1):
        out_name = f"{idx:03d}__{hf.name}" if reordered else hf.name
        source_map[out_name] = hf.name
        used_fact_numbers: set[str] = set()
        original = hf.read_bytes()
        if keep_sources:
            # Keep the parameterized version that actually produced this slide.
            (out / "source" / out_name).write_bytes(original)
        text = original.decode("utf-8")

        slots = _SlotParser(
            text, hf.name, facts, resolved_assets, used_fact_numbers, errors, strict_assets=strict_assets
        )
        text = slots.inject(text, instructor_notes)
        facts_injected += slots.fact_count
        assets_bound += slots.asset_count

        # 2. Resolve [data-ppt="chart"] containers: resolve {"fact": "Fxx"} + guard manual previews + emit deterministic SVG preview
        chart_spans: list[tuple[int, int, str]] = []
        pos = 0
        while True:
            cm = _CHART_CONTAINER_OPEN_RE.search(text, pos)
            if not cm:
                break
            tag = cm.group("tag")
            end_idx = _find_balanced_element_end(text, tag, cm.end())
            if end_idx == -1:
                pos = cm.end()
                continue
            close_tag_len = len(f"</{tag}>")
            inner = text[cm.end() : end_idx - close_tag_len]
            sm = _CHART_SCRIPT_RE.search(inner)
            if sm is None:
                pos = end_idx
                continue

            # Detect hand-authored preview nodes inside [data-ppt="chart"]
            rem = inner[: sm.start()] + inner[sm.end() :]
            rem = _HTML_COMMENT_RE.sub("", rem)
            rem = _AUTO_SVG_RE.sub("", rem)
            rem_stripped = rem.strip()
            if rem_stripped:
                if facts_supplied:
                    errors.append(
                        f"{hf.name}: chart container contains hand-authored preview markup while --facts is active; remove manual preview nodes and rely on auto-generated SVG preview"
                    )
                else:
                    warnings.append({
                        "code": "chart_manual_preview_replaced",
                        "file": hf.name,
                        "reason": "replaced hand-authored chart preview children with deterministic SVG generated from chart JSON",
                    })

            raw_body = sm.group(2).strip()
            try:
                obj = json.loads(raw_body)
            except Exception as exc:
                errors.append(f"{hf.name}: invalid chart JSON script: {exc}")
                pos = end_idx
                continue

            obj, resolved = _resolve_chart_json_obj(
                obj, hf.name, facts, facts_supplied, used_fact_numbers, errors
            )
            if resolved:
                charts_resolved += 1

            script_out = f"{sm.group(1)}{_safe_json_for_script(obj)}{sm.group(3)}"
            svg_preview = _render_chart_preview_svg(obj) if isinstance(obj, dict) else ""
            new_elem = f"{text[cm.start() : cm.end()]}\n{script_out}\n{svg_preview}\n</{tag}>"
            chart_spans.append((cm.start(), end_idx, new_elem))
            pos = end_idx

        if chart_spans:
            chunks: list[str] = []
            last = 0
            for s_i, e_i, rep_str in chart_spans:
                chunks.append(text[last:s_i])
                chunks.append(rep_str)
                last = e_i
            chunks.append(text[last:])
            text = "".join(chunks)
        else:
            # Fallback for bare <script type="application/json"> outside a data-ppt="chart" container
            def _repl_chart(m: re.Match[str]) -> str:
                nonlocal charts_resolved
                raw_body = m.group(2).strip()
                try:
                    obj = json.loads(raw_body)
                except Exception as exc:
                    errors.append(f"{hf.name}: invalid chart JSON script: {exc}")
                    return m.group(0)
                obj, resolved = _resolve_chart_json_obj(
                    obj, hf.name, facts, facts_supplied, used_fact_numbers, errors
                )
                if resolved:
                    charts_resolved += 1
                return f"{m.group(1)}{_safe_json_for_script(obj)}{m.group(3)}"

            text = _CHART_SCRIPT_RE.sub(_repl_chart, text)

        page_numbers[out_name] = sorted(used_fact_numbers)
        (out_html_dir / out_name).write_text(text, encoding="utf-8")

    # Always emit fact_lock.json when --facts is supplied (never silent bypass!)
    fact_lock_path = out / "fact_lock.json"
    emit_lock = facts_supplied or any(page_numbers.values())
    if emit_lock:
        write_json(
            fact_lock_path,
            {
                "allowed_numbers": sorted({n for nums in page_numbers.values() for n in nums}),
                "numbers_by_source": page_numbers,
                "ignore_roles": ["footer", "eyebrow", "label"],
                "ignore_years": True,
            },
        )

    status = "passed" if not errors else "failed"
    return make_report(
        "html_fact_inject",
        status,
        problems=errors,
        warnings=warnings,
        metrics={
            "slides_processed": len(files),
            "html_dir": str(out_html_dir),
            "facts_injected": facts_injected,
            "charts_resolved": charts_resolved,
            "assets_bound": assets_bound,
            "fact_lock": str(fact_lock_path) if emit_lock else None,
            "source_map": source_map,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("html_dir", help="Directory of authored HTML slides")
    ap.add_argument("-o", "--out-dir", required=True, help="Output work dir (writes html/ + fact_lock.json)")
    ap.add_argument("--facts", help="Path to facts.json")
    ap.add_argument("--tokens-css", help="Optional tokens.css to copy alongside injected HTMLs")
    args = ap.parse_args()

    try:
        report = inject_html_dir(args.html_dir, args.out_dir, facts_path=args.facts, tokens_css_path=args.tokens_css)
    except Exception as exc:
        report = make_report("html_fact_inject", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
