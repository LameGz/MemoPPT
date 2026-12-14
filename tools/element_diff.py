"""Compare two corresponding inventory slides without retaining either slide's text.

For edits within the same deck, shape IDs survive page reordering. Run positions
are zero-based structural indices, not semantic matches. A style or content
edit by itself does not reject a reusable layout.
"""
from __future__ import annotations

from itertools import zip_longest
import math


# Rounding during OOXML import/export can perturb a sub-pixel position.
_EPS = 0.05
_STYLE = ("bold", "italic", "underline", "strike", "font", "color", "spacing", "baseline")


def _key(node):
    """The inventory's source ID is slide-local and does not contain the page prefix."""
    return str(node.get("source_id") or node["id"])


def _run_changes(a, b):
    content_found = False
    for index, (old, new) in enumerate(zip_longest(a.get("runs") or [], b.get("runs") or [])):
        if old is None or new is None:
            yield dict(category="content", kind="run_added" if old is None else "run_deleted", run_index=index)
            content_found = True
            continue
        if old.get("text") != new.get("text"):
            yield dict(category="content", kind="text_edited", run_index=index)
            content_found = True
        if old.get("pt") != new.get("pt"):
            yield dict(category="style", kind="run_font_size_changed", run_index=index,
                       from_pt=old.get("pt"), to_pt=new.get("pt"))
        # A source font name or colour token might contain arbitrary document data.
        fields = [field for field in _STYLE if old.get(field) != new.get(field)]
        if fields:
            yield dict(category="style", kind="run_style_changed", run_index=index, fields=fields)
    if not content_found and a.get("text") != b.get("text"):
        yield dict(category="content", kind="text_edited")


def _delta(a, b):
    old, new = a.get("box"), b.get("box")
    if not old or not new or len(old) != 4 or len(new) != 4:
        return None
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (*old, *new)):
        return None
    return tuple(round(y - x, 5) for x, y in zip(old, new))


def _different(*values):
    return any(abs(v) > _EPS for v in values)


def compare_slides(before: dict, after: dict) -> dict:
    """Return object-level deltas. Inputs must describe versions of the same slide."""
    old = {_key(n): n for n in before["nodes"]}
    new = {_key(n): n for n in after["nodes"]}
    old_ids = {n["id"]: key for key, n in old.items()}
    new_ids = {n["id"]: key for key, n in new.items()}
    deltas = {key: _delta(old[key], new[key]) for key in old.keys() & new.keys()}
    changes = []

    for key, a in old.items():
        b = new.get(key)
        if b is None:
            changes.append(dict(id=a["id"], category="layout", kind="shape_deleted"))
            continue
        obj_id = b["id"]
        if a["kind"] != b["kind"] and {a["kind"], b["kind"]} != {"shape", "text"}:
            changes.append(dict(id=obj_id, category="layout", kind="shape_type_changed"))
        old_parent = old_ids.get(a.get("parent"), a.get("parent"))
        new_parent = new_ids.get(b.get("parent"), b.get("parent"))
        if old_parent != new_parent:
            changes.append(dict(id=obj_id, category="layout", kind="parent_changed"))
        delta = deltas[key]
        if delta is not None:
            dx, dy, dw, dh = delta
            if _different(dw, dh):
                changes.append(dict(id=obj_id, category="layout", kind="shape_resized", dw=dw, dh=dh))
            # A group's children already have its movement in their page coordinates.
            # Compare with the immediate parent's full displacement, even in nested groups.
            parent_delta = deltas.get(old_parent) if new_parent == old_parent else None
            if parent_delta and not _different(*parent_delta[2:]):
                dx, dy = round(dx - parent_delta[0], 5), round(dy - parent_delta[1], 5)
            if _different(dx, dy):
                kind = "group_moved" if b["kind"] == "group" else "shape_moved"
                changes.append(dict(id=obj_id, category="layout", kind=kind, dx=dx, dy=dy))
        transform = [field for field in ("rotation", "flip_h", "flip_v", "hidden")
                     if a.get(field) != b.get(field)]
        if transform:
            changes.append(dict(id=obj_id, category="layout", kind="transform_changed", fields=transform))
        old_algn = [p.get("attributes", {}).get("algn") for p in (a.get("paragraphs") or [])]
        new_algn = [p.get("attributes", {}).get("algn") for p in (b.get("paragraphs") or [])]
        if old_algn != new_algn:
            changes.append(dict(id=obj_id, category="style", kind="paragraph_align_changed"))
        changes.extend(dict(id=obj_id, **detail) for detail in _run_changes(a, b))

    for key, node in new.items():
        if key not in old:
            changes.append(dict(id=node["id"], category="layout", kind="shape_added"))
    return dict(layout_changed=any(c["category"] == "layout" for c in changes), changes=changes)
