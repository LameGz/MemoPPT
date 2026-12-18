"""Recover source-free, measured blueprint/2 graphs independently of template fill."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from math import gcd, hypot
import re
from statistics import median

if __package__:
    from . import block_graph, element_inventory, layout_relations, style_dna, visual_media
else:
    import block_graph
    import element_inventory
    import layout_relations
    import style_dna
    import visual_media


def _area(box):
    return box[2] * box[3]


def _union(a, b):
    x, y = min(a[0], b[0]), min(a[1], b[1])
    return [x, y, max(a[0]+a[2], b[0]+b[2])-x, max(a[1]+a[3], b[1]+b[3])-y]


def _clip(box):
    x, y, w, h = box
    left, top = max(0, x), max(0, y)
    box = [left, top, min(1, x+w)-left, min(1, y+h)-top]
    return [round(v, 4) for v in box] if min(box[2:]) >= .0051 else None


def _geometry(n):
    return n["style"]["geometry"] or ""


def _dark(n):
    fill = n["style"].get("fill") or {}
    rgb = fill.get("rgb")
    return bool(rgb and fill.get("opacity") != 0 and style_dna.contrast(rgb, "#FFFFFF") >= 4.5)


def _footer(box):
    x, y, w, h = box
    return y >= .77 and w >= .38 and .035 <= h <= .2


def _frame(n):
    if _geometry(n) in ("chevron", "rightArrow", "leftArrow"):
        return "chevron"
    if _dark(n):
        return "solid"
    if (n["style"].get("line_fill") or {}).get("kind") == "solidFill":
        return "hairline"
    if (n["style"].get("fill") or {}).get("kind") in ("solidFill", "gradFill"):
        return "tint"
    return "none"


def _pill(n):
    _, _, w, h = n["normalized_box"]
    return _geometry(n) in ("roundRect", "ellipse") and w > h and h <= .075 and not _footer(n["normalized_box"])


def _candidate(nodes, box, kind, props, frame="none", header="none"):
    # The only inventory values carried forward are coordinates and private
    # matching keys. Project onto the explicit output allowlist after clustering.
    return dict(members={n["id"] for n in nodes}, box=box, kind=kind, props=props,
                frame=frame, header=header)


def _classify(nodes, box, base, metrics):
    texts = [n for n in nodes if n["kind"] == "text"]
    # Small numbered step badges are not KPI groups.
    values = [n for n in texts if n["id"] in metrics or (
        not (_geometry(n) in ("roundRect", "ellipse") and n["box"][2] <= 1.2*n["box"][3])
        and re.fullmatch(r"[+\-−~≈]?\s*\d[\d.,\s]*[%％xX×倍万亿kKmMbB]?", n["text"].strip())
    )]
    frame = _frame(base)
    pill = any(_pill(n) for n in nodes)
    header = "pill" if pill else "none"
    if _footer(box) and texts:
        frame = frame if frame in ("chevron", "solid") else "hairline"
        return _candidate(nodes, box, "text", {"variant": "note"}, frame)
    if values:
        row = len(values) < 2 or max(n["box"][1] for n in values) - min(n["box"][1] for n in values) < 12
        return _candidate(nodes, box, "stat", {"count": len(values), "direction": "row" if row else "column"},
                          frame, header)
    if texts:
        variant = "title" if box[1] < .13 and box[2] > .33 and box[3] > .035 else "prose"
        return _candidate(nodes, box, "text", {"variant": variant}, frame, header)
    if _area(box) < .012:
        return _candidate(nodes, box, "icon", {}, frame)
    return _candidate(nodes, box, "free_svg", {}, frame)


def _clusters(slide, canvas):
    links = layout_relations.infer_relations(slide, canvas)
    notes = {e["from"]: e["to"] for e in links if e["kind"] in ("unit_of", "metric_note")
             and not e.get("ambiguous")}
    metrics = set(notes.values())
    peers = {(e["from"], e["to"]) for e in links if e["kind"] == "row_peer"}
    nodes, arrows = {}, []
    for n in slide["nodes"]:
        if n["hidden"] or n["box"] is None:
            continue
        geom = _geometry(n)
        if n["kind"] == "connector" or (n["kind"] == "shape" and (
                "Arrow" in geom or geom in ("chevron", "line", "straightConnector1"))
                and not _footer(n["normalized_box"])):
            arrows.append(n)
            continue
        box = _clip(n["normalized_box"])
        if not box or (n["kind"] in ("shape", "picture") and _area(box) >= .95):
            continue
        nodes[n["id"]] = dict(n, normalized_box=box)

    # Prefer the tightest enclosing panel. Never absorb a native data object
    # into its backdrop or treat a large illustration as a text container.
    panels = [n for n in nodes.values() if n["kind"] == "shape" and
              (_geometry(n) in ("rect", "roundRect", "chevron", "rightArrow", "leftArrow")
               or _frame(n) != "none") and _area(n["normalized_box"]) > .002]
    panels += [n for n in nodes.values() if n["kind"] == "picture" and _footer(n["normalized_box"])]
    panels.sort(key=lambda n: _area(n["normalized_box"]))
    owners = {}
    for key, n in nodes.items():
        if n["kind"] not in ("text", "chart", "table", "picture"):
            continue
        box = n["normalized_box"]
        for panel in panels:
            pbox = panel["normalized_box"]
            if panel["id"] == key or _area(pbox) < .9*_area(box):
                continue
            if block_graph._box_overlap_ratio(pbox, box) >= .84:
                owners[key] = panel["id"]
                break
        if key not in owners and n["parent"] in nodes and n["kind"] == "text":
            owners[key] = n["parent"]

    text_panels = {owner for key, owner in owners.items() if nodes[key]["kind"] == "text"}
    buckets = defaultdict(list)
    visuals, items = [], []
    for key, n in nodes.items():
        kind, box = n["kind"], n["normalized_box"]
        if kind == "group":
            continue
        owner = owners.get(key)
        if kind in ("chart", "table", "picture") and key not in text_panels:
            if kind == "picture":
                if _area(box) < .0004:
                    continue
                identified = visual_media.classify(n.get("name", "") + " " + n.get("media_description", ""))
                kind = "media" if _area(box) >= .009 or identified != "unclassified" else "icon"
            props = {}
            if kind == "media":
                props["visual"] = visual_media.from_picture(n, nodes.values())
                props["pedestal"] = "none"
            if kind == "table":
                props = {"rows": len(n["table"]["rows"]), "cols": len(n["table"]["columns_emu"])}
            if kind == "chart":
                charts = n["chart"]["charts"]
                props = {"series_count": sum(len(c["series"]) for c in charts)}
                if len(charts) == 1:
                    chart = charts[0]
                    if chart["kind"] == "lineChart":
                        props["chart_kind"] = "line_series"
                    elif chart["kind"] == "barChart" and chart.get("grouping") in ("stacked", "clustered"):
                        axis = "bar" if chart.get("direction") == "bar" else "column"
                        if chart["grouping"] == "stacked":
                            props["chart_kind"] = axis + "_stacked"
                        elif props["series_count"] > 1:
                            props["chart_kind"] = axis + "_grouped"
                        else:
                            props["chart_kind"] = "hbar_compare" if axis == "bar" else "vbar_trend"
            item = _candidate([n], box, kind, props)
            if owner and _area(nodes[owner]["normalized_box"]) <= 1.35*_area(box):
                item["frame"] = _frame(nodes[owner])
                item["members"].add(owner)
            visuals.append(item)
        elif kind == "text":
            anchor = notes.get(key, key)
            buckets[owner or owners.get(anchor, anchor)].append(n)
    used = {k for item in visuals for k in item["members"]}
    for key, members in buckets.items():
        base = nodes.get(key, members[0])
        if key in used and base["kind"] == "shape":
            base = members[0]
        if all(n["id"] != base["id"] for n in members):
            members.append(base)
        box = base["normalized_box"]
        for node in members:
            box = _union(box, node["normalized_box"])
        item = _classify(members, box, base, metrics)
        if base["parent"] and base["kind"] == "shape":
            item["members"].add(base["parent"])
        used.update(item["members"])
        items.append(item)
    for key, n in nodes.items():
        if key in used or n["kind"] != "shape":
            continue
        box = n["normalized_box"]
        if min(box[2:]) < .012 or _area(box) < .0005:
            continue
        if any(_area(box) >= _area(i["box"]) and block_graph._box_overlap_ratio(box, i["box"]) > .9
               for i in items + visuals):
            continue
        items.append(_classify([n], box, n, metrics))

    # Merge adjacent metrics or aligned heading/body lines. Keep separately
    # framed cards distinct. Row peers are descriptive, never directed edges.
    items.sort(key=lambda i: (i["box"][1], i["box"][0]))
    merged = []
    for item in items:
        x, y, w, h = item["box"]
        for prev in reversed(merged):
            if prev["kind"] != item["kind"] or prev["frame"] != "none" or item["frame"] != "none":
                continue
            px, py, pw, ph = prev["box"]
            if item["kind"] == "stat":
                if not (-.005 <= x-px-pw < .09 and abs(y-py) < .02 and
                        any(a in item["members"] and b in prev["members"] for a, b in peers)):
                    continue
                prev["props"]["count"] += item["props"]["count"]
                prev["props"]["direction"] = "row"
            elif item["kind"] == "text":
                if abs(x-px) > .016 or not -.004 <= y-py-ph <= .018 or ph+h > .18:
                    continue
                if item["props"]["variant"] == "title":
                    prev["props"]["variant"] = "title"
            else:
                continue
            _merge(prev, item)
            break
        else:
            merged.append(item)
    return merged + visuals, arrows, nodes


def _merge(target, item):
    target["box"] = _union(target["box"], item["box"])
    target["members"].update(item["members"])
    if item["header"] == "pill":
        target["header"] = "pill"


def _compact(items, nodes=None):
    # A dense slide can carry dozens of tiny navigation glyphs. Never absorb a real
    # figure, a table or a chart into their enclosing box just to meet the block cap.
    omitted = []
    if len(items) > 24 and nodes:
        repetitions = defaultdict(list)
        for item in items:
            if item["kind"] != "media":
                continue
            pic = next((nodes[k] for k in item["members"] if nodes[k]["kind"] == "picture"), None)
            if pic and pic.get("picture_index"):
                repetitions[pic["picture_index"]].append(item)
        for copies in sorted(repetitions.values(), key=len, reverse=True):
            if len(items) <= 24 or len(copies) == 1:
                break
            # Collapse only instances of the same part AND crop. Their repetition may
            # convey a data value in the source, so do not invent that count in a new draft.
            first = copies[0]
            for other in copies[1:]:
                _merge(first, other)
                items.remove(other)
            first["source_instances"] = len(copies)
            omitted.append({"id": f"repeat_{len(omitted)+1}", "kind": "picture_repetition",
                            "box": _clip(first["box"]), "importance": "critical",
                            "reason": "intentionally_simplified", "status": "approximated"})
    if len(items) > 24:
        icons = sorted((i for i in items if i["kind"] == "icon"), key=lambda i: _area(i["box"]))
        deferred = icons[:len(items) - 24]
        if deferred:
            box = deferred[0]["box"]
            for icon in deferred:
                box = _union(box, icon["box"])
                items.remove(icon)
            omitted.append({"id": "deferred_icons", "kind": f"icons_{len(deferred)}", "box": _clip(box),
                            "importance": "minor", "reason": "intentionally_simplified", "status": "omitted"})
    while len(items) > 24:
        def cost(pair):
            a, b = pair
            penalty = sum(i["kind"] != "text" for i in pair)
            gap = _area(_union(a["box"], b["box"])) - _area(a["box"]) - _area(b["box"])
            return penalty, gap
        movable = [item for item in items if item["kind"] not in ("media", "chart", "table")]
        if len(movable) < 2:
            raise ValueError("native_block_capacity_exceeded")
        a, b = min(combinations(movable, 2), key=cost)
        if a["kind"] == "text" and b["kind"] != "text":
            a, b = b, a
        _merge(a, b)
        items.remove(b)
    return omitted


def _declare_overlays(blocks):
    # Overlapping labels and media may form a stack with multiple layers.
    # All members share the largest supporting surface in that stack.
    layers = []
    for b in blocks:
        touching = [layer for layer in layers if any(
            block_graph._box_overlap_ratio(other["box"], b["box"]) > .25 for other in layer)]
        stack = [b]
        for layer in touching:
            layers.remove(layer)
            stack.extend(layer)
        layers.append(stack)
    for stack in layers:
        base = max(stack, key=lambda b: _area(b["box"]))
        for b in stack:
            if b is not base:
                b.update(overlay_of=base["id"], straddle="inside", z=2)


def _relations(arrows, items, canvas):
    by_source = {key: item["id"] for item in items for key in item["members"]}
    result = []
    for n in arrows:
        geom = _geometry(n)
        w, h = n["raw_emu"][2:]
        p, q = (0, 0), (w, h)
        if n["kind"] != "connector" and geom not in ("line", "straightConnector1"):
            p, q = ((w/2, 0), (w/2, h)) if geom in ("upArrow", "downArrow") else ((0, h/2), (w, h/2))

        def endpoint(side, point):
            target = (n.get(side) or {}).get("target")
            if target in by_source:
                return by_source[target]
            px, py = element_inventory._point(n["matrix"], *point)
            def distance(item):
                x, y, bw, bh = item["box"]
                dx = max(x*canvas["width"]-px, 0, px-(x+bw)*canvas["width"])
                dy = max(y*canvas["height"]-py, 0, py-(y+bh)*canvas["height"])
                return hypot(dx, dy), _area(item["box"])
            nearest = min(items, key=distance)
            return nearest["id"] if distance(nearest)[0] <= .12*canvas["width"] else None

        src, dst = endpoint("start", p), endpoint("end", q)
        ends = {c["kind"] for c in (n["style"]["line"] or {}).get("children", [])
                if c["attrs"].get("type", "none") != "none"}
        if geom in ("leftArrow", "upArrow") or ("headEnd" in ends and "tailEnd" not in ends):
            src, dst = dst, src
        if not src or not dst or src == dst:
            continue
        route = "curve" if "curved" in geom else "elbow" if "bent" in geom else "straight"
        rel = {"from": src, "to": dst, "kind": "leads_to", "route": route,
               "head": "arrow" if ends or "Arrow" in geom or geom == "chevron" else "none"}
        if rel not in result:
            result.append(rel)
    return result[:32]


def _style(dna, blocks, nodes):
    palette = dna["palette"]
    bg, surface = palette["canvas"], palette["surface"]
    ink = style_dna._ink(palette["text"], bg)
    if block_graph.contrast_ratio(ink, surface) < 4.5:
        surface = bg
    dark = sum(_area(n["normalized_box"]) for n in nodes.values() if _dark(n))
    boxed = sum(b["frame"] != "none" for b in blocks)
    return dict(tone=dna["tone"], background=bg, surface=surface, text=ink,
                primary=palette["primary"], accent=palette["accent"], muted=palette["muted"],
                density="dense" if len(blocks) >= 10 or boxed >= 7 else "sparse" if len(blocks) <= 4 else "balanced",
                boxed_target=boxed, pill_headers=sum(b["header"] == "pill" for b in blocks),
                dark_fill_ratio=min(.8, dark))


def _font_sizes(nodes):
    return [run["pt"] * 4 / 3 for node in nodes for run in node.get("runs", [])
            if run.get("pt") and run["text"].strip()]


def _table_slots(table, canvas):
    rows, widths = table["rows"], table["columns_emu"]
    header = int(len(rows) >= 2)
    body = rows[header:]
    grid = dict(header_rows=header, body_rows=len(body), cols=len(widths),
                row_fill="stretch", valign="middle")
    if widths and all(widths):
        total = sum(widths)
        grid["col_ratios"] = [width / total for width in widths]
    typography = {"lhr": 1.35}
    for group, height_key, font_key in ((rows[:header], "header_h_px", "header_px"),
                                        (body, "row_h_px", "cell_px")):
        heights = [row["height_emu"] for row in group if row["height_emu"]]
        if heights:
            grid[height_key] = round(median(heights) * 720 / canvas["height_emu"], 2)
        sizes = _font_sizes(cell for row in group for cell in row["cells"])
        if sizes:
            typography[font_key] = round(median(sizes))
    cols = []
    for index in range(len(widths)):
        lengths = [len(row["cells"][index].get("text", "").strip())
                   for row in body if index < len(row["cells"])] or [0]
        cols.append({"chars": [min(lengths), round(median(lengths)), max(lengths)]})
    return dict(source="ooxml_measured", grid=grid, type=typography, budget={"cols": cols})


def _text_slots(block, texts):
    sizes = _font_sizes(texts)
    typography = {}
    if sizes:
        dominant = max(sizes)
        smaller = [size for size in sizes if size < dominant]
        if block["kind"] == "stat":
            typography["num_px"] = round(dominant)
            if smaller:
                typography["label_px"] = round(median(smaller))
        elif smaller or block["props"].get("variant") == "title":
            typography["heading_px"] = round(dominant)
            if smaller:
                typography["body_px"] = round(median(smaller))
        else:
            typography["body_px"] = round(dominant)
    # Explicit paragraph and soft breaks survive inventory. Automatic wraps do not.
    lines = [line for n in texts for line in n["text"].split("\n")]
    target = sum(len(line.strip()) for line in lines)
    # One sample per block: allow 20% copy variation around the observed length.
    budget = dict(chars=[round(.8 * target), target, round(1.2 * target)],
                  lines=[max(1, len(lines) - 1), len(lines)])
    return dict(source="ooxml_measured", type=typography, budget=budget)


def _extract(slide, canvas, dna):
    items, arrows, nodes = _clusters(slide, canvas)
    omitted = _compact(items, nodes)
    if len(items) < 2:
        raise ValueError(f"insufficient_measured_blocks: page {slide['page']}")
    items.sort(key=lambda item: (round(item["box"][1], 2), item["box"][0]))
    blocks = []
    for index, item in enumerate(items, 1):
        item["id"] = f"b{index:02d}"
        block = {key: item[key] for key in ("id", "kind", "frame", "header", "props")}
        block["box"] = _clip(item["box"])
        block["evidence"] = {"basis": "ooxml_measured"}
        if block["kind"] == "media":
            if item.get("source_instances"):
                block["evidence"]["source_instances"] = item["source_instances"]
            picture = next((nodes[k] for k in sorted(item["members"]) if nodes[k]["kind"] == "picture"), None)
            if picture and str(picture.get("source_id", "")).isdigit():
                block["evidence"]["picture_id"] = int(picture["source_id"])
                block["evidence"]["appearance_measured"] = bool(picture.get("appearance"))
                if picture.get("svg_part"):
                    block["evidence"]["original_vector"] = True
                if picture.get("picture_index"):
                    block["evidence"]["picture_index"] = picture["picture_index"]
        if block["kind"] == "chart":
            block["editable"] = "native_chart"
        elif block["kind"] in ("table", "text", "stat"):
            members = [n for key, n in nodes.items() if key in item["members"]]
            if block["kind"] == "table":
                table = next(n["table"] for n in members if n["kind"] == "table")
                block["slots"] = _table_slots(table, canvas)
            else:
                block["slots"] = _text_slots(block, [n for n in members if n["kind"] == "text"])
        blocks.append(block)
    _declare_overlays(blocks)
    w, h = int(canvas["width_emu"]), int(canvas["height_emu"])
    divisor = gcd(w, h)
    return block_graph.validate_block_graph({
        "schema": block_graph.SCHEMA_V2, "origin": "ooxml_measured", "geometry_basis": "ooxml_measured",
        "source_content": "excluded", "source_aspect": f"{w//divisor}:{h//divisor}",
        "style": _style(dna, blocks, nodes), "blocks": blocks,
        "omitted_elements": omitted,
        "relations": _relations(arrows, items, canvas),
    })


def extract_deck_block_graphs(pptx_path, pages=None) -> list[dict]:
    """Extract selected one-based pages in deck order, reusing a common palette."""
    pages = None if pages is None else list(pages)
    deck = element_inventory.inventory_pptx(pptx_path, pages)
    visual_media.measure_pictures(deck, pptx_path)
    dna = style_dna.resolve_style_dna(style_dna.extract_deck_style_dna(pptx_path, pages))
    return [_extract(slide, deck["canvas"], dna) for slide in deck["slides"]]


def extract_slide_block_graph(pptx_path, page: int = 1) -> dict:
    return extract_deck_block_graphs(pptx_path, [page])[0]


extract_block_graph_from_pptx = extract_slide_block_graph
