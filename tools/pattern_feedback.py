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


def _displacement(old, new):
    return new["box"][1] - old["box"][1]


def _gaps(rules, pairs):
    """Measure relative movements, ignoring the native exporter's font insets."""
    for field, prev, cur in (
        ("caption_gap", "image", "caption_pt"),
        ("credit_gap", "caption_pt", "credit_pt"),
    ):
        if prev in pairs and cur in pairs:
            shift = _displacement(*pairs[cur]) - _displacement(*pairs[prev])
            if abs(shift) > 0.05:
                yield dict(field=field, before=rules[field], after=round(rules[field] + shift, 2))


def _evaluate(part, pattern, objects, by_name, by_id, resized):
    adjusted = False
    replaced = resized
    changes = []
    pairs = {}
    for name, role in part["objects"].items():
        old = objects[name]
        new = by_name.get(old["name"])
        if not new:
            # A renamed object with the same ID is not proof of deletion.
            if old["source_id"] in by_id:
                return None
            replaced = True
            continue
        if old["source_id"] != new["source_id"] or not new.get("box") or not old.get("box"):
            return None
        pairs[role] = (old, new)
        for d in compare_slides({"nodes": [old]}, {"nodes": [new]})["changes"]:
            if d["category"] == "content":
                continue
            if d["kind"] in ("shape_type_changed", "transform_changed", "parent_changed"):
                replaced = True
            elif d["kind"] == "run_font_size_changed":
                field = "unit_pt" if role == "value_pt" and d["run_index"] == 1 else role
                a, b = d["from_pt"], d["to_pt"]
                if a and b and field in pattern["rules"]:
                    changes.append(dict(field=field, before=a, after=b))
                adjusted = True
            else:
                adjusted = True
    if part["kind"] == "figure" and not replaced:
        changes.extend(_gaps(pattern["rules"], pairs))
    if replaced:
        return "replaced", []
    unique = []
    for change in changes:
        if change not in unique:
            unique.append(change)
    return ("adjusted" if adjusted else "adopted"), unique


def evaluate(row, before, after, resized, patterns):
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
        status = _evaluate(part, pattern, objects, by_name, by_id, resized)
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
