"""Compare one rendered slide to a validated blueprint/2, without reading its text."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import re

if __package__:
    from . import block_graph
else:
    import block_graph


def _walk(elements):
    for el in elements:
        if el.get("hidden") or el.get("visible") is False:
            continue
        yield el
        for key in ("children", "child_shapes", "accent_shapes"):
            yield from _walk(el.get(key) or [])


def _bbox(el):
    box = el.get("bbox") or el
    return tuple(float(box.get(k) or 0) for k in ("x", "y", "w", "h"))


def _svg_primary_fill(markup: str | None) -> str | None:
    if not markup:
        return None
    for match in re.finditer(r'fill="(#[0-9a-fA-F]{6})"', markup):
        color = match.group(1)
        if color.upper() != "#FFFFFF":
            return color
    return None


def _style_check(elements, style, area, warnings):
    boxed = pills = dark = shadow_cards = native_charts = 0
    for el in elements:
        kind = el.get("kind")
        part = el.get("block_part")
        _, _, w, h = _bbox(el)
        if min(w, h) <= 0:
            continue
        if kind == "chart":
            native_charts += 1
        elif (kind in {"card", "shape"} and part in {None, "frame"}
              and el.get("role") not in {"accent_edge", "accent-edge"}):
            boxed += 1
            paint = el.get("box_style") or {}
            shadow_cards += int(bool(paint.get("shadow")))
            pills += int(w >= 1.5*h and paint.get("radius_px", 0) >= .4*h)
            fill = paint.get("fill") or {}
            color = fill.get("hex") if isinstance(fill, dict) else fill
            if color and re.fullmatch(r"#[\da-fA-F]{6}", color) and block_graph.contrast_ratio(color, "#FFFFFF") >= 4.5:
                dark += w*h
        elif kind == "diagram" and part in {"frame", "header"}:
            markup = el.get("svg_markup") or ""
            if part == "frame":
                boxed += 1
            elif part == "header":
                rx_m = re.search(r'\brx="([\d.]+)"', markup)
                if h >= 16 and w >= 1.5*h and rx_m and float(rx_m.group(1)) >= .35*h:
                    pills += 1
            color = _svg_primary_fill(markup)
            if color and block_graph.contrast_ratio(color, "#FFFFFF") >= 4.5:
                dark += w*h
    observed = {"boxed_target": boxed, "pill_headers": pills, "dark_fill_ratio": round(min(1, dark/area), 3)}
    expected = {key: style[key] for key in observed}
    observed.update(shadow_cards=shadow_cards, native_charts=native_charts)
    for key, tolerance in (("boxed_target", 4 if style["density"] == "dense" else 2),
                           ("pill_headers", 1), ("dark_fill_ratio", .15)):
        if abs(expected[key] - observed[key]) > tolerance:
            warnings.append(dict(code="style_deviation", field=key, expected=expected[key], actual=observed[key]))
    return {"density": style["density"], "expected": expected, "observed": observed}


def _check_positions(nodes, boxes, width, height, problems, warnings):
    centers = {}
    for bid, (x, y, w, h) in boxes.items():
        node = nodes.get(bid)
        if not node or node.get("overlay_of") or node["kind"] == "group":
            continue
        bx, by, bw, bh = node["box"]
        expected = (bx + bw/2, by + bh/2)
        actual = ((x+w/2)/width, (y+h/2)/height)
        centers[bid] = expected, actual
        if max(abs(a-b) for a, b in zip(expected, actual)) > .2:
            warnings.append(dict(code="block_position_deviation", block_id=bid))
    # Ignore small offsets within a row/column. Compare in canvas fractions.
    for a, b in combinations(centers, 2):
        for i, axis in enumerate(("x", "y")):
            before = centers[a][0][i] - centers[b][0][i]
            after = centers[a][1][i] - centers[b][1][i]
            if abs(before) >= .08 and abs(after) >= .04 and before * after < 0:
                problems.append(dict(code="block_order_reversed", axis=axis, blocks=[a, b]))


def lint_topology(scene_or_path, graph_v2, *, strict=True) -> dict:
    """Strict mode requires directed markers even for the last remaining edge.

    Only unmarked legacy scenes in non-strict mode may infer edges from endpoints.
    A graph describes one slide. Never combine partial coverage across pages.
    """
    graph = block_graph.validate_block_graph(graph_v2)
    scene = (json.loads(Path(scene_or_path).read_text(encoding="utf-8"))
             if isinstance(scene_or_path, (str, Path)) else scene_or_path)
    slides = scene.get("slides", [scene])
    if len(slides) > 1:
        raise ValueError("expected_single_slide")
    elements = list(_walk(slides[0].get("elements", []) if slides else []))
    viewport = scene.get("viewport") or {}
    width, height = viewport.get("width") or 1280, viewport.get("height") or 720
    problems, warnings = [], []
    nodes = {node["id"]: node for node in graph["blocks"]}
    kinds, bounds, markers = defaultdict(set), {}, set()
    for el in elements:
        marker = el.get("relation")
        if marker:
            if isinstance(marker, dict):
                marker = f"{marker.get('from')}->{marker.get('to')}"
            markers.add(str(marker).replace(" ", "").replace("→", "->"))
        bid = el.get("block_id")
        if not bid:
            continue
        kinds[bid].add(el.get("block_kind"))
        x, y, w, h = _bbox(el)
        if w > 0 and h > 0:
            left, top, right, bottom = bounds.get(bid, (x, y, x+w, y+h))
            bounds[bid] = min(x, left), min(y, top), max(x+w, right), max(y+h, bottom)
    boxes = {bid: (x, y, r-x, b-y) for bid, (x, y, r, b) in bounds.items()}
    for bid in sorted(kinds.keys() - boxes.keys()):
        problems.append(dict(code="zero_block_area", block_id=bid))

    required = {bid for bid, b in nodes.items() if b["required"] and (
        b["kind"] != "group" or b["slots"] or b["header"] != "none" or b["props"].get("has_content")
    )}
    missing = sorted(required - boxes.keys())
    for bid in missing:
        problems.append(dict(code="missing_required_block", block_id=bid))
    matched_kinds = Counter()
    for bid in sorted(boxes.keys() & nodes.keys()):
        expected = nodes[bid]["kind"]
        actual = kinds[bid] - {None}
        if not actual and bid in required:
            warnings.append(dict(code="unverified_block_kind", block_id=bid))
        elif actual and actual != {expected}:
            problems.append(dict(code="block_kind_mismatch", block_id=bid, expected=expected, actual=sorted(actual)))
        elif bid in required:
            matched_kinds[expected] += 1
    for bid in sorted(boxes.keys() - nodes.keys()):
        warnings.append(dict(code="undeclared_block", block_id=bid))

    required_edges = [r for r in graph["relations"] if r["required"] and r.get("visual", True)]
    if len(required) >= 5 and not required_edges:
        warnings.append(dict(code="vacuous_relations", required_blocks=len(required)))
    missing_edges = []
    for edge in required_edges:
        src, dst = edge["from"], edge["to"]
        key = f"{src}->{dst}"
        if key in markers:
            continue
        if not strict and not markers and src in boxes and dst in boxes:
            warnings.append(dict(code="inferred_relation", relation=key))
            continue
        missing_edges.append(key)
        problems.append({"code": "missing_required_relation", "relation": key, "from": src, "to": dst})

    _check_positions(nodes, boxes, width, height, problems, warnings)
    style = _style_check(elements, graph["style"], width*height, warnings)
    scores = block_graph.structural_similarity(graph, set(boxes), matched_kinds,
                                               len(required_edges)-len(missing_edges))
    # The shared scorer omits all groups. Include groups with their own content.
    if len(required) != scores["required_blocks"] or not required:
        recall = round(1-len(missing)/max(1, len(required)), 4)
        kind = round(sum(matched_kinds.values())/len(required), 4) if required else 1.0
        scores.update(required_blocks=len(required), matched_blocks=len(required)-len(missing),
                      missing_blocks=missing, block_recall=recall, kind_recall=kind,
                      structural_score=round(.5*recall + .3*kind + .2*scores["relation_recall"], 4))
    rendered = {}
    for bid, box in boxes.items():
        actual = kinds[bid] - {None}
        rendered[bid] = {"bbox": dict(zip("xywh", box)),
                         "block_kind": next(iter(actual)) if len(actual) == 1 else None}
    metrics = {**scores, "rendered_blocks": rendered, "missing_relations": missing_edges,
               "rendered_relations": sorted(markers), "style": style,
               "native_chart_count": style["observed"]["native_charts"]}
    return {"status": "failed" if problems else "passed", **metrics, "metrics": metrics,
            "problems": problems, "warnings": warnings}
