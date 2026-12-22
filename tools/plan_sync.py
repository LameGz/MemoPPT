"""Apply representable outline edits using page identities carried in wireframe notes."""
import json
import re
from pathlib import Path

from pptx import Presentation

from _ooxml import make_report, write_json
from deck_diff import diff_decks
from outline_plan import expand, read


def shape_texts(shapes):
    for shape in shapes:
        if shape.has_text_frame:
            yield shape.shape_id, shape.text.strip()
        elif hasattr(shape, "shapes"):
            yield from shape_texts(shape.shapes)


def inspect_draft(path):
    pages = {}
    for slide in Presentation(path).slides:
        note = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
        meta = json.loads(note.text.strip()) if note else {}
        pid = meta.get("page_id")
        if not pid or pid in pages:
            raise ValueError("draft contains a missing or duplicate page identity")
        pages[pid] = dict(shape_texts(slide.shapes))
    return pages


def _training_order(doc, order, content):
    """Retain chapter identity without requiring visible divider slides."""
    if (order[:1] != [doc["cover"]["page_id"]] or order[-1:] != [doc["closing"]["page_id"]]
            or len(order) < 3):
        return [], ["training requires the opening case, at least one lesson and the closing exercise"]
    by_page = {p["page_id"]: part for part in doc["parts"] for p in part["pages"]}
    parts, seen = [], set()
    for pid in order[1:-1]:
        part = by_page[pid]
        key = part["part_id"]
        if not parts or parts[-1]["part_id"] != key:
            if key in seen:
                return [], ["interleaved training chapters require review"]
            parts.append(dict(part, pages=[]))
            seen.add(key)
        parts[-1]["pages"].append(content[pid])
    return parts, []


def update(project, draft, edited, outline, apply=False):
    project = Path(project)
    original = Path(outline).read_bytes()
    doc = json.loads(original)
    diff = diff_decks(draft,edited)
    if diff["status"] != "passed":
        return diff
    try:
        before, after = inspect_draft(draft), inspect_draft(edited)
    except ValueError as exc:
        return make_report("plan-sync", "failed", problems=[str(exc)])
    pages = {s["page_id"]:s for s in expand(doc)}
    if list(before) != list(pages) or after.keys()-before.keys():
        return make_report("plan-sync","failed",problems=["draft does not match outline or contains new pages"])
    changes, conflicts, manual = [], [], []
    targets = {p["page_id"]:(p,"claim") for p in [doc["cover"],doc["closing"]]}
    parts = {f"section-{p['part_id']}":p for p in doc["parts"]}
    if "training" not in doc:
        targets.update({pid:(part,"part_claim") for pid,part in parts.items()})
    content = {s["page_id"]:s for part in doc["parts"] for s in part["pages"]}
    targets.update({pid:(p,"claim") for pid,p in content.items()})
    for pid, shapes in before.items():
        matches = [key for key,text in shapes.items() if text == pages[pid]["claim"]]
        if len(matches) != 1:
            return make_report("plan-sync","failed",problems=[f"{pid}: ambiguous or stale draft title"])
        if pid not in after:
            changes.append(dict(kind="slide_deleted",page_id=pid))
            continue
        for key, old in shapes.items():
            new = after[pid].get(key, "")
            if new == old:
                continue
            if re.findall(r"[-+]?\d+(?:[.,]\d+)*", old) != re.findall(r"[-+]?\d+(?:[.,]\d+)*", new):
                conflicts.append(dict(kind="fact_conflict",page_id=pid,before=old,after=new))
            elif key == matches[0] and new and pid in targets:
                target, field = targets[pid]
                target[field] = new
                changes.append(dict(kind="title_edited",page_id=pid,before=old,after=new))
    order = list(after)
    if order != list(before) and "training" in doc:
        changes.append(dict(kind="page_order",order=order))
        new_parts, manual = _training_order(doc, order, content)
        if not manual:
            doc["parts"] = new_parts
    elif order != list(before):
        changes.append(dict(kind="page_order",order=order))
        if order[:2] != [doc["cover"]["page_id"],"agenda"] or order[-1:] != [doc["closing"]["page_id"]]:
            manual.append("cover, agenda and closing must remain in structural positions")
        new_parts = []
        for pid in order[2:-1]:
            if pid in parts:
                new_parts.append(dict(parts[pid], pages=[]))
            elif pid in content and new_parts:
                new_parts[-1]["pages"].append(content[pid])
            else:
                manual.append(f"{pid}: missing chapter divider")
        if not new_parts or any(not part["pages"] for part in new_parts):
            manual.append("empty chapter")
        if not manual:
            doc["parts"] = new_parts
    patch = dict(changes=changes,fact_conflicts=conflicts,manual_review=manual,
                 generated_sha256=diff["metrics"]["generated_sha256"],edited_sha256=diff["metrics"]["finalized_sha256"])
    write_json(project/"outline.patch.json",patch)
    applied = apply and not manual and doc != json.loads(original)
    if applied:
        target = Path(outline)
        if target.read_bytes() != original:
            return make_report("plan-sync", "failed", problems=["outline changed during sync"])
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=target.parent, delete=False) as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        Path(f.name).replace(target)
        lock_path = project/"plan_lock.json"
        if lock_path.exists():
            lock = read(lock_path)
            lock["invalidated"] = True
            write_json(lock_path,lock)
    return make_report("plan-sync","failed" if manual and apply else "passed",problems=manual if apply else [],
                       warnings=conflicts,metrics=dict(applied=bool(applied),patch=str(project/"outline.patch.json")))
