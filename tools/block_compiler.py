"""Composable multi-panel Block-Graph compiler (``memoppt.blueprint/2`` -> one editable 1280x720 slide).

Every block of a validated Block-Graph is compiled from its own normalized ``box`` (with ``parent``
nesting, ``overlay_of`` / ``straddle`` edge overlays and ``z`` order) into native ``<p>`` text plus
text-free ``<svg data-ppt="diagram">`` decoration. Every emitted element carries
``data-ppt-block-id`` / ``data-ppt-block-kind`` so downstream topology checks can verify coverage;
every declared relation is drawn as its own directed SVG carrying ``data-ppt-relation``.

Numbers are never printed: facts are emitted as ``data-fact`` slots for ``html_fact_inject`` and
``fact_values`` only drive text-free bar geometry.
"""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_graph  # noqa: E402
import prefs_contract  # noqa: E402
import slot_solver  # noqa: E402
import visual_media  # noqa: E402
from archetype_compiler import (  # noqa: E402
    _contrast, _ensure_contrast, _fact_values, _fit, _fmt_num, _mix, _num, _plain, _raw, _units,
    derive_tokens,
)

BLOCK_COMPILER_VERSION = "2.0"
_W, _H = 1280, 720
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_PAD = {"none": 0, "hairline": 14, "tint": 14, "solid": 14, "bubble": 14, "chevron": 10,
        "elevated": 18, "ruled": 14, "accent_left": 16, "dashed": 14, "bracket": 0}
# v5.2 consulting typography scale (px); ``style.type_scale`` overrides, deck_lint role floors still apply.
_TYPE_SCALE = {"title_px": 36, "subtitle_px": 19, "heading_px": 20, "body_px": 14, "label_px": 12, "footer_px": 12}
# v5.1 consulting frames are always native ``div[data-ppt="shape"]``; the legacy rectangular frames
# switch to native shapes with ``props.native_frame`` (their v5.0 SVG grammar stays the default).
_NATIVE_FRAMES = ("elevated", "ruled", "accent_left", "dashed")
_RECT_FRAMES = ("hairline", "tint", "solid") + _NATIVE_FRAMES
_MULTI_CHARTS = {"column_grouped": "column", "bar_grouped": "bar", "line_series": "line",
                 "bar_stacked": "bar_stacked", "column_stacked": "column_stacked",
                 "combo_column_line": "combo_column_line"}
_BAR_TYPES = ("column", "bar", "bar_stacked", "column_stacked")
_SHORT_FRAMES = ("solid", "hairline", "tint")
_STRIP_H, _STRIP_GAP = slot_solver.STRIP_HEIGHT, slot_solver.STRIP_GAP
_SPARK_H, _ALERT_ROOM = 26, 34
_SHADOW = "0 8px 24px rgba(15,23,42,0.09)"
_HEADER_H = {"none": 0, "text": 24, "pill": 28, "tab": 28, "rule": 30}
_TAIL = 14
# deck_lint role floors (pt * 4/3, rounded up to whole px).
_ROLE_MIN_PX = {"title": 27, "subtitle": 19, "kpi": 38, "body": 14, "banner": 15, "label": 12, "kpi?": 14}
_SVG_TAGS = {"g", "path", "circle", "rect", "ellipse", "line", "polyline", "polygon", "defs",
             "lineargradient", "stop"}
_SVG_FORBIDDEN = re.compile(
    r"<\s*/?\s*(text|tspan|image|foreignobject|script|style|a|use|iframe)\b|href|\bon\w+\s*=|javascript:|"
    r"https?:|data:|url\(\s*['\"]?(?!#)", re.I)
_ICON_PATHS = {
    "balance": '<path d="M24 8V40M15 40H33M9 14H39"/><path d="M9 14L4 27H14ZM39 14L34 27H44Z"/>'
               '<circle cx="24" cy="9" r="2.5"/>',
    "shield": '<path d="M24 5L39 11V23C39 32 32.5 39 24 43C15.5 39 9 32 9 23V11Z"/><path d="M17 24L22 29L31 19"/>',
    "bolt": '<path d="M27 5L12 27H23L20 43L36 20H25Z"/>',
    "chip": '<rect x="13" y="13" width="22" height="22" rx="3"/><rect x="19" y="19" width="10" height="10" rx="1.5"/>'
            '<path d="M18 13V7M24 13V7M30 13V7M18 41V35M24 41V35M30 41V35M13 18H7M13 24H7M13 30H7M41 18H35M41 24H35'
            'M41 30H35"/>',
    "layers": '<path d="M24 8L42 17L24 26L6 17Z"/><path d="M6 24L24 33L42 24"/><path d="M6 31L24 40L42 31"/>',
    "target": '<circle cx="24" cy="24" r="17"/><circle cx="24" cy="24" r="10"/><circle cx="24" cy="24" r="3"/>',
    "arrow": '<path d="M8 24H38M29 15L38 24L29 33"/>',
    "clock": '<circle cx="24" cy="24" r="17"/><path d="M24 13V24L31 29"/>',
    "people": '<circle cx="18" cy="16" r="6"/><circle cx="33" cy="18" r="5"/>'
              '<path d="M6 40C6 31 11 26 18 26S30 31 30 40M30 28C37 28 42 32 42 40"/>',
    "globe": '<circle cx="24" cy="24" r="17"/><path d="M7 24H41M24 7C17 13 17 35 24 41M24 7C31 13 31 35 24 41"/>',
    "chart": '<path d="M8 8V40H41"/><rect x="14" y="26" width="6" height="14"/><rect x="24" y="18" width="6" height="22"/>'
             '<rect x="34" y="11" width="6" height="29"/>',
    "check": '<circle cx="24" cy="24" r="17"/><path d="M16 24L22 30L33 18"/>',
    "spark": '<path d="M24 5L28 20L43 24L28 28L24 43L20 28L5 24L20 20Z"/>',
    "briefcase": '<rect x="6" y="15" width="36" height="25" rx="3"/><path d="M18 15V10H30V15M6 25H42"/>',
    "heart": '<path d="M24 41L9 26C4 21 5 12 12 10C17 8.5 21 11 24 15C27 11 31 8.5 36 10C43 12 44 21 39 26Z"/>',
    "compass": '<circle cx="24" cy="24" r="17"/><path d="M31 17L27 27L17 31L21 21Z"/>',
}
_NODE_ICONS = ("target", "layers", "chip", "bolt", "shield", "clock", "arrow", "balance")


# ---------------------------------------------------------------------------
# Small geometry / markup helpers
# ---------------------------------------------------------------------------

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _r(v):
    return round(v, 1)


def _clamp_rect(rect, area):
    x, y, w, h = rect
    ax, ay, aw, ah = area
    w, h = min(w, aw), min(h, ah)
    return [_clamp(x, ax, ax + aw - w), _clamp(y, ay, ay + ah - h), w, h]


def _overlap(a, b):
    ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return ox * oy if ox > 0 and oy > 0 else 0.0


def _water_fill(needs, total):
    """Heights ``>= needs`` summing to ``total`` that stay as even as possible (taller rows keep their need)."""
    if not needs:
        return []
    t = total / len(needs)
    for _ in range(len(needs)):
        fixed = [n for n in needs if n > t]
        free = len(needs) - len(fixed)
        if not free:
            break
        nt = (total - sum(fixed)) / free
        if abs(nt - t) < 1e-6:
            break
        t = nt
    return [max(float(n), t) for n in needs]


def _text_w(raw, size):
    """Conservative single-line width estimate (px)."""
    return _units(_raw(raw)) * size * 1.12 + 2


def sanitize_free_svg(markup: str) -> str:
    """Accept only text-free vector primitives (no ``<text>``/``<image>``/``href``/scripts/external urls)."""
    if not isinstance(markup, str) or len(markup) > 20000:
        raise ValueError("unsafe_free_svg")
    if _SVG_FORBIDDEN.search(markup):
        raise ValueError("unsafe_free_svg")
    for tag in re.findall(r"<\s*/?\s*([A-Za-z][\w:-]*)", markup):
        if tag.lower() not in _SVG_TAGS:
            raise ValueError("unsafe_free_svg")
    if re.search(r">\s*[^<\s][^<]*<", markup) or re.search(r"^[^<]*[^<\s][^<]*<", markup.strip()):
        raise ValueError("unsafe_free_svg")  # character data would be text inside the diagram
    return markup


_BINDING_SCHEMA_HINTS = {
    "text": "{'title'?, 'body'?, 'bullets'?: [...], 'heading'?, 'subtitle'?}",
    "stat": "{'items': [{'label', 'fact'|'value', 'unit'?, 'note'?}], 'heading'?}",
    "chart": "{'categories': [...], 'series': [{'name', 'values': [...]}]} or {'items': [...]}",
    "flow": "{'steps': [{'title', 'body'?}], 'heading'?}",
    "table": "{'headers': [...], 'rows': [[...]]}",
    "media": "{'subject', 'slot_id'?, 'caption'?}",
    "icon": "{'label'?, 'icon_kind'?}",
}


def _block_binding_hint(block: dict[str, Any]) -> str:
    return f"{block['id']} ({block['kind']}): {_BINDING_SCHEMA_HINTS.get(block['kind'], '{...}')}"


def _bind(raw, graph):
    if not isinstance(raw, dict):
        raise ValueError("invalid_bindings")
    src = raw["blocks"] if isinstance(raw.get("blocks"), dict) else raw
    ids = {b["id"] for b in graph["blocks"]}
    unknown = sorted(set(src) - ids)
    if unknown:
        expected = ", ".join(f"{b['id']}[{b['kind']}]" for b in graph["blocks"] if b["kind"] != "group")
        raise ValueError(
            "unknown_binding_block: " + ",".join(unknown)
            + f" (expected block ids: {expected}; wrap block content under {{\"page_id\": \"p01\", \"blocks\": {{...}}}} or run `memoppt slot-brief`)"
        )
    out = {}
    for bid, val in src.items():
        if isinstance(val, (str, int, float)) and not isinstance(val, bool):
            val = {"body": str(val)}
        if not isinstance(val, dict):
            raise ValueError("invalid_binding: " + bid)
        out[bid] = val
    return out


def _item(value):
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return {"label": str(value)}
    if not isinstance(value, dict):
        raise ValueError("invalid_binding_item")
    return value


def _items(binding, key="items"):
    raw = binding.get(key) or []
    if not isinstance(raw, list):
        raise ValueError("invalid_binding_items")
    return [_item(v) for v in raw]


def _heading(item):
    return item.get("title") or item.get("label") or item.get("heading") or item.get("name")


def _body(item):
    return item.get("body") or item.get("description") or item.get("detail")


# ---------------------------------------------------------------------------
# Layout planner (shared by the compiler and the synthetic trial generator)
# ---------------------------------------------------------------------------

class _Plan:
    def __init__(self, graph):
        self.g = graph
        self.t = derive_tokens(graph["style"])
        self.by_id = {b["id"]: b for b in graph["blocks"]}
        self.index = {b["id"]: i for i, b in enumerate(graph["blocks"])}
        self.children = {bid: [] for bid in self.by_id}
        self.overlays = {bid: [] for bid in self.by_id}
        for b in graph["blocks"]:
            if b.get("parent"):
                self.children[b["parent"]].append(b["id"])
            if b.get("overlay_of"):
                self.overlays[b["overlay_of"]].append(b["id"])
        self.order = self._topo()
        self.depth = {}
        for bid in self.order:
            b = self.by_id[bid]
            self.depth[bid] = self.depth[b["parent"]] + 1 if b.get("parent") else 0
        self.eff_z = {}
        for bid in self.order:
            b = self.by_id[bid]
            z = b["z"]
            if b.get("parent"):
                z = max(z, self.eff_z[b["parent"]])
            if b.get("overlay_of"):
                z = max(z, self.eff_z[b["overlay_of"]] + 1)
            self.eff_z[bid] = z
        self.rect = {}
        for bid in self.order:
            self.rect[bid] = self._place(self.by_id[bid])
        self.inset = {bid: [0.0, 0.0, 0.0, 0.0] for bid in self.by_id}  # top, right, bottom, left
        self.avoid = {bid: [] for bid in self.by_id}
        for bid, overs in self.overlays.items():
            body = self.body(bid)
            pad_x, pad_y = self.pads(bid)
            for oid in overs:
                o = self.rect[oid]
                side = self.by_id[oid].get("straddle")
                if side == "top" and _overlap(o, body):
                    self.inset[bid][0] = max(self.inset[bid][0], o[1] + o[3] - body[1] + 6 - pad_y)
                elif side == "bottom" and _overlap(o, body):
                    self.inset[bid][2] = max(self.inset[bid][2], body[1] + body[3] - o[1] + 6 - pad_y)
                elif side == "left" and _overlap(o, body):
                    self.inset[bid][3] = max(self.inset[bid][3], o[0] + o[2] - body[0] + 6 - pad_x)
                elif side == "right" and _overlap(o, body):
                    self.inset[bid][1] = max(self.inset[bid][1], body[0] + body[2] - o[0] + 6 - pad_x)
                else:
                    self.avoid[bid].append(o)

    def _topo(self):
        done, out = set(), []

        def visit(bid, stack):
            if bid in done:
                return
            if bid in stack:
                raise ValueError("block_ref_cycle: " + bid)
            b = self.by_id[bid]
            for ref in (b.get("parent"), b.get("overlay_of")):
                if ref:
                    visit(ref, stack | {bid})
            done.add(bid)
            out.append(bid)

        for b in self.g["blocks"]:
            visit(b["id"], frozenset())
        return out

    def frame(self, bid):
        return self.by_id[bid]["frame"]

    def pads(self, bid):
        """``(horizontal, vertical)`` frame padding; wide elevated cards get executive breathing room."""
        frame = self.by_id[bid]["frame"]
        if frame == "elevated" and self.rect[bid][2] >= 260:
            return 24.0, 22.0
        if self.short_frame(bid):
            return _PAD[frame], 4.0
        return _PAD[frame], _PAD[frame]

    def short_frame(self, bid):
        """Single-line framed text (badge / kicker bar / strip, ``h <= 48px``): 4px vertical padding, centred."""
        b = self.by_id[bid]
        _, _, w, h = self.rect[bid]
        return b["kind"] == "text" and b["frame"] in _SHORT_FRAMES and h <= 48 and w >= max(80.0, 2 * h)

    def header_h(self, bid):
        b = self.by_id[bid]
        if b["header"] == "none":
            return 0
        if b["header"] == "pill" and b["props"].get("header_straddle"):
            return 0
        return _HEADER_H[b["header"]] + 8

    def _place(self, b):
        x, y, w, h = b["box"]
        rect = [x * _W, y * _H, w * _W, h * _H]
        parent = b.get("parent")
        if parent:
            px, py, pw, ph = self.body(parent)
            top = self.header_h(parent)
            if b["props"].get("relative"):
                rect = [px + x * pw, py + top + y * (ph - top), w * pw, h * (ph - top)]
            if rect[1] < py + top:
                cut = py + top - rect[1]
                rect = [rect[0], py + top, rect[2], max(16.0, rect[3] - cut)]
            rect = _clamp_rect(rect, [px, py + top, pw, max(16.0, ph - top)])
        target, side = b.get("overlay_of"), b.get("straddle")
        if target and side:
            tx, ty, tw, th = self.rect[target]
            if side == "top":
                rect[1] = ty - rect[3] / 2
            elif side == "bottom":
                rect[1] = ty + th - rect[3] / 2
            elif side == "left":
                rect[0] = tx - rect[2] / 2
            elif side == "right":
                rect[0] = tx + tw - rect[2] / 2
            else:
                rect = _clamp_rect(rect, [tx, ty, tw, th])
        return [_r(v) for v in _clamp_rect(rect, [0, 0, _W, _H])]

    def body(self, bid):
        """Frame body rect (the block rect minus a bubble tail)."""
        x, y, w, h = self.rect[bid]
        b = self.by_id[bid]
        if b["frame"] == "bubble":
            tail = b["tail"]
            if tail in ("bottom_left", "bottom_right"):
                return [x, y, w, h - _TAIL]
            if tail == "left":
                return [x + _TAIL, y, w - _TAIL, h]
            if tail == "right":
                return [x, y, w - _TAIL, h]
        return [x, y, w, h]

    def inner(self, bid):
        x, y, w, h = self.body(bid)
        b = self.by_id[bid]
        pad_x, pad = self.pads(bid)
        t, rgt, btm, lft = self.inset[bid]
        pl = pr = pad_x
        if b["frame"] == "chevron":
            pl, pr = h * 0.32 + 12, h * 0.5 + 8
        elif b["frame"] != "none" and b["props"].get("shape") == "pill":
            pad, pl, pr = 2, max(10.0, h / 2), max(10.0, h / 2)
        top = pad + max(0.0, t)
        if b["header"] == "pill" and b["props"].get("header_straddle"):
            top = max(top, 14 + 6)
        return [x + pl + max(0.0, lft), y + top, max(8.0, w - pl - pr - max(0.0, lft) - max(0.0, rgt)),
                max(8.0, h - top - pad - max(0.0, btm))]

    def content(self, bid):
        x, y, w, h = self.inner(bid)
        hh = self.header_h(bid)
        return [x, y + hh, w, max(8.0, h - hh)]

    def emit_order(self):
        return sorted(self.order, key=lambda bid: (self.eff_z[bid], self.depth[bid], self.index[bid]))


# ---------------------------------------------------------------------------
# Compiler
# ---------------------------------------------------------------------------

_COVER_SAFE_DISTORTION = 0.15


def resolve_media_fit(fit: str | None, *, asset_kind: str | None = None, distortion: float | None = None) -> str:
    """Media ``object-fit``: never ``fill``. ``auto`` is ``contain`` (screenshots, charts, diagrams, logos,
    unknown) and only becomes ``cover`` for photos whose crop distortion is low."""
    if fit in ("contain", "cover"):
        return fit
    if asset_kind == "photo" and distortion is not None and 0 <= distortion <= _COVER_SAFE_DISTORTION:
        return "cover"
    return "contain"


_WARN_FLAG_SKIP = ("binding_missing",)


def _fit_warning_blocks(warnings: list[str]) -> list[str]:
    out: list[str] = []
    for w in warnings:
        code, _, rest = w.partition(":")
        if code in _WARN_FLAG_SKIP or not rest:
            continue
        out += [bid for bid in rest.split("|") if bid and bid not in out]
    return out


class _Compiler:
    def __init__(self, graph, bindings, page_id, graph_id, trial, fact_values, prefs=None, *,
                 render_relations: bool = True):
        self.g, self.page_id, self.graph_id, self.trial = graph, page_id, graph_id, trial
        self.render_relations = bool(render_relations)
        self.prefs = prefs
        self.prefs_skipped, self.prefs_avoid_hits = [], []
        self.plan = _Plan(graph)
        self.t = self.plan.t
        self.style = graph["style"]
        self.bind = bindings
        self.values = _fact_values(fact_values)
        self.units = {fid: unit for fid, (_, unit) in self.values.items() if unit and not (
            isinstance(fact_values[fid], dict) and _raw(fact_values[fid].get("display")))}
        self.fact_ids, self.warnings, self.image_requests, self.native_charts = [], [], [], []
        self.back, self.front = {}, {}
        self.rendered = []
        self.relations = []
        self.rel_markup = []
        self.texts = []
        self.contrasts = []
        self.cur = None
        self.uid = 0
        self.no_icon = False
        ts = dict(_TYPE_SCALE, body_px=15 if self.style.get("density") == "sparse" else 14)
        ts.update(self.style.get("type_scale") or {})
        self.ts = ts
        # An explicit ``style.type_scale`` opts the whole slide into the v5.2 consulting defaults.
        self.consulting = bool(self.style.get("type_scale"))
        self.slots = slot_solver.solve_block_slots(graph, _plan=self.plan, prefs=prefs)

    def avoided(self, b):
        """Active ``avoid_block`` rule hitting an optional (``required=False``) block, else ``None``."""
        if not self.prefs or b.get("required", True) or b["kind"] == "group":
            return None
        hits = prefs_contract.rules_for(self.prefs, target_kind="block_kind", targets=(b["kind"],),
                                        effects=("avoid_block",)) + \
            prefs_contract.rules_for(self.prefs, target_kind="role", targets=(slot_solver.block_role(b),),
                                     effects=("avoid_block",))
        return hits[0]["rule_id"] if hits else None

    def slot(self, bid):
        return self.slots.get(bid) or {"type": {}, "grid": {}, "budget": {}, "align_group": None}

    # -- v5.2 consulting structures -------------------------------------------
    def consult_card(self, b):
        """Consulting frames (and any framed card on a ``type_scale`` slide) use the steady heading/body scale."""
        return self.framed_card(b) and (b["frame"] in _NATIVE_FRAMES or self.consulting)

    def rule_band(self, bid):
        """Header band height above the rule of a ``ruled`` column with a tinted body panel (``None`` if off)."""
        b = self.plan.by_id[bid]
        p = b["props"]
        if b["frame"] != "ruled" or not (p.get("body_fill") == "tint" or p.get("header_above_rule")):
            return None
        data = self.bind.get(bid, {})
        head = data.get("heading") or data.get("title")
        size = self.ts["heading_px"]
        _, hh = _fit(head, size, self.plan.body(bid)[2], math.ceil(size * 1.3))
        icon = 38 if p.get("icon_kind") in _ICON_PATHS else 0
        return float(max(76 if icon else 36, icon + hh + 10))

    def panel_tint(self, role):
        surface, canvas = self.t["surface"], self.t["canvas"]
        return surface if surface != canvas and _contrast(surface, canvas) >= 1.06 else _mix(canvas, role, 0.06)

    def outer_bg(self, b):
        ref = b.get("parent") or b.get("overlay_of")
        return self.bg_of(ref) if ref else self.t["canvas"]

    def draw_band_header(self, b, data):
        """Icon + bold heading ABOVE the rule; returns the tinted panel content rect below it."""
        x, y, w, h = self.plan.body(b["id"])
        band = self.rule_band(b["id"])
        role = self.role_color(b["accent_role"])
        bg = self.outer_bg(b)
        top = y
        icon = b["props"].get("icon_kind")
        if icon in _ICON_PATHS:
            s, k = 30, 30 / 48
            col = self.role_color(b["props"].get("icon_color_role") or b["accent_role"])
            self.svg([x, y, s, s],
                     f'<g transform="translate({_r(x)} {_r(y)}) scale({k:.4f})" fill="none" stroke="{col}" '
                     f'stroke-width="3" stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[icon]}</g>', "icon")
            top += s + 8
        head = data.get("heading") or data.get("title")
        if _raw(head):
            size = self.ts["heading_px"]
            hcol = self.role_text("heading_color_role", bg) or self.strong_on(role, bg)
            self.p(x, top, w, size, hcol, _plain(head), _raw(head), weight=700, lh=math.ceil(size * 1.3), bg=bg,
                   part="header")
        return [x + 16, y + band + 14, max(8.0, w - 32), max(8.0, h - band - 28)]

    def r_bracket(self, b, data):
        """Horizontal consulting bracket: ``‹──── label ────›`` (text-free SVG) + native centred takeaway."""
        x, y, w, h = self.plan.body(b["id"])
        bg = self.bg_of(b["id"])
        role = self.role_color(b["accent_role"])
        props = b["props"]
        head = data.get("heading") or data.get("title") or data.get("label")
        body = data.get("body") or data.get("text")
        bodies = body if isinstance(body, list) else [body]
        hsize = int(_clamp(_num(props.get("heading_size")) or 15, 14, 15))
        lh = math.ceil(hsize * 1.3)
        ly = y + lh / 2
        tip = min(8.0, h / 4)
        line = self.strong_on(role, bg) if b["accent_role"] != "primary" else role
        d = [f'<path d="M{_r(x + 1)} {_r(ly)}H{_r(x + w - 1)}" fill="none" stroke="{line}" stroke-width="1.5" '
             f'stroke-dasharray="4 3"/>',
             f'<path d="M{_r(x + tip + 1)} {_r(ly - tip)}L{_r(x + 1)} {_r(ly)}L{_r(x + tip + 1)} {_r(ly + tip)}'
             f'M{_r(x + w - tip - 1)} {_r(ly - tip)}L{_r(x + w - 1)} {_r(ly)}L{_r(x + w - tip - 1)} {_r(ly + tip)}" '
             f'fill="none" stroke="{line}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>']
        if _raw(head):
            lw = min(w - 4 * tip - 16, _text_w(head, hsize) + 28)
            if lw < _text_w(head, hsize):
                self.warn("header_overflow")
            lx = x + (w - lw) / 2
            d.append(f'<rect x="{_r(lx)}" y="{_r(y)}" width="{_r(lw)}" height="{lh}" fill="{bg}"/>')
            self.p(lx, y, lw, hsize, self.strong_on(role, bg), _plain(head), _raw(head), weight=700, align="center",
                   lh=lh, bg=bg, part="header")
        rule = props.get("bottom_rule", True)
        if rule:
            d.append(f'<rect x="{_r(x)}" y="{_r(y + h - 1)}" width="{_r(w)}" height="1" fill="{self.t["hairline"]}"/>')
        self.svg([x, y, w, h], "".join(d), "frame")
        paras = [self.para(t, size=max(14, self.ts["body_px"]), min_size=14, weight=600, color=self.ink_on(bg),
                           align="center", lhr=1.32) for t in bodies]
        self.emit_stack([x + 16, y + lh + 8, w - 32, max(8.0, h - lh - 8 - (6 if rule else 0))], [{"paras": paras}],
                        valign="center")

    # -- colours -------------------------------------------------------------
    def role_color(self, role):
        t = self.t
        if role.startswith("series_"):
            return t["series"][int(role[-1]) % len(t["series"])]
        return {"primary": t["primary"], "accent": t["accent"], "accent_2": t["accent_2"],
                "muted": t["muted"]}.get(role, t["primary"])

    def tint_of(self, color, bg=None):
        return _mix(bg or self.t["canvas"], color, 0.10 if self.t["tone"] == "light" else 0.22)

    def fill_of(self, bid):
        b = self.plan.by_id[bid]
        frame, role = b["frame"], self.role_color(b["accent_role"])
        fill = b["props"].get("fill")
        if frame in ("hairline", "bubble", "elevated", "dashed"):
            return self.tint_of(role) if fill == "tint" else self.t["surface"]
        if frame == "ruled" and self.rule_band(bid) is not None:
            return self.panel_tint(role)
        if frame in ("ruled", "accent_left"):
            return self.tint_of(role) if fill == "tint" else self.t["surface"] if fill == "surface" else None
        if frame == "tint":
            surface, canvas = self.t["surface"], self.t["canvas"]
            if b["props"].get("translucent"):
                return _mix(canvas, self.t["ink"], 0.10)
            # A brand surface (e.g. a soft blue panel colour) beats a muddy canvas/primary mix.
            if (b["accent_role"] == "primary" and fill != "tint" and surface != canvas
                    and _contrast(surface, canvas) >= 1.06):
                return surface
            return self.tint_of(role)
        if frame in ("solid", "chevron"):
            return role
        return None

    def bg_of(self, bid):
        seen = set()
        while bid and bid not in seen:
            seen.add(bid)
            fill = self.fill_of(bid)
            if fill:
                return fill
            b = self.plan.by_id[bid]
            bid = b.get("parent") or b.get("overlay_of")
        return self.t["canvas"]

    def ink_on(self, bg):
        t = self.t
        if _contrast(t["ink"], bg) >= 4.5:
            return t["ink"]
        dark = t["ink"] if t["tone"] == "light" else t["canvas"]
        best = max(("#FFFFFF", dark), key=lambda c: _contrast(c, bg))
        return _ensure_contrast(best, bg)

    def muted_on(self, bg):
        return _ensure_contrast(self.t["muted"], bg) if _contrast(self.t["muted"], bg) < 4.5 else self.t["muted"]

    @staticmethod
    def deep(color):
        """``color`` darkened just enough to carry white text at 4.5:1."""
        for step in range(0, 21):
            cand = _mix(color, "#000000", step / 20)
            if _contrast("#FFFFFF", cand) >= 4.5:
                return cand
        return "#000000"

    def strong_on(self, color, bg):
        """A brand colour usable as text on ``bg`` (nudged until 4.5:1)."""
        return _ensure_contrast(color, bg)

    # -- emission ------------------------------------------------------------
    def attrs(self, part):
        b = self.cur
        return f'data-ppt-block-id="{b["id"]}" data-ppt-block-kind="{b["kind"]}" data-ppt-block-part="{part}"'

    def gid(self, tag):
        self.uid += 1
        return f"{self.page_id}-{self.cur['id']}-{tag}{self.uid}"

    def svg(self, rect, drawing, part="decor"):
        if not drawing:
            return
        x0, y0 = max(0, math.floor(rect[0])), max(0, math.floor(rect[1]))
        x1, y1 = min(_W, math.ceil(rect[0] + rect[2])), min(_H, math.ceil(rect[1] + rect[3]))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        self.back.setdefault(self.cur["id"], []).append(
            f'<svg data-ppt="diagram" {self.attrs(part)} style="position:absolute;left:{x0}px;top:{y0}px;'
            f'width:{x1 - x0}px;height:{y1 - y0}px" viewBox="{x0} {y0} {x1 - x0} {y1 - y0}">{drawing}</svg>')

    def shape(self, rect, css, part="frame"):
        """Empty native ``div[data-ppt="shape"]`` (fill, border, accent edges and shadow map to DrawingML)."""
        x, y = round(rect[0]), round(rect[1])
        w, h = max(1, round(rect[0] + rect[2]) - x), max(1, round(rect[1] + rect[3]) - y)
        self.back.setdefault(self.cur["id"], []).append(
            f'<div data-ppt="shape" {self.attrs(part)} style="position:absolute;left:{x}px;top:{y}px;width:{w}px;'
            f'height:{h}px;{css}"></div>')

    def p(self, x, y, w, size, color, markup, raw, *, role="body", weight=400, align="left", lh=None, bg=None,
          part="text", letter_spacing=None, delta_key=None):
        if not markup:
            return 0
        lh = lh or math.ceil(size * 1.35)
        bg = bg or self.bg_of(self.cur["id"])
        if _contrast(color, bg) < 4.5:
            color = _ensure_contrast(color, bg)
        self.contrasts.append(round(_contrast(color, bg), 2))
        x, y, w = round(x), round(y), max(8, round(w))
        _, h = _fit(raw, size, w, lh)
        self.texts.append((self.cur["id"], [x, y, w, h]))
        ls = f";letter-spacing:{letter_spacing:g}px" if letter_spacing else ""
        tags = self.attrs(part)
        if delta_key is not None:
            column, category = delta_key
            tags += f' data-ppt-delta-column="{column}" data-ppt-delta-category="{_plain(category)}"'
        self.front.setdefault(self.cur["id"], []).append(
            f'<p {tags} data-ppt-role="{role}" style="position:absolute;left:{x}px;top:{y}px;'
            f'width:{w}px;font-size:{size}px;line-height:{lh}px;font-weight:{weight};color:{color};'
            f'text-align:{align}{ls}">{markup}</p>')
        return h

    def warn(self, code):
        self.warnings.append(f"{code}:{self.cur['id']}")

    def _size_px(self, val, default):
        """Resolve numeric or semantic size token (e.g. 'title', 'label', 'body', '18px') to px."""
        if val is None or isinstance(val, bool):
            return default
        if isinstance(val, (int, float)):
            return int(round(val)) if val > 0 else default
        if isinstance(val, str):
            s = val.strip().lower()
            if s.endswith("px"):
                s = s[:-2].strip()
            try:
                num = float(s)
                return int(round(num)) if num > 0 else default
            except ValueError:
                pass
            ts = self.ts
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
        return default

    # -- text fitting ------------------------------------------------------
    @staticmethod
    def para(raw, markup=None, *, size=16, min_size=14, weight=400, role="body", color=None, align="left",
             gap=4, lhr=1.35, ls=None):
        floor = _ROLE_MIN_PX.get(role, 12)
        size = max(size, floor)
        return {"raw": _raw(raw), "markup": markup if markup is not None else _plain(raw), "size": size,
                "min": max(floor, min(size, min_size)), "weight": weight, "role": role, "color": color, "align": align,
                "gap": gap, "lhr": lhr, "ls": ls}

    def stack_layout(self, w, groups, avail, gap=8):
        last = None
        for step in range(0, 40):
            s = 1 - step * 0.025
            total, placed, at_min = 0.0, [], True
            for g in groups:
                lft, rgt = g.get("indent", (0, 0))
                top, btm = g.get("pad", (0, 0))
                gw = max(8, w - lft - rgt)
                y, ps = top, []
                for k, p in enumerate(g["paras"]):
                    if not p["raw"]:
                        continue
                    size = max(p["min"], int(p["size"] * s))
                    at_min &= size == p["min"]
                    lh = math.ceil(size * p["lhr"])
                    if ps:
                        y += max(2, round(p["gap"] * max(s, 0.5)))
                    _, h = _fit(p["raw"], size, gw, lh)
                    ps.append((y, size, lh, h, p))
                    y += h
                gh = y + btm
                placed.append((gh, ps))
                total += gh
            gap_s = gap * max(s, 0.5)
            total += gap_s * max(0, len(groups) - 1)
            last = (False, placed, total, gap_s)
            if total <= avail + 0.5:
                return True, placed, total, gap_s
            if at_min:
                break
        return last

    def emit_stack(self, rect, groups, *, gap=8, valign="top", bg=None, decorate=None):
        x, y, w, h = rect
        ok, placed, total, gap_s = self.stack_layout(w, groups, h, gap)
        if not ok:
            self.warn("text_overflow")
        gy = y + (max(0.0, h - total) / 2 if valign == "center" else max(0.0, h - total) if valign == "bottom"
                  else 0.0)
        out = []
        for g, (gh, ps) in zip(groups, placed):
            lft, rgt = g.get("indent", (0, 0))
            gbg = g.get("bg") or bg
            if decorate:
                decorate(g, [x, gy, w, gh], ps)
            for py, size, lh, _, p in ps:
                markup = p["markup"](size) if callable(p["markup"]) else p["markup"]
                role = p["role"]
                if role == "kpi?":
                    role = "kpi" if size >= 38 else "body"
                color = p["color"] or self.ink_on(gbg or self.bg_of(self.cur["id"]))
                self.p(x + lft, gy + py, w - lft - rgt, size, color, markup, p["raw"], role=role,
                       weight=p["weight"], align=p["align"], lh=lh, bg=gbg, letter_spacing=p.get("ls"))
            out.append([x, gy, w, gh])
            gy += gh + gap_s
        return out

    # -- facts -----------------------------------------------------------------
    def fact(self, item, size):
        unit_px = max(12, round(size * 0.5))
        small = f'<span style="font-size:{unit_px}px;line-height:{unit_px}px">'
        if "fact" in item:
            fid = item["fact"]
            if not isinstance(fid, str) or not _ID.fullmatch(fid):
                raise ValueError("invalid_fact_id")
            if fid not in self.fact_ids:
                self.fact_ids.append(fid)
            known = self.values.get(fid)
            digits = _fmt_num(known[0]) if known else "000000"
            unit = _raw(item.get("unit"))
            if unit:
                return (f'<span data-fact="{fid}" data-fact-mode="raw"></span>{small} {_plain(unit)}</span>',
                        f"{digits} {unit}")
            if fid in self.units:
                gap = " " if self.units[fid][:1].isalnum() else ""
                return (f'<span data-fact="{fid}" data-fact-mode="raw"></span>{small}{gap}'
                        f'<span data-fact="{fid}" data-fact-mode="unit"></span></span>', digits + gap + self.units[fid])
            return f'<span data-fact="{fid}"></span>', digits + (known[1] if known and known[1] else "00")
        if item.get("value") is not None:
            return _plain(item.get("value")), _raw(item.get("value"))
        return "", ""

    def metric(self, item):
        if "fact" in item and item["fact"] in self.values:
            return self.values[item["fact"]]
        value = _num(item.get("value"))
        return None if value is None else (value, _raw(item.get("unit")))

    def ratios(self, items):
        """Text-free bar lengths: strictly proportional to comparable non-negative values (or explicit ratios).

        Missing values, mixed units or negative values never invent a rank/default trend: every bar gets the
        same minimal placeholder length and ``bar_ratio_unknown`` is reported.
        """
        n = len(items)
        explicit = [_num(i.get("ratio")) for i in items]
        if n and all(r is not None for r in explicit):
            return [_clamp(r, 0.04, 1.0) for r in explicit]
        vals = [self.metric(i) for i in items]
        if n and all(v is not None for v in vals):
            nums = [v for v, _ in vals]
            if len({u for _, u in vals}) == 1 and all(v >= 0 for v in nums) and max(nums) > 0:
                top = max(nums)
                return [max(0.04, v / top) for v in nums]
        if n:
            self.warn("bar_ratio_unknown")
        return [0.08] * n

    # -- frames & headers ----------------------------------------------------
    def frame_css(self, b, fill, role, rx):
        frame, props = b["frame"], b["props"]
        bgc = fill or "transparent"
        if frame == "tint" and props.get("translucent"):
            rgb = ",".join(str(int(self.t["ink"][i:i+2], 16)) for i in (1, 3, 5))
            return f"background:rgba({rgb},0.10);"
        if frame == "elevated":
            if props.get("borderless", True):
                radius = int(_clamp(_num(props.get("radius_px")) if _num(props.get("radius_px")) is not None else 4,
                                    0, 24))
                return f"background:{bgc};border-radius:{radius}px;box-shadow:{_SHADOW};"
            subtle = _mix(self.t["canvas"], self.t["ink"], 0.08 if self.t["tone"] == "light" else 0.18)
            return f"background:{bgc};border-radius:10px;border:1px solid {subtle};box-shadow:{_SHADOW};"
        if frame == "ruled":
            css = f"background:{bgc};"
            if props.get("rule_top", True):
                css += f"border-top:3px solid {role};"
            if props.get("rule_bottom", True):
                css += f"border-bottom:1.5px solid {role};"
            return css
        if frame == "accent_left":
            return f"background:{bgc};border-left:4px solid {role};"
        if frame == "dashed":
            return f"background:{bgc};border:1.5px dashed {role};border-radius:8px;"
        if frame == "hairline":
            return f"background:{bgc};border:1px solid {self.border_of(b)};border-radius:{_r(rx)}px;"
        return f"background:{bgc};border-radius:{_r(rx)}px;"  # tint / solid

    def border_of(self, b):
        role = b["props"].get("border_role")
        return self.role_color(role) if role in block_graph.ACCENT_ROLES else self.t["hairline"]

    def draw_frame(self, bid, height=None):
        b = self.plan.by_id[bid]
        frame = b["frame"]
        if frame == "none":
            return False
        x, y, w, h = self.plan.body(bid)
        h = h if height is None else height
        fill = self.fill_of(bid)
        role = self.role_color(b["accent_role"])
        rx = h / 2 if b["props"].get("shape") == "pill" else min(12, h / 2)
        band = self.rule_band(bid)
        if band is not None:
            css = f"background:{fill};border-top:2px solid {role};"
            if b["props"].get("rule_bottom", True):
                css += f"border-bottom:1.5px solid {role};"
            self.shape([x, y + band, w, max(8.0, h - band)], css)
            return True
        if frame == "bracket":
            return False  # drawn with its label by ``r_bracket``
        if frame in _RECT_FRAMES and (frame in _NATIVE_FRAMES or b["props"].get("native_frame")
                                      or b["props"].get("translucent")):
            if b["kind"] == "group" and any(self.plan.by_id[k]["props"].get("shared_legend")
                                            for k in self.plan.children[bid]):
                h = max(1, h - 32)
            self.shape([x, y, w, h], self.frame_css(b, fill, role, rx))
            return True
        if frame == "hairline":
            d = (f'<rect x="{_r(x + .5)}" y="{_r(y + .5)}" width="{_r(w - 1)}" height="{_r(h - 1)}" rx="{_r(rx)}" '
                 f'fill="{fill}" stroke="{self.border_of(b)}" stroke-width="1"/>')
        elif frame in ("tint", "solid"):
            d = f'<rect x="{_r(x)}" y="{_r(y)}" width="{_r(w)}" height="{_r(h)}" rx="{_r(rx)}" fill="{fill}"/>'
        elif frame == "chevron":
            n = h * 0.32
            pts = [(x, y), (x + w - h / 2, y), (x + w, y + h / 2), (x + w - h / 2, y + h), (x, y + h), (x + n, y + h / 2)]
            d = f'<polygon points="{" ".join(f"{_r(a)},{_r(c)}" for a, c in pts)}" fill="{fill}"/>'
        else:  # bubble
            stroke = role
            d = (f'<rect x="{_r(x + .75)}" y="{_r(y + .75)}" width="{_r(w - 1.5)}" height="{_r(h - 1.5)}" '
                 f'rx="{_r(rx)}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
            tail = b["tail"]
            if tail != "none":
                if tail in ("bottom_left", "bottom_right"):
                    bx = x + 28 if tail == "bottom_left" else x + w - 28
                    base = [(bx - 9, y + h - 2), (bx + 9, y + h - 2)]
                    tip = (bx - 6 if tail == "bottom_left" else bx + 6, y + h + _TAIL - 1)
                else:
                    by = y + min(h * 0.35, 40)
                    ex = x + 2 if tail == "left" else x + w - 2
                    base = [(ex, by - 9), (ex, by + 9)]
                    tip = (x - _TAIL + 1 if tail == "left" else x + w + _TAIL - 1, by + 4)
                poly = [base[0], tip, base[1]]
                d += (f'<polygon points="{" ".join(f"{_r(a)},{_r(c)}" for a, c in poly)}" fill="{fill}"/>'
                      f'<polyline points="{_r(base[0][0])},{_r(base[0][1])} {_r(tip[0])},{_r(tip[1])} '
                      f'{_r(base[1][0])},{_r(base[1][1])}" fill="none" stroke="{stroke}" stroke-width="1.5" '
                      f'stroke-linejoin="round"/>')
        rect = self.plan.rect[bid]
        self.svg(rect if height is None else [rect[0], rect[1], rect[2], height], d, "frame")
        return True

    def draw_header(self, bid):
        b = self.plan.by_id[bid]
        kind = b["header"]
        if kind == "none":
            return False
        label = self.bind.get(bid, {}).get("header")
        if not _raw(label):
            self.warn("header_missing")
            return False
        x, y, w, _ = self.plan.inner(bid)
        role = self.role_color(b["accent_role"])
        bg = self.bg_of(bid)
        raw = _raw(label)
        size = 15 if kind in ("text", "rule") else 14
        while size > 12 and _text_w(raw, size) > w - (28 if kind in ("pill", "tab") else 0):
            size -= 1
        if _text_w(raw, size) > w - (28 if kind in ("pill", "tab") else 0):
            self.warn("header_overflow")
        lh = math.ceil(size * 1.35)
        hrole = "label" if size < 14 else "body"
        if kind in ("text", "rule"):
            centered = b["kind"] == "stat" and b["props"].get("align") == "center"
            self.p(x, y + (_HEADER_H[kind] - lh) / 2 - (2 if kind == "rule" else 0), w, size,
                   self.strong_on(role, bg) if kind == "rule" else self.ink_on(bg), _plain(label), raw,
                   role=hrole, weight=700, align="center" if centered else "left", part="header")
            if kind == "rule":
                ry = y + _HEADER_H[kind] - 2
                self.svg([x, ry - 1, w, 4],
                         f'<rect x="{_r(x)}" y="{_r(ry - 1)}" width="{_r(w)}" height="1" fill="{self.t["hairline"]}"/>'
                         f'<rect x="{_r(x)}" y="{_r(ry - 1.5)}" width="{_r(min(w, 56))}" height="3" rx="1.5" '
                         f'fill="{role}"/>', "header")
            return True
        pw = min(w, _text_w(raw, size) + 28)
        ph = _HEADER_H[kind]
        px, py = x, y
        if kind == "pill" and b["props"].get("header_straddle"):
            bx, by, bw, _ = self.plan.body(bid)
            px, py = bx + 16, by - ph / 2
            pw = min(bw - 32, pw)
        if kind == "pill":
            d = f'<rect x="{_r(px)}" y="{_r(py)}" width="{_r(pw)}" height="{ph}" rx="{ph / 2}" fill="{role}"/>'
        else:
            d = (f'<path d="M{_r(px)} {_r(py + ph)}V{_r(py + 8)}Q{_r(px)} {_r(py)} {_r(px + 8)} {_r(py)}'
                 f'H{_r(px + pw - 8)}Q{_r(px + pw)} {_r(py)} {_r(px + pw)} {_r(py + 8)}V{_r(py + ph)}Z" fill="{role}"/>'
                 f'<rect x="{_r(x)}" y="{_r(py + ph - 1)}" width="{_r(w)}" height="2" fill="{role}"/>')
        self.svg([min(px, x), py, max(pw, w if kind == "tab" else pw) + abs(px - x), ph + 2], d, "header")
        self.p(px + 14, py + (ph - lh) / 2, pw - 28, size, self.ink_on(role), _plain(label), raw, role=hrole,
               weight=700, align="center", bg=role, part="header")
        return True

    # -- block kinds -----------------------------------------------------------
    def role_text(self, key, bg):
        """Contrast-safe text colour for an optional ``props[key]`` accent role (``None`` when unset)."""
        role = self.cur["props"].get(key)
        return self.strong_on(self.role_color(role), bg) if role in block_graph.ACCENT_ROLES else None

    def framed_card(self, b):
        return b["frame"] not in ("none", "solid", "chevron", "bracket") and b["props"].get("shape") != "pill"

    def inline_icon(self, b, c, align):
        """Keep the icon beside the copy on short cards with a takeaway strip."""
        icon = b["props"].get("icon_kind")
        if icon not in _ICON_PATHS or self.no_icon:
            return c
        s = slot_solver.CARD_ICON
        side = slot_solver.card_side_icon(b["props"], align, c[2], c[3])
        if c[3] < (s if side else s + 10 + 20):
            self.warn("icon_no_room")
            return c
        col = self.role_color(b["props"].get("icon_color_role") or b["accent_role"])
        x = c[0] + (c[2] - s) / 2 if align == "center" else c[0] + c[2] - s if align == "right" else c[0]
        k = s / 48
        y = c[1] + (c[3] - s) / 2 if side else c[1]
        self.svg([x, y, s, s],
                 f'<g transform="translate({_r(x)} {_r(y)}) scale({k:.4f})" fill="none" stroke="{col}" '
                 f'stroke-width="3" stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[icon]}</g>', "icon")
        if side:
            dx = s + slot_solver.CARD_ICON_GAP
            return [c[0] + dx, c[1], c[2] - dx, c[3]]
        return [c[0], c[1] + s + 10, c[2], c[3] - s - 10]

    def scaled_groups(self, b, c, build):
        """Pace sparse copy in a tall framed card by relaxing paragraph gaps (``build(k)``, ``k`` in 0..1).

        Body type never grows with the box: sibling cards keep one body size whatever their copy length.
        """
        groups = build(0.0)
        if not (self.framed_card(b) and c[3] >= 150):
            return groups
        ok, _, total, _ = self.stack_layout(c[2], groups, c[3])
        if not ok or total >= 0.42 * c[3]:
            return groups
        for k in (1.0, 0.5):
            cand = build(k)
            ok, _, total, _ = self.stack_layout(c[2], cand, c[3])
            if ok and total <= 0.9 * c[3]:
                return cand
        return groups

    def r_text(self, b, c, data):
        props = b["props"]
        if self.plan.short_frame(b["id"]) and "valign" not in props:
            props = {**props, "valign": "center"}
        v = props.get("variant", "prose")
        if v in ("prose", "note", "bullets", "formula"):
            c = self.bottom_strip(b, c, data)
        bg = self.bg_of(b["id"])
        ink, muted = self.ink_on(bg), self.muted_on(bg)
        role = self.role_color(b["accent_role"])
        centered = b["frame"] in ("solid", "chevron") or props.get("shape") == "pill"
        align = props.get("align") if props.get("align") in ("left", "center", "right") else None
        if v == "title":
            sub_col = self.role_text("subtitle_color_role", bg) or (
                self.strong_on(role, bg) if b["accent_role"] != "primary" else muted)
            ts = self.ts
            # Heavy (800) display channel on consulting slides: deck_lint warns unless fonts.json has a heavy_face.
            weight = int(_clamp(_num(props.get("title_weight")) or (800 if self.consulting else 700), 400, 900))
            sub_px = ts["subtitle_px"]
            title = self.para(data.get("title"), size=self._size_px(props.get("size"), ts["title_px"]), min_size=27, weight=weight,
                              role="title", color=self.role_text("title_color_role", bg) or ink, lhr=1.25,
                              align=align or "left", ls=-0.4)
            if props.get("subtitle_compact", False) or sub_px < 19:
                # Authoritative compact lead: bold body copy (deck_lint subtitle floor is 14pt / ~19px).
                sub = self.para(data.get("subtitle"), size=16 if sub_px >= 19 else max(14, round(sub_px)),
                                min_size=14, weight=600, role="body", color=sub_col, gap=6, align=align or "left",
                                lhr=1.32)
            else:
                sub = self.para(data.get("subtitle"), size=max(19, round(sub_px)), min_size=19, role="subtitle",
                                color=sub_col, gap=6, align=align or "left")
            return self.emit_stack(c, [{"paras": [title, sub]}], valign="center" if b["frame"] != "none" else "top")
        if v in ("kicker", "footer"):
            text = data.get("body") or data.get("text") or data.get("label") or data.get("title")
            if v == "footer" and isinstance(text, list):
                # Multi-line source / methodology footnotes: compact muted lines.
                paras = [self.para(t, size=self.ts["footer_px"], min_size=12, role="label", color=muted,
                                   align=align or "left", gap=2, lhr=1.25) for t in text if _raw(t)]
                return self.emit_stack(c, [{"paras": paras}], valign=props.get("valign", "center"))
            text = "　·　".join(_raw(t) for t in text if _raw(t)) if isinstance(text, list) else text
            if v == "kicker":
                raw = _raw(text)
                raw = raw.upper() if props.get("uppercase", True) else raw
                size = int(_clamp(self._size_px(props.get("size"), 14), 13, 15))
                para = self.para(raw, size=size, min_size=12, weight=700, role="label",
                                 color=self.role_text("title_color_role", bg) or self.strong_on(role, bg),
                                 align=align or "left", lhr=1.3, ls=0.3)
            else:
                para = self.para(text, size=self.ts["footer_px"], min_size=12, role="label", color=muted,
                                 align=align or "left", lhr=1.35)
            return self.emit_stack(c, [{"paras": [para]}], valign=props.get("valign", "center"))
        if v == "nav_strip":
            return self.r_nav_strip(b, c, data, bg)
        if v == "nav_rail":
            return self.r_nav_rail(b, c, data, bg)
        if v == "formula":
            groups = [{"paras": [
                self.para(data.get("formula") or data.get("body"), size=self._size_px(b["props"].get("size"), 26), min_size=16,
                          weight=700, color=self.strong_on(self.role_color(b["accent_role"]), bg), align="center",
                          lhr=1.3),
                self.para(data.get("caption"), size=14, min_size=12, role="label", color=muted, align="center", gap=6),
            ]}]
            return self.emit_stack(c, groups, valign="center")
        if v == "bullets":
            return self.r_bullets(b, c, data, bg)
        heading, body = data.get("heading") or data.get("title"), data.get("body") or data.get("text")
        bodies = body if isinstance(body, list) else [body]
        if centered:
            a = align or "center"
            hcol = self.role_text("heading_color_role", bg) or ink
            if props.get("icon_kind"):
                c = self.inline_icon(b, c, a)
            size = 16 if c[3] >= 22 else 15  # banner floor is 11pt (~14.7px)
            paras = [self.para(heading, size=size + 1, min_size=15, weight=700, role="banner", color=hcol, align=a)]
            paras += [self.para(t, size=size, min_size=15, weight=700 if not heading else 400, role="banner",
                                color=ink, align=a) for t in bodies]
            return self.emit_stack(c, [{"paras": paras}], valign=props.get("valign", "center"))
        slot = self.slot(b["id"])
        single = bodies[0] if len(bodies) == 1 else None
        if (slot["grid"].get("inline_label") and v in ("note", "prose") and _raw(heading) and _raw(single)
                and b["frame"] not in ("solid", "chevron")):
            return self.r_inline_label(b, c, heading, single, ink, align or "left")
        a = align or "left"
        hcol = self.role_text("heading_color_role", bg) or (
            self.strong_on(role, bg) if b["frame"] in ("ruled", "accent_left") and b["accent_role"] != "primary"
            else ink)
        if props.get("icon_kind"):
            c = self.inline_icon(b, c, a)

        consult = self.consult_card(b)

        def build(k):
            bcol = ink if v == "prose" else muted
            if consult:
                hs, bs = self.ts["heading_px"], max(14, self.ts["body_px"])
                paras = [self.para(heading, size=hs, min_size=15, weight=700, color=hcol, align=a, lhr=1.3)]
            else:
                hs, bs = round(17 + 4 * k), 16 if v == "prose" else 15
                # A measured standalone caption or title-sized line is not generic 16 px body copy.
                # Use its original hierarchy as a starting size, then fit the new text to the box.
                if slot.get("source") == "ooxml_measured":
                    measured = (b.get("slots") or {}).get("type") or {}
                    if measured.get("body_px"):
                        bs = int(_clamp(measured["body_px"], 14, 48))
                    if measured.get("heading_px") or not any(bodies):
                        hs = int(_clamp(measured.get("heading_px", bs), 14, 56))
                paras = [self.para(heading, size=hs, min_size=14, weight=700, color=hcol, align=a)]
            # A clause boundary keeps a single trailing character off its own line in Office.
            clauses = (re.split(r"(?<=[，；])", single) if props.get("bottom_strip") and isinstance(single, str)
                       and _text_w(single, 14) > c[2] else [])
            split = len(clauses) == 2 and all(t and _text_w(t, 14) <= c[2] for t in clauses)
            for i, t in enumerate(clauses if split else bodies):
                gap = 0 if split and i else round(6 + (4 if consult else 6) * k)
                paras.append(self.para(t, size=bs, min_size=14, color=bcol, gap=gap, align=a,
                                       lhr=1.32 if consult else 1.35))
            return [{"paras": paras}]

        return self.emit_stack(c, self.scaled_groups(b, c, build), valign=props.get("valign", "top"))

    def bottom_strip(self, b, c, data):
        """``props.bottom_strip``: a 30px solid takeaway strip flush at the card bottom; returns the rect above it."""
        text = data.get("bottom_strip")
        if not (b["props"].get("bottom_strip") or _raw(text)):
            return c
        if c[3] < _STRIP_H + _STRIP_GAP + 20:
            self.warn("bottom_strip_no_room")
            return c
        if not _raw(text) and self.trial:
            text = "关键结论 Key takeaway"
        col = self.role_color(b["props"].get("bottom_strip_role") or "accent")
        sy = c[1] + c[3] - _STRIP_H
        self.svg([c[0], sy, c[2], _STRIP_H], f'<rect x="{_r(c[0])}" y="{_r(sy)}" width="{_r(c[2])}" '
                 f'height="{_STRIP_H}" rx="4" fill="{col}"/>', "strip")
        if _raw(text):
            para = self.para(text, size=13, min_size=12, weight=700, role="label", color=self.ink_on(col),
                             align="center", lhr=1.3)
            self.emit_stack([c[0] + 8, sy, max(8.0, c[2] - 16), _STRIP_H], [{"paras": [para]}], valign="center",
                            bg=col)
        else:
            self.warn("bottom_strip_missing")
        return [c[0], c[1], c[2], c[3] - _STRIP_H - _STRIP_GAP]

    def r_inline_label(self, b, c, heading, body, ink, align):
        """Shallow wide note/prose bar: compact left icon + one horizontal ``<strong>heading：</strong>body``."""
        icon = b["props"].get("icon_kind")
        x = c[0]
        if icon in _ICON_PATHS and not self.no_icon:
            s, k = 24, 24 / 48
            ix, iy = c[0] + 4, c[1] + (c[3] - s) / 2
            col = self.role_color(b["props"].get("icon_color_role") or b["accent_role"])
            self.svg([ix, iy, s, s],
                     f'<g transform="translate({_r(ix)} {_r(iy)}) scale({k:.4f})" fill="none" stroke="{col}" '
                     f'stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[icon]}</g>',
                     "icon")
            x = c[0] + 34
        size = int(self.slot(b["id"])["type"].get("body_px") or 16)
        para = self.para(f"{_raw(heading)}：{_raw(body)}", f"<strong>{_plain(heading)}：</strong>{_plain(body)}",
                         size=size, min_size=14, color=ink, align=align, lhr=1.32)
        return self.emit_stack([x, c[1], max(8.0, c[2] - (x - c[0])), c[3]], [{"paras": [para]}],
                               valign="center")

    def nav_items(self, data):
        items = _items(data)
        if not items and isinstance(data.get("body"), list):
            items = [_item(v) for v in data["body"]]
        return [it for it in items if _raw(_heading(it))]

    def r_nav_strip(self, b, c, data, bg):
        """Top horizontal section navigation: evenly spaced labels, the active one in brand colour + accent rule."""
        items = self.nav_items(data)
        if not items:
            self.warn("binding_items_missing")
            return
        n = len(items)
        active = b["props"].get("active_index", 0)
        role = self.role_color(b["accent_role"])
        sw = c[2] / n
        size = 14
        while size > 12 and any(_text_w(_heading(it), size) > sw - 12 for it in items):
            size -= 1
        lh = math.ceil(size * 1.35)
        if any(_fit(_heading(it), size, sw - 12, lh)[1] > max(lh, c[3] - 6) for it in items):
            self.warn("text_overflow")
        base = c[1] + c[3] - 1
        line = self.t["hairline"]
        drawing = [f'<rect x="{_r(c[0])}" y="{_r(base - .5)}" width="{_r(c[2])}" height="1" fill="{line}"/>']
        muted, strong = self.muted_on(bg), self.strong_on(role, bg)
        sep_h = _clamp(c[3] * 0.42, 8, 20)
        for i, it in enumerate(items):
            label = _heading(it)
            on = i == active
            h = _fit(label, size, sw - 12, lh)[1]
            if i:
                drawing.append(f'<rect x="{_r(c[0] + i * sw - .5)}" y="{_r(c[1] + (c[3] - 4 - sep_h) / 2)}" width="1" '
                               f'height="{_r(sep_h)}" fill="{line}"/>')
            self.p(c[0] + i * sw + 6, c[1] + max(0.0, (c[3] - 4 - h) / 2), sw - 12, size, strong if on else muted,
                   _plain(label), _raw(label), role="label", weight=700 if on else 400, align="center", lh=lh,
                   part="nav")
            if on:
                drawing.append(f'<rect x="{_r(c[0] + i * sw + 6)}" y="{_r(base - 2)}" width="{_r(sw - 12)}" height="3" '
                               f'rx="1.5" fill="{role}"/>')
        self.svg([c[0], c[1], c[2], c[3]], "".join(drawing), "nav")

    def r_nav_rail(self, b, c, data, bg):
        """Vertical sidebar navigation: stacked section labels with an active marker (contrast-safe ink).

        Narrow consulting rails (< 110px, down to ~56px) use the full rail width, compact centred labels,
        subtle dividers and an active indicator flush with the rail's left edge.
        """
        items = self.nav_items(data)
        if not items:
            self.warn("binding_items_missing")
            return
        n = len(items)
        active = b["props"].get("active_index", 0)
        role = self.role_color(b["accent_role"])
        filled = self.fill_of(b["id"]) is not None
        ink = self.ink_on(bg)
        mark = ink if filled else role
        bx, _, bw, _ = self.plan.body(b["id"])
        narrow = bw < 110
        area = [bx, c[1], bw, c[3]] if narrow else c
        mx = bx + 1 if narrow else c[0]
        tx, tw = (bx + 6, bw - 10) if narrow else (c[0] + 10, c[2] - 10)
        slot = c[3] / n
        divider = _mix(bg, ink, 0.28)
        drawing = []
        if not filled:
            drawing.append(f'<rect x="{_r(mx)}" y="{_r(c[1])}" width="1" height="{_r(c[3])}" fill="{self.t["hairline"]}"/>')
        size = max(12, self.ts["label_px"]) if narrow else (14 if c[2] >= 90 else 12)
        align = "center" if narrow else b["props"].get("align", "left")
        for i, it in enumerate(items):
            on = i == active
            col = ink if (filled or on) else self.muted_on(bg)
            if i:
                drawing.append(f'<rect x="{_r(tx + 2)}" y="{_r(c[1] + i * slot - .5)}" width="{_r(max(4.0, tw - 4))}" '
                               f'height="1" fill="{divider}"/>')
            group = {"paras": [self.para(_heading(it), size=size, min_size=12, role="label",
                                         weight=700 if on else 400, color=col, align=align)]}
            rows = self.emit_stack([tx, c[1] + i * slot + 2, tw, slot - 4], [group], valign="center")
            if on and rows:
                y0, gh = rows[0][1], rows[0][3]
                drawing.append(f'<rect x="{_r(mx)}" y="{_r(y0)}" width="3" height="{_r(max(8.0, gh))}" rx="1.5" '
                               f'fill="{mark}"/>')
        self.svg(area, "".join(drawing), "nav")

    def r_bullets(self, b, c, data, bg):
        items = _items(data)
        if not items:
            self.warn("binding_items_missing")
            return []
        style = b["props"].get("bullet_style", "dot")
        role = self.role_color(b["accent_role"])
        both = all(_raw(_heading(it)) and _raw(_body(it)) for it in items)
        inline = (style == "inline_lead" or bool(b["props"].get("inline_lead", False))
                  or (style == "dot" and self.style.get("density") == "dense" and both))
        inset = style == "inset" and not inline
        sub_bg = self.tint_of(role, bg) if inset else bg
        ink, muted = self.ink_on(sub_bg), self.muted_on(sub_bg)
        hcol = self.role_text("heading_color_role", sub_bg) or ink
        align = b["props"].get("align") if b["props"].get("align") in ("left", "center", "right") else "left"
        if b["props"].get("icon_kind"):
            c = self.inline_icon(b, c, align)
        consult = self.consult_card(b) or self.consulting
        bs = max(14, self.ts["body_px"])
        # Slot-solved step-up: a wide band with <= 2 bullets reads at the solved (align-group locked) size.
        step = self.slot(b["id"])["type"].get("body_px")
        step = int(step) if isinstance(step, (int, float)) and step > bs and len(items) <= 2 else None
        if step:
            bs = step

        def build(k):
            groups = []
            for i, it in enumerate(items):
                head, body = _heading(it), _body(it)
                if inline:
                    if _raw(head) and _raw(body):
                        paras = [self.para(f"{_raw(head)}：{_raw(body)}",
                                           f"<strong>{_plain(head)}：</strong>{_plain(body)}", size=bs, min_size=14,
                                           color=ink, align=align, lhr=1.32)]
                    else:
                        paras = [self.para(head or body, size=bs, min_size=14, color=ink, align=align, lhr=1.32)]
                    groups.append({"paras": paras, "indent": (14, 0), "pad": (0, 0), "bg": sub_bg, "i": i})
                    continue
                if consult:
                    hs, ds, gap = max(15, bs + 1), bs, round(2 + 2 * k)
                elif step:
                    hs, ds, gap = (step + 2 if _raw(body) else step), step, round(2 + 4 * k)
                else:
                    hs, ds, gap = round(16 + 4 * k), 15, round(2 + 4 * k)
                paras = [self.para(head, size=hs, min_size=14, weight=700 if body else 400,
                                   color=hcol if body else ink, align=align)]
                paras.append(self.para(body, size=ds, min_size=14, color=muted if head else ink, gap=gap,
                                       align=align))
                groups.append({"paras": paras, "indent": (12, 10) if inset else ((16, 0) if style == "dot" else (0, 0)),
                               "pad": (8, 8) if inset else (0, 0), "bg": sub_bg, "i": i})
            return groups

        groups = self.scaled_groups(b, c, build)
        drawing = []

        def deco(g, rect, ps):
            x, y, w, h = rect
            col = self.t["series"][g["i"] % len(self.t["series"])]
            if inline and ps:
                lh = ps[0][2]
                drawing.append(f'<circle cx="{_r(x + 4)}" cy="{_r(y + ps[0][0] + lh / 2)}" r="2.8" fill="{role}"/>')
            elif inset:
                drawing.append(f'<rect x="{_r(x + .5)}" y="{_r(y + .5)}" width="{_r(w - 1)}" height="{_r(h - 1)}" rx="8" '
                               f'fill="{sub_bg}" stroke="{self.t["hairline"]}" stroke-width="1"/>'
                               f'<rect x="{_r(x)}" y="{_r(y + 8)}" width="3" height="{_r(max(4, h - 16))}" rx="1.5" '
                               f'fill="{col}"/>')
            elif style == "dot" and ps:
                lh = ps[0][2]
                drawing.append(f'<circle cx="{_r(x + 5)}" cy="{_r(y + ps[0][0] + lh / 2)}" r="4" fill="{col}"/>')

        out = self.emit_stack(c, groups, gap=8 if inset or inline else 10, decorate=deco)
        self.svg(c, "".join(drawing), "markers")
        return out

    def r_stat(self, b, c, data):
        items = _items(data)
        if not items:
            self.warn("binding_items_missing")
            return
        bg = self.bg_of(b["id"])
        raw_dir = str(b["props"].get("direction") or "").strip().lower()
        if raw_dir in ("row", "horizontal", "right", "ltr"):
            direction = "row"
        elif raw_dir in ("column", "vertical", "down", "ttb"):
            direction = "column"
        else:
            direction = "row" if c[2] / max(1, c[3]) > 1.6 else "column"
        ratios = self.ratios(items) if b["props"].get("bars", "none") == "ratio" else None
        n = len(items)
        series = self.t["series"]
        props = b["props"]
        emph = props.get("emphasis_index")
        emph = emph if type(emph) is int and 0 <= emph < n else None

        def color_of(i):
            if n == 1:
                return self.role_color(b["accent_role"])
            role = items[i].get("accent_role")
            if role in block_graph.ACCENT_ROLES:
                return self.role_color(role)
            if emph is not None:
                return self.role_color(b["accent_role"]) if i == emph else self.ink_on(bg)
            return series[i % len(series)]

        slot = self.slot(b["id"])
        locked = slot["type"].get("num_px") if slot.get("align_group") else None
        if not locked and n == 1 and slot.get("source") == "ooxml_measured":
            measured = (b.get("slots") or {}).get("type") or {}
            if measured.get("num_px"):
                locked = _clamp(min(measured["num_px"], (c[3] - 30) / 1.2), 18, 112)
        cols = [color_of(i) for i in range(n)]
        sparks = self.spark_series(b, items)
        sp = (_SPARK_H + 4) if sparks else 0
        if direction == "row":
            # Full-height tinted cells only when asked for; otherwise a clean editorial KPI strip.
            cell_tint = b["frame"] == "tint" or b["props"].get("cell_frame") == "tint"
            align = b["props"].get("align") if b["props"].get("align") in ("left", "center") else "center"
            gap = 10 if cell_tint else 16
            cw = (c[2] - gap * (n - 1)) / n
            drawing = []
            for i, it in enumerate(items):
                col = cols[i]
                cell = [c[0] + i * (cw + gap), c[1], cw, c[3]]
                if cell_tint:
                    fill = self.tint_of(col, bg)
                    drawing.append(f'<rect x="{_r(cell[0])}" y="{_r(cell[1])}" width="{_r(cw)}" height="{_r(c[3])}" '
                                   f'rx="10" fill="{fill}"/>')
                    num_size = int(locked or _clamp(min(c[3] * 0.36, cw / 3.2), 20, 34))
                    inner = [cell[0] + 6, cell[1] + 6, cw - 12, cell[3] - (24 if ratios else 12) - sp]
                    by = cell[1] + cell[3] - 12
                else:
                    fill = bg
                    rx = cell[0] + (cw - 44) / 2 if align == "center" else cell[0] + 4
                    drawing.append(f'<rect x="{_r(rx)}" y="{_r(cell[1])}" width="44" height="3" rx="1.5" fill="{col}"/>')
                    if i:
                        dx = cell[0] - gap / 2
                        drawing.append(f'<rect x="{_r(dx - .5)}" y="{_r(cell[1] + 8)}" width="1" '
                                       f'height="{_r(max(4.0, c[3] - 16))}" fill="{self.t["hairline"]}"/>')
                    num_size = int(locked or _clamp(min(c[3] * 0.42, cw / 2.6), 24, 52))
                    raw0 = self.fact(it, num_size)[1]
                    while num_size > 18 and _text_w(raw0, num_size) > cw - 12:
                        num_size -= 1
                    inner = [cell[0] + 4, cell[1] + 9, cw - 8, cell[3] - 9 - (14 if ratios else 0) - sp]
                    by = cell[1] + cell[3] - 7
                paras = [self.para(self.fact(it, num_size)[1], (lambda s, it=it: self.fact(it, s)[0]), size=num_size,
                                   min_size=18, weight=700, role="kpi?", color=self.strong_on(col, fill), align=align,
                                   lhr=1.2),
                         self.para(_heading(it), size=13, min_size=12, role="label", color=self.muted_on(fill),
                                   align=align, gap=2)]
                if ratios:
                    drawing.append(self.ratio_bar(cell[0] + 12, by, cw - 24, 5, ratios[i], col, fill))
                if sparks:
                    drawing.append(self.sparkline([cell[0] + 10, inner[1] + inner[3] + 4, cw - 20, _SPARK_H],
                                                  sparks[i], col))
                self.emit_stack(inner, [{"paras": paras}], valign="center", bg=fill)
            self.svg(c, "".join(drawing), "cells")
            return
        groups, bars = [], []
        num_size = int(locked or 40)
        for i, it in enumerate(items):
            col = cols[i]
            paras = [self.para(_heading(it), size=15, min_size=14, color=self.muted_on(bg)),
                     self.para(self.fact(it, num_size)[1], (lambda s, it=it: self.fact(it, s)[0]), size=num_size,
                               min_size=22, weight=700, role="kpi?", color=self.strong_on(col, bg), lhr=1.2, gap=0)]
            groups.append({"paras": paras, "pad": (0, (12 if ratios else 0) + sp), "i": i})

        def deco(g, rect, ps):
            col = cols[g["i"]]
            if ratios:
                bars.append(self.ratio_bar(rect[0], rect[1] + rect[3] - 7, rect[2] * 0.92, 6, ratios[g["i"]], col, bg))
            if sparks:
                top = rect[1] + rect[3] - (12 if ratios else 0) - _SPARK_H - 2
                bars.append(self.sparkline([rect[0], top, rect[2] * 0.92, _SPARK_H], sparks[g["i"]], col))

        self.emit_stack(c, groups, gap=12, valign="center" if b["props"].get("valign") == "center" else "top",
                        decorate=deco)
        self.svg(c, "".join(bars), "bars")

    def spark_series(self, b, items):
        """Per-item numeric sparkline series (``None`` when the block declares no sparkline)."""
        def series(it):
            vals = it.get("sparkline")
            if isinstance(vals, list) and len(vals) >= 3 and all(
                    isinstance(v, dict) and v.get("fact") in self.values for v in vals):
                refs = [v["fact"] for v in vals]
                if len({self.values[f][1] for f in refs + [it.get("fact")] if f in self.values}) != 1:
                    return None
                for fid in refs:
                    if fid not in self.fact_ids:
                        self.fact_ids.append(fid)
                return [self.values[fid][0] for fid in refs]
            if isinstance(vals, list) and len(vals) >= 3 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals):
                return [float(v) for v in vals]
            return None

        found = [series(it) for it in items]
        if not (b["props"].get("sparkline") or any(found)):
            return None
        out = []
        for i, vals in enumerate(found):
            if vals is None and self.trial:
                vals = [float(3 + ((i + 1) * k * 7) % 11 + k) for k in range(7)]
            elif vals is None:
                self.warn("sparkline_missing")
            out.append(vals)
        return out

    def sparkline(self, band, vals, col):
        """Text-free mini trend: normalised polyline, translucent baseline and an end-point dot."""
        if not vals:
            return ""
        sx, sy, sw, sh = band
        pad = 3
        lo, hi = min(vals), max(vals)
        m = len(vals)
        pts = [(sx + pad + k * (sw - 2 * pad) / (m - 1),
                sy + sh / 2 if hi == lo else sy + sh - pad - (v - lo) / (hi - lo) * (sh - 2 * pad))
               for k, v in enumerate(vals)]
        base = sy + sh - pad
        ex, ey = pts[-1]
        return (f'<line x1="{_r(sx)}" y1="{_r(base)}" x2="{_r(sx + sw)}" y2="{_r(base)}" stroke="{self.t["hairline"]}" '
                f'stroke-width="1" opacity=".7"/>'
                f'<polyline points="{" ".join(f"{_r(a)},{_r(q)}" for a, q in pts)}" fill="none" stroke="{col}" '
                f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<circle cx="{_r(ex)}" cy="{_r(ey)}" r="3" fill="{col}"/>')

    def ratio_bar(self, x, y, w, h, ratio, color, bg):
        track = _mix(bg, self.t["ink"], 0.12 if self.t["tone"] == "light" else 0.22)
        return (f'<rect x="{_r(x)}" y="{_r(y)}" width="{_r(w)}" height="{h}" rx="{h / 2}" fill="{track}"/>'
                f'<rect x="{_r(x)}" y="{_r(y)}" width="{_r(max(h, w * ratio))}" height="{h}" rx="{h / 2}" fill="{color}"/>')

    def r_chart(self, b, c, data):
        kind = b["props"].get("chart_kind", "hbar_compare")
        multi = kind in _MULTI_CHARTS or (isinstance(data.get("series"), list)
                                          and isinstance(data.get("categories"), list))
        items = [] if multi else _items(data)
        if not multi and not items:
            self.warn("binding_items_missing")
            return
        caption = data.get("caption")
        bg = self.bg_of(b["id"])
        if _raw(caption):
            cap_h = _fit(caption, 13, c[2], 18)[1]
            self.p(c[0], c[1] + c[3] - cap_h, c[2], 13, self.muted_on(bg), _plain(caption), _raw(caption),
                   role="label", lh=18, part="caption")
            c = [c[0], c[1], c[2], c[3] - cap_h - 6]
        if multi:
            return self.chart_native(b, c, data, kind, bg)
        getattr(self, "chart_" + kind)(b, c, items, bg)

    def chart_palette(self, n):
        """Series colours from ``style.ladder`` or ``[primary, accent, accent_2]`` (de-duplicated, extended)."""
        lad = self.style.get("ladder")
        base = list(lad) if lad else [self.t["primary"], self.t["accent"], self.t["accent_2"]]
        out = list(dict.fromkeys(c.upper() for c in base))
        k = 0
        while len(out) < n:
            out.append(_mix(out[k % len(out)], self.t["canvas"], 0.45))
            k += 1
        return out

    def chart_native(self, b, c, data, kind, bg):
        """A real native PowerPoint chart: ``div[data-ppt="chart"]`` + JSON (facts resolved by html_fact_inject)."""
        cats, series = data.get("categories"), data.get("series")
        if (not isinstance(cats, list) or not cats or not isinstance(series, list) or not series
                or any(not isinstance(s, dict) or not isinstance(s.get("values"), list)
                       or len(s["values"]) != len(cats) for s in series)):
            self.warn("chart_series_invalid")
            return
        ctype = _MULTI_CHARTS.get(kind) or (data.get("type") if data.get("type") in ("column", "bar", "line")
                                            else "column")
        colors = self.chart_palette(len(series))
        out_series, literal = [], False
        for i, s in enumerate(series):
            values = []
            for v in s["values"]:
                val = self.chart_value(v)
                if val is None:
                    self.warn("chart_series_invalid")
                    return
                literal = literal or not isinstance(val, dict)
                values.append(val)
            col = s.get("color")
            col = col.upper() if isinstance(col, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", col) else colors[i]
            out_series.append({"name": _raw(s.get("name")) or f"Series {chr(65 + i % 26)}", "color": col,
                               "values": values})
        if literal and not self.trial:
            self.warn("chart_ungrounded_literal")
        props = b["props"]
        payload = {"type": ctype}
        if _raw(data.get("title")):
            payload["title"] = _raw(data.get("title"))
        labels = bool(props.get("data_labels", True))
        # v5.2 consulting chart defaults (opt-in via ``style.type_scale`` or ``props.chart_style="consulting"``):
        # data labels replace the redundant value axis and cluttered gridlines; tighter clustered gaps.
        n_ser = len(out_series)
        # v5.1.1: dense labelled column/bar charts get the consulting polish automatically (explicit props win);
        # line charts keep their axes and gridlines because those help read the curves.
        auto = ctype in _BAR_TYPES and labels and len(cats) * n_ser >= 6
        consult = (self.consulting or props.get("chart_style") == "consulting" or auto) and ctype != "combo_column_line"
        dark = self.t["tone"] == "dark"
        payload.update({
            "categories": [_raw(_heading(_item(cat))) if isinstance(cat, dict) else _raw(cat) for cat in cats],
            "series": out_series,
            "data_labels": labels,
            "gridlines": bool(props.get("gridlines", not labels if consult else True)),
            "value_axis": bool(props.get("value_axis", not labels if consult else True)),
            # A single series never needs a legend unless one is explicitly requested.
            "legend": props.get("legend") if props.get("legend") in ("right", "bottom", "top", "left", "none")
            else ("none" if n_ser <= 1 else "right" if c[2] >= 620 else "bottom"),
            "data_label_size_pt": float(_clamp(_num(props.get("data_label_size_pt")) or 8.5, 6, 24)),
            "data_label_bold": bool(props.get("data_label_bold", False)),
            "gridline_color": _mix(self.t["canvas"], self.t["ink"], 0.14) if dark else self.t["hairline"],
            "axis_color": self.t["muted"],
        })
        fmt = props.get("number_format")
        if isinstance(fmt, str) and fmt and len(fmt) <= 32 and not re.search(r"[<>&]", fmt):
            payload["number_format"] = fmt
        else:
            fids = [v["fact"] for s in out_series for v in s["values"] if isinstance(v, dict)]
            if fids and not literal and all(fid in self.values and self.values[fid][1] in ("%", "％") for fid in fids):
                payload["number_format"] = '0"%"'
        stacked = ctype in ("bar_stacked", "column_stacked")
        if ctype in _BAR_TYPES:
            gap = _num(props.get("gap_width"))
            if gap is None:
                gap = (65 if n_ser >= 3 else 100) if consult else 120
            payload["gap_width"] = int(_clamp(gap, 0, 500))
            ov = _num(props.get("overlap"))
            ov = ov if ov is not None else (100 if stacked else -12 if n_ser >= 2 else 0)
            payload["overlap"] = int(_clamp(ov, -100, 100))
        if ctype == "combo_column_line":
            payload["line_series_count"] = int(_clamp(int(_num(props.get("line_series_count")) or 1), 1,
                                                      max(1, n_ser - 1)))
        target = self.chart_target(props, data, out_series)
        if target:
            payload["target_line"] = target
        dcols = self.chart_delta_columns(props, data, payload["categories"])
        head_w = max((_text_w(col["header"], 12) + 10 for col in dcols), default=0)
        dw = min(c[2] * 0.30, max(96.0, max(68.0, head_w) * len(dcols))) if dcols else 0
        x, y = round(c[0]), round(c[1])
        w, h = max(40, round(c[2] - (dw + 8 if dcols else 0))), max(40, round(c[3]))
        if props.get("shared_legend"):
            if self.shared_chart_key(x, y, w, h, out_series, bg):
                payload["legend"], h = "none", h - 32
            else:
                self.warn("shared_legend_incompatible")
        if props.get("end_labels"):
            reserve = self.line_end_labels(x, y, w, h, payload, bg)
            if reserve:
                payload["legend"], w = "none", w - reserve
            else:
                self.warn("end_labels_unavailable")
        if ctype in ("line", "combo_column_line") and not labels and payload["value_axis"]:
            payload["plot_size"] = [w, h]
        if ctype in ("bar", "bar_stacked"):
            # Pin one inner plot in chart-local CSS pixels. The SVG, native plot,
            # target line and out-of-chart text must all use these same bounds.
            legend = payload["legend"] if n_ser > 1 else "none"
            if legend in ("top", "left"):
                legend = "bottom"
            payload["legend"] = legend
            left = min(w * .3, max(46, 16 + max(_text_w(cat, 14) for cat in payload["categories"])))
            side = 0 if legend != "right" else max(72, 42 + max(_text_w(s["name"], 14) for s in out_series))
            right = w - min(w * .45, side + (44 if labels else 16))
            top = max(28 if dcols else 8, (28 if payload.get("title") else 0) + (20 if target else 8))
            bottom = h - (34 if legend == "bottom" else 8) - (22 if payload["value_axis"] else 0)
            if bottom <= top or right <= left:
                if dcols or target:
                    raise ValueError(f"bar_plot_too_small:{b['id']}")
                self.warn("bar_plot_too_small")
            else:
                payload["bar_plot"] = dict(width=w, height=h, left=left, top=top, right=right, bottom=bottom,
                                           delta_cols=len(dcols))
        if dcols:
            self.delta_strip([c[0] + c[2] - dw, y, dw, h], dcols, bg, payload)
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        body = body.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        self.back.setdefault(b["id"], []).append(
            f'<div data-ppt="chart" {self.attrs("plot")} style="position:absolute;left:{x}px;top:{y}px;width:{w}px;'
            f'height:{h}px;color:{self.ink_on(bg)}"><script type="application/json">{body}</script></div>')
        info = {"block_id": b["id"], "type": ctype, "categories": len(cats), "series": len(out_series)}
        if target:
            info["target_line"] = True
        if dcols:
            info["delta_cols"] = len(dcols)
        self.native_charts.append(info)

    def shared_chart_key(self, x, y, w, h, series, bg):
        """Share a key only while the rebound charts still have identical series in identical order."""
        row = sorted((b for b in self.g["blocks"] if b["kind"] == "chart" and b["props"].get("shared_legend")
                      and not self.avoided(b)), key=lambda b: b["box"][0])
        widths = [math.ceil(_text_w(s["name"], 13)) + 24 for s in series]
        raw = self.bind[self.cur["id"]]["series"]
        def signature(items):
            return [(s.get("name"), s.get("color")) for s in items]
        if (len(row) < 2 or len(row) % 2 == 0 or len(series) < 2
                or any(b["props"].get("chart_kind") != "column_grouped"
                       or signature(self.bind.get(b["id"], {}).get("series", [])) != signature(raw)
                       or self.plan.content(b["id"])[2] < sum(widths)
                       or self.plan.content(b["id"])[3] < 145
                       or self.bind.get(b["id"], {}).get("caption") for b in row)):
            return False
        if row[len(row) // 2]["id"] == self.cur["id"]:
            left = x + (w - sum(widths)) / 2
            top = y + h - 26
            for s, width in zip(series, widths):
                self.shape([left, top + 4, 11, 11], f'background:{s["color"]};', "legend-key")
                self.p(left + 16, top, width - 16, 13, self.ink_on(bg), _plain(s["name"]), s["name"],
                       role="label", lh=19, part="legend-label")
                left += width
        return True

    def line_end_labels(self, x, y, w, h, payload, bg):
        """Attach native labels to the same pinned scale as the SVG and the editable chart."""
        from html_fact_inject import _line_plot

        if (payload["type"] != "line" or payload["data_labels"] or not payload["value_axis"]
                or len(payload["categories"]) < 2 or payload.get("target_line")):
            return 0
        series, labels = [], []
        for s in payload["series"]:
            if not all(isinstance(v, dict) and v["fact"] in self.values for v in s["values"]):
                return 0
            values = [self.values[v["fact"]][0] for v in s["values"]]
            series.append({"values": values})
            fid = s["values"][-1]["fact"]
            raw = s["name"] + "  " + _fmt_num(values[-1])
            markup = _plain(s["name"]) + f' <span data-fact="{fid}" data-fact-mode="raw"></span>'
            labels.append((values[-1], s["color"], raw, markup))
        reserve = 28 + math.ceil(max(_text_w(label[2], 13) for label in labels))
        plot = _line_plot({**payload, "legend": "none", "series": series, "plot_size": [w - reserve, h]})
        if not plot or w - reserve < 220 or plot["bottom"] - plot["top"] < 23 * len(labels):
            return 0
        # Preserve vertical order even for ties. Reserve space below each label for all remaining ones.
        prev = -math.inf
        for i, (value, color, raw, markup) in enumerate(sorted(labels, key=lambda a: -a[0])):
            point = y + plot["bottom"] - value * (plot["bottom"] - plot["top"]) / plot["maximum"]
            center = min(max(point, prev + 23), y + plot["bottom"] - (len(labels) - i - 1) * 23)
            prev = center
            left = x + w - reserve
            last = x + plot["right"] - (plot["right"] - plot["left"]) / (2 * len(payload["categories"])) + 6
            self.svg([last, min(point, center) - 2, left + 22 - last, abs(center - point) + 4],
                     f'<path d="M{_r(last)} {_r(point)} H{left-6} L{left+15} {_r(center)} H{left+22}" '
                     f'fill="none" stroke="{color}" stroke-width="2"/>', "end-leader")
            self.p(left + 26, center - 9, reserve - 26, 13, self.strong_on(color, bg), markup, raw,
                   role="label", weight=700, lh=18, part="end-label")
        return reserve

    def chart_value(self, v):
        """A chart scalar: finite number or ``{"fact": id}`` (registered for ``fact_lock``); ``None`` if invalid."""
        if isinstance(v, dict) and "fact" in v:
            fid = v["fact"]
            if not isinstance(fid, str) or not _ID.fullmatch(fid):
                raise ValueError("invalid_fact_id")
            if fid not in self.fact_ids:
                self.fact_ids.append(fid)
            return {"fact": fid}
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            return v
        return None

    def chart_target(self, props, data, series):
        """``data.target_line = {"value": num | {"fact"}, "label"}`` (synthesised in trial mode)."""
        raw = data.get("target_line")
        if not isinstance(raw, dict):
            if raw is not None:
                self.warn("target_line_invalid")
            if not props.get("target_line"):
                return None
            if not self.trial:
                self.warn("target_line_missing")
                return None
            nums = [self.values[v["fact"]][0] if isinstance(v, dict) and v["fact"] in self.values else v
                    for ser in series for v in ser["values"]]
            nums = [v for v in nums if isinstance(v, (int, float))]
            first = next((v for ser in series for v in ser["values"] if isinstance(v, dict)), None)
            raw = {"value": round(max(nums) * 0.8, 2) if nums else first, "label": "目标 Target"}
        value = self.chart_value(raw.get("value"))
        if value is None:
            self.warn("target_line_invalid")
            return None
        out = {"value": value}
        if _raw(raw.get("label")):
            out["label"] = _raw(raw.get("label"))
        return out

    def chart_delta_columns(self, props, data, categories):
        """Normalize keyed and legacy positional columns to the chart's category order."""
        want = props.get("delta_cols")
        if not want:
            return []
        ncat = len(categories)
        raw = data.get("delta_columns")
        if not (isinstance(raw, list) and raw):
            if not self.trial:
                self.warn("delta_columns_missing")
                return []
            heads = ("同比 YoY", "环比 QoQ")
            raw = [{"header": heads[j % 2],
                    "values": [{"value": ("+" if (i + j) % 3 else "-") + f"{2 + (i * 3 + j) % 7}%"}
                               for i in range(ncat)]} for j in range(int(want))]
        out = []
        for col in raw[:int(want)]:
            values = col.get("values") if isinstance(col, dict) else None
            if isinstance(values, dict):
                if (len(set(categories)) != ncat or set(values) != set(categories)
                        or any(isinstance(v, dict) and "category" in v and _raw(v["category"]) != k
                               for k, v in values.items())):
                    raise ValueError(f"delta_category_mismatch:{self.cur['id']}")
                values = [values[category] for category in categories]
            elif isinstance(values, list) and any(isinstance(v, dict) and "category" in v for v in values):
                keyed = {_raw(v.get("category")): v for v in values if isinstance(v, dict)}
                if len(values) != ncat or "" in keyed or len(keyed) != ncat or set(keyed) != set(categories):
                    raise ValueError(f"delta_category_mismatch:{self.cur['id']}")
                values = [keyed[category] for category in categories]
            elif not isinstance(values, list) or len(values) != ncat:
                self.warn("delta_columns_invalid")
                return []
            items = [v if isinstance(v, dict) else {"value": v} for v in values]
            out.append({"header": col.get("header"), "values": items})
        return out

    def delta_sign(self, item):
        if "fact" in item:
            known = self.values.get(item["fact"])
            return None if not known else (known[0] > 0) - (known[0] < 0)
        val = item.get("value")
        num = _num(val)
        if num is None and isinstance(val, str):
            txt = val.strip()
            num = _num(txt.lstrip("+-").rstrip("%％"))
            if num is not None and txt.startswith("-"):
                num = -abs(num)
        return None if num is None else (num > 0) - (num < 0)

    def delta_strip(self, rect, dcols, bg, payload):
        """Crisp delta columns beside the native plot: headers on top, one value per category row."""
        x, y, w, h = rect
        cw = w / len(dcols)
        hsize, hlh = 12, 16
        hdr = hlh + 8
        plot = payload.get("bar_plot")
        if plot:
            top, bottom = y + plot["top"], y + plot["bottom"]
        else:
            top, bottom = y + hdr + 4, y + h - (26 if payload["legend"] == "bottom" else 6)
        ncat = len(dcols[0]["values"])
        rh = (bottom - top) / max(1, ncat)
        size, lh = 13, 18
        if rh < lh:
            self.warn("text_overflow")
        line = self.t["hairline"]
        pos, neg = self.strong_on(self.t["primary"], bg), self.strong_on(self.t["accent"], bg)
        drawing = [f'<rect x="{_r(x)}" y="{_r(y)}" width="1" height="{_r(h)}" fill="{line}"/>',
                   f'<rect x="{_r(x + 6)}" y="{_r(y + hdr - 2)}" width="{_r(w - 6)}" height="1" fill="{line}"/>']
        for j, col in enumerate(dcols):
            cx = x + j * cw
            head = col["header"]
            if _raw(head):
                if _text_w(head, hsize) > cw - 6:
                    self.warn("header_overflow")
                self.p(cx + 4, y, cw - 6, hsize, self.muted_on(bg), _plain(head), _raw(head), role="label",
                       weight=700, align="center", lh=hlh, part="delta-header")
            for i, item in enumerate(col["values"]):
                s = size
                markup, raw = self.fact(item, s)
                if not markup:
                    continue
                while s > 12 and _text_w(raw, s) > cw - 6:
                    s -= 1
                if _text_w(raw, s) > cw - 6:
                    self.warn("text_overflow")
                markup, raw = self.fact(item, s)
                sign = self.delta_sign(item)
                color = pos if sign and sign > 0 else neg if sign and sign < 0 else self.ink_on(bg)
                self.p(cx + 4, top + i * rh + (rh - lh) / 2, cw - 6, s, color, markup, raw, role="label",
                       weight=700, align="center", lh=lh, part="delta",
                       delta_key=(j, payload["categories"][i]) if plot else None)
        self.svg(rect, "".join(drawing), "delta")

    def chart_hbar_compare(self, b, c, items, bg):
        n = len(items)
        ratios = self.ratios(items)
        slot = c[3] / n
        bh = _clamp(slot * 0.66, 24, 46)
        size = 15 if bh >= 28 else 14
        lh = math.ceil(size * 1.3)
        drawing = []
        for i, it in enumerate(items):
            col = self.deep(self.t["series"][i % len(self.t["series"])])
            y = c[1] + i * slot + (slot - bh) / 2
            fw = max(bh, c[2] * ratios[i])
            track = _mix(bg, self.t["ink"], 0.08 if self.t["tone"] == "light" else 0.18)
            drawing.append(f'<rect x="{_r(c[0])}" y="{_r(y)}" width="{_r(c[2])}" height="{_r(bh)}" rx="{_r(bh / 2)}" '
                           f'fill="{track}"/><rect x="{_r(c[0])}" y="{_r(y)}" width="{_r(fw)}" height="{_r(bh)}" '
                           f'rx="{_r(bh / 2)}" fill="{col}"/>')
            fm, fraw = self.fact(it, size)
            head = _heading(it)
            raw = "　".join(filter(None, [_raw(head), fraw]))
            markup = "　".join(filter(None, [_plain(head), fm]))
            tw = _text_w(raw, size)
            ty = y + (bh - lh) / 2
            if tw + 28 <= fw:
                self.p(c[0] + 14, ty, fw - 24, size, "#FFFFFF", markup, raw, weight=700, lh=lh, bg=col,
                       part="bar-label")
            elif tw + 12 <= c[2] - fw:
                self.p(c[0] + fw + 10, ty, c[2] - fw - 10, size, self.ink_on(bg), markup, raw, weight=700, lh=lh,
                       bg=bg if fw + 10 < c[2] else col, part="bar-label")
            else:
                self.warn("text_overflow")
                self.p(c[0] + 14, ty, c[2] - 24, size, "#FFFFFF", markup, raw, weight=700, lh=lh, bg=col,
                       part="bar-label")
        self.svg(c, "".join(drawing), "bars")

    def chart_progress(self, b, c, items, bg):
        ratios = self.ratios(items)
        groups, bars = [], []
        for i, it in enumerate(items):
            groups.append({"paras": [self.para(_heading(it), size=15, min_size=14, color=self.ink_on(bg))],
                           "pad": (0, 14), "i": i, "it": it})

        x, y, w, h = c

        def deco(g, rect, ps):
            col = self.t["series"][g["i"] % len(self.t["series"])]
            bars.append(self.ratio_bar(x, rect[1] + rect[3] - 9, w, 8, ratios[g["i"]], col, bg))

        # The label column leaves the right third of each row for the injected value.
        vw = min(140, w * 0.34)
        rows = self.emit_stack([x, y, w - vw - 8, h], groups, gap=10, decorate=deco)
        for g, rect in zip(groups, rows):
            markup, raw = self.fact(g["it"], 15)
            if markup:
                col = self.t["series"][g["i"] % len(self.t["series"])]
                self.p(x + w - vw, rect[1], vw, 15, self.strong_on(col, bg), markup, raw, weight=700, align="right",
                       part="value")
        self.svg(c, "".join(bars), "bars")

    def chart_vbar_trend(self, b, c, items, bg):
        n = len(items)
        ratios = self.ratios(items)
        x, y, w, h = c
        sw = w / n
        lab = [(_raw(_heading(it)), self.fact(it, 14)) for it in items]
        lab_lines = max([_fit(t, 13, sw - 4, 17)[1] for t, _ in lab] + [17])
        val_h = max([_fit(f[1], 14, sw - 4, 19)[1] for _, f in lab if f[0]] + [0])
        band = lab_lines + val_h + 6
        top_room = 26
        if h - band - top_room < 30:
            self.warn("text_overflow")
        plot_h = max(20.0, h - band - top_room)
        base = y + top_room + plot_h
        role = self.role_color(b["accent_role"])
        arrow_col = self.t["accent_2"]
        drawing = [f'<defs><linearGradient id="{self.gid("g")}" x1="0" y1="0" x2="0" y2="1">'
                   f'<stop offset="0" stop-color="{role}"/><stop offset="1" stop-color="{_mix(role, bg, .55)}"/>'
                   f'</linearGradient></defs>']
        grad = drawing[0].split('id="')[1].split('"')[0]
        drawing.append(f'<rect x="{_r(x)}" y="{_r(base)}" width="{_r(w)}" height="1.5" fill="{self.t["hairline"]}"/>')
        tops = []
        for i, r in enumerate(ratios):
            bw = sw * 0.56
            bx = x + i * sw + (sw - bw) / 2
            bh = max(4.0, plot_h * max(0.04, r))  # strictly proportional: 20 is half the height of 40
            drawing.append(f'<rect x="{_r(bx)}" y="{_r(base - bh)}" width="{_r(bw)}" height="{_r(bh)}" rx="4" '
                           f'fill="url(#{grad})"/>')
            tops.append((bx + bw / 2, base - bh - 12))
        if n >= 2:
            (x0, y0), (x1, y1) = tops[0], tops[-1]
            y0 = min(y0, base - 18)
            c1 = (x0 + (x1 - x0) * 0.45, y0)
            c2 = (x1 - (x1 - x0) * 0.3, y1 + (y0 - y1) * 0.15)
            ux, uy = x1 - c2[0], y1 - c2[1]
            norm = math.hypot(ux, uy) or 1
            ux, uy = ux / norm, uy / norm
            ex, ey = x1 - ux * 8, y1 - uy * 8
            head = [(x1, y1), (ex - uy * 6, ey + ux * 6), (ex + uy * 6, ey - ux * 6)]
            drawing.append(f'<path d="M{_r(x0)} {_r(y0)}C{_r(c1[0])} {_r(c1[1])} {_r(c2[0])} {_r(c2[1])} {_r(ex)} {_r(ey)}" '
                           f'fill="none" stroke="{arrow_col}" stroke-width="3" stroke-linecap="round"/>'
                           f'<polygon points="{" ".join(f"{_r(a)},{_r(q)}" for a, q in head)}" fill="{arrow_col}"/>')
        self.svg([x, y, w, top_room + plot_h + 2], "".join(drawing), "plot")
        ink, muted = self.ink_on(bg), self.muted_on(bg)
        for i, (text, (fm, fraw)) in enumerate(lab):
            lx = x + i * sw + 2
            self.p(lx, base + 6, sw - 4, 13, muted, _plain(text), text, role="label", align="center", lh=17,
                   part="axis")
            if fm:
                self.p(lx, base + 6 + lab_lines, sw - 4, 14, ink, fm, fraw, weight=700, align="center", lh=19,
                       part="value")

    def r_flow(self, b, c, data):
        lanes_raw = data.get("lanes")
        if isinstance(lanes_raw, list) and lanes_raw:
            lanes = [{"title": ln.get("title"), "steps": _items(ln, "steps")} if isinstance(ln, dict)
                     else {"title": None, "steps": [_item(s) for s in ln]} for ln in lanes_raw]
        else:
            lanes = [{"title": data.get("title"), "steps": _items(data, "steps")}]
        lanes = [ln for ln in lanes if ln["steps"]]
        if not lanes:
            self.warn("binding_items_missing")
            return
        bg = self.bg_of(b["id"])
        n = len(lanes)
        gap = 56 if n > 1 else 0
        lw = (c[2] - gap * (n - 1)) / n
        divider = b["props"].get("divider", "vs" if n == 2 else "line")
        role = self.role_color(b["accent_role"])
        raw_icons = b["props"].get("icons")
        icons = raw_icons if isinstance(raw_icons, (list, tuple)) and raw_icons else _NODE_ICONS
        raw_alerts = data.get("alerts")
        want_alerts = bool(b["props"].get("alert_markers")) or (isinstance(raw_alerts, list) and bool(raw_alerts))
        drawing = []
        for li, lane in enumerate(lanes):
            lx = c[0] + li * (lw + gap)
            ly, lh_ = c[1], c[3]
            if _raw(lane["title"]):
                col = self.t["series"][li % len(self.t["series"])]
                th = self.p(lx, ly, lw, 15, self.strong_on(col, bg), _plain(lane["title"]), _raw(lane["title"]),
                            weight=700, align="center" if n > 1 else "left", part="lane")
                ly, lh_ = ly + th + 8, lh_ - th - 8
            steps = lane["steps"]
            k = len(steps)
            raw_dir = str(b["props"].get("direction") or "").strip().lower()
            if raw_dir in ("row", "horizontal", "right", "ltr"):
                row = True
            elif raw_dir in ("column", "vertical", "down", "ttb"):
                row = False
            else:
                row = lw / k >= 110
            col = self.t["series"][li % len(self.t["series"])] if n > 1 else role
            alerts = self.flow_alerts(raw_alerts, k, li) if want_alerts else []
            if alerts and not row:
                self.warn("alert_markers_need_row_flow")
                alerts = []
            on_arrow = alerts and (not any(_raw(label) for _, label in alerts) or (
                b["props"].get("alert_color") and lh_ >= 150
                and all(_text_w(label, 12) + 80 < lw / k for _, label in alerts)))
            if alerts and not on_arrow:
                ly, lh_ = ly + _ALERT_ROOM, lh_ - _ALERT_ROOM
                drawing += self.alert_markers(alerts, lx, ly, lw / k, bg)
            if row:
                phases = b["props"].get("phase_labels")
                if phases and not all(st.get("phase") and isinstance(st.get("ordinal"), dict)
                                      and "fact" in st["ordinal"] for st in steps):
                    self.warn("phase_labels_missing")
                    phases = False
                sw = lw / (k + 1) if phases and n == 1 else lw / k
                if phases and n == 1:
                    lx += sw
                if phases:
                    ly, lh_ = ly + 34, lh_ - 34
                r = _clamp(min(sw * 0.2, lh_ * 0.16), 13, 24)
                groups = []
                for i, st in enumerate(steps):
                    heading = _heading(st)
                    if phases and _raw(st["phase"]) not in _raw(heading):
                        heading = f'{_raw(st["phase"])} · {_raw(heading)}'
                    groups.append({"paras": [
                        self.para(heading, size=17 if phases or alerts else 15, min_size=14, weight=700, color=self.ink_on(bg),
                                  align="center"),
                        self.para(_body(st), size=14, min_size=14, color=self.muted_on(bg), align="center", gap=2)]})
                avail = lh_ - 2 * r - 10
                fits = [self.stack_layout(sw - 8, [g], avail) for g in groups]
                if not all(f[0] for f in fits):
                    self.warn("text_overflow")
                need = 2 * r + 10 + max(f[2] for f in fits)
                cy = ly + max(0.0, (lh_ - need) / 2) + r + 2
                if phases and n == 1:
                    key = _raw(data.get("phase_heading")) or "流程步骤"
                    if _text_w(key, 17) > sw - 12:
                        self.warn("text_overflow")
                    self.p(lx - sw + 6, cy - 12, sw - 12, 17, self.strong_on(col, bg), _plain(key), key,
                           role="label", weight=700, align="center", lh=24, part="phase-heading")
                    drawing.append(self.arrow((lx - sw / 2 + _text_w(key, 17) / 2 + 14, cy),
                                              (lx + sw / 2 - r - 6, cy), col))
                text_top = cy + r + 8
                avail = ly + lh_ - text_top
                for i, (st, g) in enumerate(zip(steps, groups)):
                    cx = lx + (i + 0.5) * sw
                    if phases:
                        number, digits = self.fact(st["ordinal"], 22)
                        if _text_w(digits, 22) > sw - 8 or cy - r - 34 < c[1] - 1:
                            self.warn("text_overflow")
                        self.p(cx - sw / 2 + 4, cy - r - 34, sw - 8, 22, self.strong_on(col, bg),
                               number, digits, role="label", weight=700, align="center", lh=27, part="phase")
                    drawing.append(self.node(cx, cy, r, col, icons[i % len(icons)], b["props"].get("node", "circle")))
                    if i < k - 1:
                        drawing.append(self.arrow((cx + r + 6, cy), (cx + sw - r - 6, cy), col))
                    elif phases and n == 1:
                        drawing.append(self.arrow((cx + r + 6, cy), (lx + k * sw - 4, cy), col))
                    self.emit_stack([lx + i * sw + 4, text_top, sw - 8, avail], [g])
                if on_arrow:
                    if cy - 32 < ly and any(_raw(label) for _, label in alerts):
                        self.warn("text_overflow")
                    drawing += self.alert_markers(alerts, lx, cy + 16, sw, bg, on_arrow=True)
            else:
                sh = lh_ / k
                r = _clamp(min(sh * 0.3, lw * 0.12), 12, 22)
                for i, st in enumerate(steps):
                    sy = ly + i * sh
                    cx, cy = lx + r + 1, sy + r + 2
                    drawing.append(self.node(cx, cy, r, col, icons[i % len(icons)], b["props"].get("node", "circle")))
                    if i < k - 1:
                        drawing.append(self.arrow((cx, cy + r + 4), (cx, sy + sh + 2 - 4), col))
                    g = {"paras": [self.para(_heading(st), size=15, min_size=14, weight=700, color=self.ink_on(bg)),
                                   self.para(_body(st), size=14, min_size=14, color=self.muted_on(bg), gap=2)]}
                    self.emit_stack([lx + 2 * r + 12, sy, lw - 2 * r - 12, sh - 4], [g])
        if n > 1:
            for li in range(1, n):
                dx = c[0] + li * (lw + gap) - gap / 2
                drawing.append(f'<rect x="{_r(dx - .75)}" y="{_r(c[1] + 4)}" width="1.5" height="{_r(c[3] - 8)}" '
                               f'fill="{self.t["hairline"]}"/>')
                if divider == "vs":
                    cy = c[1] + c[3] / 2
                    vs_fill = self.t["accent_2"]
                    drawing.append(f'<circle cx="{_r(dx)}" cy="{_r(cy)}" r="19" fill="{vs_fill}"/>')
                    self.p(dx - 17, cy - 10, 34, 14, self.ink_on(vs_fill), "VS", "VS", role="label", weight=700,
                           align="center", lh=20, bg=vs_fill, part="divider")
        self.svg(c, "".join(drawing), "flow")

    def flow_alerts(self, raw, k, lane):
        """Normalised ``[(after_step, label)]`` alert markers for one lane (1-based gap between steps)."""
        if k < 2:
            return []
        out = []
        if isinstance(raw, list) and raw:
            for i, a in enumerate(raw):
                a = _item(a)
                if int(_num(a.get("lane")) or 0) != lane:
                    continue
                step = _num(a.get("after_step"))
                step = int(step) if step is not None else len(out) + 1
                if not 1 <= step <= k - 1:
                    self.warn("alert_marker_out_of_range")
                    continue
                out.append((step, _heading(a)))
        elif lane == 0:
            labels = ("风险 Risk", "瓶颈 Gap", "预警 Alert")
            out = [(i + 1, labels[i] if self.trial else None) for i in range(min(3, k - 1))]
        return out

    def alert_markers(self, alerts, lx, ly, sw, bg, *, on_arrow=False):
        """Alert circles with native labels above the connector or beside the badge."""
        props = self.cur["props"]
        acol = props.get("alert_color") or self.role_color(props.get("alert_role") or "accent_2")
        mark = self.ink_on(acol)
        out = []
        size, lh = 12, 16
        for step, label in alerts:
            mx, my = lx + step * sw, ly - 16
            out.append(f'<circle cx="{_r(mx)}" cy="{_r(my)}" r="10" fill="{acol}"/>'
                       f'<rect x="{_r(mx - 1.4)}" y="{_r(my - 6)}" width="2.8" height="7.5" rx="1.4" fill="{mark}"/>'
                       f'<circle cx="{_r(mx)}" cy="{_r(my + 4.6)}" r="1.6" fill="{mark}"/>')
            if _raw(label):
                lw = min(sw - 28, _text_w(label, size) + 8)
                if _fit(label, size, lw, lh)[1] > lh:
                    self.warn("text_overflow")
                tx, ty = (mx - lw / 2, my - 32) if on_arrow else (mx + 14, my - lh / 2)
                self.p(tx, ty, lw, size, self.strong_on(acol, bg), _plain(label), _raw(label),
                       role="label", weight=700, align="center", lh=lh, bg=bg, part="alert")
        return out

    def node(self, cx, cy, r, col, icon, shape):
        s = r * 1.15 / 48
        glyph = (f'<g transform="translate({_r(cx - 24 * s)} {_r(cy - 24 * s)}) scale({s:.3f})" fill="none" '
                 f'stroke="{self.ink_on(col)}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round">'
                 f'{_ICON_PATHS.get(icon, _ICON_PATHS["target"])}</g>')
        if shape == "square":
            return (f'<rect x="{_r(cx - r)}" y="{_r(cy - r)}" width="{_r(2 * r)}" height="{_r(2 * r)}" rx="{_r(r * .3)}" '
                    f'fill="{col}"/>' + glyph)
        return f'<circle cx="{_r(cx)}" cy="{_r(cy)}" r="{_r(r)}" fill="{col}"/>' + glyph

    def arrow(self, a, b, col, width=2):
        (x0, y0), (x1, y1) = a, b
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 6:
            return ""
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        ex, ey = x1 - ux * 7, y1 - uy * 7
        head = [(x1, y1), (ex - uy * 4.5, ey + ux * 4.5), (ex + uy * 4.5, ey - ux * 4.5)]
        return (f'<line x1="{_r(x0)}" y1="{_r(y0)}" x2="{_r(ex)}" y2="{_r(ey)}" stroke="{col}" stroke-width="{width}" '
                f'stroke-linecap="round"/><polygon points="{" ".join(f"{_r(p)},{_r(q)}" for p, q in head)}" fill="{col}"/>')

    def r_table(self, b, c, data):
        cols = data.get("columns") or []
        rows = data.get("rows") or []
        if not isinstance(cols, list) or not isinstance(rows, list) or not (cols or rows):
            self.warn("binding_items_missing")
            return
        if any(not isinstance(r, list) for r in rows):
            raise ValueError("invalid_table_row")
        ncol = max([len(cols)] + [len(r) for r in rows])
        slot = self.slot(b["id"])
        grid, stype = slot["grid"], slot["type"]
        bg = self.bg_of(b["id"])
        head_fill = self.role_color(b["accent_role"])
        zebra = self.tint_of(head_fill, bg)

        def cell(v):
            if isinstance(v, dict):
                return v
            return {"label": v}

        def raw_of(v, size):
            v = cell(v)
            return self.fact(v, size)[1] if ("fact" in v or "value" in v) else _raw(_heading(v) or v.get("label"))

        # Column ratios: explicit (props.col_ratios / col_weights / OOXML-measured) win; solver defaults are
        # blended 50/50 with the real per-column copy length so narrow tag columns never waste half the width.
        ratios = grid.get("col_ratios") if isinstance(grid.get("col_ratios"), list) else None
        explicit = bool(grid.get("ratios_explicit")) and ratios is not None and len(ratios) == ncol
        if ratios is None or len(ratios) != ncol:
            ratios = [0.38, 0.62] if ncol == 2 else [1.0 / ncol] * ncol
        if not explicit and ncol >= 2:
            units = [max(2.0, max([_units(raw_of(r[ci], 16)) for r in [cols] + rows if ci < len(r)] or [2.0]))
                     for ci in range(ncol)]
            share = [u / sum(units) for u in units]
            mixed = [_clamp(0.5 * d + 0.5 * s, 0.12, 0.65) for d, s in zip(ratios, share)]
            ratios = [m / sum(mixed) for m in mixed]
        tot = sum(float(v) for v in ratios)
        ratios = [float(v) / tot for v in ratios]
        widths = [c[2] * r for r in ratios]

        # Row geometry: rows stretch to fill the box (rows re-solved when the bound row count differs).
        nrows = len(rows)
        hdr_h = float(grid.get("header_h_px") or max(32, min(54, round(0.12 * c[3])))) if cols else 0.0
        body_rows = int(grid.get("body_rows") or nrows or 1)
        row_h = float(grid.get("row_h_px") or slot_solver.table_row_h(c[3], hdr_h, max(1, nrows)))
        size = int(stype.get("cell_px") or 16)
        hdr_px = int(stype.get("header_px") or size)
        if nrows and nrows != body_rows:
            row_h = slot_solver.table_row_h(c[3], hdr_h, nrows)
            size = slot_solver.table_cell_px(row_h, nrows, self.style.get("density", "balanced"))
            hdr_px = slot_solver.ladder_near(0.95 * size, 13, 22)
        dense = self.style.get("density") == "dense" and row_h < 38
        floor = 13 if dense else 14
        if nrows * row_h + hdr_h > c[3] + 0.5:
            row_h = max(20.0, (c[3] - hdr_h) / max(1, nrows))

        def needs(size, hpx):
            lh, hl = math.ceil(size * 1.35), math.ceil(hpx * 1.35)
            head = max([_fit(raw_of(v, hpx) or " ", hpx, widths[ci] - 20, hl)[1] for ci, v in enumerate(cols)]
                       or [0]) + 12 if cols else 0
            body = [max([_fit(raw_of(r[ci], size) or " ", size, widths[ci] - 20, lh)[1] if ci < len(r) else 0
                         for ci in range(ncol)] or [0]) + 12 for r in rows]
            return head, body

        while True:
            head_need, body_need = needs(size, hdr_px)
            h_hdr = max(hdr_h, float(head_need))
            fill_h = max(0.0, min(c[3] - h_hdr, max(nrows * row_h, 0.0), nrows * 140.0))
            if sum(body_need) <= fill_h + 0.5 or size <= floor:
                break
            size = slot_solver.ladder_step_down(size, floor)
            hdr_px = min(hdr_px, slot_solver.ladder_near(0.95 * size, 13, 22))
        if h_hdr + sum(body_need) > c[3] + 0.5:
            self.warn("text_overflow")
        heights = _water_fill(body_need, max(fill_h, float(sum(body_need))))
        int_h = [round(v) for v in heights]
        if int_h:
            int_h[-1] += round(sum(heights)) - sum(int_h)
        h_hdr = round(h_hdr)
        total_h = h_hdr + sum(int_h)
        lh = math.ceil(size * 1.35)
        ink, on_head = self.ink_on(bg), self.ink_on(head_fill)
        align = b["props"].get("align")
        align = align if align in ("center", "right") else "left"
        out = [f'<table {self.attrs("table")} data-ppt-role="table" style="position:absolute;left:{round(c[0])}px;'
               f'top:{round(c[1])}px;width:{round(c[2])}px;height:{total_h}px;border-collapse:collapse;'
               f'table-layout:fixed;font-size:{size}px;line-height:{lh}px;color:{ink}">']
        out.append("<colgroup>" + "".join(f'<col style="width:{r * 100:.2f}%"/>' for r in ratios) + "</colgroup>")
        if cols:
            hlh = math.ceil(hdr_px * 1.35)
            out.append(f'<tr style="height:{h_hdr}px">' + "".join(
                f'<th style="padding:6px 10px;text-align:{align};vertical-align:middle;font-size:{hdr_px}px;'
                f'line-height:{hlh}px;font-weight:700;background:{head_fill};color:{on_head}">'
                f'{_plain(_heading(cell(v)) if isinstance(v, dict) else v)}</th>' for v in cols)
                + "".join("<th></th>" for _ in range(ncol - len(cols))) + "</tr>")
            self.contrasts.append(round(_contrast(on_head, head_fill), 2))
        for ri, row in enumerate(rows):
            fill = zebra if ri % 2 else self.t["surface"] if self.fill_of(b["id"]) is None else bg
            col = self.ink_on(fill)
            self.contrasts.append(round(_contrast(col, fill), 2))
            tds = []
            for ci in range(ncol):
                v = cell(row[ci]) if ci < len(row) else {"label": ""}
                markup = self.fact(v, size)[0] if ("fact" in v or "value" in v) else _plain(v.get("label"))
                weight = 700 if ("fact" in v or "value" in v) else 400
                tds.append(f'<td style="padding:6px 10px;text-align:{align};vertical-align:middle;border-bottom:1px solid '
                           f'{self.t["hairline"]};background:{fill};color:{col};font-weight:{weight}">{markup}</td>')
            out.append(f'<tr style="height:{int_h[ri]}px">' + "".join(tds) + "</tr>")
        out.append("</table>")
        self.front.setdefault(b["id"], []).append("".join(out))

    def r_media(self, b, c, data):
        x, y, w, h = c
        bg = self.bg_of(b["id"])
        if "svg" in data:
            raise ValueError("media_cannot_be_redrawn_as_svg")
        visual = visual_media.bind(b["props"], data)
        evidence = visual["role"] in visual_media.EVIDENCE
        pedestal = b["props"].get("pedestal", "none")
        if evidence:
            pedestal = "none"
        acc = self.t["accent"]
        d = []
        if pedestal == "glow":
            cx, cy = x + w / 2, y + h * 0.8
            for k, op in enumerate((0.05, 0.07, 0.10, 0.14)):
                f = 1 - k * 0.2
                d.append(f'<ellipse cx="{_r(cx)}" cy="{_r(cy)}" rx="{_r(w * 0.44 * f)}" ry="{_r(h * 0.13 * f)}" '
                         f'fill="{acc}" opacity="{op}"/>')
        elif pedestal == "orbit":
            cx, cy = x + w / 2, y + h * 0.58
            d.append(f'<ellipse cx="{_r(cx)}" cy="{_r(cy)}" rx="{_r(w * 0.46)}" ry="{_r(h * 0.3)}" fill="none" '
                     f'stroke="{acc}" stroke-width="1.2" stroke-dasharray="3 6" opacity=".6"/>'
                     f'<ellipse cx="{_r(cx)}" cy="{_r(cy)}" rx="{_r(w * 0.38)}" ry="{_r(h * 0.22)}" fill="none" '
                     f'stroke="{self.t["hairline"]}" stroke-width="1"/>'
                     f'<circle cx="{_r(cx - w * 0.46)}" cy="{_r(cy)}" r="4" fill="{acc}"/>'
                     f'<circle cx="{_r(cx + w * 0.46)}" cy="{_r(cy)}" r="4" fill="{acc}"/>')
        if d:
            self.svg(c, "".join(d), "pedestal")
        slot = b["props"].get("slot_id") or f"{self.page_id}_{b['id']}"
        if not isinstance(slot, str) or not _ID.fullmatch(slot):
            raise ValueError("invalid_slot_id")
        rx, ry, rw, rh = (round(v) for v in c)
        p = b["props"]
        fit = "contain" if evidence else resolve_media_fit(p.get("fit"))
        focal = p.get("focal") or [0.5, 0.5]
        if visual["role"] != "unclassified" and rh >= 90 and rw >= 120:
            rh -= 24
            c = (x, y, w, rh)
            self.front.setdefault(b["id"], []).append(
                f'<p data-asset-credit="{slot}" {self.attrs("credit")} data-ppt-role="footnote" '
                f'style="position:absolute;left:{rx}px;top:{ry+rh+4}px;width:{rw}px;'
                f'font-size:14px;line-height:18px;text-align:center;color:{self.muted_on(bg)}"></p>')
        if self.trial:
            # Keep the trial frame separate from the small, editable caption.
            label = "待配原图" if evidence else "待配图"
            self.back.setdefault(b["id"], []).append(
                f'<p data-ppt="shape" {self.attrs("media")} data-media-placeholder="trial" aria-label="{label}" '
                f'style="position:absolute;left:{rx}px;top:{ry}px;width:{rw}px;height:{rh}px;'
                f'border:1px dashed {self.t["hairline"]}"></p>')
        elif "fit" in p or "focal" in p:
            # Explicit fit/focal: scene_to_pptx maps object-fit + object-position to a distortion-free srcRect.
            fx, fy = (f"{round(v * 100, 2):g}%" for v in focal)
            self.back.setdefault(b["id"], []).append(
                f'<img data-asset-slot="{slot}" {self.attrs("media")} data-ppt-slot-id="{slot}" '
                f'data-ppt-fit-mode="{fit}" alt="" style="position:absolute;left:{rx}px;top:{ry}px;width:{rw}px;'
                f'height:{rh}px;object-fit:{fit};object-position:{fx} {fy}"/>')
        else:
            self.back.setdefault(b["id"], []).append(
                f'<img data-asset-slot="{slot}" {self.attrs("media")} alt="" style="position:absolute;left:{rx}px;'
                f'top:{ry}px;width:{rw}px;height:{rh}px;object-fit:contain"/>')
        subject = _plain(data.get("subject"))
        self.image_requests.append({
            **visual_media.binding_fields(visual, data),
            "required": b["required"],
            "allow_ai_generation": (data.get("allow_ai_generation", True) is True
                                    and visual["role"] in visual_media.ILLUSTRATIONS
                                    and not (data.get("asset_id") or data.get("entity_id"))),
            "fit_mode": fit, "focal": list(focal),
            "block_id": b["id"], "slot_id": slot, "page_id": self.page_id, "graph_id": self.graph_id,
            "subject": _raw(data.get("subject")) if subject else "", "asset_policy": "new_text_free_asset",
            "box_px": [rx, ry, rw, rh], "aspect_ratio": round(rw / max(1, rh), 4), "background_hex": bg,
            "transparent_preferred": not evidence, "pedestal": pedestal,
            "overlay_tags": len(_items(data, "overlay_tags")),
            "composition": {
                "anchor": "center", "subject_fill": 0.72, "margins": "even", "shadow": "soft_contact_only",
                "tone": self.t["tone"], "forbid": ["text", "numbers", "logos", "ui_chrome", "watermark"],
                "keep_clear": "stepped surfaces stay clear for native overlay tags" if data.get("overlay_tags") else "",
                "summary": (f"One text-free subject centred in a {rw}x{rh} frame filling about 72% of it; transparent "
                            f"PNG preferred, otherwise a flat {bg} background blending into the {self.t['tone']} canvas."),
            },
        })
        if evidence:
            self.image_requests[-1]["composition"] = {
                "summary": "Keep the entire approved source image, its scale and annotations intact.",
                "forbid": ["redraw", "generation", "crop"],
            }
        occupied = self.overlay_tags(b, c, _items(data, "overlay_tags"))
        if self.trial and rw >= 68 and rh >= 24:
            # Never cover an actual annotation just to show a trial hint.
            left = rx + (rw - 64) / 2
            for top in (ry + (rh - 20) / 2, ry + 2, ry + rh - 22):
                if not any(_overlap((left - 2, top - 2, 68, 24), tag) for tag in occupied):
                    self.p(left, top, 64, 14, self.ink_on(bg), label, label, role="label",
                           align="center", lh=20, bg=bg, part="media-hint")
                    break

    def overlay_tags(self, b, c, tags):
        if not tags:
            return []
        x, y, w, h = c
        n = len(tags)
        size, ph = 13, 26
        lh = 18
        spots = b["props"].get("tag_positions")
        if not (isinstance(spots, list) and len(spots) >= n):
            spots = None
        step = (h * 0.64) / max(1, n - 1)
        if n > 1 and step < ph + 6:
            self.warn("overlay_tags_crowded")
        drawing, occupied = [], []
        for i, tg in enumerate(tags):
            label = _heading(tg)
            raw = _raw(label)
            pw = min(w * 0.5, _text_w(raw, size) + 24)
            if spots:
                fx, fy = (float(v) for v in spots[i][:2])
                px, py = x + fx * w - pw / 2, y + fy * h - ph / 2
            else:
                py = y + h * 0.78 - i * step - ph / 2
                px = x + w * 0.04 + (i * (w * 0.92 - pw) / max(1, n - 1) if n > 1 else (w * 0.92 - pw) / 2)
            px, py = _clamp(px, x, x + w - pw), _clamp(py, y, y + h - ph)
            occupied.append((px, py, pw, ph))
            col = self.t["series"][i % len(self.t["series"])]
            drawing.append(f'<rect x="{_r(px)}" y="{_r(py)}" width="{_r(pw)}" height="{ph}" rx="{ph / 2}" fill="{col}"/>'
                           f'<circle cx="{_r(px + 10)}" cy="{_r(py + ph / 2)}" r="3" fill="{self.ink_on(col)}"/>')
            self.p(px + 16, py + (ph - lh) / 2, pw - 22, size, self.ink_on(col), _plain(label), raw, role="label",
                   weight=700, align="center", lh=lh, bg=col, part="tag")
        self.svg(c, "".join(drawing), "tags")
        return occupied

    def r_icon(self, b, c, data):
        x, y, w, h = c
        bg = self.bg_of(b["id"])
        role = self.role_color(b["accent_role"])
        icon = b["props"].get("icon_kind", "target")
        label, body = _heading(data) or data.get("header_text"), _body(data)
        inline = b["props"].get("layout") == "inline" or (b["props"].get("layout") != "stack" and w / max(1, h) > 1.8)
        s = _clamp(min(64, w * 0.45, h * (0.8 if inline else 0.42)), 28, 64)
        if inline:
            cx, cy = x + s / 2, y + min(h / 2, s / 2 + 4)
            text = [x + s + 12, y, w - s - 12, h]
            align = "left"
        else:
            cx, cy = x + w / 2, y + s / 2 + 2
            text = [x, y + s + 10, w, h - s - 10]
            align = "center"
        fill = self.tint_of(role, bg)
        k = s * 0.62 / 48
        self.svg([cx - s / 2, cy - s / 2, s, s],
                 f'<circle cx="{_r(cx)}" cy="{_r(cy)}" r="{_r(s / 2)}" fill="{fill}" stroke="{role}" stroke-width="1.5"/>'
                 f'<g transform="translate({_r(cx - 24 * k)} {_r(cy - 24 * k)}) scale({k:.3f})" fill="none" '
                 f'stroke="{role}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round">'
                 f'{_ICON_PATHS[icon]}</g>', "icon")
        paras = [self.para(label, size=15, min_size=14, weight=700, color=self.ink_on(bg), align=align),
                 self.para(body, size=14, min_size=14, color=self.muted_on(bg), align=align, gap=2)]
        if any(p["raw"] for p in paras):
            self.emit_stack(text, [{"paras": paras}], valign="center" if inline else "top")

    def r_group(self, b, c, data):
        kids = [self.plan.by_id[k] for k in self.plan.children[b["id"]]]
        comb = b["props"].get("combinator", "stack")
        divider = b["props"].get("divider", "none")
        drawing = []
        line = self.t["hairline"]
        if kids and divider in ("vs", "line") and len(kids) >= 2:
            rects = sorted((self.plan.rect[k["id"]] for k in kids), key=lambda r: (r[0], r[1]))
            a, nb = rects[0], rects[1]
            vertical = nb[0] >= a[0] + a[2] - 2
            if vertical:
                dx = (a[0] + a[2] + nb[0]) / 2
                drawing.append(f'<rect x="{_r(dx - .75)}" y="{_r(c[1] + 4)}" width="1.5" height="{_r(c[3] - 8)}" fill="{line}"/>')
                cx, cy = dx, c[1] + c[3] / 2
            else:
                rects = sorted(rects, key=lambda r: r[1])
                a, nb = rects[0], rects[1]
                dy = (a[1] + a[3] + nb[1]) / 2
                drawing.append(f'<rect x="{_r(c[0] + 4)}" y="{_r(dy - .75)}" width="{_r(c[2] - 8)}" height="1.5" fill="{line}"/>')
                cx, cy = c[0] + c[2] / 2, dy
            if divider == "vs":
                vs = self.t["accent_2"]
                drawing.append(f'<circle cx="{_r(cx)}" cy="{_r(cy)}" r="19" fill="{vs}"/>')
                self.p(cx - 17, cy - 10, 34, 14, self.ink_on(vs), "VS", "VS", role="label", weight=700,
                       align="center", lh=20, bg=vs, part="divider")
        elif not kids:
            items = _items(data)
            if items:
                self.group_items(b, c, items, comb, divider)
        self.svg(c, "".join(drawing), "divider")

    def group_items(self, b, c, items, comb, divider):
        n = len(items)
        cols = 1 if comb == "stack" else int(b["props"].get("cols") or n)
        cols = max(1, min(cols, n))
        rows = math.ceil(n / cols)
        gap = 48 if divider == "vs" and cols == 2 else 12
        cw = (c[2] - gap * (cols - 1)) / cols
        ch = (c[3] - 12 * (rows - 1)) / rows
        bg = self.bg_of(b["id"])
        drawing = []
        for i, it in enumerate(items):
            r_, k = divmod(i, cols)
            cx, cy = c[0] + k * (cw + gap), c[1] + r_ * (ch + 12)
            col = self.t["series"][i % len(self.t["series"])]
            fill = self.tint_of(col, bg)
            drawing.append(f'<rect x="{_r(cx)}" y="{_r(cy)}" width="{_r(cw)}" height="{_r(ch)}" rx="10" fill="{fill}"/>'
                           f'<rect x="{_r(cx)}" y="{_r(cy + 10)}" width="3" height="{_r(max(4, ch - 20))}" rx="1.5" fill="{col}"/>')
            paras = [self.para(_heading(it), size=16, min_size=14, weight=700, color=self.ink_on(fill)),
                     self.para(_body(it), size=14, min_size=14, color=self.muted_on(fill), gap=3)]
            self.emit_stack([cx + 14, cy + 10, cw - 24, ch - 20], [{"paras": paras}], bg=fill)
        if divider == "vs" and cols == 2:
            dx, dy = c[0] + cw + gap / 2, c[1] + c[3] / 2
            vs = self.t["accent_2"]
            drawing.append(f'<circle cx="{_r(dx)}" cy="{_r(dy)}" r="19" fill="{vs}"/>')
            self.p(dx - 17, dy - 10, 34, 14, self.ink_on(vs), "VS", "VS", role="label", weight=700, align="center",
                   lh=20, bg=vs, part="divider")
        self.svg(c, "".join(drawing), "cells")

    def r_free_svg(self, b, c, data):
        if any(k in data for k in ("subject", "visual", "asset_id", "entity_id", "must_show")):
            raise ValueError("image_binding_requires_media_block")
        markup = data.get("svg") or b["props"].get("svg")
        vb = b["props"].get("viewbox", "0 0 100 100")
        if not (isinstance(vb, str) and re.fullmatch(r"-?[\d.]+ -?[\d.]+ [\d.]+ [\d.]+", vb)):
            raise ValueError("invalid_free_svg_viewbox")
        role = self.role_color(b["accent_role"])
        if markup:
            inner = sanitize_free_svg(markup)
        else:
            motif = b["props"].get("motif", "rings")
            if motif == "wave":
                inner = (f'<path d="M0 60 Q25 30 50 60 T100 60" fill="none" stroke="{role}" stroke-width="3"/>'
                         f'<path d="M0 75 Q25 45 50 75 T100 75" fill="none" stroke="{role}" stroke-width="1.5" opacity=".5"/>')
            elif motif == "dots":
                inner = "".join(f'<circle cx="{10 + 20 * i}" cy="{10 + 20 * j}" r="2.5" fill="{role}" opacity=".45"/>'
                                for i in range(5) for j in range(5))
            elif motif in ("accent_rule", "rule", "divider", "line"):
                inner = f'<line x1="0" y1="50" x2="100" y2="50" stroke="{role}" stroke-width="8" stroke-linecap="round"/>'
            else:
                if motif != "rings":
                    self.warn("unknown_svg_motif")
                inner = "".join(f'<circle cx="50" cy="50" r="{r}" fill="none" stroke="{role}" stroke-width="1.5" '
                                f'opacity="{op}"/>' for r, op in ((46, .25), (34, .45), (22, .7)))
                inner += f'<circle cx="50" cy="50" r="8" fill="{role}"/>'
        x, y, w, h = c
        vx, vy, vw, vh = (float(v) for v in vb.split())
        s = min(w / vw, h / vh)
        tx, ty = x + (w - vw * s) / 2 - vx * s, y + (h - vh * s) / 2 - vy * s
        self.svg(c, f'<g transform="translate({_r(tx)} {_r(ty)}) scale({s:.4f})">{inner}</g>', "free_svg")

    # -- relations -------------------------------------------------------------
    def route(self, rel):
        a, b = self.plan.body(rel["from"]), self.plan.body(rel["to"])
        acx, acy, bcx, bcy = a[0] + a[2] / 2, a[1] + a[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
        gx = max(b[0] - (a[0] + a[2]), a[0] - (b[0] + b[2]))
        gy = max(b[1] - (a[1] + a[3]), a[1] - (b[1] + b[3]))
        horizontal = gx >= gy
        if horizontal:
            right = bcx >= acx
            lo, hi = max(a[1], b[1]), min(a[1] + a[3], b[1] + b[3])
            ya, yb = ((lo + hi) / 2,) * 2 if hi - lo >= 12 else (acy, bcy)
            sx = a[0] + a[2] + 3 if right else a[0] - 3
            ex = b[0] - 2 if right else b[0] + b[2] + 2
            s, e, axis = (sx, ya), (ex, yb), (1 if right else -1, 0)
        else:
            down = bcy >= acy
            lo, hi = max(a[0], b[0]), min(a[0] + a[2], b[0] + b[2])
            xa, xb = ((lo + hi) / 2,) * 2 if hi - lo >= 12 else (acx, bcx)
            sy = a[1] + a[3] + 3 if down else a[1] - 3
            ey = b[1] - 2 if down else b[1] + b[3] + 2
            s, e, axis = (xa, sy), (xb, ey), (0, 1 if down else -1)
        s = (_clamp(s[0], 2, _W - 2), _clamp(s[1], 2, _H - 2))
        e = (_clamp(e[0], 2, _W - 2), _clamp(e[1], 2, _H - 2))
        kind = rel["route"]
        if kind == "straight" or (kind == "elbow" and (abs(s[0] - e[0]) < 1 or abs(s[1] - e[1]) < 1)):
            pts = [s, e]
        elif kind == "elbow":
            if horizontal:
                mx = (s[0] + e[0]) / 2
                pts = [s, (mx, s[1]), (mx, e[1]), e]
            else:
                my = (s[1] + e[1]) / 2
                pts = [s, (s[0], my), (e[0], my), e]
        else:
            pts = [s, e]
        if kind == "curve":
            span = max(30.0, abs((e[0] - s[0]) if horizontal else (e[1] - s[1])) * 0.5)
            c1 = (s[0] + axis[0] * span, s[1] + axis[1] * span)
            c2 = (e[0] - axis[0] * span, e[1] - axis[1] * span)
            tangent = (axis[0], axis[1])
        else:
            c1 = c2 = None
            (px, py), (qx, qy) = pts[-2], pts[-1]
            L = math.hypot(qx - px, qy - py) or 1
            tangent = ((qx - px) / L, (qy - py) / L)
        return pts, c1, c2, tangent, horizontal

    def draw_relation(self, rel):
        pts, c1, c2, (ux, uy), _ = self.route(rel)
        color = {"contrasts": self.t["accent_2"], "evidence": self.t["accent"]}.get(rel["kind"], self.t["line"])
        e = pts[-1]
        back = 8 if rel["head"] == "arrow" else 0
        end = (e[0] - ux * back, e[1] - uy * back)
        if c1:
            d = (f"M{_r(pts[0][0])} {_r(pts[0][1])}C{_r(c1[0])} {_r(c1[1])} {_r(c2[0])} {_r(c2[1])} "
                 f"{_r(end[0])} {_r(end[1])}")
        else:
            body = pts[:-1] + [end]
            d = "M" + "L".join(f"{_r(x)} {_r(y)}" for x, y in body)
        dash = ' stroke-dasharray="4 4"' if rel["kind"] == "annotates" else ""
        drawing = (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
                   f'stroke-linejoin="round"{dash}/>')
        head_pts = []
        if rel["head"] == "arrow":
            head_pts = [e, (end[0] - uy * 5.5, end[1] + ux * 5.5), (end[0] + uy * 5.5, end[1] - ux * 5.5)]
            drawing += f'<polygon points="{" ".join(f"{_r(x)},{_r(y)}" for x, y in head_pts)}" fill="{color}"/>'
        elif rel["head"] == "dot":
            drawing += f'<circle cx="{_r(e[0])}" cy="{_r(e[1])}" r="4" fill="{color}"/>'
        drawing += f'<circle cx="{_r(pts[0][0])}" cy="{_r(pts[0][1])}" r="2.5" fill="{color}"/>'
        allp = pts + head_pts + ([c1, c2] if c1 else [])
        x0, y0 = min(p[0] for p in allp) - 8, min(p[1] for p in allp) - 8
        x1, y1 = max(p[0] for p in allp) + 8, max(p[1] for p in allp) + 8
        x0, y0, x1, y1 = max(0, math.floor(x0)), max(0, math.floor(y0)), min(_W, math.ceil(x1)), min(_H, math.ceil(y1))
        name = f'{rel["from"]}->{rel["to"]}'
        self.rel_markup.append(
            f'<svg data-ppt="diagram" data-ppt-relation="{name}" data-ppt-relation-kind="{rel["kind"]}" '
            f'style="position:absolute;left:{x0}px;top:{y0}px;width:{x1 - x0}px;height:{y1 - y0}px" '
            f'viewBox="{x0} {y0} {x1 - x0} {y1 - y0}">{drawing}</svg>')
        self.relations.append({
            "from": rel["from"], "to": rel["to"], "kind": rel["kind"], "route": rel["route"], "head": rel["head"],
            "points_px": [[_r(x), _r(y)] for x, y in pts], "path": d,
            "head_px": [_r(e[0]), _r(e[1])], "direction": [round(ux, 3), round(uy, 3)],
            "bbox_px": [x0, y0, x1 - x0, y1 - y0],
        })

    # -- texture ---------------------------------------------------------------
    def texture(self):
        tex = self.style.get("texture", "none")
        if tex == "none":
            return ""
        ink = self.t["ink"]
        op = 0.10 if self.t["tone"] == "light" else 0.14
        pid = f"{self.page_id}-tex"
        if tex == "dot":
            pat = (f'<pattern id="{pid}" width="24" height="24" patternUnits="userSpaceOnUse">'
                   f'<circle cx="12" cy="12" r="1.1" fill="{ink}" opacity="{op}"/></pattern>')
        elif tex == "grid":
            pat = (f'<pattern id="{pid}" width="40" height="40" patternUnits="userSpaceOnUse">'
                   f'<path d="M40 0H0V40" fill="none" stroke="{ink}" stroke-width="1" opacity="{op * .8:.3f}"/></pattern>')
        else:
            acc = self.t["accent"]
            pat = (f'<pattern id="{pid}" width="160" height="160" patternUnits="userSpaceOnUse">'
                   f'<g fill="none" stroke="{acc}" stroke-width="1" opacity="{op:.2f}">'
                   f'<path d="M0 30H40L60 50H110M110 50V90L130 110H160M20 160V120L40 100H70M90 0V20L110 40"/></g>'
                   f'<g fill="{acc}" opacity="{op * 1.6:.2f}"><circle cx="110" cy="50" r="2.5"/>'
                   f'<circle cx="70" cy="100" r="2.5"/><circle cx="110" cy="40" r="2"/><circle cx="40" cy="30" r="2"/>'
                   f'</g></pattern>')
        return (f'<svg data-ppt="diagram" data-ppt-texture="{tex}" style="position:absolute;left:0px;top:0px;'
                f'width:{_W}px;height:{_H}px" viewBox="0 0 {_W} {_H}"><defs>{pat}</defs>'
                f'<rect width="{_W}" height="{_H}" fill="url(#{pid})"/></svg>')

    # -- assembly --------------------------------------------------------------
    def compact_frame(self, bid, fi, ti):
        """``props.compact_frame``: trim dead space below top-aligned copy (never under ``min_height_px``)."""
        b = self.plan.by_id[bid]
        if b["frame"] in ("bubble", "chevron") or b["props"].get("valign", "top") != "top" or self.plan.overlays[bid] \
                or self.plan.children[bid]:
            return
        bottoms = [r[1] + r[3] for owner, r in self.texts[ti:] if owner == bid]
        if not bottoms:
            return
        x, y, w, h = self.plan.body(bid)
        need = max(bottoms) - y + self.plan.pads(bid)[1] + max(0.0, self.plan.inset[bid][2])
        new_h = max(float(_num(b["props"].get("min_height_px")) or 48), need)
        if new_h >= h - 8:
            return
        frames = self.back[bid]
        rest = frames[fi + 1:]
        del frames[fi:]
        self.draw_frame(bid, height=_r(new_h))
        frames.extend(rest)

    def build(self):
        renderers = {"text": self.r_text, "stat": self.r_stat, "chart": self.r_chart, "flow": self.r_flow,
                     "table": self.r_table, "media": self.r_media, "icon": self.r_icon, "group": self.r_group,
                     "free_svg": self.r_free_svg}
        for bid in self.plan.emit_order():
            b = self.plan.by_id[bid]
            self.cur = b
            avoid = self.avoided(b)
            if avoid:
                self.prefs_skipped.append(bid)
                self.prefs_avoid_hits.append(avoid)
                continue
            data = self.bind.get(bid, {})
            if b["kind"] not in ("group", "free_svg", "media") and not data and b.get("required", True):
                self.warn("binding_missing")
            fi, ti = len(self.back.get(bid, [])), len(self.texts)
            if b["frame"] == "bracket" and b["kind"] == "text":
                if data:
                    self.r_bracket(b, data)
                continue
            framed = self.draw_frame(bid)
            content = self.plan.content(bid)
            if self.rule_band(bid) is not None:
                content = self.draw_band_header(b, data)
                if b["props"].get("variant", "prose") != "title":
                    data = {k: v for k, v in data.items() if k not in ("heading", "title")}
                self.no_icon = True
            else:
                self.draw_header(bid)
            if data or b["kind"] in ("group", "free_svg", "media"):
                renderers[b["kind"]](b, content, data)
            self.no_icon = False
            if framed and b["props"].get("compact_frame") and b["kind"] == "text":
                self.compact_frame(bid, fi, ti)
        self.cur = None
        if self.render_relations:
            for rel in self.g["relations"]:
                if rel.get("visual", True):
                    self.draw_relation(rel)
        # Cross-block text collisions (estimated) and off-canvas text.
        for i, (ba, ra) in enumerate(self.texts):
            if ra[0] < 0 or ra[1] < 0 or ra[0] + ra[2] > _W or ra[1] + ra[3] > _H:
                self.warnings.append(f"text_off_canvas:{ba}")
            for bb, rb in self.texts[i + 1:]:
                if ba != bb and _overlap(ra, rb) > 2:
                    self.warnings.append(f"text_collision:{ba}|{bb}")
        order = self.plan.emit_order()
        parts = [self.texture()]
        for bid in order:
            parts += self.back.get(bid, [])
        parts += self.rel_markup
        for bid in order:
            parts += self.front.get(bid, [])
        self.rendered = [b["id"] for b in self.g["blocks"] if self.back.get(b["id"]) or self.front.get(b["id"])]
        return [p for p in parts if p]


def compile_block_graph_html(
    graph: dict[str, Any], bindings: dict[str, Any], *, page_id: str = "p01", graph_id: str = "bg_preview",
    trial_mode: bool = False, fact_values: dict[str, Any] | None = None, prefs: dict[str, Any] | None = None,
    archetype_id: str | None = None, render_relations: bool = True,
) -> dict[str, Any]:
    """Compile a ``memoppt.blueprint/2`` Block-Graph plus new bindings into one editable 1280x720 slide.

    ``bindings`` maps block ids to their new content (optionally wrapped in ``{"blocks": {...}}``).
    ``fact_values`` maps fact ids to numbers (or ``{"value", "unit"}``) and only drives bar geometry.
    ``prefs`` (``memoppt.prefs/1``) feeds the slot solver and drops optional blocks hit by an active
    ``avoid_block`` rule. ``archetype_id`` (or a non-default ``graph_id``) is stamped on the slide container.
    """
    g = block_graph.validate_block_graph(graph)
    if not all(isinstance(v, str) and _ID.fullmatch(v) for v in (page_id, graph_id)):
        raise ValueError("invalid_slide_id")
    if archetype_id is not None and (not isinstance(archetype_id, str) or not _ID.fullmatch(archetype_id)):
        raise ValueError("invalid_archetype_id")
    prefs = prefs_contract.validate_prefs(prefs) if prefs else None
    prefs = prefs if prefs and prefs["rules"] else None  # an empty snapshot is identical to no prefs
    eff_render_rels = bool(render_relations) and (
        not isinstance(bindings, dict) or bindings.get("render_relations", True) is not False
    )
    comp = _Compiler(g, _bind(bindings, g), page_id, graph_id, bool(trial_mode), fact_values, prefs,
                     render_relations=eff_render_rels)
    parts = comp.build()
    rendered_set = set(comp.rendered)
    skipped_set = set(comp.prefs_skipped)
    warn_set = set(comp.warnings)
    unrendered_required = [
        b["id"] for b in g["blocks"]
        if b["kind"] != "group" and b.get("required", True) and b["id"] not in skipped_set
        and (b["id"] not in rendered_set or f"binding_missing:{b['id']}" in warn_set)
    ]
    by_id = {b["id"]: b for b in g["blocks"]}
    binding_hints = [_block_binding_hint(by_id[bid]) for bid in unrendered_required]
    warned = _fit_warning_blocks(comp.warnings)
    if warned:
        marks = {f'data-ppt-block-id="{bid}"': f'data-ppt-block-id="{bid}" data-ppt-fit-warning="1"' for bid in warned}
        pat = re.compile("|".join(re.escape(k) for k in marks))
        parts = [pat.sub(lambda m: marks[m.group(0)], p_) for p_ in parts]
    arch = archetype_id or (graph_id if graph_id != "bg_preview" else None)
    body_attr = f' data-ppt-archetype-id="{arch}"' if arch else ""
    font = f'"{g["style"]["font_family"]}",' if g["style"].get("font_family") else ""
    html = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        f'<meta name="ppt-page-id" content="{page_id}"/>'
        f'<meta name="ppt-block-graph-id" content="{graph_id}"/>'
        f'<meta name="ppt-block-compiler" content="{BLOCK_COMPILER_VERSION}"/>'
        '<style>*{margin:0;padding:0;box-sizing:border-box}body{position:relative;width:1280px;height:720px;'
        f'overflow:hidden;background:{g["style"]["background"]};font-family:{font}"Microsoft YaHei",Arial,sans-serif'
        f'}}p{{overflow-wrap:anywhere}}</style></head><body data-ppt-slide{body_attr}>'
        + "\n".join(parts) + "</body></html>"
    )
    applied = sorted({r for s in comp.slots.values() for r in s.get("prefs_applied", ())} | set(comp.prefs_avoid_hits))
    return {
        "prefs_sha256": prefs["prefs_sha256"] if prefs else None,
        "prefs_applied": applied,
        "prefs_skipped_blocks": list(comp.prefs_skipped),
        "archetype_id": arch,
        "html": html,
        "fact_ids": list(comp.fact_ids),
        "image_requests": comp.image_requests,
        "rendered_blocks": list(comp.rendered),
        "unrendered_required_blocks": unrendered_required,
        "binding_hints": binding_hints,
        # Groups without frame, header or divider position their children but emit no markup of their own.
        "structural_blocks": [b["id"] for b in g["blocks"] if b["kind"] == "group" and b["id"] not in comp.rendered],
        "rendered_relations": comp.relations,
        "block_count": len(comp.rendered),
        "graph_block_count": len(g["blocks"]),
        "compiler_version": BLOCK_COMPILER_VERSION,
        "fit_warnings": list(dict.fromkeys(comp.warnings)),
        "blocks_px": {bid: list(r) for bid, r in comp.plan.rect.items()},
        "min_text_contrast": min(comp.contrasts) if comp.contrasts else None,
        "native_charts": list(comp.native_charts),
        "slots": comp.slots,
        "budget_audit": slot_solver.audit_bindings_budget(g, comp.bind, _slots=comp.slots),
    }


# ---------------------------------------------------------------------------
# Synthetic three-round trial fill
# ---------------------------------------------------------------------------

_THEMES = (
    ("short_cn_en", {
        "title": "边缘推理 Edge AI 响应链路", "subtitle": "现场测试 / Field test",
        "labels": ("采样 Sample", "排队 Queue", "推理 Infer", "回传 Return", "确认 Ack", "缓存 Cache", "调度 Route",
                   "校验 Check"),
        "sentences": ("传感器提交任务。", "按到达顺序调度。", "本地执行模型。", "返回检测结果。", "记录完成时间。",
                      "异常自动回退。"),
        "headers": ("关键约束", "Key metric", "执行流程", "结论 Summary", "边界", "Evidence"),
        "formula": "T = Q + I + R", "unit": "ms",
        "values": (12, 28, 46, 18, 15, 33, 21, 9, 40, 26, 17, 30, 24, 11, 37, 19),
        "subject": "isometric edge inference server stack, text-free",
        "lanes": ("现状 Now", "目标 Next"), "short_lanes": ("现状", "目标"),
        "short_title": "边缘推理链路", "short_subtitle": "现场测试",
        "short_labels": ("采样", "排队", "推理", "回传", "确认", "缓存", "调度", "校验"),
        "micro_labels": ("采样", "排队", "推理", "回传", "确认", "缓存", "调度", "校验"),
        "short_headers": ("约束", "指标", "流程", "结论", "边界", "证据"),
        "series": ("基线 Base", "优化 Tuned", "目标 Goal"),
        "footer": "资料来源：现场测试记录 / Field log",
    }),
    ("long_stress", {
        "title": "跨地域订单处理链路的峰值负载、库存校验与异常回退策略全景复盘",
        "subtitle": "Fulfillment review / 高峰期按区域拆分积压任务，核对库存、物流与客户通知的处理进度",
        "labels": ("接收全渠道订单请求", "校验实时库存快照", "分配最优履约仓库", "生成干线配送任务", "核销末端签收记录",
                   "回放异常补偿队列", "同步客户通知状态", "归档审计追踪日志"),
        "sentences": (
            "按渠道合并重复请求，保留原始订单与 API 回执之间的对应关系，便于后续逐笔追溯与对账。",
            "对照 ERP 核验库存差异，将待确认的批次移入复核队列，并通知区域仓库主管及时处理。",
            "结合仓库负载和运输半径，重新分配延迟订单的履约路径，优先保障高价值客户的时效承诺。",
            "比对承运商 SLA 和发运窗口，标记可能超时的跨区任务，提前触发备用运力的调度预案。",
            "按地区核对签收回单，追踪缺失记录并通知客户服务团队，在承诺时限内完成主动回访。",
            "峰值期间启用分级限流与熔断策略，确保核心交易链路稳定，非核心查询请求延后处理。",
        ),
        "headers": ("峰值负载与库存约束", "Operational evidence", "端到端处理流程", "复盘结论与后续行动",
                    "关键边界条件", "跨区域对比"),
        "formula": "吞吐 = 并发 × 窗口 × 批量 ÷ 延迟", "short_formula": "吞吐 = 并发 ÷ 延迟", "unit": "单",
        "values": (126840, 114590, 105320, 98245, 93420, 88710, 81230, 76540, 70115, 65890, 61200, 57340, 52980,
                   48760, 44310, 40125),
        "subject": "isometric logistics hub with stacked parcels and conveyor lanes, text-free",
        "lanes": ("当前链路 Current pipeline", "优化链路 Optimized pipeline"),
        "short_lanes": ("当前链路", "优化链路"),
        "short_title": "订单处理链路峰值复盘", "short_subtitle": "高峰期履约复盘",
        "short_labels": ("接收订单", "校验库存", "分配仓库", "干线配送", "签收核销", "异常补偿", "客户通知", "审计归档"),
        "micro_labels": ("订单", "库存", "仓库", "配送", "签收", "补偿", "通知", "审计"),
        "short_headers": ("负载约束", "运营证据", "处理流程", "复盘结论", "边界条件", "区域对比"),
        "series": ("当前链路", "优化链路", "目标链路"),
        "footer": "资料来源：区域履约中心运营日志、承运商回单与客服工单系统，按统一口径整理",
    }),
    ("cross_domain_transfer", {
        "title": "新能源汽车电池热管理", "subtitle": "EV Thermal Management / 冬季快充前的温度调节",
        "labels": ("电芯测温", "冷板循环", "热泵预热", "阀组分流", "快充就绪", "座舱联动", "余热回收", "故障保护"),
        "sentences": ("比较模组间温差，定位低温区域。", "启动冷却液循环，均衡电芯温度。", "回收电驱余热，降低加热功耗。",
                      "协调电池和座舱的热量分配。", "确认电池达到允许快充的温度。", "超温时降低充电功率。"),
        "headers": ("热管理约束", "Thermal data", "预热流程", "结论", "安全边界", "工况对比"),
        "formula": "Q = m × c × ΔT", "unit": "℃",
        # Non-negative magnitudes: bars are drawn strictly proportional, so signed values would be refused.
        "values": (12, 3, 16, 21, 25, 6, 9, 18, 27, 4, 12, 22, 7, 10, 14, 30),
        "subject": "isometric EV battery pack with cooling plates, text-free",
        "lanes": ("冬季工况", "夏季工况"), "short_lanes": ("冬季", "夏季"),
        "short_title": "电池热管理", "short_subtitle": "冬季快充预热",
        "short_labels": ("测温", "冷板", "预热", "分流", "快充", "座舱", "余热", "保护"),
        "micro_labels": ("测温", "冷板", "预热", "分流", "快充", "座舱", "余热", "保护"),
        "short_headers": ("约束", "数据", "流程", "结论", "边界", "对比"),
        "series": ("冬季", "夏季", "过渡季"),
        "footer": "资料来源：整车热管理台架测试",
    }),
)


def _default_count(b):
    p, kind = b["props"], b["kind"]
    if kind == "chart":
        return int(p.get("count") or {"hbar_compare": 2, "vbar_trend": 5, "progress": 3}.get(
            p.get("chart_kind", "hbar_compare"), 4))
    if kind == "flow":
        return int(p.get("steps") or p.get("count") or 3)
    if kind == "media":
        tags = p.get("overlay_tags", p.get("tags", 0))
        return int(tags) if isinstance(tags, (int, float)) and not isinstance(tags, bool) else 0
    if kind == "group":
        return int(p.get("count") or 0)
    if kind == "text" and p.get("variant") in ("nav_strip", "nav_rail"):
        return int(p.get("count") or 4)
    return int(p.get("count") or 3)


def _clause(sentence):
    """The first complete clause of an authored sentence (never a mid-word character cut)."""
    head = re.split(r"[，,；;]", sentence, maxsplit=1)[0].strip()
    if head == sentence.strip():
        return sentence
    return head + ("。" if sentence.rstrip().endswith("。") else "")


# Copy tiers: 0 full authored copy, 1 first-clause sentences + short subtitle, 2 + short labels/headers/title,
# 3 + one-label bodies, 4 micro slots (two-character labels, title without subtitle, body without heading).
# Every tier is complete authored copy; nothing is truncated mid-string.
_TIERS = (0, 1, 2, 3, 4)


def _trial_binding(b, th, name, cur, facts, has_children, tier=0):
    kind, p = b["kind"], b["props"]
    vals = th["values"]

    def nxt(key):
        cur["i"] += 1
        seq = th[key]
        idx = cur["i"] % len(seq)
        if tier >= 4 and key in ("sentences", "labels"):
            return th["micro_labels"][idx % len(th["micro_labels"])]
        if key == "sentences":
            if tier >= 3:
                return th["short_labels"][idx % len(th["short_labels"])]
            return _clause(seq[idx]) if tier >= 1 else seq[idx]
        if key in ("labels", "headers") and tier >= 2:
            short = th["short_" + key]
            return short[idx % len(short)]
        return seq[idx]

    def fact():
        fid = f"F{len(facts) + 1}"
        facts[fid] = {"value": vals[len(facts) % len(vals)], "unit": th["unit"], "source": "synthetic/" + name}
        return fid

    out = {}
    if b["header"] != "none":
        out["header"] = nxt("headers")
    n = _default_count(b)
    if kind == "text":
        v = p.get("variant", "prose")
        if v == "title":
            out.update(title=th["short_title"] if tier >= 2 else th["title"],
                       subtitle=th["short_subtitle"] if tier >= 1 else th["subtitle"])
            if tier >= 4:
                del out["subtitle"]
        elif v == "formula":
            out.update(formula=th.get("short_formula", th["formula"]) if tier >= 2 else th["formula"],
                       caption=nxt("labels"))
        elif v == "bullets":
            out["items"] = [{"title": nxt("labels"), "body": nxt("sentences")} if p.get("bullet_style") == "inset"
                            else nxt("sentences") for _ in range(n)]
        elif v == "kicker":
            out["body"] = nxt("headers")
        elif v == "footer":
            out["body"] = _clause(th["footer"]) if tier >= 1 else th["footer"]
        elif v in ("nav_strip", "nav_rail"):
            out["items"] = [nxt("labels") for _ in range(n)]
        elif v == "note" and (b["frame"] in ("solid", "chevron") or p.get("shape") == "pill"):
            out["body"] = nxt("headers") if b["box"][3] * _H < 40 else nxt("sentences")
        else:
            out.update(heading=nxt("labels"), body=nxt("sentences"))
            if tier >= 4:
                del out["heading"]
        if p.get("bottom_strip") and v in ("prose", "note", "bullets", "formula"):
            out["bottom_strip"] = th["short_headers"][(cur["i"] + 1) % len(th["short_headers"])]
    elif kind == "chart" and p.get("chart_kind") in _MULTI_CHARTS:
        nser = int(p.get("series_count") or 3)
        cats = []
        for _ in range(n):
            cur["i"] += 1
            cats.append(th["short_labels"][cur["i"] % len(th["short_labels"])])  # axis labels stay concise
        out["categories"] = cats
        out["series"] = [{"name": th["series"][k % len(th["series"])], "values": [{"fact": fact()} for _ in cats]}
                         for k in range(nser)]
        if p.get("target_line"):
            out["target_line"] = {"value": {"fact": fact()}, "label": "目标"}
        if p.get("delta_cols"):
            heads = ("同比", "环比")
            out["delta_columns"] = []
            for j in range(int(p["delta_cols"])):
                vals_j = []
                for i in range(len(cats)):
                    fid = f"F{len(facts) + 1}"
                    facts[fid] = {"value": (1 if (i + j) % 3 else -1) * (2 + (i * 3 + j) % 7), "unit": "%",
                                  "source": "synthetic/" + name}
                    vals_j.append({"fact": fid})
                out["delta_columns"].append({"header": heads[j % 2], "values": vals_j})
    elif kind in ("stat", "chart"):
        out["items"] = [{"label": nxt("labels"), "fact": fact()} for _ in range(n)]
        if kind == "stat" and p.get("sparkline"):
            for i, it in enumerate(out["items"]):
                it["sparkline"] = [vals[(i + k) % len(vals)] for k in range(6)]
    elif kind == "flow":
        lanes = int(p.get("lanes") or 1)
        steps = lambda: [{"label": nxt("labels"), "body": nxt("sentences")} for _ in range(n)]  # noqa: E731
        if lanes > 1:
            titles = th["short_lanes"] if tier >= 2 else th["lanes"]
            out["lanes"] = [{"title": titles[k % 2], "steps": steps()} for k in range(lanes)]
        else:
            out["steps"] = steps()
        if p.get("alert_markers") and n >= 2:
            out["alerts"] = [{"after_step": i + 1, "label": th["micro_labels"][(cur["i"] + i) % 8]}
                             for i in range(min(3, n - 1))]
    elif kind == "table":
        rows, cols = int(p.get("rows") or 3), int(p.get("cols") or 3)
        out["columns"] = [nxt("headers") for _ in range(cols)]
        out["rows"] = [[nxt("labels")] + [nxt("sentences") for _ in range(cols - 2)] + [{"fact": fact()}]
                       for _ in range(rows)]
    elif kind == "media":
        out["subject"] = th["subject"]
        if n:
            out["overlay_tags"] = [nxt("labels") for _ in range(n)]
    elif kind == "icon":
        out["label"] = nxt("labels")
        w, h = b["box"][2] * _W, b["box"][3] * _H
        if h >= 120 or w / h > 1.8:  # room for a caption under or beside the glyph
            out["body"] = nxt("sentences")
    elif kind == "group" and not has_children and n:
        out["items"] = [{"title": nxt("labels"), "body": nxt("sentences")} for _ in range(n)]
    return out


def _copy_units(obj, key=None):
    if isinstance(obj, dict):
        return sum(_copy_units(v, k) for k, v in obj.items() if k not in ("fact", "unit", "subject"))
    if isinstance(obj, list):
        return sum(_copy_units(v, key) for v in obj)
    return _units(obj) if isinstance(obj, str) else 0


def _capacity_tier(plan, b, build):
    """Pick the fullest authored copy tier whose text volume suits the block's measured content area."""
    c = plan.content(b["id"])
    # px^2 per CJK-width unit at ~16px type with 1.35 line height; denser kinds keep more room for glyphs.
    budget = c[2] * c[3] / (16 * 16 * 1.4) * (0.55 if b["kind"] == "text" else 0.4)
    for tier in _TIERS:
        if _copy_units(build(tier)) <= budget:
            return tier
    return _TIERS[-1]


def _fill(g, plan, th, name, tiers=None):
    cur, facts, bindings, chosen = {"i": -1}, {}, {}, {}
    for b in g["blocks"]:
        has_children = bool(plan.children[b["id"]])

        def build(tier, b=b, has_children=has_children):
            return _trial_binding(b, th, name, dict(cur), dict(facts), has_children, tier)

        tier = tiers[b["id"]] if tiers is not None else _capacity_tier(plan, b, build)
        data = _trial_binding(b, th, name, cur, facts, has_children, tier)
        chosen[b["id"]] = tier
        if data:
            bindings[b["id"]] = data
    return bindings, facts, chosen


_LONG_KEYS = ("body", "subtitle", "caption", "rows", "items", "steps", "lanes", "description")


def _shrink(obj, factor, labels_too, key=None):
    """Shorten long-form strings first; titles and labels only once body text alone cannot fit."""
    if isinstance(obj, dict):
        return {k: (v if k in ("fact", "unit", "subject") else _shrink(v, factor, labels_too, k))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_shrink(v, factor, labels_too, key) for v in obj]
    if isinstance(obj, str) and (labels_too or key in _LONG_KEYS):
        keep = max(2, int(len(obj) * factor))
        return obj if keep >= len(obj) else obj[:keep].rstrip("，、；/ ")
    return obj


def _fit_offenders(res):
    bad = {w.split(":", 1)[1] for w in res["fit_warnings"] if w.startswith(("text_overflow:", "header_overflow:"))}
    bad |= {x for w in res["fit_warnings"] if w.startswith("text_collision:") for x in w.split(":", 1)[1].split("|")}
    return bad


def synthetic_block_trial_cases(graph: dict[str, Any], *, allow_shrink: bool = False) -> list[dict[str, Any]]:
    """Three cross-domain fills (``short_cn_en``, ``long_stress``, ``cross_domain_transfer``) for every block.

    Default (honest) mode never truncates copy: each block receives complete authored copy whose tier
    (full / first clause / short labels / one label) is sized up front from the block's measured content
    area. A verification compile may step an overflowing block to the next authored tier (reported in
    ``capacity_fallbacks``); anything that still overflows stays visible in ``fit_warnings``.
    ``allow_shrink=True`` restores the legacy 0.8x truncation loop and records ``shrunk_blocks`` /
    ``shrink_rounds`` explicitly.
    """
    g = block_graph.validate_block_graph(graph)
    plan = _Plan(g)
    cases = []
    for name, th in _THEMES:
        if allow_shrink:
            bindings, facts, _ = _fill(g, plan, th, name, dict.fromkeys(plan.by_id, 0))
            tries, shrunk, rounds = dict.fromkeys(bindings, 0), set(), 0
            for _ in range(16):
                res = compile_block_graph_html(g, {"blocks": bindings}, trial_mode=True, fact_values=facts)
                bad = _fit_offenders(res) & set(bindings)
                if not bad:
                    break
                rounds += 1
                for bid in sorted(bad):
                    before = bindings[bid]
                    bindings[bid] = _shrink(before, 0.8, tries[bid] >= 5)
                    if bindings[bid] == before:
                        bindings[bid] = _shrink(before, 0.8, True)
                    tries[bid] += 1
                    shrunk.add(bid)
            res = compile_block_graph_html(g, {"blocks": bindings}, trial_mode=True, fact_values=facts)
            extra = {"shrunk_blocks": sorted(shrunk), "shrink_rounds": rounds, "trial_shrunk_blocks": len(shrunk),
                     "copy_tiers": {}, "capacity_fallbacks": []}
        else:
            bindings, facts, tiers = _fill(g, plan, th, name)
            fallbacks = set()
            for _ in range(len(_TIERS)):
                res = compile_block_graph_html(g, {"blocks": bindings}, trial_mode=True, fact_values=facts)
                bad = {bid for bid in _fit_offenders(res) & set(bindings) if tiers[bid] < _TIERS[-1]}
                if not bad:
                    break
                for bid in bad:
                    tiers[bid] += 1
                    fallbacks.add(bid)
                bindings, facts, tiers = _fill(g, plan, th, name, tiers)
            res = compile_block_graph_html(g, {"blocks": bindings}, trial_mode=True, fact_values=facts)
            extra = {"shrunk_blocks": [], "shrink_rounds": 0, "trial_shrunk_blocks": 0,
                     "copy_tiers": {bid: t for bid, t in tiers.items() if t and bid in bindings},
                     "capacity_fallbacks": sorted(fallbacks)}
        cases.append({"name": name, "bindings": {"blocks": deepcopy(bindings)}, "facts": {"facts": deepcopy(facts)},
                      "fit_warnings": list(res["fit_warnings"]), **extra})
    return cases
