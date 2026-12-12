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
_CAPTION = re.compile(r"^(?:(?:图表?|附图|表)\s*[一二三四五六七八九十\d.:：-]|图注|fig(?:ure)?\.?\s*\d|table\s*\d|caption\b)", re.I)
_SOURCE = re.compile(r"^(?:(?:资料|数据|图片|图表|信息)?来源|出处|图源|sources?\b|credits?\b)", re.I)
_FOOTNOTE = re.compile(r"^(?:注(?:释)?\s*[:：]|备注\s*[:：]|notes?\s*:|[＊*†])", re.I)
_PAGE = re.compile(r"(?:(?:page|p\.)\s*)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?|第\s*\d+\s*页", re.I)
_NUMBER = re.compile(r"[¥￥$€±+−–-]?\s*\d+(?:[,，]\d{3})*(?:[.．]\d+)?")
_UNIT = re.compile(
    r"[%％‰倍分个件项次家人页份套台只吨年月周天日秒度]|[百千万亿兆]?元|[万亿]|[万亿]人|小时|分钟|毫秒|"
    r"°[CF]|℃|[kmg]?w|[kmg]?wh|[kmg]?hz|[kmgt]?b(?:/s|ps)?|[μumn]?s|[cmk]?m|kg|fps|tops|pts?|pp", re.I)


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
        m = _NUMBER.match(self.text)
        return m and (m.end() == len(self.text) or _UNIT.fullmatch(self.text[m.end():].strip()))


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
    ambiguous = top["confidence"] < .72 or (
        len(ranked) > 1 and top["confidence"] - ranked[1]["confidence"] < .10
    )
    top["candidates"] = [dict(id=c["target"], confidence=round(c["confidence"], 3)) for c in ranked[:3]]
    top["ambiguous"] = ambiguous
    if ambiguous:
        top["confidence"] = min(.49, top["confidence"])
        top["follow"] = None
        top["evidence"].append("review_required")
    return _edge(kind, node, **top)


def _stack(text, anchor, limit, blockers):
    """Measure the next line, without jumping over intervening content."""
    gap = text.y - anchor.bottom
    if gap < -1 or gap > limit:
        return None
    left, right = max(text.x, anchor.x), min(text.right, anchor.right)
    overlap = (right - left) / min(text.w, anchor.w)
    if overlap < .5:
        return None
    if any(o.id not in (anchor.id, text.id) and anchor.bottom - 1 <= o.y and
           o.bottom <= text.y + 1 and min(o.right, right) - max(o.x, left) > .25 * (right - left)
           for o in blockers):
        return None
    offsets = {"center": abs(text.x + text.right - anchor.x - anchor.right) / 2,
               "left": abs(text.x - anchor.x), "right": abs(text.right - anchor.right)}
    align = min(offsets, key=offsets.get)
    aligned = offsets[align] <= max(4, .05 * anchor.w)
    evidence = ["below", "horizontal_overlap"]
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

    values = [t for t in texts if t.numeric]
    result.extend(_units(texts, values, scale))
    captions = defaultdict(list)
    for t in texts:
        if t.numeric or _UNIT.fullmatch(t.text) or t.h > 60 * scale:
            continue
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
        for figure in visuals:
            if figure.parent and t.parent and figure.parent != t.parent:
                continue
            c = _stack(t, figure, 36 * scale, blockers)
            if c:
                if explicit:
                    c["confidence"] = min(.99, c["confidence"] + .18)
                    c["evidence"].append("caption_marker")
                elif not (t.parent and t.parent == figure.parent):
                    c["confidence"] = min(.69, c["confidence"])
                options.append(c)
        if options:
            link = _choose("caption_of", t, options)
            result.append(link)
            if not link["ambiguous"]:
                captions[link["to"]].append(t)

    for source in sources:
        options = []
        for figure in visuals:
            if figure.parent and source.parent and figure.parent != source.parent:
                continue
            for anchor in captions.get(figure.id) or [figure]:
                c = _stack(source, anchor, 28 * scale, blockers)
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
