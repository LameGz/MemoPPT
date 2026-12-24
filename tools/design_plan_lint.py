"""Content-free checks against the actual HTML extraction, in delivery order."""
from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath
import re

from layout_signature import CATEGORIES

SCHEMA = "memoppt.design-plan-lint/1"
BLOCKING_FINDINGS = {
    "page_alignment", "invalid_required_components", "missing_chart", "missing_table",
    "missing_media", "original_media_unverified",
}
NATIVE = {"chart", "table", "media"}
KINDS = NATIVE | {"text", "stat", "flow", "free_svg", "icon"}
ALIASES = dict(image="media", picture="media", diagram="free_svg", svg="free_svg",
               metric="stat", metrics="stat", kpi="stat", value="stat", process="flow", step="flow",
               title="text", note="text", bullets="text", prose="text")
SELECTIONS = ("reuse", "adapt", "synthesize")
VERIFIED = ("visual_verified", "transfer_verified", "blueprint_trial_passed")


def pairing_key(category, components):
    """Stable across templates and independent of plan or source labels."""
    kinds = {ALIASES.get(k, k) for k in components} & KINDS
    return (category if category in CATEGORIES else "unknown") + ":" + "+".join(sorted(kinds))


def entry_token(value):
    if isinstance(value, str) and re.fullmatch(
        r"builtin:[a-z_]{1,48}|archetype:arc_[a-f0-9]{8,64}|personal_layout:layout_[a-f0-9]{8,64}"
        r"|html_template:tpl_[a-z_]{1,8}_[a-z_]{1,8}_[a-f0-9]{8}"
        r"|(?:archetype|personal_layout|html_template):(?:snapshot)?\d+", value):
        return value
    return None


def _summary(option):
    category = option.get("template_category")
    category = category if category in CATEGORIES else "unknown"
    return dict(entry_id=entry_token(option.get("entry_id")), template_category=category,
                pairing_key=pairing_key(category, option.get("components", [])))


def _elements(nodes):
    for node in nodes:
        if node.get("hidden") or node.get("visible") is False:
            continue
        box = node.get("bbox") or {}
        if box and (box.get("w", 1) <= 0 or box.get("h", 1) <= 0):
            continue
        yield node
        yield from _elements(node.get("children", []))


def _measure(slide, bounds):
    kinds, images = set(), []
    outside = False
    for el in _elements(slide.get("elements", [])):
        kind = el.get("kind")
        role = el.get("role")
        if role in ("background", "decoration", "footer", "nav_strip", "nav_rail"):
            continue
        kind = ALIASES.get(kind, kind)
        if kind not in KINDS:
            continue
        if kind == "chart" and any(k in el and not el[k] for k in ("categories", "series")):
            continue
        if kind == "table" and "rows" in el and not el["rows"]:
            continue
        if kind == "text" and "text" in el and not str(el["text"] or "").strip():
            continue
        if kind == "media":
            if el.get("is_svg_icon") or role == "icon":
                kinds.add("icon")
                continue
            images.append(el)
        kinds.add(kind)
        # A role or block tag on a text box can never stand in for a native object.
        if kind in ("text", "free_svg"):
            for tag in (role, el.get("block_kind")):
                feature = ALIASES.get(tag, tag)
                if feature in ("stat", "flow", "icon"):
                    kinds.add(feature)
            if kind == "text" and re.search(r"[→⇒➜]", el.get("text") or ""):
                kinds.add("flow")
        box = el.get("bbox")
        if bounds and box:
            l, t, r, b = bounds
            x, y = box["x"], box["y"]
            outside |= x < l or y < t or x + box["w"] > r or y + box["h"] > b
    return kinds, images, outside


def _filename(value):
    return PurePosixPath(str(value or "").replace("\\", "/")).name


def _align(plans, slides):
    ids = {p["page_id"]: i for i, p in enumerate(plans)}
    if not ids or len(ids) != len(plans):
        raise ValueError("invalid_design_pages")
    sources = {_filename(p["source_html"]): i for i, p in enumerate(plans) if p.get("source_html")}
    indices = []
    for i, slide in enumerate(slides):
        name = _filename(slide.get("source_html"))
        stem = PurePosixPath(name).stem
        if slide.get("page_id"):
            idx = ids.get(slide["page_id"])
        else:
            idx = sources.get(name, ids.get(stem, ids.get(re.sub(r"^\d+__", "", stem), i)))
        indices.append(idx if idx is not None and idx < len(plans) else None)
    counts = Counter(indices)
    for idx, slide in zip(indices, slides):
        yield (plans[idx] if idx is not None else {}), slide, idx is None or counts[idx] > 1
    for idx, p in enumerate(plans):
        if idx not in counts:
            yield p, {}, True


def lint_design_plan(design_plan, scene):
    area = design_plan.get("deck_style", {}).get("safe_area_px")
    viewport = scene.get("viewport", {})
    bounds = (
        area.get("left", area.get("l", 0)),
        area.get("top", area.get("t", 0)),
        viewport.get("width", 1280) - area.get("right", area.get("r", 0)),
        viewport.get("height", 720) - area.get("bottom", area.get("b", 0)),
    ) if area else None
    pages = []
    for i, (plan, slide, misaligned) in enumerate(_align(design_plan["pages"], scene["slides"]), 1):
        findings = []
        suggested = _summary(plan)
        override = slide.get("catalog_entry")
        choice = plan
        if override == "custom_html":
            choice = dict(plan, entry_id=None, selection="synthesize", verification="unverified")
        elif override and override != plan.get("entry_id"):
            choice = next((p for p in plan.get("alternatives", []) if p.get("entry_id") == override), None)
            if choice is None:
                choice = dict(plan, entry_id=override, selection="adapt", verification="unverified")
                findings.append("unknown_catalog_entry")
        selected = _summary(choice)
        selection = choice.get("selection")
        selected["selection"] = selection if selection in SELECTIONS else "adapt"
        if choice.get("verification") in VERIFIED:
            selected["verification"] = choice["verification"]
        if misaligned:
            findings.append("page_alignment")
        kinds, images, outside = _measure(slide, bounds)
        required = {ALIASES.get(k, k) for k in choice.get("components", [])}
        required |= {ALIASES.get(k, k) for k in plan.get("components", [])} & NATIVE
        if plan.get("allow_ai_generation") is False:
            required.add("media")
        if not required or required - KINDS:
            findings.append("invalid_required_components")
        for k in sorted((required & KINDS) - kinds):
            findings.append("missing_" + k)
        count = plan.get("capacity_brief", {}).get("actual", {}).get("media", 0)
        if "media" in required and images and len(images) < count:
            findings.append("missing_media")
        if plan.get("allow_ai_generation") is False and images:
            originals = [el for el in images if el.get("original_verified") is True
                         or (el.get("source") == "supplied" and el.get("original_verified") is not False)]
            if len(originals) < max(count, 1):
                findings.append("original_media_unverified")
        verified = not findings
        if outside:
            findings.append("outside_safe_area")
        # Decorative SVGs are flexible and should not fragment composition history.
        core = kinds - ({"free_svg", "icon"} - required)
        status = "deviated" if not verified else (
            "adapted" if outside or choice is not plan or core != required else "matched")
        pid = plan.get("page_id")
        origin = plan.get("origin")
        pages.append(dict(page_id=pid if isinstance(pid, str) and re.fullmatch(r"[\w.-]{1,80}", pid) else f"p{i:02d}",
                          planned_entry_id=suggested["entry_id"],
                          planned_origin=origin if origin in ("learned", "builtin", "synthesized") else None,
                          planned_selection=plan.get("selection") if plan.get("selection") in SELECTIONS else None,
                          suggested=suggested, selected=selected, realized_components=sorted(kinds),
                          realized_pairing_key=pairing_key(selected["template_category"], core),
                          status=status, verified=verified, findings=findings,
                          blocking_findings=[f for f in findings if f in BLOCKING_FINDINGS],
                          advisory_findings=[f for f in findings if f not in BLOCKING_FINDINGS]))
    failed = sum(not p["verified"] for p in pages)
    blocking = sum(bool(p["blocking_findings"]) for p in pages)
    advisory = sum(bool(p["advisory_findings"]) for p in pages)
    return dict(schema=SCHEMA, status="failed" if failed else "passed", pages=pages,
                blocking_status="failed" if blocking else "passed",
                metrics=dict(pages=len(pages), verified=len(pages)-failed, deviated=failed,
                             blocking_pages=blocking, advisory_pages=advisory))


def lineage(evidence):
    realized = dict(components=evidence["realized_components"], pairing_key=evidence["realized_pairing_key"],
                    **{k: evidence[k] for k in ("status", "verified", "findings")})
    return dict(suggested=evidence["suggested"], selected=evidence["selected"], realized=realized)


def voting_archetype(row):
    selected = row.get("selected") or {}
    entry = entry_token(selected.get("entry_id"))
    if (entry and entry.startswith("archetype:arc_") and selected.get("verification") in VERIFIED
            and row["realized"].get("verified") is True and selected.get("selection") in ("reuse", "adapt")):
        return entry.split(":")[1]
    return None
