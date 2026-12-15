"""Compile compatible personal designs with new, project-local content."""

from __future__ import annotations

from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import secrets

from _ooxml import write_json
from _taxonomy import normalize_intent
from html_fact_inject import _normalize_facts
from pattern_render import assemble
from pattern_store import read_patterns, check_profile
from template_fill import fit_contents, measurement_page

_FIELDS = {
    "metrics": {"items", "axis"},
    "figure": {"caption", "credit", "aside", "entity_id", "asset_id"},
    "comparison": {"items"},
    "takeaway": {"text"},
}
_COMMON = {"kind", "pattern_id"}


def _read(file):
    return json.loads(Path(file).read_bytes())


def _check(request):
    if not isinstance(request, dict) or request.keys() != {"page_id", "intent", "title", "modules"}:
        raise ValueError("invalid_composition_fields")
    if not isinstance(request["page_id"], str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,80}", request["page_id"]
    ):
        raise ValueError("invalid_page_id")
    request["intent"] = normalize_intent(request["intent"], strict=True)
    modules = request["modules"]
    if not isinstance(modules, list) or not modules:
        raise ValueError("missing_modules")
    seen = set()
    for m in modules:
        kind = m.get("kind") if isinstance(m, dict) else None
        if not isinstance(kind, str) or kind not in _FIELDS or set(m) - _COMMON - _FIELDS[kind]:
            raise ValueError("invalid_module_fields")
        if kind in seen:
            raise ValueError("repeated_module_kind")
        seen.add(kind)
        for field in ("pattern_id", "asset_id", "entity_id"):
            if field in m and (
                not isinstance(m[field], str) or not m[field].strip() or len(m[field]) > 256
            ):
                raise ValueError("invalid_" + field)
        if kind == "figure" and not (m.get("asset_id") or m.get("entity_id")):
            raise ValueError("image_identity_required")
        if kind in ("metrics", "comparison") and not isinstance(m.get("items"), list):
            raise ValueError("missing_items")
        if "axis" in m and m["axis"] not in ("row", "column"):
            raise ValueError("invalid_axis")


def _matches(pattern, data):
    kind, r = pattern["kind"], pattern["rules"]
    if data["kind"] != kind or data.get("pattern_id", pattern["pattern_id"]) != pattern["pattern_id"]:
        return False
    if "count" in r and r["count"] != len(data["items"]):
        return False
    if kind == "metrics":
        return data.get("axis", r["axis"]) == r["axis"] and all(
            isinstance(i, dict) and bool(i.get("note")) == bool(r["note_pt"]) for i in data["items"]
        )
    if kind == "figure":
        return bool(data.get("credit")) == bool(r["credit_pt"])
    return True


def _candidates(prep, modules, path):
    prepared = {p["pattern_id"] for p in prep["personal_patterns"]}
    library = read_patterns(path, None if prep.get("mix_genres") else prep["genre"])
    options = []
    for data in modules:
        matches = [p for p in library if p["pattern_id"] in prepared and _matches(p, data)]
        if not matches:
            raise ValueError("no_compatible_pattern: " + data["kind"])
        # Retain a bounded search even for large, long-lived libraries.
        options.append(matches[:8])
    # Rank sums let every slot try its runner-up before one slot consumes the
    # whole trial budget. Only four different kinds can occur in a request.
    indices = product(*(range(len(o)) for o in options))
    return (tuple(o[i] for o, i in zip(options, combo)) for combo in sorted(indices, key=sum)[:64])


def _panel_paint(layout):
    """Only decorative panels get paint rules. Text and boxes are already sized."""
    styles = []
    for n in layout["nodes"]:
        if not n["name"].startswith("dna_panel_"):
            continue
        paint = []
        if n["border_px"]:
            paint.append(f'border:{n["border_px"]}px solid {n["border_color"]};')
        if n["radius_px"]:
            paint.append(f'border-radius:{n["radius_px"]}px;')
        if n["shadow"] == "soft":
            paint.append("box-shadow:0 3px 10px rgba(15,23,42,0.14);")
        if paint:
            styles.append(f'[data-ppt-name="{n["name"]}"]' + "{" + "".join(paint) + "}")
    return "".join(styles)


def compose_slide(project, bindings, path, facts_path=None, force=False, style_dna: dict | None = None):
    pdir = Path(project)
    prep, request = _read(pdir / "prepare.json"), _read(bindings)
    check_profile(path, prep.get("personal_profile"))
    _check(request)
    pid = request["page_id"]
    output = pdir / "html" / f"{pid}.html"
    record = pdir / "layout_fills" / f"{pid}.json"
    if (output.exists() or record.exists()) and not force:
        raise ValueError("page_exists")
    raw = Path(facts_path).read_bytes() if facts_path else None
    facts = _normalize_facts(json.loads(raw)) if raw is not None else {}
    token = secrets.token_hex(12)
    key = "mix_" + token
    failures = set()
    options = _candidates(prep, request["modules"], path)
    with measurement_page() as page:
        for patterns in options:
            try:
                layout, fields, parts = assemble(
                    prep["theme"], prep["safe_area_px"], request, patterns, facts, token,
                    style_dna=style_dna,
                )
                paint = _panel_paint(layout) if style_dna is not None else ""
                rendered = {}
                doc = fit_contents(page, layout, key, pid, fields, facts, (0, 0), measurements=rendered)
                if paint:
                    doc = doc.replace("</style>", paint + "</style>", 1)
            except ValueError as exc:
                failures.add(str(exc))
                continue
            image = None
            for pattern, part, data in zip(patterns, parts, request["modules"]):
                part.update(
                    sources=pattern["sources"],
                    why=pattern["why"],
                    rules=pattern["rules"],
                    choice="specified" if "pattern_id" in data else "compatible",
                )
                if pattern["kind"] == "figure":
                    box = next(n["box"] for n in layout["nodes"] if n["kind"] == "picture")
                    image = dict(
                        page_id=pid,
                        role="figure",
                        aspect=pattern["rules"]["aspect"],
                        box_px=box,
                        entity_id=data.get("entity_id"),
                        asset_id=data.get("asset_id"),
                    )
            receipt = dict(
                layout_id=key,
                page_id=pid,
                modules=parts,
                html_sha256=sha256(doc.encode()).hexdigest(),
                profile=prep.get("personal_profile"),
                needs_image=image is not None,
                image_request=image,
                facts_sha256=sha256(raw).hexdigest() if raw is not None else None,
            )
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(doc.encode())
            detailed = [
                dict(part, rendered={name: rendered[name] for name in part["objects"]}) for part in parts
            ]
            write_json(record, {**receipt, "modules": detailed})
            return {**receipt, "html": str(output), "receipt": str(record)}
    raise ValueError("no_fitting_composition: " + ", ".join(sorted(failures)))


# Keep existing CLI and host adapters on exactly the same implementation.
compose = compose_slide
