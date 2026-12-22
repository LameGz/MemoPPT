"""Deterministic parametric slot solver for ``memoppt.blueprint/2`` Block-Graphs.

For every non-group block the solver turns the block's measured pixel content box (the exact
``block_compiler._Plan`` geometry on the 1280x720 canvas) into a typed slot contract:

- ``type``   font sizes on a fixed consulting ladder (``LADDER_PX``),
- ``grid``   inner layout (table rows/cols/ratios, inline label bars, flow steps ...),
- ``budget`` ``[min, target, max]`` character budgets (CJK-width units) per field,

plus an ``align_group`` id that locks sibling blocks (same kind/variant in one row or column) to the
same minimum safe type sizes. Explicit priors in ``block["slots"]`` (e.g. OOXML-measured grids) are
preserved and only missing fields are filled in. Pure geometry/typography: no source text is read.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_graph  # noqa: E402
from archetype_compiler import _raw, _units  # noqa: E402

SOLVER_VERSION = "slot_solver/1"
LADDER_PX = (12, 13, 14, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 56)
_TYPE_SCALE = {"title_px": 36, "subtitle_px": 19, "heading_px": 20, "body_px": 14, "label_px": 12, "footer_px": 12}
_SPARSE_VARIANTS = ("title", "footer", "kicker", "nav_strip", "nav_rail", "formula")
_ROW_TOL_POS, _ROW_TOL_SIZE = 0.04, 0.06
STRIP_HEIGHT, STRIP_GAP = 30, 6
CARD_ICON, CARD_ICON_GAP = 38, 12


def card_side_icon(props, align, width, height):
    """Content bounds here exclude the bottom strip and frame padding."""
    return bool(props.get("icon_kind") and props.get("bottom_strip") and align == "left"
                and width >= 220 and height < 115)


# ---------------------------------------------------------------------------
# Ladder helpers
# ---------------------------------------------------------------------------

def ladder_floor(value: float, lo: int, hi: int) -> int:
    """Highest ladder value ``<= value``, clamped to ``[lo, hi]``."""
    fits = [p for p in LADDER_PX if p <= value + 1e-9]
    return int(max(lo, min(hi, fits[-1] if fits else lo)))


def ladder_near(value: float, lo: int, hi: int) -> int:
    """Ladder value closest to ``value`` (ties go down), clamped to ``[lo, hi]``."""
    best = min(LADDER_PX, key=lambda p: (abs(p - value), p))
    return int(max(lo, min(hi, best)))


def ladder_step_down(px: int, lo: int) -> int:
    lower = [p for p in LADDER_PX if p < px]
    return int(max(lo, lower[-1] if lower else lo))


def _chars(cap: float) -> list[int]:
    cap = max(1.0, float(cap))
    return [max(2, round(0.35 * cap)), max(3, round(0.60 * cap)), max(4, round(0.85 * cap))]


def _int(value: Any, default: int) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError):
        return default
    return out if out > 0 else default


def table_cell_px(row_h: float, body_rows: int, density: str = "balanced") -> int:
    """Body cell font size for a table row height (shared with ``block_compiler.r_table``)."""
    k = 5.0 if body_rows <= 3 else (4.2 if body_rows == 4 else (3.0 if body_rows == 5 else 2.6))
    lo = 13 if density == "dense" and row_h < 38 else 14
    return ladder_floor(row_h / k, lo, 24)


def table_row_h(avail_h: float, header_h: float, body_rows: int) -> int:
    return int(max(28, min(140, round((avail_h - header_h) / max(1, body_rows)))))


def _ratios(raw: Any, n: int) -> list[float] | None:
    if not isinstance(raw, list) or len(raw) != n or n < 1:
        return None
    vals = []
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            return None
        vals.append(float(v))
    tot = sum(vals)
    return [round(v / tot, 4) for v in vals]


# ---------------------------------------------------------------------------
# Per-kind solvers: (block, w, h, ctx, prior, force) -> slot parts
# ---------------------------------------------------------------------------

def _apply_force(type_: dict[str, Any], force: dict[str, int] | None) -> dict[str, Any]:
    for key, val in (force or {}).items():
        if key in type_:
            type_[key] = val
    return type_


def _solve_table(b, w, h, ctx, prior, force):
    p = b["props"]
    pgrid = prior.get("grid") if isinstance(prior.get("grid"), dict) else {}
    body_rows = _int(pgrid.get("body_rows") or p.get("rows"), 3)
    explicit = _ratios(pgrid.get("col_ratios"), len(pgrid.get("col_ratios") or [])) if pgrid.get("col_ratios") \
        else None
    if explicit is None:
        for key in ("col_ratios", "col_weights"):
            raw = p.get(key)
            if isinstance(raw, list) and raw:
                explicit = _ratios(raw, len(raw))
                if explicit:
                    break
    cols = _int(pgrid.get("cols") or p.get("cols") or (len(explicit) if explicit else 0), 3)
    if explicit is not None and len(explicit) != cols:
        cols = len(explicit)
    header_h = int(max(32, min(54, round(0.12 * h))))
    if isinstance(pgrid.get("header_h_px"), (int, float)) and not isinstance(pgrid.get("header_h_px"), bool):
        header_h = int(pgrid["header_h_px"])
    row_h = table_row_h(h, header_h, body_rows)
    if isinstance(pgrid.get("row_h_px"), (int, float)) and not isinstance(pgrid.get("row_h_px"), bool):
        row_h = int(pgrid["row_h_px"])
    if explicit is not None:
        ratios = explicit
    elif cols == 2:
        ratios = [0.38, 0.62]
    else:
        ratios = [round(1.0 / cols, 4)] * cols
    cell = table_cell_px(row_h, body_rows, ctx["density"])
    lo = 13 if ctx["density"] == "dense" and row_h < 38 else 14
    if min(ratios) * w - 20 < 4 * cell:
        cell = ladder_step_down(cell, lo)
    header = ladder_near(0.95 * cell, 13, 22)
    type_ = _apply_force({"cell_px": cell, "header_px": header}, force)
    cell = type_["cell_px"]
    lines_max = max(1, int((row_h - 10) / (cell * 1.32)))
    budget_cols = []
    for i, r in enumerate(ratios):
        col_w = r * w
        c_col = max(3, int(col_w / cell))
        # The leading column of a multi-column table is a row label: short tags are fine (no under-budget).
        budget_cols.append({"width_px": round(col_w, 1), "lines_max": lines_max, "chars": _chars(c_col * lines_max),
                            "sparse": i == 0 and cols >= 2})
    grid = {"header_rows": 1, "body_rows": body_rows, "cols": cols, "header_h_px": header_h, "row_h_px": row_h,
            "col_ratios": ratios, "ratios_explicit": explicit is not None, "row_fill": "stretch", "valign": "middle"}
    return type_, grid, {"cols": budget_cols, "rows": body_rows}, False


def _resolve_size_px(val, ts, default):
    if val is None or isinstance(val, bool):
        return int(default)
    if isinstance(val, (int, float)):
        return int(round(val)) if val > 0 else int(default)
    if isinstance(val, str):
        s = val.strip().lower()
        if s.endswith("px"):
            s = s[:-2].strip()
        try:
            num = float(s)
            return int(round(num)) if num > 0 else int(default)
        except ValueError:
            pass
        named = {
            "title": ts.get("title_px", 32),
            "display": ts.get("title_px", 32),
            "xl": ts.get("title_px", 32),
            "subtitle": ts.get("subtitle_px", 16),
            "heading": ts.get("heading_px", 18),
            "large": ts.get("heading_px", 18),
            "lg": ts.get("heading_px", 18),
            "body": ts.get("body_px", 15),
            "medium": ts.get("body_px", 15),
            "md": ts.get("body_px", 15),
            "label": ts.get("label_px", 13),
            "small": ts.get("label_px", 13),
            "sm": ts.get("label_px", 13),
            "footer": ts.get("footer_px", 12),
            "caption": ts.get("footer_px", 12),
        }
        if s in named:
            return int(round(named[s]))
    return int(default)


def _solve_text(b, w, h, ctx, prior, force):
    p, ts = b["props"], ctx["ts"]
    v = p.get("variant", "prose")
    body_base = max(14, int(ts["body_px"]))
    if v == "title":
        title = _resolve_size_px(p.get("size"), ts, ts["title_px"])
        sub = 16 if p.get("subtitle_compact") or ts["subtitle_px"] < 19 else max(19, int(ts["subtitle_px"]))
        type_ = _apply_force({"title_px": title, "subtitle_px": sub}, force)
        lines = max(1, min(2, int(h * 0.62 / (type_["title_px"] * 1.25))))
        cap = int(w / type_["title_px"]) * lines
        return type_, {"lines_max": lines}, {"title_chars": _chars(cap),
                                              "subtitle_chars": _chars(int(w / type_["subtitle_px"]))}, True
    if v in ("footer", "kicker", "nav_strip", "nav_rail"):
        px = {"footer": int(ts["footer_px"]), "kicker": 13, "nav_strip": 13, "nav_rail": 12}[v]
        type_ = _apply_force({"label_px": px}, force)
        px = type_["label_px"]
        if v == "nav_strip":
            n = _int(p.get("count"), 4)
            return type_, {"items": n}, {"item_chars": _chars(int(w / n / px))}, True
        if v == "nav_rail":
            n = _int(p.get("count"), 4)
            return type_, {"items": n}, {"item_chars": _chars(int(w / px) * 2)}, True
        lines = max(1, int(h / (px * 1.35)))
        return type_, {"lines_max": lines}, {"chars": _chars(int(w / px) * lines)}, True
    if v == "formula":
        type_ = _apply_force({"formula_px": _resolve_size_px(p.get("size"), ts, 26), "label_px": 14}, force)
        return type_, {}, {"chars": _chars(int(w / type_["formula_px"]))}, True
    if v == "bullets":
        n = _int(p.get("count"), 3)
        per = h / max(1, n)
        heading = int(max(18, min(20, ts["heading_px"])))
        body = body_base
        if per >= 44 and n <= 2 and w >= 700:
            body = max(body, ladder_floor(min(18, 0.60 * ctx["title_px"]), 14, 18))
        type_ = _apply_force({"heading_px": heading, "body_px": body}, force)
        body = type_["body_px"]
        lines = max(1, int(per / (body * 1.32)))
        return type_, {"items": n, "per_item_h_px": round(per, 1)}, \
            {"items": n, "item_chars": _chars(int((w - 16) / body) * lines)}, False
    shallow = v in ("note", "prose") and h <= 82 and w >= 480 and b["frame"] not in ("solid", "chevron") \
        and p.get("shape") != "pill"
    if shallow:
        body = ladder_floor(h / 3.4, 14, 18)
        type_ = _apply_force({"body_px": body, "heading_px": body}, force)
        icon = 34 if p.get("icon_kind") else 0
        cap = int((w - icon) / type_["body_px"])
        grid = {"inline_label": True, "lines_max": 1, "icon_px": 24 if icon else 0, "text_offset_px": icon}
        return type_, grid, {"chars": _chars(cap), "heading_chars": [2, 4, 8]}, False
    heading = int(ts["heading_px"])
    body = body_base
    if v == "prose" and h >= 120 and w >= 300 and not ctx.get("grouped"):
        body = max(body, 16)
    if heading < 1.2 * body:
        heading = next(px for px in LADDER_PX if px >= 1.2 * body)
    type_ = _apply_force({"heading_px": heading, "body_px": body}, force)
    body = type_["body_px"]
    if p.get("bottom_strip"):
        h -= STRIP_HEIGHT + STRIP_GAP
    if card_side_icon(p, p.get("align", "left"), w, h):
        w -= CARD_ICON + CARD_ICON_GAP
    elif p.get("icon_kind"):
        h -= CARD_ICON + 10
    room = h - type_["heading_px"] * 1.3 - 6
    lines = max(1, int(room / (body * 1.32)))
    return type_, {"lines_max": lines}, {"heading_chars": _chars(int(w / type_["heading_px"])),
                                          "body_chars": _chars(int(w / body) * lines)}, False


def _stat_dims(b, w, h):
    p = b["props"]
    n = _int(p.get("count"), 1)
    direction = p.get("direction") or ("row" if w / max(1.0, h) > 1.6 else "column")
    return n, direction


def _solve_stat(b, w, h, ctx, prior, force):
    n, direction = _stat_dims(b, w, h)
    if direction == "row":
        cw = (w - 16 * (n - 1)) / n
        tight = h < 90 or cw < 140
        label = 13 if tight else 14
        zone = min(h - (label * 1.35 + 6) - 12, cw * 0.45)
    else:
        cw = w
        per = h / n
        tight = per < 90 or w < 140
        label = 13 if tight else 14
        zone = min(per - (label * 1.35 + 6) - 8, w * 0.38)
    num = ladder_floor(min(zone / 1.15, 1.6 * ctx["title_px"], 56), 24, 56)
    type_ = _apply_force({"num_px": num, "label_px": label}, force)
    return type_, {"items": n, "direction": direction, "cell_w_px": round(cw, 1)}, \
        {"items": n, "label_chars": [4, 10, 20]}, True


def _solve_chart(b, w, h, ctx, prior, force):
    p = b["props"]
    axis = 11 if w < 400 else 12
    type_ = _apply_force({"axis_px": axis}, force)
    count = _int(p.get("count"), 4)
    series = _int(p.get("series_count"), 1)
    cats_max = max(2, min(12, int(w / 70)))
    cat_chars = max(2, int((w / max(1, count)) / (type_["axis_px"] * 1.1)))
    grid = {"categories": count, "categories_range": [2, cats_max], "series_count": series,
            "data_label_pt": 8.5, "chart_kind": str(p.get("chart_kind", "hbar_compare"))}
    return type_, grid, {"cat_max_chars": cat_chars, "label_chars": [2, 4, cat_chars]}, True


def _solve_flow(b, w, h, ctx, prior, force):
    p = b["props"]
    steps = _int(p.get("steps") or p.get("count"), 3)
    lanes = _int(p.get("lanes"), 1)
    lane_w = (w - 56 * (lanes - 1)) / lanes
    phase_key = int(bool(p.get("phase_labels")) and lanes == 1)
    step_w = lane_w / max(1, steps + phase_key)
    type_ = _apply_force({"heading_px": 16 if step_w < 200 else 18, "body_px": 13 if step_w < 150 else 14}, force)
    text_h = max(20.0, h - 70 - 34 * phase_key)
    lines = max(1, int((text_h - type_["heading_px"] * 1.35) / (type_["body_px"] * 1.35)))
    return type_, {"steps": steps, "lanes": lanes, "step_w_px": round(step_w, 1)}, {
        "steps": steps,
        "step_title_chars": _chars(max(2, int((step_w - 8) / type_["heading_px"])) * 1.4),
        "step_body_chars": _chars(int((step_w - 8) / type_["body_px"]) * lines),
    }, False


def _solve_icon(b, w, h, ctx, prior, force):
    type_ = _apply_force({"heading_px": 15, "body_px": 14}, force)
    return type_, {}, {"label_chars": [2, 4, 10], "body_chars": _chars(int(w / 14) * 2)}, True


def _solve_media(b, w, h, ctx, prior, force):
    w_px, h_px = max(1.0, float(w)), max(1.0, float(h))
    fit = "cover" if b["props"].get("fit") == "cover" else "contain"
    grid = {"box_px": [round(w_px), round(h_px)], "aspect": round(w_px / h_px, 4),
            "min_px": [max(320, round(w_px)), max(240, round(h_px))], "suggested_fit": fit}
    return {}, grid, {}, True


_SOLVERS = {"table": _solve_table, "text": _solve_text, "stat": _solve_stat, "chart": _solve_chart,
            "flow": _solve_flow, "icon": _solve_icon, "media": _solve_media, "free_svg": _solve_media}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _context(g):
    style = g["style"]
    ts = dict(_TYPE_SCALE, body_px=15 if style.get("density") == "sparse" else 14)
    ts.update(style.get("type_scale") or {})
    return {"ts": ts, "title_px": float(ts["title_px"]), "density": style.get("density", "balanced")}


def _align_groups(g, by_id):
    """Union sibling blocks of one kind (+ text variant) sharing a row or a column."""
    cands = [b for b in g["blocks"] if b["kind"] not in ("group", "media", "free_svg")]
    parent = {b["id"]: b["id"] for b in cands}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def sig(b):
        return (b["kind"], b["props"].get("variant", "prose") if b["kind"] == "text" else None)

    for i, a in enumerate(cands):
        for c in cands[i + 1:]:
            if sig(a) != sig(c) or (a["kind"] == "text" and sig(a)[1] == "title"):
                continue
            (x1, y1, w1, h1), (x2, y2, w2, h2) = a["box"], c["box"]
            row = abs(y1 - y2) <= _ROW_TOL_POS and abs(h1 - h2) <= _ROW_TOL_SIZE
            col = abs(x1 - x2) <= _ROW_TOL_POS and abs(w1 - w2) <= _ROW_TOL_SIZE
            if row or col:
                parent[find(c["id"])] = find(a["id"])
    members: dict[str, list[str]] = {}
    for b in cands:
        members.setdefault(find(b["id"]), []).append(b["id"])
    out, k = {}, 0
    for b in cands:  # deterministic: graph order of each group's first member
        root = find(b["id"])
        if root in out or len(members[root]) < 2:
            continue
        out[root] = (f"ag_{b['kind']}_{k}", members[root])
        k += 1
    return {gid: ids for gid, ids in out.values()}


def _merge(solved: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    out = dict(solved)
    for key in ("type", "grid", "budget"):
        if isinstance(prior.get(key), dict):
            out[key] = {**solved[key], **prior[key]}
    for key in ("sparse_ok", "source"):
        if key in prior:
            out[key] = prior[key]
    if prior.get("align_group"):
        out["align_group"] = prior["align_group"]
    override = prior.get("override")
    if isinstance(override, dict):
        for key in ("type", "grid", "budget"):
            if isinstance(override.get(key), dict):
                out[key] = {**out[key], **override[key]}
        out["override"] = override
    for key, val in prior.items():  # legacy custom keys pass through untouched
        if key not in out and key not in ("solver",):
            out[key] = val
    return out


# ---------------------------------------------------------------------------
# memoppt.prefs/1 consumption (active rules tighten budgets; hints are advisory only)
# ---------------------------------------------------------------------------

_ROLE_OF_VARIANT = {"title": "title", "footer": "footer", "kicker": "kicker", "nav_strip": "nav", "nav_rail": "nav",
                    "formula": "formula", "bullets": "body", "prose": "body", "note": "body"}
_PRIMARY_CHARS = {"title": ("title_chars",)}
_FONT_KEY = {"title": ("title_px", 24, 56), "footer": ("label_px", 12, 16), "kicker": ("label_px", 12, 16),
             "nav": ("label_px", 12, 16), "formula": ("formula_px", 18, 40)}
_KIND_FONT = {"table": ("cell_px", 13, 24), "stat": ("label_px", 12, 16), "chart": ("axis_px", 11, 14),
              "flow": ("body_px", 13, 18), "icon": ("body_px", 14, 18)}


def block_role(b: dict[str, Any]) -> str:
    if b["kind"] == "text":
        return _ROLE_OF_VARIANT.get(b["props"].get("variant", "prose"), "body")
    return b["kind"]


def _triples(budget: dict[str, Any]) -> list[str]:
    return [k for k, v in budget.items() if isinstance(v, list) and len(v) == 3
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)]


def _primary_fields(role: str, budget: dict[str, Any]) -> list[str]:
    keys = _triples(budget)
    pref = _PRIMARY_CHARS.get(role) or ("chars", "body_chars", "item_chars", "step_body_chars", "label_chars")
    return [next(k for k in pref if k in keys)] if any(k in keys for k in pref) else []


def _apply_max_chars(tri: list[int], val: float) -> list[int]:
    lo, tgt, hi = tri
    new_hi = max(1, min(int(hi), int(val)))
    new_tgt = min(int(tgt), new_hi - 2 if new_hi - 2 > 0 else new_hi)
    return [min(int(lo), new_tgt), new_tgt, new_hi]


def _apply_scale(tri: list[int], val: float) -> list[int]:
    phys = int(tri[2])
    s = max(0.6, min(1.15, float(val)))
    hi = max(1, min(phys, round(tri[2] * s)))
    tgt = max(1, min(hi, round(tri[1] * s)))
    return [max(1, min(tgt, round(tri[0] * s))), tgt, hi]


def _font_spec(b: dict[str, Any], role: str, type_: dict[str, Any], density: str):
    if role in _FONT_KEY:
        return _FONT_KEY[role]
    if b["kind"] == "text":
        key = "body_px"
        return key, (13 if density == "dense" else 14), 24
    return _KIND_FONT.get(b["kind"])


def apply_prefs_to_slot(b: dict[str, Any], slot: dict[str, Any], prefs: dict[str, Any] | None, *,
                        genre: str | None = None, density: str = "balanced") -> tuple[dict[str, Any], list[str]]:
    """Apply active role/block_kind rules to one solved slot. Never exceeds the physical solved capacity."""
    import prefs_contract  # noqa: E402 - tiny stateless module
    role = block_role(b)
    hits: list[str] = []
    rules = prefs_contract.rules_for(prefs, target_kind="role", targets=(role,), genre=genre) + \
        prefs_contract.rules_for(prefs, target_kind="block_kind", targets=(b["kind"],), genre=genre)
    if not rules or b["kind"] in ("group", "media", "free_svg"):
        return slot, hits
    slot = {**slot, "type": dict(slot["type"]), "budget": dict(slot["budget"])}
    bu = slot["budget"]
    for r in sorted(rules, key=lambda r: (("budget_scale", "max_chars", "font_shift").index(r["effect"])
                                          if r["effect"] in ("budget_scale", "max_chars", "font_shift") else 9,
                                          r["rule_id"])):
        eff, val = r["effect"], r["value"]
        if eff == "max_chars":
            fields = _primary_fields(role, bu)
            for k in fields:
                bu[k] = _apply_max_chars(bu[k], val)
        elif eff == "budget_scale":
            fields = _triples(bu)
            for k in fields:
                bu[k] = _apply_scale(bu[k], val)
        elif eff == "font_shift":
            spec = _font_spec(b, role, slot["type"], density)
            fields = []
            if spec and isinstance(slot["type"].get(spec[0]), (int, float)):
                key, lo, hi = spec
                old = int(slot["type"][key])
                new = int(max(min(lo, old), min(max(hi, old), old + int(val))))
                if new != old:
                    slot["type"][key] = new
                    fields = [key]
                    if new > old:  # larger type -> proportionally fewer characters fit
                        for k in _triples(bu):
                            bu[k] = _apply_scale(bu[k], max(0.6, old / new))
        else:
            continue
        if fields:
            hits.append(r["rule_id"])
    if hits:
        slot["prefs_applied"] = hits
        slot["prefs_sha256"] = prefs.get("prefs_sha256")
    return slot, hits


def advisory_hints(graph: dict[str, Any], prefs: dict[str, Any] | None, *, genre: str | None = None) -> list[str]:
    """Human-readable hint lines for ``status == "hint"`` rules (numeric budgets stay untouched)."""
    import prefs_contract
    out = []
    for b in graph["blocks"]:
        if b["kind"] == "group":
            continue
        role = block_role(b)
        rules = prefs_contract.rules_for(prefs, target_kind="role", targets=(role,), status="hint", genre=genre) + \
            prefs_contract.rules_for(prefs, target_kind="block_kind", targets=(b["kind"],), status="hint",
                                     genre=genre)
        for r in rules:
            out.append(f"{b['id']} [{r['target_kind']}={r['target']}] hint {r['effect']}={r['value']} "
                       f"(support {r['support']}, {r['rule_id']})")
    return out


def safe_margins(area):
    """Accept prepare's CSS names and recipe's short names, in canvas pixels."""
    area = area or {}
    safe = {k[0]: area.get(k, area.get(k[0], 0)) for k in ("left", "top", "right", "bottom")}
    if (any(type(n) not in (int, float) or not math.isfinite(n) or n < 0 for n in safe.values())
            or safe["l"] + safe["r"] >= 1280 or safe["t"] + safe["b"] >= 720):
        raise ValueError("invalid_safe_area")
    return safe


def fit_safe_area(graph, area):
    """Project absolute boxes once. Relative children inherit their parent's new bounds."""
    safe = safe_margins(area)
    if not any(safe.values()):
        return graph
    sx = 1 - (safe["l"] + safe["r"]) / 1280
    sy = 1 - (safe["t"] + safe["b"]) / 720
    blocks = []
    for b in graph["blocks"]:
        if b.get("parent") and b["props"].get("relative"):
            blocks.append(b)
            continue
        x, y, w, h = b["box"]
        blocks.append(dict(b, box=[safe["l"]/1280 + sx*x, safe["t"]/720 + sy*y, sx*w, sy*h]))
    return dict(graph, blocks=blocks)


def solve_block_slots(graph: dict[str, Any], *, _plan: Any = None, prefs: dict[str, Any] | None = None,
                      genre: str | None = None, safe_area_px=None) -> dict[str, dict[str, Any]]:
    """Solve the typed slot contract (type / grid / budget / align_group) of every non-group block.

    ``prefs`` (``memoppt.prefs/1``) applies only ``active`` rules; ``hint`` rules never change numbers.
    """
    if prefs:
        import prefs_contract
        prefs = prefs_contract.validate_prefs(prefs)
    if _plan is None:
        g = block_graph.validate_block_graph(graph)
        if safe_area_px:
            g = fit_safe_area(g, safe_area_px)
        from block_compiler import _Plan  # lazy: block_compiler imports this module
        _plan = _Plan(g)
    else:
        g = graph
    ctx = _context(g)
    by_id = {b["id"]: b for b in g["blocks"]}
    groups = _align_groups(g, by_id)
    group_of = {bid: gid for gid, ids in groups.items() for bid in ids}

    def solve(b, force=None):
        _, _, w, h = _plan.content(b["id"])
        prior = b.get("slots") or {}
        c = dict(ctx, grouped=b["id"] in group_of)
        type_, grid, budget, sparse = _SOLVERS[b["kind"]](b, w, h, c, prior, force)
        grid = {"content_w_px": round(w, 1), "content_h_px": round(h, 1), **grid}
        slot = {"solver": SOLVER_VERSION, "align_group": group_of.get(b["id"]), "sparse_ok": bool(sparse),
                "type": type_, "grid": grid, "budget": budget, "source": "solver"}
        return _merge(slot, prior) if prior else slot

    out = {b["id"]: solve(b) for b in g["blocks"] if b["kind"] != "group"}
    for gid, ids in groups.items():
        keys = set.intersection(*(set(out[i]["type"]) for i in ids))
        force = {k: min(out[i]["type"][k] for i in ids) for k in keys
                 if all(isinstance(out[i]["type"][k], (int, float)) for i in ids)}
        if any(out[i]["type"].get(k) != v for i in ids for k, v in force.items()):
            for i in ids:
                out[i] = solve(by_id[i], force)
    if prefs and prefs.get("rules"):
        for bid in out:
            out[bid], _ = apply_prefs_to_slot(by_id[bid], out[bid], prefs, genre=genre, density=ctx["density"])
    return out


def _range(ch: list[int]) -> str:
    return f"{ch[0]}-{ch[2]}字"


def _brief_line(bid: str, kind: str, slot: dict[str, Any], b: dict[str, Any]) -> str:
    t, gr, bu = slot["type"], slot["grid"], slot["budget"]
    tag = f" ({slot['align_group']})" if slot.get("align_group") else ""
    if kind == "table":
        ratios = ":".join(str(round(r * 100)) for r in gr.get("col_ratios", []))
        cols = ", ".join(f"列{i + 1}: {_range(c['chars'])}" for i, c in enumerate(bu.get("cols", [])))
        return (f"{bid} [table] {gr.get('body_rows')}行×{gr.get('cols')}列 | cell={t.get('cell_px')}px "
                f"row_h={gr.get('row_h_px')}px ({ratios}) | {cols}{tag}")
    if kind == "text":
        v = b["props"].get("variant", "prose")
        if v == "title":
            return f"{bid} [text/title] title={t['title_px']}px | 标题 {_range(bu['title_chars'])}{tag}"
        if gr.get("inline_label"):
            return (f"{bid} [text/{v}] 单行横排 小标题：正文 | body={t['body_px']}px | 合计 {_range(bu['chars'])}"
                    f"{tag}")
        if v == "bullets":
            return (f"{bid} [text/bullets] {bu['items']}条 | body={t['body_px']}px | 每条 "
                    f"{_range(bu['item_chars'])}{tag}")
        if "body_chars" in bu:
            return (f"{bid} [text/{v}] heading={t['heading_px']}px body={t['body_px']}px | 标题 "
                    f"{_range(bu['heading_chars'])}, 正文 {_range(bu['body_chars'])}{tag}")
        key = next((k for k in ("chars", "item_chars") if k in bu), None)
        return f"{bid} [text/{v}] " + (f"{_range(bu[key])}" if key else "") + tag
    if kind == "stat":
        return f"{bid} [stat] num={t['num_px']}px label={t['label_px']}px | 标签 {_range(bu['label_chars'])}{tag}"
    if kind == "flow":
        return (f"{bid} [flow] {gr['steps']}步 | 步骤名 {_range(bu['step_title_chars'])}, 说明 "
                f"{_range(bu['step_body_chars'])}{tag}")
    if kind == "chart":
        return f"{bid} [chart] axis={t['axis_px']}px | 类目≤{bu['cat_max_chars']}字{tag}"
    if kind == "media" and gr.get("box_px"):
        bw, bh = gr["box_px"]
        return f"{bid} [media] {bw}x{bh}px aspect={gr['aspect']} | fit={gr['suggested_fit']}{tag}"
    return f"{bid} [{kind}]{tag}"


def format_slot_brief(graph: dict[str, Any], *, archetype_id: str | None = None,
                      prefs: dict[str, Any] | None = None, genre: str | None = None) -> dict[str, Any]:
    """Concise per-block slot brief for a copy-writing host (sizes, grids and character budgets)."""
    g = block_graph.validate_block_graph(graph)
    if prefs:
        import prefs_contract
        prefs = prefs_contract.validate_prefs(prefs)
    prefs = prefs if prefs and prefs["rules"] else None  # an empty snapshot is identical to no prefs
    slots = solve_block_slots(g, prefs=prefs, genre=genre)
    by_id = {b["id"]: b for b in g["blocks"]}
    lines = [_brief_line(bid, by_id[bid]["kind"], slot, by_id[bid]) for bid, slot in slots.items()]
    hints = advisory_hints(g, prefs, genre=genre) if prefs else []
    applied = sorted({r for s in slots.values() for r in s.get("prefs_applied", ())})
    text = "\n".join(lines + ([f"提示(advisory): {h}" for h in hints]))
    return {"solver": SOLVER_VERSION, "archetype_id": archetype_id, "slots_by_id": slots,
            "summary_lines": lines, "text_brief": text, "advisory_hints": hints,
            "prefs_applied": {"rule_ids": applied, "prefs_sha256": prefs.get("prefs_sha256") if prefs else None}}


# ---------------------------------------------------------------------------
# Binding audit
# ---------------------------------------------------------------------------

def _u(value: Any) -> float:
    return round(_units(_raw(value)), 1) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else 0.0


def _head(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    return item.get("title") or item.get("label") or item.get("heading") or item.get("name")


def _bod(item: Any) -> Any:
    return item.get("body") or item.get("description") or item.get("detail") if isinstance(item, dict) else None


def audit_bindings_budget(graph: dict[str, Any], bindings: dict[str, Any], *,
                          _slots: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Check bound copy lengths against the solved ``budget`` of every bound block."""
    if _slots is None:
        g = block_graph.validate_block_graph(graph)
        slots = solve_block_slots(g)
    else:
        g, slots = graph, _slots
    by_id = {b["id"]: b for b in g["blocks"]}
    src = bindings.get("blocks") if isinstance(bindings, dict) and isinstance(bindings.get("blocks"), dict) \
        else (bindings if isinstance(bindings, dict) else {})
    over, under, mismatch, checked = [], [], [], 0

    def check(bid, field, units, budget, sparse):
        if not budget or units <= 0:
            return
        lo, tgt, hi = budget
        base = {"block_id": bid, "field": field, "units": units, "min": lo, "target": tgt, "max": hi}
        if units > hi:
            over.append({**base, "delta": round(hi - units, 1),
                         "hint": f"shorten {field} by ~{math.ceil(units - tgt)} chars (target {tgt})"})
        elif units < lo and not sparse:
            under.append({**base, "delta": round(lo - units, 1),
                          "hint": f"expand {field} by ~{math.ceil(tgt - units)} chars (target {tgt})"})

    for bid, data in src.items():
        if bid not in slots:
            continue
        if isinstance(data, (str, int, float)) and not isinstance(data, bool):
            data = {"body": str(data)}
        if not isinstance(data, dict):
            continue
        b, slot = by_id[bid], slots[bid]
        bu, gr, sparse = slot["budget"], slot["grid"], bool(slot.get("sparse_ok"))
        kind, v = b["kind"], b["props"].get("variant", "prose")
        checked += 1
        if kind == "text":
            body = data.get("body") or data.get("text")
            head = data.get("heading") or data.get("title")
            if v == "title":
                check(bid, "title", _u(data.get("title")), bu.get("title_chars"), True)
                check(bid, "subtitle", _u(data.get("subtitle")), bu.get("subtitle_chars"), True)
            elif v == "bullets":
                items = data.get("items") if isinstance(data.get("items"), list) else []
                if "count" in b["props"] and len(items) != bu.get("items"):
                    mismatch.append({"block_id": bid, "field": "items", "units": len(items),
                                     "min": bu.get("items"), "target": bu.get("items"), "max": bu.get("items"),
                                     "delta": bu.get("items", 0) - len(items),
                                     "hint": f"provide exactly {bu.get('items')} items"})
                for i, it in enumerate(items):
                    check(bid, f"items[{i}]", _u(_head(it)) + _u(_bod(it)), bu.get("item_chars"), sparse)
            elif gr.get("inline_label"):
                check(bid, "heading+body", _u(head) + _u(body if not isinstance(body, list) else " ".join(
                    map(str, body))), bu.get("chars"), sparse)
            elif "body_chars" in bu:
                check(bid, "heading", _u(head), bu.get("heading_chars"), True)
                texts = body if isinstance(body, list) else [body]
                check(bid, "body", sum(_u(t) for t in texts), bu.get("body_chars"), sparse)
            elif v in ("nav_strip", "nav_rail"):
                for i, it in enumerate(data.get("items") or []):
                    check(bid, f"items[{i}]", _u(_head(it)), bu.get("item_chars"), True)
            elif "chars" in bu:
                texts = body if isinstance(body, list) else [body or data.get("label") or head]
                check(bid, "body", sum(_u(t) for t in texts), bu.get("chars"), True)
        elif kind == "table":
            rows = data.get("rows") if isinstance(data.get("rows"), list) else []
            cols = bu.get("cols") or []
            if rows and len(rows) != gr.get("body_rows"):
                mismatch.append({"block_id": bid, "field": "rows", "units": len(rows), "min": gr.get("body_rows"),
                                 "target": gr.get("body_rows"), "max": gr.get("body_rows"),
                                 "delta": gr.get("body_rows", 0) - len(rows),
                                 "hint": "row count differs from the solved grid; rows are re-stretched to fill"})
            for ri, row in enumerate(rows):
                if not isinstance(row, list):
                    continue
                for ci, cell in enumerate(row[:len(cols)]):
                    if isinstance(cell, dict) and ("fact" in cell or "value" in cell):
                        continue
                    check(bid, f"rows[{ri}][{ci}]", _u(_head(cell) if isinstance(cell, dict) else cell),
                          cols[ci]["chars"], sparse or bool(cols[ci].get("sparse")))
        elif kind == "stat":
            for i, it in enumerate(data.get("items") or []):
                check(bid, f"items[{i}].label", _u(_head(it)), bu.get("label_chars"), True)
        elif kind == "flow":
            steps = data.get("steps") if isinstance(data.get("steps"), list) else []
            for i, st in enumerate(steps):
                check(bid, f"steps[{i}].title", _u(_head(st)), bu.get("step_title_chars"), sparse)
                check(bid, f"steps[{i}].body", _u(_bod(st)), bu.get("step_body_chars"), sparse)
        elif kind == "chart":
            hi = bu.get("cat_max_chars")
            for i, cat in enumerate(data.get("categories") or []):
                check(bid, f"categories[{i}]", _u(_head(cat)), [1, 2, hi] if hi else None, True)
    severe = any(i["units"] > 1.3 * i["max"] for i in over)
    status = "failed" if severe else ("warn" if over or under or mismatch else "passed")
    return {"status": status, "solver": SOLVER_VERSION, "checked_blocks": checked, "over_budget": over,
            "under_budget": under, "items_mismatch": mismatch}
