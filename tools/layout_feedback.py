"""Write one structural outcome per verified delivery page, without archiving slides."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import BadZipFile, ZipFile

if __package__:
    from ._ooxml import P, safe_read_xml
    from .element_diff import compare_slides
    from .element_inventory import inventory_pptx
else:
    from _ooxml import P, safe_read_xml
    from element_diff import compare_slides
    from element_inventory import inventory_pptx


def _read(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        raise ValueError("feedback input unavailable") from None


def _page_ids(data):
    """Use presentation slide IDs, not slide numbers or ZIP part filenames."""
    with ZipFile(BytesIO(data)) as archive:
        root, error = safe_read_xml(archive, "ppt/presentation.xml")
        if error or root is None:
            raise ValueError("invalid presentation")
        ids = [node.get("id") for node in root.findall(f".//{{{P}}}sldId")]
    counts = Counter(ids)
    return {index: sid for index, sid in enumerate(ids, 1)
            if sid and sid.isdecimal() and counts[sid] == 1}


def _trusted_pair(old, new):
    # Different decks can share slide IDs. Also require identifiable shapes in
    # common. Do not infer deletion or rejection from partial/ambiguous matches.
    def anchors(slide):
        if any(w["code"] in {"duplicate_id", "incomplete_transform"} for w in slide["warnings"]):
            return {}
        return {(n["source_id"], n["name"], n["kind"]): n for n in slide["nodes"]
                if n.get("source_id") and n.get("name") and n.get("box")}
    a, b = anchors(old), anchors(new)
    if not a or not b or old.get("hidden") != new.get("hidden"):
        return False
    common = a.keys() & b.keys()
    if len(common) < min(2, len(a), len(b)) or 2 * len(common) < max(len(a), len(b)):
        return False
    # Newly generated factory names and IDs often repeat across unrelated files.
    # Verify at least one surviving position or nonempty piece of content locally.
    return any(a[k]["box"] == b[k]["box"] or
               (a[k]["text"] and a[k]["text"] == b[k]["text"]) for k in common)


def _paired_slides(original, edited, eligible, identical):
    originals = _page_ids(original)
    finals = {sid: i for i, sid in _page_ids(edited).items()}
    pairs = {i: finals[originals[i]] for i in eligible if originals.get(i) in finals}
    if not pairs:
        return
    before = inventory_pptx(BytesIO(original), list(pairs))
    after = before if identical else inventory_pptx(BytesIO(edited), list(pairs.values()))
    targets = {slide["page"]: slide for slide in after["slides"]}
    pt_scale = float((before.get("canvas") or {}).get("width_emu") or 12192000) / 12192000.0
    for slide in before["slides"]:
        page = slide["page"]
        final = targets[pairs[page]]
        changed = before["canvas"]["height"] != after["canvas"]["height"]
        yield page, slide, final, changed, pt_scale


def emit_edit_events(generated, final, *, edit_map=None, delivery_group_id=None, scope_id="global"):
    from edit_events import diff_pptx_edits
    return diff_pptx_edits(generated, final, edit_map=edit_map,
                           delivery_group_id=delivery_group_id, scope_id=scope_id)


def record_feedback(db: Path, generated, final, slot_map=None, sha256: str = "", confirmed: bool = False,
                    accepted_as_is: bool = False, *, emit_only: bool = False, edit_map=None,
                    delivery_group_id=None, scope_id="global") -> dict:
    """Emit stateless events or validate the legacy submission before recording."""
    if emit_only:
        return emit_edit_events(generated, final, edit_map=edit_map if edit_map is not None else slot_map,
                                delivery_group_id=delivery_group_id, scope_id=scope_id)
    if confirmed is not True:
        raise ValueError("confirmation required")
    slots = slot_map if isinstance(slot_map, dict) else json.loads(_read(slot_map))
    if not isinstance(slots, dict) or not isinstance(slots.get("slides"), list):
        raise ValueError("invalid slot map")
    original = _read(generated)
    delivery = hashlib.sha256(original).hexdigest()
    if slots.get("output_sha256") != delivery:
        raise ValueError("slot map does not match generated PPTX")
    edited = _read(final)
    digest = hashlib.sha256(edited).hexdigest()
    if not isinstance(sha256, str) or sha256.lower() != digest:
        raise ValueError("final SHA-256 mismatch")
    identical = digest == delivery
    if identical and accepted_as_is is not True:
        raise ValueError("identical final requires explicit acceptance")
    if not Path(db).is_file():
        raise ValueError("personal library unavailable")

    rows = slots["slides"]
    if not all(isinstance(row, dict) and type(row.get("page_num")) is int for row in rows):
        raise ValueError("invalid page in slot map")
    counts = Counter(row["page_num"] for row in rows)
    rows = [r for r in rows if "realized" not in r or r["realized"].get("verified") is True]
    from pattern_store import check_profile
    for profile in {r.get("profile") for r in rows if r.get("lineage") in ("filled","composed")}:
        check_profile(db,profile)
    metrics = dict(delivery=delivery, recorded=0, adopted=0, adjusted=0, replaced=0, duplicates=0,
                   skipped=len(rows), modules=[])
    with closing(sqlite3.connect(db)) as conn:
        import pattern_feedback
        active = set()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_layouts'").fetchone():
            active = {row[0] for row in conn.execute("SELECT layout_id FROM personal_layouts WHERE active=1")}
        eligible = {row["page_num"]: row["template_id"] for row in rows
                    if counts[row["page_num"]] == 1 and row.get("lineage") == "filled"
                    and isinstance(row.get("template_id"), str) and row["template_id"] in active}
        composed = {row["page_num"]:row for row in rows
                    if counts[row["page_num"]] == 1 and row.get("lineage")=="composed"}
        patterns = pattern_feedback.active_patterns(conn) if composed else {}
        if not eligible and not (patterns and composed):
            return metrics
        # Parse the exact verified bytes, and only the selected delivery pages.
        outcomes, modules = [], []
        preview = slots.get("engine") == "html-preview"
        if preview:
            if not identical or accepted_as_is is not True:
                raise ValueError("HTML feedback requires an unchanged, explicitly accepted delivery")
            from portable_preview import accepted_pages
            outcomes, modules, used = accepted_pages(original,rows,active,patterns)
            metrics["skipped"] -= used
        try:
            pairs = () if preview else _paired_slides(original, edited, eligible.keys() | composed.keys(), identical)
            for page, slide, end, changed, pt_scale in pairs:
                if page in composed:
                    decisions = pattern_feedback.evaluate(composed[page],slide,end,changed,patterns,pt_scale=pt_scale)
                    if decisions:
                        modules.extend(decisions)
                        metrics["skipped"] -= 1
                elif identical or _trusted_pair(slide,end):
                    changed = changed or (not identical and compare_slides(slide,end)["layout_changed"])
                    outcomes.append((page, "replaced" if changed else "adopted"))
        except (ValueError, BadZipFile, KeyError, OSError):
            raise ValueError("invalid feedback presentation") from None
        with conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS delivery_context("
                "delivery TEXT PRIMARY KEY, delivery_group_id TEXT NOT NULL, "
                "genre TEXT, confirmed INTEGER NOT NULL DEFAULT 1)"
            )
            group_id = str(slots.get("delivery_group_id") or delivery)
            slot_genre = str(slots.get("genre") or "").strip() or None
            conn.execute(
                "INSERT OR IGNORE INTO delivery_context(delivery,delivery_group_id,genre,confirmed) VALUES(?,?,?,1)",
                (delivery, group_id, slot_genre),
            )
            pattern_feedback.record(conn,delivery,modules,metrics)
            for page, outcome in outcomes:
                added = conn.execute(
                    "INSERT INTO personal_outcomes(delivery,page,layout_id,outcome) "
                    "SELECT ?,?,layout_id,? FROM personal_layouts WHERE layout_id=? AND active=1 "
                    "ON CONFLICT(delivery,page) DO NOTHING",
                    (delivery, page, outcome, eligible[page]),
                ).rowcount
                metrics["skipped"] -= 1
                if added:
                    metrics["recorded"] += 1
                    metrics[outcome] += 1
                else:
                    metrics["duplicates"] += 1
    return metrics
