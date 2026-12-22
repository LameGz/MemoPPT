"""Deterministic, content-free signatures. All references are wireframe ordinals."""
from collections import Counter, defaultdict
from math import isfinite

import block_graph as bg
import slot_solver
from _taxonomy import normalize_intent
from design_patterns import FIELDS

CATEGORIES = dict(cover="封面", section="章节", summary="结论行动", metrics="指标",
                  evidence_media="实物证据", compare="方案对照", sequence="流程演进",
                  table="表格分析", chart="图表解读", unknown="未分类")
NAMES = dict(text="正文", stat="指标", media="图片", flow="流程", chart="图表", table="表格",
             group="分组", icon="图标", free_svg="示意图", title="标题", kicker="眉题",
             footer="页注", note="注解", bullets="要点", formula="公式", nav_strip="导航",
             nav_rail="侧导航", label="标签", caption="图注", source="来源", unit="单位",
             shape="装饰", metrics="指标组", comparison="对照栏", figure="图文", takeaway="结论")
PATTERNS = dict(metrics="metrics", comparison="compare", figure="evidence_media", takeaway="summary")
LEGACY = dict(central_hero_infographic="evidence_media", split_hero_cards="evidence_media",
              kpi_dashboard_grid="metrics", process_comparison="sequence")
ROLES = dict(evidence_media=["observe", "evidence"], compare=["contrast", "boundary"],
             chart=["evidence"], table=["evidence"], sequence=["mechanism"],
             metrics=["evidence"], summary=["action"])
STYLE = dict(tone="light", background="#FFFFFF", surface="#F1F5F9", primary="#153759",
             accent="#0A756A", text="#14283C", muted="#506174")


def category(value):
    name = normalize_intent(value, strict=False) if isinstance(value, str) else ""
    return name if name in CATEGORIES else "unknown"


def _wire(block, pixels=False):
    props = block.get("props") or {}
    role = props.get("variant") or block.get("role")
    kind = block.get("kind")
    if kind == "picture":
        kind = "media"
    if kind not in bg.BLOCK_KINDS:
        kind = "shape"
    if role == "value":
        kind = "stat"
    if role == "page_number":
        role = "footer"
    frame = block.get("frame")
    if frame not in bg.FRAMES:
        frame = "solid" if pixels and block.get("fill") else "none"
    scale = (1280, 720, 1280, 720) if pixels else (1, 1, 1, 1)
    box = [round(max(0., min(1., n / d)), 5) for n, d in zip(block["box"], scale)]
    return dict(box=box, kind=kind, frame=frame, role_tag=role if role in NAMES else kind)


def _bands(items, axis):
    # A small overlap is typical of rounded panels or touching rules.
    bands, edge = [], -1
    for item in sorted(items, key=lambda i: i["box"][axis]):
        start, extent = item["box"][axis::2]
        if start >= edge - min(.012, extent * .15):
            bands.append([])
        bands[-1].append(item)
        edge = max(edge, start + extent)
    return bands


def _leaf(item):
    return {k: v for k, v in item.items() if k != "box"} | {"type": "leaf"}


def _tree(items, inferred):
    if len(items) == 1:
        return items[0].get("tree") or _leaf(items[0])
    if not items:
        return dict(type="overlay", children=[])
    cols, rows = _bands(items, 0), _bands(items, 1)
    if len(cols) > 1 and len(rows) > 1 and len(cols)*len(rows) == len(items) and all(
            len(c) == len(rows) for c in cols) and all(len(r) == len(cols) for r in rows):
        return dict(type="grid", rows=len(rows), cols=len(cols),
                    children=[_tree(row, inferred) for row in rows])
    # Touching or narrowly separated columns may form a paired matrix beside
    # a list. Use aligned row positions to separate the two regions.
    if len(cols) >= 3:
        def row_signature(col):
            return sorted((round(i["box"][1], 2), round(i["box"][3], 2)) for i in col)
        merged = []
        for j, col in enumerate(cols):
            if j and len(col) > 1 and row_signature(col) == row_signature(cols[j-1]):
                merged[-1].extend(col)
            else:
                merged.append(col.copy())
        if len(merged) > 1:
            cols = merged
    if len(cols) > 1:
        op, bands = "split", cols
    elif len(rows) > 1:
        op, bands = "stack", rows
    else:
        return dict(type="overlay", children=[_tree([i], inferred) for i in items])
    for a, b in zip(bands, bands[1:]):
        inferred.append({"kind": "left_of" if op == "split" else "above",
                         "from": a[0]["index"], "to": b[0]["index"]})
    children, last = [], None
    for band in bands:
        child = _tree(band, inferred)
        item = band[0]
        if last and child["type"] == "leaf" and all(
                last.get(k) == item.get(k) for k in ("kind", "role_tag", "frame", "count")) and all(
                abs(x-y) <= .012 for x, y in zip(last["box"][2:], item["box"][2:])):
            prev = children[-1]
            prev["repeat"] = prev.get("repeat", 1) + 1
            prev.setdefault("indices", [prev["index"]]).append(item["index"])
        else:
            children.append(child)
        last = item if child["type"] == "leaf" else None
    node = dict(type=op, children=children)
    if op == "split":
        widths = [max(i["box"][0]+i["box"][2] for i in band) - min(i["box"][0] for i in band)
                  for band in bands]
        if sum(widths):
            node["ratio"] = [round(w / sum(widths)*100) for w in widths]
    return node


def _describe(node):
    op = node["type"]
    if op == "leaf":
        name = "分组柱状图" if node.get("chart_kind") == "column_grouped" else NAMES[node["role_tag"]]
        frame = {"solid": "实色", "elevated": "悬浮", "accent_left": "左强调"}.get(node["frame"], "")
        return frame + name + "".join(f"×{node[k]}" for k in ("count", "repeat") if node.get(k, 1) > 1)
    title = dict(stack="纵排", split="分栏", overlay="叠放", grid="矩阵")[op]
    if op == "grid":
        title = f"{node['rows']}×{node['cols']}" + title
    if node.get("ratio"):
        title += " " + "∶".join(map(str, node["ratio"]))
    return title + "（" + "，".join(map(_describe, node["children"])) + "）"


def _leaves(tree):
    if tree["type"] == "leaf":
        yield tree
    for child in tree.get("children", []):
        yield from _leaves(child)


def _regions(tree):
    op = tree["type"]
    parts = tree["children"] if op in ("split", "stack") else [tree]
    result = []
    for i, part in enumerate(parts):
        tag = "主体" if len(parts) == 1 else (
            ("左右" if op == "split" else "上下")[i] if len(parts) == 2 else f"区域{i+1}")
        leaves = list(_leaves(part))
        result.append(dict(region=tag, components=[n["kind"] for n in leaves],
                           summary=_describe(part)))
    return result


def _classify(tree, kinds, wires):
    if "chart" in kinds:
        return "chart"
    if "table" in kinds:
        return "table"
    if "flow" in kinds:
        return "sequence"
    if "stat" in kinds:
        return "metrics"
    if "media" in kinds:
        if len(wires) <= 3 and any(w["role_tag"] == "title" for w in wires):
            return "section" if len(wires) == 2 else "cover"
        return "evidence_media"
    if tree["type"] == "grid" or (tree["type"] == "split" and len(tree["children"]) == 2):
        return "compare"
    return "unknown"


def _label(cat, tree, kinds):
    parts = tree.get("children", [])
    if tree["type"] == "split" and len(parts) == 2:
        a, b = parts
        count = max((n.get("repeat", 1) for n in _leaves(b) if n["kind"] == "text"), default=0)
        if a["type"] == "grid" and count > 1:
            return f"左{a['rows']}×{a['cols']}配对矩阵｜右{count}行短说明"
        if any(n["kind"] == "chart" for n in _leaves(a)) and count:
            return f"双栏图表解读｜左图右{count}条"
        if any(n["role_tag"] == "title" for n in _leaves(a)) and b.get("kind") == "media":
            return CATEGORIES[cat] + "｜左标题右图"
    if cat == "sequence" and "stat" in kinds:
        return "指标与流程｜分栏说明与步骤"
    return CATEGORIES[cat] + "｜" + dict(stack="纵排", split="分栏", overlay="叠放", grid="矩阵",
                                         leaf="单区")[tree["type"]]


def _budget(slot):
    budget, grid = slot["budget"], slot["grid"]
    result = {}
    for key, value in budget.items():
        if key == "cols" and isinstance(value, list):
            result["column_chars"] = [c["chars"] for c in value if isinstance(c, dict)
                                      and _numbers(c.get("chars"))]
        elif key in {"chars", "body_chars", "heading_chars", "title_chars", "subtitle_chars",
                     "label_chars", "cat_max_chars", "step_title_chars", "step_body_chars",
                     "items", "steps", "rows", "bullet_chars", "bullets", "item_chars"} and _numbers(value):
            result[key] = value
    for key in ("categories", "categories_range", "series_count", "cols", "body_rows", "box_px",
                "min_px", "aspect", "lines_max", "items"):
        if _numbers(grid.get(key)):
            result[key] = grid[key]
    if grid.get("suggested_fit") in bg.MEDIA_FITS:
        result["suggested_fit"] = grid["suggested_fit"]
    if grid.get("chart_kind") in bg.CHART_KINDS:
        result["chart_kind"] = grid["chart_kind"]
    return result


def _numbers(value):
    vals = value if isinstance(value, list) else [value]
    return all(type(n) in (int, float) and isfinite(n) for n in vals)


def _legacy(asset):
    blocks = []
    for region in asset.get("regions", []):
        role = region["role"]
        variant = {"header": "title", "headline": "title", "takeaway": "note"}.get(role, role)
        kind = "text"
        props = dict(variant=variant if variant in bg.TEXT_VARIANTS else "prose")
        if role in ("hero", "hero_visual", "hero_visual_slot", "image", "visual", "evidence"):
            kind, props = "media", dict(asset_policy="new_text_free_asset")
        elif role.startswith(("metric", "kpi")):
            kind, props = "stat", dict(count=asset.get("slots", {}).get("metrics_count", 3))
        elif role.startswith(("step", "process")):
            kind, props = "flow", dict(count=asset.get("slots", {}).get("steps_count", 3))
        elif role.startswith(("card", "callout", "column", "compar")):
            key = ("cards_count" if role.startswith("card") else
                   "callout_count" if role.startswith("callout") else "columns_count")
            props = dict(variant="bullets", count=asset.get("slots", {}).get(key, 2))
        elif role == "chart":
            kind, props = "chart", {}
        blocks.append(dict(id=region["id"], box=region["box"], kind=kind, props=props))
    return blocks


def layout_signature(asset, *, safe_area_px=None):
    """Project an already decoded blueprint, layout or component into safe structure."""
    if asset.get("kind") in PATTERNS:
        return pattern_signature(asset)
    personal = "nodes" in asset
    legacy = asset.get("schema") == "memoppt.blueprint/1" or "regions" in asset
    blocks = _legacy(asset) if legacy else asset.get("nodes" if personal else "blocks", [])
    wires = [_wire(b, personal) for b in blocks]
    indices = {b.get("id", i): i for i, b in enumerate(blocks)}
    inferred, explicit, budgets = [], [], []
    for r in asset.get("relations", []):
        if r.get("kind") in (*bg.REL_KINDS, "caption_of", "source_of", "unit_of", "metric_note",
                              "page_number", "footer", "aligned", "same_row", "same_column"):
            ends = {k: indices.get(r.get(k), "page" if r.get(k) == "page" else None) for k in ("from", "to")}
            if None not in ends.values():
                explicit.append(dict(kind=r["kind"], **ends))
    if personal:
        slots = {s["slot"]: s for s in asset.get("slots", []) if isinstance(s, dict) and "slot" in s}
        for i, b in enumerate(blocks):
            if b.get("slot"):
                n = b.get("capacity", slots.get(b["slot"], {}).get("capacity"))
                budgets.append(dict(index=i, kind=wires[i]["kind"], **({"max_chars": n} if type(n) is int else {})))
    elif blocks:
        graph = dict(schema=bg.SCHEMA_V2, source_content="excluded", style=asset.get("style") or STYLE,
                     blocks=blocks, relations=asset.get("relations", []))
        if not legacy:
            graph.update({k: asset[k] for k in ("origin", "geometry_basis", "reading_order") if k in asset})
        try:
            solved = slot_solver.solve_block_slots(graph, safe_area_px=safe_area_px)
        except (ValueError, KeyError, TypeError):
            # Some pre-v2 layouts violate current overlap/props constraints. Never invent budgets.
            solved = {}
        budgets = [dict(index=indices[key], kind=wires[indices[key]]["kind"], **_budget(s))
                   for key, s in solved.items()]
    children = defaultdict(list)
    kinds = set()
    body_wires = [w for w in wires if w["kind"] != "shape"
                  and w["role_tag"] not in ("nav_strip", "nav_rail", "footer", "kicker")]
    for i, (block, wire) in enumerate(zip(blocks, wires)):
        kind, role = wire["kind"], wire["role_tag"]
        item = dict(wire, index=i)
        props = block.get("props") or {}
        count = props.get("steps") or props.get("count")
        if kind == "chart" and props.get("chart_kind") in bg.CHART_KINDS:
            item["chart_kind"] = props["chart_kind"]
        if type(count) is int and count > 1 and kind != "chart":
            item["count"] = count
        if kind not in ("group", "shape"):
            kinds.add(kind)
        if kind == "shape":
            continue
        parent = indices.get(block.get("parent"))
        is_top_banner = (
            role == "title" and wire["box"][1] < .2 and wire["box"][3] < .18
            and any(w is not wire and w["box"][1] >= wire["box"][1] + wire["box"][3] - .02 for w in body_wires)
            and not any(
                w is not wire and w["box"][1] < wire["box"][1] + wire["box"][3] - .02
                and (w["box"][0] >= wire["box"][0] + wire["box"][2] - .02
                     or wire["box"][0] >= w["box"][0] + w["box"][2] - .02)
                for w in body_wires
            )
        )
        if parent is None and (role in ("nav_strip", "nav_rail", "footer", "kicker") or is_top_banner):
            continue
        children[parent].append(item)

    def subtree(parent):
        items = children.get(parent, [])
        for item in items:
            if item["kind"] == "group" and item["index"] in children:
                item["tree"] = subtree(item["index"])
        return _tree(items, inferred)

    tree = subtree(None)
    hint = category(asset.get("intent") or asset.get("archetype_hint"))
    if hint == "unknown" and any(r["kind"] == "contrasts" for r in explicit):
        hint = "compare"
    if legacy:
        hint = LEGACY.get(asset.get("archetype"), hint)
    derived = _classify(tree, kinds, wires)
    cat = derived if hint == "unknown" else hint
    compatible = {derived}
    if "stat" in kinds:
        compatible.add("metrics")
    if cat in ("section", "cover"):
        compatible.update(("section", "cover"))
    regions = _regions(tree)
    capacity = dict(slot_count=len(budgets), slots=budgets,
                    charts=[s for s in budgets if s["kind"] == "chart"])
    if legacy:
        capacity["counts"] = {k: v for k, v in asset.get("slots", {}).items()
                              if k in ("metrics_count", "steps_count", "columns_count", "cards_count",
                                       "callout_count") and type(v) is int}
    if blocks and not personal and not budgets:
        capacity["status"] = "unavailable"
    return dict(template_category=cat, compatible_categories=sorted(compatible - {cat, "unknown"}),
                classification_basis="explicit_hint" if hint != "unknown" else "geometry_and_components",
                label=_label(cat, tree, kinds), skeleton=tree, skeleton_summary=_describe(tree),
                component_pairing=regions, components=sorted(kinds),
                pairing_summary=" · ".join(r["region"] + r["summary"] for r in regions),
                capacity=capacity,
                relations_explicit=explicit, relations_inferred=inferred, wireframe_boxes=wires,
                training_roles=ROLES.get(cat, []))


def pattern_signature(asset, combinations=()):
    kind = asset["kind"]
    rules = {}
    for key, domain in FIELDS[kind].items():
        v = asset.get("rules", {}).get(key)
        if isinstance(domain, set):
            if isinstance(v, str) and v in domain:
                rules[key] = v
        elif type(v) in (float, int) and domain[0] <= v <= domain[1]:
            rules[key] = v
    position = asset.get("rules", {}).get("caption_position")
    if kind == "figure" and position in ("above", "below", "right"):
        rules["caption_position"] = position
    combos = Counter(tuple(sorted(k for k in group if k in PATTERNS)) for group in combinations)
    history = [dict(components=list(group), pages=n) for group, n in sorted(combos.items()) if len(group) > 1]
    result = layout_signature(dict(intent=PATTERNS[kind]))
    label = NAMES[kind]
    pairing = "、".join("＋".join(NAMES[k] for k in h["components"]) + f"（{h['pages']}页）" for h in history)
    result.update(label=label, components=[kind], rules=rules, cooccurrence=history,
                  skeleton=dict(type="leaf", kind=kind), skeleton_summary=label,
                  component_pairing=[dict(region="模块", components=[kind], summary=label)],
                  pairing_summary=pairing or label)
    return result
