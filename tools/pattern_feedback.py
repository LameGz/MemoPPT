"""Attribute edits to the exact native shapes emitted for each pattern.

Names are generated from the composition nonce, module position and immutable
design ID. A copied template tag alone is never evidence of a delivered module.
"""

from __future__ import annotations

from collections import Counter
import json
import re

from element_diff import compare_slides
from pattern_render import prefix
from pattern_store import has_patterns, validated


def _field(kind, suffix):
    if kind == "figure":
        return {
            "caption": "caption_pt",
            "credit": "credit_pt",
            "image": "image",
            "aside_heading": "aside_heading",
            "aside_body": "aside_body",
        }.get(suffix)
    if kind == "takeaway":
        return {"text": "text_pt", "mark": "decoration", "surface": "decoration"}.get(suffix)
    if kind == "metrics":
        if re.fullmatch(r"band|rule|sep\d+", suffix):
            return "decoration"
        group = re.fullmatch(r"(value|label|note)\d+", suffix)
    elif kind == "comparison":
        if re.fullmatch(r"rule\d+", suffix):
            return "decoration"
        group = re.fullmatch(r"(heading|body)\d+", suffix)
    else:
        return None
    return group[1] + "_pt" if group else None


def verified_parts(row, slide):
    """Verify roles and the complete set of exported names before accepting the map."""
    key = row.get("template_id")
    parts = row.get("modules")
    if (
        not isinstance(key, str)
        or not re.fullmatch(r"mix_[a-f0-9]{24}", key)
        or not isinstance(parts, list)
        or not parts
        or row.get("page_num") != slide["page"]
    ):
        return []
    stem = f"s{slide['page']:02d}/"
    native = Counter(n["name"][len(stem) :] for n in slide["nodes"] if n["name"].startswith(stem + "mp_"))
    expected = Counter()
    for i, part in enumerate(parts):
        if not isinstance(part, dict):
            return []
        pid = part.get("pattern_id")
        objects = part.get("objects")
        if (
            not isinstance(pid, str)
            or not re.fullmatch(r"pat_[a-f0-9]{64}", pid)
            or type(part.get("index")) is not int
            or part["index"] != i
            or not isinstance(objects, dict)
            or not objects
        ):
            return []
        start = prefix(key[4:], i, pid)
        for name, role in objects.items():
            if (
                not isinstance(name, str)
                or not name.startswith(start)
                or not role
                or _field(part.get("kind"), name[len(start) :]) != role
            ):
                return []
            expected[name] += 1
    return parts if native == expected and all(v == 1 for v in native.values()) else []


def active_patterns(conn):
    if not has_patterns(conn):
        return {}
    found = {}
    for key, spec in conn.execute("SELECT id,spec FROM design_patterns WHERE active=1"):
        item = validated(json.loads(spec))
        if key != item["pattern_id"]:
            raise ValueError("pattern_index_mismatch")
        found[key] = item
    return found


def _edge_gap(prev, cur, position="below"):
    if position == "right":
        return cur["box"][0] - (prev["box"][0] + prev["box"][2])
    if position == "above":
        prev, cur = cur, prev
    return cur["box"][1] - (prev["box"][1] + prev["box"][3])


def _gaps(rules, pairs):
    """Measure facing edges for the caption and its vertically stacked credit."""
    position = rules.get("caption_position", "below")
    for field, prev, cur in (
        ("caption_gap", "image", "caption_pt"),
        ("credit_gap", "caption_pt", "credit_pt"),
    ):
        if prev in pairs and cur in pairs:
            old_prev, new_prev = pairs[prev]
            old_cur, new_cur = pairs[cur]
            direction = "below" if field == "credit_gap" and position == "right" else position
            shift = _edge_gap(new_prev, new_cur, direction) - _edge_gap(old_prev, old_cur, direction)
            if abs(shift) > 0.05:
                yield dict(field=field, before=rules[field], after=round(rules[field] + shift, 2))


def _value_unit_pts(runs):
    """Extract (numeric_pt, unit_pt) robustly even when PowerPoint splits numeric runs."""
    items = [(str(r.get("text") or ""), r.get("pt")) for r in (runs or []) if str(r.get("text") or "").strip()]
    if not items:
        return None, None
    val_pts = []
    unit_pts = []
    for txt, pt in items:
        if any(ch.isdigit() for ch in txt):
            if pt:
                val_pts.append(pt)
        elif pt:
            unit_pts.append(pt)
    if not val_pts and items[0][1]:
        val_pts.append(items[0][1])
    vpt = val_pts[0] if len(set(val_pts)) == 1 else None
    upt = unit_pts[-1] if unit_pts and len(set(unit_pts)) == 1 else None
    return vpt, upt


def _evaluate(part, pattern, objects, by_name, by_id, resized, pt_scale=1.0):
    adjusted = False
    replaced = resized
    changes = []
    pairs = {}
    scale = pt_scale if pt_scale and pt_scale > 0 else 1.0
    for name, role in part["objects"].items():
        old = objects[name]
        new = by_name.get(old["name"])
        if not new:
            # A renamed object with the same ID is not proof of deletion.
            if old["source_id"] in by_id:
                return None
            if role == "decoration":
                adjusted = True
            else:
                replaced = True
            continue
        if old["source_id"] != new["source_id"] or not new.get("box") or not old.get("box"):
            return None
        pairs[role] = (old, new)
        raw_changes = compare_slides({"nodes": [old]}, {"nodes": [new]})["changes"]
        if role == "value_pt" and len(old.get("runs") or []) != len(new.get("runs") or []):
            old_v, old_u = _value_unit_pts(old.get("runs"))
            new_v, new_u = _value_unit_pts(new.get("runs"))
            if old_v and new_v and abs(old_v - new_v) > 0.05:
                changes.append(dict(field="value_pt", before=round(old_v / scale, 2), after=round(new_v / scale, 2)))
                adjusted = True
            if old_u and new_u and abs(old_u - new_u) > 0.05 and "unit_pt" in pattern["rules"]:
                changes.append(dict(field="unit_pt", before=round(old_u / scale, 2), after=round(new_u / scale, 2)))
                adjusted = True
            for d in raw_changes:
                if d["category"] == "content" or d["kind"] == "run_font_size_changed":
                    continue
                if d["kind"] in ("shape_type_changed", "transform_changed", "parent_changed"):
                    replaced = True
                else:
                    adjusted = True
            continue
        for d in raw_changes:
            if d["category"] == "content":
                continue
            if d["kind"] in ("shape_type_changed", "transform_changed", "parent_changed"):
                replaced = True
            elif d["kind"] == "run_font_size_changed":
                field = "unit_pt" if role == "value_pt" and d["run_index"] == 1 else role
                a, b = d["from_pt"], d["to_pt"]
                if a and b and field in pattern["rules"]:
                    changes.append(dict(field=field, before=round(a / scale, 2), after=round(b / scale, 2)))
                adjusted = True
            else:
                adjusted = True
    if part["kind"] == "figure" and not replaced:
        gap_changes = list(_gaps(pattern["rules"], pairs))
        changes.extend(gap_changes)
        if gap_changes:
            adjusted = True
    if replaced:
        return "replaced", []
    unique = []
    for change in changes:
        if change not in unique:
            unique.append(change)
    return ("adjusted" if adjusted else "adopted"), unique


def evaluate(row, before, after, resized, patterns, pt_scale=1.0):
    if before.get("hidden") != after.get("hidden") or any(
        w["code"] in {"duplicate_id", "incomplete_transform"}
        for slide in (before, after)
        for w in slide["warnings"]
    ):
        return []
    parts = verified_parts(row, before)
    if not parts:
        return []
    stem = f"s{before['page']:02d}/"
    objects = {n["name"][len(stem) :]: n for n in before["nodes"] if n["name"].startswith(stem + "mp_")}
    by_id = {n["source_id"]: n for n in after["nodes"]}
    by_name = {n["name"]: n for n in after["nodes"] if n["name"].startswith(stem + "mp_")}
    if len(by_name) != sum(n["name"].startswith(stem + "mp_") for n in after["nodes"]):
        return []
    # One surviving nonce-bound anchor can identify the page even after a
    # large module is removed. With no anchors, leave all outcomes unknown.
    if not any(
        o["name"] in by_name
        and o["source_id"] == by_name[o["name"]]["source_id"]
        and o["kind"] == by_name[o["name"]]["kind"]
        for o in objects.values()
    ):
        return []
    results = []
    for part in parts:
        pattern = patterns.get(part["pattern_id"])
        if not pattern or pattern["kind"] != part["kind"]:
            continue
        status = _evaluate(part, pattern, objects, by_name, by_id, resized, pt_scale=pt_scale)
        if status:
            results.append(
                dict(
                    page=before["page"],
                    index=part["index"],
                    kind=part["kind"],
                    pattern_id=part["pattern_id"],
                    outcome=status[0],
                    changes=status[1],
                )
            )
    return results


def record(conn, delivery, items, metrics):
    for item in items:
        added = conn.execute(
            """
            INSERT INTO design_outcomes(delivery,page,module,id,outcome,changes)
            SELECT ?,?,?,id,?,? FROM design_patterns WHERE id=? AND active=1
            ON CONFLICT(delivery,page,module) DO NOTHING""",
            (
                delivery,
                item["page"],
                item["index"],
                item["outcome"],
                json.dumps(item["changes"], sort_keys=True),
                item["pattern_id"],
            ),
        ).rowcount
        if added:
            metrics["recorded"] += 1
            metrics[item["outcome"]] += 1
            metrics["modules"].append(item)
        else:
            metrics["duplicates"] += 1
