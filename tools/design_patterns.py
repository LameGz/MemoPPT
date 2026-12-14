"""Recognize reusable spatial relationships without retaining source content.

Observation, interpretation and validation are separate. The inventory remains
private. Only the versioned numerical/enum rules cross the storage boundary.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

if __package__:
    from .layout_relations import _INLINE_UNIT_RE, _UNIT, _VALUE, _is_list
else:
    from layout_relations import _INLINE_UNIT_RE, _UNIT, _VALUE, _is_list

VERSION = 1
_PT = (4, 180)
_ALIGN = {"left", "center", "right"}
FIELDS = {
    "metrics": {
        "axis": {"row", "column"},
        "count": (1, 6),
        "align": _ALIGN,
        "label_position": {"above", "below"},
        "label_pt": _PT,
        "value_pt": _PT,
        "unit_pt": (0, 120),
        "note_pt": (0, 90),
        "gap": (0, 48),
        "gutter": (0, 300),
    },
    "figure": {
        "aspect": (0.2, 6),
        "caption_gap": (0, 68),
        "credit_gap": (0, 45),
        "caption_pt": _PT,
        "credit_pt": (0, 72),
        "align": _ALIGN,
    },
    "takeaway": {
        "accent": {"left", "top", "none"},
        "text_pt": _PT,
        "height": (20, 160),
        "inset": (0, 144),
    },
    "comparison": {
        "count": (2, 4),
        "heading_pt": _PT,
        "body_pt": _PT,
        "gap": (0, 56),
        "gutter": (0, 240),
        "align": _ALIGN,
    },
}


def definition(kind, rules):
    """Whitelist even locally authored definitions. Never accept HTML or arbitrary CSS."""
    if not isinstance(kind, str) or kind not in FIELDS or not isinstance(rules, dict):
        raise ValueError("invalid_pattern_kind")
    clean = {}
    if kind == "figure" and "caption_position" in rules:
        rules = rules.copy()
        position = rules.pop("caption_position")
        if position not in ("below", "above", "right"):
            raise ValueError("invalid_pattern_enum")
        if position != "below":
            clean["caption_position"] = position
    if rules.keys() != FIELDS[kind].keys():
        raise ValueError("invalid_pattern_fields")
    for field, domain in FIELDS[kind].items():
        value = rules[field]
        if isinstance(domain, set):
            if not isinstance(value, str) or value not in domain:
                raise ValueError("invalid_pattern_enum")
            clean[field] = value
        else:
            if (
                type(value) not in (float, int)
                or not domain[0] <= value <= domain[1]
                or not math.isfinite(value)
                or (field == "count" and type(value) is not int)
            ):
                raise ValueError("invalid_pattern_measurement")
            clean[field] = int(value) if field == "count" else round(float(value), 3)
    if kind == "metrics" and (
        clean["value_pt"] <= max(clean["label_pt"], clean["note_pt"])
        or clean["unit_pt"] > clean["value_pt"]
    ):
        raise ValueError("inconsistent_metric_hierarchy")
    if kind == "comparison" and clean["heading_pt"] <= clean["body_pt"]:
        raise ValueError("inconsistent_comparison_hierarchy")
    if kind == "figure" and (
        clean["credit_pt"] > clean["caption_pt"] or (clean["credit_gap"] and not clean["credit_pt"])
    ):
        raise ValueError("inconsistent_caption_hierarchy")
    raw = {"version": VERSION, "kind": kind, "rules": clean}
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**raw, "pattern_id": "pat_" + digest}


def explain(pattern):
    """Describe a testable design hypothesis. Never assert the author's intention."""
    r = pattern["rules"]
    kind = pattern["kind"]
    if kind == "metrics":
        axis = "横向" if r["axis"] == "row" else "纵向"
        unit = f"单位缩至数值字号的 {r['unit_pt'] / r['value_pt']:.0%}，" if r["unit_pt"] else ""
        return dict(
            why=f"{axis}排布，{unit}数值字号为标签的 {r['value_pt'] / r['label_pt']:.1f} 倍，便于先找数值再读含义。",
            use_when=f"并列呈现 {r['count']} 个有依据的指标，每项只讲一个含义。",
            avoid_when="连续趋势或因果关系需要曲线、时间轴或文字说明。",
        )
    if kind == "figure":
        return dict(
            why=f"说明距图 {r['caption_gap']:g} 像素，随图移动，减少读者在图与解释之间来回寻找。",
            use_when=f"一张宽高比约 {r['aspect']:g} 的证据图，需要明确说明和可核实的出处。",
            avoid_when="图文归属不明、来源未知或裁切会丢掉重要标注。",
        )
    if kind == "comparison":
        return dict(
            why=f"{r['count']} 列同级标题对齐，各列按相同顺序阅读，便于横向对照。",
            use_when="几种方案有相同的比较维度和相近的文字量。",
            avoid_when="各项有严格时间顺序或一项远长于其余各项。",
        )
    return dict(
        why="将一句结论和上方证据分开，读者可以迅速回到本页的决定。",
        use_when="有一句明确的判断或行动建议。",
        avoid_when="结论尚无依据，或有多项需要逐一讨论的决定。",
    )


def _propose(kind, rules, evidence):
    try:
        pattern = definition(kind, rules)
    except ValueError:
        return None
    return {**pattern, **explain(pattern), "evidence": evidence}


def _pt(node):
    return max(
        (r["pt"] for r in node.get("runs", []) if r.get("pt") and r.get("text", "").strip()), default=0
    )


def _align(node):
    paragraphs = node.get("paragraphs") or [{}]
    return {"ctr": "center", "r": "right"}.get(paragraphs[0].get("attributes", {}).get("algn"), "left")


def _gap(above, below):
    a, b = above["box"], below["box"]
    return round(b[1] - a[1] - a[3], 2)


_STEP = re.compile(r"^(?:step\s*#?\s*\d|步骤\s*\d|第\s*\d+\s*步|\d+(?:[.)、:：]|\s|$)|(?:19|20)\d{2}年)", re.I)
_YEAR = re.compile(r"(?:19|20)\d{2}年?")


def _plain_text(node):
    return node["kind"] == "text" and not any(_is_list(p) for p in node.get("paragraphs", []))


def _heading(text):
    text = text.strip()
    return bool(text and not _VALUE.fullmatch(text) and not _STEP.match(text) and not re.match(r"^[£¥￥$€±+−–-]?\d", text))


def _sequence(values):
    if any(_YEAR.fullmatch(v) for v in values):
        return True
    if len(values) < 2 or not all(re.fullmatch(r"\d{1,4}", v) for v in values):
        return False
    numbers = list(map(int, values))
    return all(b == a + 1 for a, b in zip(numbers, numbers[1:]))


def _column_match(heading, body):
    """Match the text anchors, not the outer left edges of inset text boxes."""
    if not (_plain_text(heading) and _plain_text(body) and _heading(heading["text"])):
        return False
    align = _align(heading)
    if align != _align(body) or not body["text"].strip() or _VALUE.fullmatch(body["text"].strip()):
        return False
    x, _, w, _ = heading["box"]
    left, _, width, _ = body["box"]
    anchor = {"left": 0, "center": .5, "right": 1}[align]
    return .85 * w <= width <= 1.15 * w and abs(left - x + anchor * (width - w)) <= 5


@dataclass(frozen=True)
class _Paragraph:
    text: str
    pt: float
    align: str
    unit_pt: float


def _paragraph_views(node):
    """Read resolved runs transiently. Paragraphs have no independent shape geometry or IDs."""
    paragraphs = node.get("paragraphs", [])
    if not 2 <= len(paragraphs) <= 3 or not _plain_text(node):
        return ()
    views = []
    for i, para in enumerate(paragraphs):
        runs = [r for r in node["runs"] if r.get("paragraph") == i and r.get("text", "").strip()]
        if not runs or any(not r.get("pt") for r in runs):
            return ()
        text = "".join(r["text"] for r in runs).strip()
        align = {"ctr": "center", "r": "right"}.get(para.get("attributes", {}).get("algn"), "left")
        digits = [r["pt"] for r in runs if re.search(r"\d", r["text"])]
        numeric = _VALUE.fullmatch(text)
        pt = max(digits) if numeric else max(r["pt"] for r in runs)
        unit_pt = 0
        if numeric and len(runs) > 1 and _UNIT.fullmatch(runs[-1]["text"].strip()):
            unit_pt = runs[-1]["pt"]
        views.append(_Paragraph(text, pt, align, unit_pt))
    if len({p.align for p in views}) != 1:
        return ()
    return tuple(views)


def _card_rows(cards, limit, axis=0):
    for row in _cluster_by_coord(cards, 1 - axis, tol=6):
        if not 2 <= len(row) <= limit:
            continue
        row.sort(key=lambda item: item[0]["box"][axis])
        boxes = [n["box"] for n, _ in row]
        if max(b[2] for b in boxes) > 1.12 * min(b[2] for b in boxes):
            continue
        gaps = [b[axis] - a[axis] - a[axis + 2] for a, b in zip(boxes, boxes[1:])]
        if min(gaps) < 0 or max(gaps) - min(gaps) > 10:
            continue
        yield row, median(gaps)


def _single_box_patterns(nodes):
    metrics, comparisons = [], []
    for node in nodes.values():
        views = _paragraph_views(node)
        if not views:
            continue
        numbers = [i for i, p in enumerate(views) if _VALUE.fullmatch(p.text)]
        if numbers:
            if len(numbers) != 1 or numbers[0] > 1:
                continue
            i = numbers[0]
            value, label = views[i], views[1 - i]
            if value.pt < 20 or value.pt < 1.35 * label.pt or _YEAR.fullmatch(value.text):
                continue
            if any(re.search(r"\d", p.text) for p in views if p is not value):
                continue
            note_pt = views[2].pt if len(views) == 3 else 0
            if note_pt > label.pt:
                continue
            rules = dict(align=value.align, label_position="above" if i else "below",
                         label_pt=label.pt, value_pt=value.pt, unit_pt=value.unit_pt, note_pt=note_pt)
            metrics.append((node, (rules, value.text)))
        elif len(views) == 2:
            h, b = views
            if _heading(h.text) and h.pt >= 1.15 * b.pt and not _STEP.match(b.text):
                comparisons.append((node, (h, b)))

    # Within one text box PowerPoint exposes no rendered line boxes. Record
    # zero additional gap rather than treating the unused height as spacing.
    grouped = set()
    for axis, name in enumerate(("row", "column")):
        for row, gutter in _card_rows(metrics, 6, axis):
            rules, values = zip(*(data for _, data in row))
            if any(r != rules[0] for r in rules) or _sequence(values):
                continue
            if len(row) < 3 and not all(_INLINE_UNIT_RE.fullmatch(v) for v in values):
                continue
            grouped.update(n["id"] for n, _ in row)
            yield _propose("metrics", dict(rules[0], axis=name, count=len(row), gap=0, gutter=gutter),
                           dict(single_box=True, rows=len(row) if axis else 1, columns=1 if axis else len(row)))
    for node, (rules, value) in metrics:
        if node["id"] not in grouped and _INLINE_UNIT_RE.fullmatch(value):
            yield _propose("metrics", dict(rules, axis="row", count=1, gap=0, gutter=0),
                           dict(single_box=True, rows=1, columns=1))
    for row, gutter in _card_rows(comparisons, 4):
        headings, bodies = zip(*(views for _, views in row))
        if len({p.align for p in headings}) != 1:
            continue
        if any(max(p.pt for p in level) > 1.15 * min(p.pt for p in level) for level in (headings, bodies)):
            continue
        yield _propose("comparison", dict(count=len(row), heading_pt=median(p.pt for p in headings),
                                          body_pt=median(p.pt for p in bodies), align=headings[0].align,
                                          gap=0, gutter=gutter), dict(single_box=True, equal_columns=True))


def _cluster_by_coord(items, coord_idx, tol=8.0):
    ordered = sorted(items, key=lambda row: row[0]["box"][coord_idx])
    clusters = []
    for row in ordered:
        c = row[0]["box"][coord_idx]
        if clusters and abs(c - clusters[-1][0][0]["box"][coord_idx]) <= tol:
            clusters[-1].append(row)
        else:
            clusters.append([row])
    return clusters


def _metrics(nodes, edges):
    # A numeric caption alone does not establish a KPI. Require a measured
    # subordinate label and, for a single item, an identifiable unit.
    units = {e["to"]: e for e in edges if e["kind"] == "unit_of"}
    candidates = []
    for e in edges:
        if e["kind"] != "metric_note":
            continue
        value, below = nodes[e["to"]], nodes[e["from"]]
        if not _plain_text(value) or not _plain_text(below) or not _VALUE.fullmatch(value["text"].strip()):
            continue
        x, y, w, h = value["box"]
        if _pt(value) < 14 or not 0 < _pt(below) < _pt(value) or _gap(value, below) < -1:
            continue
        above = [
            t
            for t in nodes.values()
            if _plain_text(t)
            and not _VALUE.fullmatch(t["text"].strip())
            and t["parent"] == value["parent"]
            and -1 <= _gap(t, value) <= 22
            and 0 < _pt(t) < _pt(value)
            and abs(t["box"][0] - x) < max(5, 0.08 * w)
            and 0.55 * w <= t["box"][2] <= 1.5 * w
        ]
        label = min(above, key=lambda t: abs(_gap(t, value))) if above else below
        unit = units.get(value["id"])
        unit_pt = 0
        if unit:
            if unit["from"] == value["id"]:
                unit_pt = value["runs"][unit["from_run"]].get("pt") or 0
            else:
                unit_pt = _pt(nodes[unit["from"]])
        candidates.append((value, label, below, unit_pt))

    groups = []
    seen_sets = set()
    # First group by same parent, then sub-cluster aligned rows/columns across sibling cards
    by_parent = defaultdict(list)
    for row in candidates:
        by_parent[row[0]["parent"]].append(row)
    for group in by_parent.values():
        key = frozenset(r[0]["id"] for r in group)
        if key not in seen_sets:
            seen_sets.add(key)
            groups.append(group)
    for coord_idx in (1, 0):
        for cluster in _cluster_by_coord(candidates, coord_idx, tol=8.0):
            if len(cluster) >= 2:
                key = frozenset(r[0]["id"] for r in cluster)
                if key not in seen_sets:
                    seen_sets.add(key)
                    groups.append(cluster)

    for group in groups:
        count = len(group)
        if not 1 <= count <= 6:
            continue
        if count == 1:
            vtext = str(group[0][0].get("text") or "").strip()
            has_inline_unit = bool(_INLINE_UNIT_RE.search(vtext)) and _pt(group[0][0]) >= 28
            if not group[0][3] and not has_inline_unit:
                continue
        if len({(v["id"], label["id"]) for v, label, _, _ in group}) != count:
            continue
        if len({label is below for _, label, below, _ in group}) != 1:
            continue
        boxes = [v["box"] for v, *_ in group]

        def spread(i):
            return max(b[i] for b in boxes) - min(b[i] for b in boxes)

        if spread(1) <= 8:
            axis, i = "row", 0
        elif spread(0) <= 8:
            axis, i = "column", 1
        else:
            continue
        ordered_values = sorted((v for v, *_ in group), key=lambda v: v["box"][i])
        if _sequence([v["text"].strip() for v in ordered_values]):
            continue
        ordered = [v["box"] for v in ordered_values]
        gutters = [b[i] - a[i] - a[i + 2] for a, b in zip(ordered, ordered[1:])]
        if gutters and (min(gutters) < -1 or max(gutters) - min(gutters) > 24):
            continue
        sizes = [_pt(v) for v, *_ in group]
        if max(sizes) > 1.18 * min(sizes):
            continue
        top_label = group[0][1] is not group[0][2]
        rules = dict(
            axis=axis,
            count=count,
            value_pt=median(sizes),
            align=_align(group[0][0]),
            label_pt=median(_pt(row[1]) for row in group),
            note_pt=median(_pt(row[2]) for row in group) if top_label else 0,
            label_position="above" if top_label else "below",
            unit_pt=median(row[3] for row in group),
            gap=max(0, median(_gap(v, b) for v, _, b, _ in group)),
            gutter=max(0, median(gutters)) if gutters else 0,
        )
        yield _propose(
            "metrics",
            rules,
            dict(
                columns=count if axis == "row" else 1,
                rows=1 if axis == "row" else count,
                baseline_spread_px=round(spread(1), 2),
                same_group=bool(len({r[0]["parent"] for r in group}) == 1 and group[0][0]["parent"]),
                units=sum(bool(row[3]) for row in group),
            ),
        )


def _figures(nodes, edges):
    for rel in edges:
        if rel["kind"] != "caption_of":
            continue
        image, caption = nodes[rel["to"]], nodes[rel["from"]]
        if image["kind"] != "picture" or image.get("linked"):
            continue
        if sum(e["kind"] == "caption_of" and e["to"] == image["id"] for e in edges) != 1:
            continue
        credits = [
            nodes[e["from"]]
            for e in edges
            if e["kind"] == "source_of" and e["to"] == image["id"] and e.get("follow") == caption["id"]
        ]
        if len(credits) > 1:
            continue
        position = rel.get("caption_position", "below")
        if position == "above":
            gap = _gap(caption, image)
        elif position == "right":
            gap = round(caption["box"][0] - image["box"][0] - image["box"][2], 2)
        else:
            gap = _gap(image, caption)
        credit_gap = 0
        if credits:
            credit_gap = _gap(credits[0], caption) if position == "above" else _gap(caption, credits[0])
        r = dict(
            aspect=image["box"][2] / image["box"][3],
            caption_gap=gap,
            caption_position=position,
            caption_pt=_pt(caption),
            credit_gap=credit_gap,
            credit_pt=_pt(credits[0]) if credits else 0,
            align=_align(caption),
        )
        yield _propose(
            "figure",
            r,
            dict(
                confidence=rel["confidence"],
                has_credit=bool(credits),
                source_vector=bool(image.get("svg_part")),
            ),
        )


def _peer_rows(nodes, edges):
    """Connected row peers form a candidate only if the entire run agrees."""
    links = defaultdict(set)
    for edge in edges:
        if edge["kind"] == "row_peer":
            a, b = edge["from"], edge["to"]
            links[a].add(b)
            links[b].add(a)
    seen = set()
    for key in links:
        if key in seen:
            continue
        todo = {key}
        ids = set()
        while todo:
            item = todo.pop()
            ids.add(item)
            todo.update(links[item] - ids)
        seen.update(ids)
        if not 2 <= len(ids) <= 6:
            continue
        row = sorted((nodes[i] for i in ids), key=lambda n: n["box"][0])
        boxes = [n["box"] for n in row]
        if max(b[1] for b in boxes) - min(b[1] for b in boxes) > 5:
            continue
        if max(b[2] for b in boxes) > 1.1 * min(b[2] for b in boxes):
            continue
        gutter = [b[0] - a[0] - a[2] for a, b in zip(boxes, boxes[1:])]
        if min(gutter) < 0 or max(gutter) - min(gutter) > 10:
            continue
        yield row, median(gutter)


def _sibling_metrics(columns, gutter):
    if any(len(c) != 3 for c in columns):
        return
    levels = list(zip(*columns))
    sizes = [median(_pt(t) for t in level) for level in levels]
    value = 0 if sizes[0] > sizes[1] else 1
    if sizes[value] < 14 or any(not _VALUE.fullmatch(t["text"].strip()) for t in levels[value]):
        return
    if _sequence([n["text"].strip() for n in levels[value]]) or any(
        not _plain_text(n) for col in columns for n in col
    ):
        return
    for level in levels:
        pts = [_pt(n) for n in level]
        tops = [n["box"][1] for n in level]
        if not min(pts) or max(pts) > min(pts) * 1.15 or max(tops) - min(tops) > 5:
            return
    if len({_align(n) for col in columns for n in col}) != 1:
        return
    if any(max(n["box"][0] for n in c) - min(n["box"][0] for n in c) > 6 for c in columns):
        return
    gaps = [_gap(a, b) for c in columns for a, b in zip(c, c[1:])]
    if min(gaps) < -1 or max(gaps) > 28:
        return
    units = []
    for t in levels[value]:
        runs = [r for r in t["runs"] if r.get("text", "").strip()]
        units.append((runs[-1].get("pt") or 0) if len(runs) == 2 else 0)
    r = dict(
        axis="row",
        count=len(columns),
        value_pt=sizes[value],
        align=_align(columns[0][0]),
        label_pt=sizes[1 - value],
        note_pt=sizes[2],
        label_position="above" if value else "below",
        unit_pt=median(units),
        gap=max(0, median(gaps)),
        gutter=gutter,
    )
    tops = [n["box"][1] for n in levels[value]]
    yield _propose(
        "metrics",
        r,
        dict(
            rows=1,
            columns=len(columns),
            sibling_groups=len(columns),
            baseline_spread_px=round(max(tops) - min(tops), 2),
        ),
    )


def _repeated(nodes, edges):
    children = defaultdict(list)
    for n in nodes.values():
        if n["kind"] != "shape":
            children[n["parent"]].append(n)
    for row, gutter in _peer_rows(nodes, edges):
        if all(n["kind"] == "group" for n in row):
            columns = [sorted(children[n["id"]], key=lambda t: t["box"][1]) for n in row]
            if all(t["kind"] == "text" for c in columns for t in c):
                yield from _sibling_metrics(columns, gutter)
        elif len(row) <= 4 and all(
            n["kind"] == "text" and n["parent"] is None for n in row
        ):
            bodies = []
            for heading in row:
                matches = [
                    b for b in children[None]
                    if 0 <= _gap(heading, b) <= 36 and _column_match(heading, b)
                    and _pt(heading) >= 12 and _pt(heading) >= 1.15 * _pt(b) > 0
                ]
                if len(matches) != 1:
                    break
                bodies.append(matches[0])
            if len(bodies) != len(row) or len({_align(n) for n in row + bodies}) > 1:
                continue
            yield _propose(
                "comparison",
                dict(
                    count=len(row),
                    heading_pt=median(map(_pt, row)),
                    body_pt=median(map(_pt, bodies)),
                    gap=median(_gap(a, b) for a, b in zip(row, bodies)),
                    gutter=gutter,
                    align=_align(row[0]),
                ),
                dict(equal_columns=True, grouped=False),
            )


def _callouts(nodes, canvas):
    for n in nodes.values():
        _, y, w, h = n["box"]
        if (
            n["kind"] != "text"
            or n["parent"]
            or not 0.69 * canvas["height"] <= y < 0.9 * canvas["height"]
            or not 30 <= h <= 140
            or w < 0.55 * canvas["width"]
            or _pt(n) < 10
            or not (n["style"].get("fill") or {}).get("rgb")
            or len(n["paragraphs"]) != 1
        ):
            continue
        attrs = n["body"]["attributes"]
        inset = float(attrs.get("lIns", 0)) * 1280 / canvas["width_emu"]
        yield _propose(
            "takeaway",
            dict(accent="none", text_pt=_pt(n), height=h, inset=inset),
            dict(width_fraction=round(w / canvas["width"], 3), bottom_band=True, grouped=False),
        )


def _groups(nodes, canvas):
    children = defaultdict(list)
    for n in nodes.values():
        if n["parent"] in nodes:
            children[n["parent"]].append(n)
    columns = []
    for parent, items in children.items():
        x, y, w, h = nodes[parent]["box"]
        texts = sorted((n for n in items if n["kind"] == "text" and _pt(n)), key=lambda n: n["box"][1])
        if any(n["kind"] not in {"text", "shape"} for n in items):
            continue
        if (
            len(texts) == 1
            and w >= 0.55 * canvas["width"]
            and 0.69 * canvas["height"] <= y < 0.9 * canvas["height"]
            and _pt(texts[0]) >= 10
            and 30 <= h <= 150
        ):
            shapes = [n["box"] for n in items if n["kind"] == "shape"]
            if not any(b[2] >= 0.75 * w and b[3] >= 0.7 * h for b in shapes):
                continue
            accent = "none"
            if any(b[0] - x < 12 and b[2] < 14 and b[3] > h * 0.6 for b in shapes):
                accent = "left"
            elif any(b[1] - y < 12 and b[3] < 14 and b[2] > w * 0.6 for b in shapes):
                accent = "top"
            yield _propose(
                "takeaway",
                dict(accent=accent, text_pt=_pt(texts[0]), height=h, inset=texts[0]["box"][0] - x),
                dict(width_fraction=round(w / canvas["width"], 3), bottom_band=True),
            )
        if (
            len(texts) == 2
            and _pt(texts[0]) >= 1.15 * _pt(texts[1]) > 0
            and _gap(*texts) >= 0
            and _column_match(*texts)
        ):
            columns.append((x, y, w, texts))
    columns.sort(key=lambda col: col[0])
    if not 2 <= len(columns) <= 4:
        return
    if len({_align(c[3][0]) for c in columns}) != 1:
        return
    if max(c[1] for c in columns) - min(c[1] for c in columns) > 6:
        return
    if max(c[2] for c in columns) > 1.12 * min(c[2] for c in columns):
        return
    gutters = [b[0] - a[0] - a[2] for a, b in zip(columns, columns[1:])]
    if min(gutters) < 0 or max(gutters) - min(gutters) > 10:
        return
    yield _propose(
        "comparison",
        dict(
            count=len(columns),
            heading_pt=median(_pt(c[3][0]) for c in columns),
            body_pt=median(_pt(c[3][1]) for c in columns),
            gap=median(_gap(*c[3]) for c in columns),
            gutter=median(gutters),
            align=_align(columns[0][3][0]),
        ),
        dict(equal_columns=True),
    )


def discover(slide, canvas):
    """Independent of whole-page admission. Ambiguous and rotated objects stay unbound."""
    nodes = {}
    for n in slide["nodes"]:
        box = n.get("box")
        if (
            not box
            or n.get("hidden")
            or n.get("rotation")
            or n.get("flip_h")
            or n.get("flip_v")
            or min(box[2:]) <= 0
            or not all(map(math.isfinite, box))
            or (n["parent"] is not None and n["parent"] not in nodes)
        ):
            continue
        nodes[n["id"]] = n
    edges = [
        e
        for e in slide["relations"]
        if not e.get("ambiguous") and e["confidence"] >= 0.75 and e["from"] in nodes and e["to"] in nodes
    ]
    found = [
        *_metrics(nodes, edges),
        *_single_box_patterns(nodes),
        *_figures(nodes, edges),
        *_groups(nodes, canvas),
        *_repeated(nodes, edges),
        *_callouts(nodes, canvas),
    ]
    return list({p["pattern_id"]: p for p in found if p}.values())
