"""Conservative layout hints in logical pixels. Never serialize text or shape names.

A target can be a hypothesis. Only non-null follow fields suggest joint motion.
Group membership comes from the original tree; inferred links never rewrite it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re


_VISUAL = {"picture", "image", "diagram", "chart", "table", "svg"}
_FIGURE_MARKER = re.compile(
    r"^(?:(?:图表?|附图)\s*[一二三四五六七八九十\d.:：-]|图注|fig(?:ure)?\.?\s*\d|fig\.(?:\s|$)|figure(?:\s*[:./-]|\s+[A-Z]\b|$))",
    re.I,
)
_CAPTION = re.compile(rf"{_FIGURE_MARKER.pattern}|^(?:表\s*[\d一二三四五六七八九十.:：-]|table\s*\d|caption\b)", re.I)
_SOURCE = re.compile(r"^(?:(?:资料|数据|图片|图表|信息)?来源|出处|图源|sources?\b|credits?\b)", re.I)
_FOOTNOTE = re.compile(r"^(?:注(?:释)?\s*[:：]|备注\s*[:：]|notes?\s*:|[＊*†])", re.I)
_PAGE = re.compile(r"(?:(?:page|p\.)\s*)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?|第\s*\d+\s*页", re.I)
_CURRENCY = r"[£¥￥$€]"
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:，\d{3})+|\d+)(?:[.．]\d+)?"
_SIGN = r"[±+−–-]?\s*"
_NUMBER = re.compile(rf"{_SIGN}{_CURRENCY}?\s*{_AMOUNT}")
_UNIT = re.compile(
    r"[%％‰倍分个件项次家人页份套台只吨年月周天日秒度]|[百千万亿兆]?元|[万亿]|[万亿]人|小时|分钟|毫秒|"
    r"[x×k]|-?bits?|个月|千人|°[CF]|℃|[kmg]?w|[kmg]?wh|[kmg]?hz|[kmgt]?b(?:/s|ps)?|[μumn]?s|[cmk]?m|kg|fps|tops|pts?|pp", re.I)

_VALUE = re.compile(rf"{_NUMBER.pattern}\s*(?:{_UNIT.pattern})?\+?", re.I)
_INLINE_UNIT_RE = re.compile(
    rf"^(?:{_SIGN}{_CURRENCY}\s*{_AMOUNT}\s*(?:{_UNIT.pattern})?|{_NUMBER.pattern}\s*(?:{_UNIT.pattern}))\+?$",
    re.I,
)


def _is_list(paragraph):
    """Inventory resolves inherited bullet choices, including explicit buNone."""
    attrs = paragraph.get("attributes", {})
    formatting = paragraph.get("formatting", {})
    bullet = formatting.get("bullet") or {}
    kind = bullet.get("kind") if isinstance(bullet, dict) else bullet
    markers = {"buChar", "buAutoNum", "buBlip"}
    return (attrs.get("lvl", 0) not in (0, "0", None) or kind in markers
            or bool(markers.intersection(formatting)))


@dataclass
class _Node:
    id: str
    parent: str | None
    kind: str
    x: float
    y: float
    w: float
    h: float
    text: str
    runs: list
    pt: float | None
    hint: str

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    @property
    def numeric(self):
        return _VALUE.fullmatch(self.text)


def _nodes(slide):
    for n in slide.get("nodes", ()):
        box = n.get("box")
        if not n.get("id") or n.get("hidden") or n.get("visible") is False or not box or len(box) != 4:
            continue
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in box):
            continue
        runs = n.get("runs") or []
        text = n.get("text") or "".join(r.get("text") or "" for r in runs)
        hint = n.get("placeholder") or n.get("semantic") or ""
        if isinstance(hint, dict):
            hint = hint.get("type", "")
        if any((r.get("field") or {}).get("type") == "slidenum" for r in runs):
            hint = "sldnum"
        pts = (r.get("pt") for r in runs)
        pt = max((p for p in pts if isinstance(p, (float, int)) and 0 < p < math.inf), default=None)
        yield _Node(n["id"], n.get("parent"), n["kind"], *box, text.strip(), runs, pt, str(hint).lower())


def _edge(kind, node, target, confidence, evidence, **details):
    return {"kind": kind, "from": node.id, "to": target, "confidence": round(confidence, 3),
            "evidence": evidence, **details}


def _choose(kind, node, candidates):
    ranked = sorted(candidates, key=lambda c: (-c["confidence"], c["target"]))
    top = ranked[0]
    ambiguous = (kind == "caption_of" and len(ranked) > 1) or top["confidence"] < .72 or (
        len(ranked) > 1 and top["confidence"] - ranked[1]["confidence"] < .10
    )
    top["candidates"] = [dict(id=c["target"], confidence=round(c["confidence"], 3)) for c in ranked[:3]]
    top["ambiguous"] = ambiguous
    if ambiguous:
        top["confidence"] = min(.49, top["confidence"])
        top["follow"] = None
        top["evidence"].append("review_required")
    return _edge(kind, node, **top)


def _stack(text, anchor, limit, blockers, position="below"):
    """Measure the next line, without jumping over intervening content."""
    def bounds(n):
        if position == "right":
            return n.x, n.right, n.y, n.bottom
        if position == "above":
            return -n.bottom, -n.y, n.x, n.right
        return n.y, n.bottom, n.x, n.right

    start, _, a, b = bounds(text)
    _, end, c, d = bounds(anchor)
    gap = start - end
    if gap < -1 or gap > limit:
        return None
    left, right = max(a, c), min(b, d)
    overlap = (right - left) / min(b - a, d - c)
    if overlap < .5:
        return None
    for o in blockers:
        if o.id in (anchor.id, text.id):
            continue
        near, far, low, high = bounds(o)
        in_corridor = end - 1 <= near and far <= start + 1
        if gap > 0 and (end <= near < start or end < far <= start):
            in_corridor = True
        if in_corridor and min(high, right) - max(low, left) > .25 * (right - left):
            return None
    first, last = ("top", "bottom") if position == "right" else ("left", "right")
    offsets = {"center": abs(a + b - c - d) / 2, first: abs(a - c), last: abs(b - d)}
    align = min(offsets, key=offsets.get)
    aligned = offsets[align] <= max(4, .05 * (d - c))
    evidence = [position, "vertical_overlap" if position == "right" else "horizontal_overlap"]
    score = .34 + .18 * overlap + .10 * (1 - max(gap, 0) / limit)
    if aligned:
        evidence.append("align_" + align)
        score += .14
    if text.parent and text.parent == anchor.parent:
        evidence.append("same_group")
        score += .15
    return dict(target=anchor.id, follow=anchor.id, gap_px=round(gap, 3),
                align=align if aligned else None, confidence=score, evidence=evidence)


def _units(texts, values, scale):
    for v in values:
        parts = [(i, r["text"].strip()) for i, r in enumerate(v.runs) if (r.get("text") or "").strip()]
        if len(parts) == 2 and _NUMBER.fullmatch(parts[0][1]) and _UNIT.fullmatch(parts[1][1]):
            yield _edge("unit_of", v, v.id, .99, ["same_textbox", "number_then_unit"],
                        from_run=parts[1][0], to_run=parts[0][0], align="baseline", follow=None, ambiguous=False)

    for unit in texts:
        if not _UNIT.fullmatch(unit.text):
            continue
        options = []
        for v in values:
            gap = unit.x - v.right
            if not (-scale <= gap <= 30 * scale and _NUMBER.fullmatch(v.text)):
                continue
            if abs(unit.bottom - v.bottom) > .4 * min(v.h, unit.h):
                continue
            if unit.parent != v.parent or (unit.pt and v.pt and unit.pt > v.pt):
                continue
            options.append(dict(target=v.id, follow=v.id, gap_px=round(gap, 3), align="baseline",
                                confidence=.91 - .12 * max(0, gap) / (30 * scale),
                                evidence=["numeric_neighbor", "unit_token", "lower_edges_near"]))
        if options:
            yield _choose("unit_of", unit, options)


def _peers(nodes, tolerance):
    """Adjacent sibling geometry is descriptive and does not bind motion."""
    lines = defaultdict(list)
    for n in nodes:
        if n.kind in {"text", "group", "shape"} or n.kind in _VISUAL:
            family = "visual" if n.kind in _VISUAL else n.kind
            lines[n.parent, family].append(n)
    for peers in lines.values():
        for row in (True, False):
            previous = {}
            for n in sorted(peers, key=lambda a: (a.x if row else a.y, a.id)):
                origin, across, size = (n.x, n.y, n.w) if row else (n.y, n.x, n.h)
                band = round(across / tolerance)
                matches = [previous[b] for b in (band - 1, band, band + 1)
                           if b in previous and abs(previous[b][1] - across) <= tolerance]
                if matches:
                    end, _, ref = max(matches, key=lambda item: item[0])
                    if end <= origin:
                        alignment = "top" if row else "left"
                        yield _edge("row_peer" if row else "column_peer", n, ref.id, .82,
                                    ["sibling", "align_" + alignment], gap_px=round(origin - end, 3),
                                    align=alignment, follow=None, equal_width=abs(n.w - ref.w) <= tolerance,
                                    equal_height=abs(n.h - ref.h) <= tolerance)
                previous[band] = (origin + size, across, n)


def infer_relations(slide: dict, canvas: dict) -> list[dict]:
    """Use opaque object IDs and page-relative boxes. Leave uncertain associations unbound."""
    width, height = canvas["width"], canvas["height"]
    if width <= 0 or height <= 0:
        raise ValueError("canvas dimensions must be positive")
    scale = width / 1280
    ordered = list(_nodes(slide))
    groups = {n.id for n in ordered if n.kind == "group"}
    result = [_edge("member_of", n, n.parent, 1, ["explicit_group"], follow=n.parent)
              for n in ordered if n.parent in groups and n.parent != n.id]
    nodes = [n for n in ordered if n.w > 0 and n.h > 0]
    result.extend(_peers(nodes, 3 * scale))
    visuals = [n for n in nodes if n.kind in _VISUAL and n.w * n.h < .95 * width * height]
    blockers = [n for n in nodes if n.kind not in {"group", "background"}]
    texts, sources = [], []
    for t in nodes:
        if t.kind not in {"text", "shape"} or not (t.text or t.hint):
            continue
        bottom = t.y >= height * .90 and t.h <= 38 * scale and (not t.pt or t.pt <= 14)
        numbered = _PAGE.fullmatch(t.text) and (not t.text.isdigit() or t.w < .15 * width)
        if t.hint in {"sldnum", "page_number"} or (bottom and numbered and not t.parent):
            result.append(_edge("page_number", t, "page", .95, ["page_number_pattern" if numbered
                                else "page_number_field"], follow=None, on_replace="regenerate"))
        elif t.hint in {"ftr", "footer"} or (bottom and not t.parent and not _CAPTION.match(t.text)):
            result.append(_edge("footer", t, "page", .90, ["bottom_band" if bottom
                                else "footer_field"], follow=None, on_replace="recheck"))
        elif _SOURCE.match(t.text) or t.hint in {"source", "source_note"}:
            sources.append(t)
        elif not _FOOTNOTE.match(t.text):
            texts.append(t)

    lists = {n["id"] for n in slide.get("nodes", ()) if any(_is_list(p) for p in n.get("paragraphs", []))}
    texts = [t for t in texts if t.id not in lists]
    values = [t for t in texts if t.numeric]
    result.extend(_units(texts, values, scale))
    captions = defaultdict(list)
    for t in texts:
        if t.numeric or _UNIT.fullmatch(t.text) or t.h > 60 * scale:
            continue
        marked = bool(_FIGURE_MARKER.match(t.text))
        explicit = bool(_CAPTION.match(t.text) or t.hint == "caption")
        options = []
        if not explicit:
            for v in values:
                if t.parent != v.parent or t.w > 2.5 * v.w:
                    continue
                smaller = t.pt < v.pt if t.pt and v.pt else t.h < v.h * .85
                if not smaller:
                    continue
                c = _stack(t, v, 18 * scale, blockers)
                if c:
                    c["confidence"] = min(.98, c["confidence"] + .09)
                    c["evidence"].append("smaller_than_metric")
                    options.append(c)
        if options:
            result.append(_choose("metric_note", t, options))
            continue
        if not explicit and t.pt and t.pt > 16:
            continue
        positions = ("below", "above", "right") if marked else ("below",)
        for figure in visuals:
            if figure.parent and t.parent and figure.parent != t.parent:
                continue
            for position in positions:
                c = _stack(t, figure, (64 if marked else 36) * scale, blockers, position)
                if not c:
                    continue
                c["caption_position"] = position
                if explicit:
                    # An explicit, wholly adjacent side label need not touch the top edge.
                    bonus = .25 if position == "right" and figure.y <= t.y and t.bottom <= figure.bottom else .18
                    c["confidence"] = min(.99, c["confidence"] + bonus)
                    c["evidence"].append("caption_marker")
                elif not (t.parent and t.parent == figure.parent):
                    c["confidence"] = min(.69, c["confidence"])
                options.append(c)
        if options:
            link = _choose("caption_of", t, options)
            result.append(link)
            if not link["ambiguous"]:
                captions[link["to"]].append((t, link))

    # Exclusive ownership in both directions. Multiple plausible captions
    # must not all follow one image when the template is moved.
    for links in captions.values():
        if len(links) > 1:
            for _, link in links:
                link.update(ambiguous=True, confidence=.49, follow=None)
                link["evidence"].append("review_required")

    for source in sources:
        options = []
        for figure in visuals:
            if figure.parent and source.parent and figure.parent != source.parent:
                continue
            links = captions.get(figure.id)
            if links and len(links) > 1:
                continue
            anchor, link = links[0] if links else (figure, {})
            direction = "above" if link.get("caption_position") == "above" else "below"
            c = _stack(source, anchor, 28 * scale, blockers, direction)
            if c:
                c["target"] = figure.id
                c["evidence"].append("source_marker")
                c["confidence"] = min(.98, c["confidence"] + .14)
                options.append(c)
        if options:
            result.append(dict(_choose("source_of", source, options), on_replace="reverify"))
        else:
            result.append(_edge("source_of", source, "page", .45, ["unbound_source"],
                                ambiguous=True, candidates=[], follow=None, on_replace="reverify"))
    return result
