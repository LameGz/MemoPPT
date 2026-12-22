"""Compile learned image archetypes and/or PPTX Style DNA into a source-free Design Recipe Pack.

``memoppt.design-recipe/1`` bridges deterministic compilation and free-form host-agent
HTML+SVG authoring: it exposes measured color roles, contrast-checked pairs, 1280x720
pixel spatial budgets, surface-tier grammar (including frameless T0 / flat / divider
modes), text-free SVG motif templates, anti-AI-card rules, and self-check thresholds,
while guaranteeing zero source text, zero source images, and read-only library access.
"""

from __future__ import annotations

import json
from math import ceil
from pathlib import Path
import re
from typing import Any

if __package__:
    from ._ooxml import write_json
    from ._taxonomy import normalize_genre
    from . import archetype_compiler, block_graph, html_fact_inject, image_store, style_dna, style_dna_store
else:
    from _ooxml import write_json
    from _taxonomy import normalize_genre
    import archetype_compiler
    import block_graph
    import html_fact_inject
    import image_store
    import style_dna
    import style_dna_store

RECIPE_SCHEMA = "memoppt.design-recipe/1"
_FORBIDDEN_KEYS = {
    "text", "content", "body", "title", "subtitle", "ocr", "source_image",
    "base64", "html", "css", "script", "url", "href", "src", "source_path",
    "filename", "notes", "speaker_notes",
}
_UNSAFE_VALUE = re.compile(r"https?://|data:|<script|<iframe|javascript:", re.I)
_UNSAFE_SVG_MOTIF = re.compile(r"<\s*(text|tspan|image|foreignObject|script)\b|\b(?:xlink:)?href\s*=", re.I)
_ANTI_PATTERNS = [
    "mat_behind_hero",
    "uniform_rounded_cards",
    "boxed_every_bullet",
    "decorative_wave_lines",
    "color_cycle_without_meaning",
    "numeric_ordinals_in_text",
    "css_box_shadow",
    "css_radial_or_filter",
    "text_inside_svg",
    "footer_takeaway_below_y680",
]


def _check_svg_motif(name: str, template: str) -> None:
    if not isinstance(name, str) or not isinstance(template, str):
        raise ValueError("invalid_recipe_motif")
    if _UNSAFE_SVG_MOTIF.search(template):
        raise ValueError(f"unsafe_recipe_motif: {name}")


def _scan_leaks(value: Any, path: tuple[str, ...] = ()) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("invalid_recipe_key")
            kl = k.lower()
            if kl in _FORBIDDEN_KEYS:
                raise ValueError(f"forbidden_recipe_key: {k}")
            if path == ("motifs",):
                _check_svg_motif(k, v)
            else:
                _scan_leaks(v, path + (k,))
    elif isinstance(value, list):
        for item in value:
            _scan_leaks(item, path + ("[]",))
    elif isinstance(value, str):
        if _UNSAFE_VALUE.search(value):
            raise ValueError("forbidden_recipe_value")


def validate_recipe(recipe: dict[str, Any]) -> dict[str, Any]:
    """Validate a ``memoppt.design-recipe/1`` payload against leak & SVG allowlists."""
    if not isinstance(recipe, dict) or recipe.get("schema") != RECIPE_SCHEMA:
        raise ValueError("invalid_recipe_schema")
    required = {
        "schema", "provenance", "canvas", "palette", "panel_grammar",
        "type_ladder", "space_budget", "hierarchy", "motifs",
        "anti_patterns", "self_check",
    }
    missing = required - recipe.keys()
    if missing:
        raise ValueError("missing_recipe_fields: " + ",".join(sorted(missing)))
    _scan_leaks(recipe)
    return recipe


def _palette_from_resolved_dna(resolved: dict[str, Any]) -> dict[str, Any]:
    pal = resolved["palette"]
    canvas = pal["canvas"]
    surface = pal["surface"]
    primary = pal["primary"]
    accent = pal["accent"]
    ink = archetype_compiler._ensure_contrast(pal["text"], canvas, 4.5)
    muted = archetype_compiler._ensure_contrast(pal["muted"], canvas, 4.5)
    on_accent = archetype_compiler._ensure_contrast(accent, canvas, 4.5)
    hairline = pal.get("border") or archetype_compiler._mix(canvas, ink, 0.18)
    tint = archetype_compiler._mix(canvas, primary, 0.08)
    return {
        "tone": resolved["tone"],
        "roles": {
            "canvas": canvas,
            "surface": surface,
            "ink": ink,
            "muted": muted,
            "primary": primary,
            "accent": accent,
            "on_accent": on_accent,
            "hairline": hairline,
            "tint": tint,
            "series": [primary, accent, on_accent],
        },
        "area_budget": {"canvas_min": 0.55, "primary_max": 0.14, "accent_max": 0.06},
        "contrast_pairs": [
            ["ink", "canvas", round(archetype_compiler._contrast(ink, canvas), 2)],
            ["ink", "surface", round(archetype_compiler._contrast(ink, surface), 2)],
            ["#FFFFFF", "primary", round(archetype_compiler._contrast("#FFFFFF", primary), 2)],
        ],
    }


def _palette_from_blueprint(bp: dict[str, Any]) -> dict[str, Any]:
    tokens = archetype_compiler.derive_tokens(bp["style"])
    roles = {
        "canvas": tokens["canvas"],
        "surface": tokens["surface"],
        "ink": tokens["ink"],
        "muted": tokens["muted"],
        "primary": tokens["primary"],
        "accent": tokens["accent"],
        "on_accent": tokens["on_accent"],
        "hairline": tokens["hairline"],
        "tint": tokens["tint"],
        "series": list(tokens["series"]),
    }
    return {
        "tone": tokens["tone"],
        "roles": roles,
        "area_budget": {"canvas_min": 0.55, "primary_max": 0.12, "accent_max": 0.05},
        "contrast_pairs": [
            ["ink", "canvas", round(archetype_compiler._contrast(roles["ink"], roles["canvas"]), 2)],
            ["ink", "surface", round(archetype_compiler._contrast(roles["ink"], roles["surface"]), 2)],
            ["#FFFFFF", "primary", round(archetype_compiler._contrast("#FFFFFF", roles["primary"]), 2)],
        ],
    }


def _space_budget_from_zones(zones: dict[str, Any]) -> list[dict[str, Any]]:
    budget: list[dict[str, Any]] = []
    tier_map = {
        "header": "T0",
        "explain": "T0",
        "hero": "T0",
        "metrics": "T1",
        "cards": "T1",
        "compare": "T2",
        "steps": "T0",
        "footer": "T3",
    }
    for zone_name, box in zones.get("groups", {}).items():
        if not isinstance(box, list) or len(box) != 4:
            continue
        x, y, w, h = (int(v) for v in box)
        entry: dict[str, Any] = {
            "zone": zone_name,
            "box_px": [x, y, w, h],
            "area_pct": round((w * h) / (1280 * 720) * 100.0, 2),
            "source": zones.get("source", {}).get(zone_name, "default"),
            "tier": tier_map.get(zone_name, "T1"),
        }
        if zone_name == "hero":
            entry["may_bleed"] = 0.15
        if zone_name == "metrics":
            entry["orientation"] = "vertical_stack" if h > w else "horizontal_strip"
        budget.append(entry)
    return budget


def _space_budget_from_dna(resolved: dict[str, Any]) -> list[dict[str, Any]]:
    sp = resolved["space"]
    sr = sp["safe_ratio"]
    if isinstance(sr, (list, tuple)) and len(sr) == 4:
        top_r, right_r, bottom_r, left_r = (float(v) for v in sr)
    else:
        top_r = right_r = bottom_r = left_r = float(sr)
    sx = int(round(left_r * 1280))
    sy = int(round(top_r * 720))
    sw = max(400, int(round((1.0 - left_r - right_r) * 1280)))
    sh = max(300, int(round((1.0 - top_r - bottom_r) * 720)))
    hdr_h = max(64, int(round(sp["header_ratio"] * 720)))
    ftr_h = max(36, int(round(sp["footer_ratio"] * 720)))
    body_y = sy + hdr_h + 12
    body_h = max(200, (sy + sh) - body_y - ftr_h - 12)
    return [
        {"zone": "header", "box_px": [sx, sy, sw, hdr_h], "area_pct": round(sw * hdr_h / (1280 * 720) * 100, 2), "source": "ooxml_measured", "tier": "T0"},
        {"zone": "main", "box_px": [sx, body_y, sw, body_h], "area_pct": round(sw * body_h / (1280 * 720) * 100, 2), "source": "ooxml_measured", "tier": "T0"},
        {"zone": "footer", "box_px": [sx, sy + sh - ftr_h, sw, ftr_h], "area_pct": round(sw * ftr_h / (1280 * 720) * 100, 2), "source": "ooxml_measured", "tier": "T0"},
    ]


def _style_components(bp, resolved_dna):
    # Style priority: explicit PPTX Style DNA overrides palette/panel grammar if provided,
    # otherwise fall back to the image archetype's measured/validated palette.
    if resolved_dna:
        palette = _palette_from_resolved_dna(resolved_dna)
        ts = resolved_dna["type_scale"]
        type_ladder = {
            "family": "Microsoft YaHei",
            "display": [int(round(ts["title"]["pt"])), int(ts["title"]["weight"])],
            "kpi": [int(round(ts["kpi"]["pt"])), int(ts["kpi"]["weight"])],
            "heading": [int(round(ts["subtitle"]["pt"])), int(ts["subtitle"]["weight"])],
            "prose": [int(round(ts["body"]["pt"])), int(ts["body"]["weight"])],
            "caption": [int(round(ts["caption"]["pt"])), int(ts["caption"]["weight"])],
            "max_levels": 5,
        }
        panel_grammar = {
            "primary_mode": resolved_dna["panel"]["mode"],
            "radius_px": int(round(resolved_dna["panel"]["radius_px"])),
            "border_px": float(resolved_dna["panel"]["border_px"]),
            "padding_px": int(round(resolved_dna["panel"]["padding_px"])),
            "chrome": list(resolved_dna["chrome"]),
            "tiers": {"T0": "frameless_text", "T1": "hairline_card", "T2": "tinted_panel", "T3": "single_focal_accent"},
            "boxed_max": 5,
            "t3_max": 1,
        }
    else:
        palette = _palette_from_blueprint(bp)
        st = bp.get("style") or {}
        ts_in = st.get("type_scale") if isinstance(st.get("type_scale"), dict) else {}
        fam = st.get("font_family") or "Microsoft YaHei"
        t_px = int(round(ts_in["title_px"])) if "title_px" in ts_in else 36
        h_px = int(round(ts_in["heading_px"])) if "heading_px" in ts_in else 20
        b_px = int(round(ts_in["body_px"])) if "body_px" in ts_in else 14
        c_px = int(round(ts_in["footer_px"])) if "footer_px" in ts_in else 12
        type_ladder = {
            "family": fam,
            "unit": "px",
            "display": [t_px, max(t_px, 40), 800 if ts_in else 700],
            "kpi": [44, 52, 700],
            "heading": [h_px, 700],
            "prose": [b_px, max(b_px, 15), 400],
            "caption": [c_px, max(c_px, 13), 400],
            "max_levels": 5,
        }
        if ts_in:
            type_ladder["type_scale"] = dict(ts_in)
        panel_grammar = {
            "primary_mode": "outlined",
            "radius_px": 8,
            "border_px": 1.0,
            "padding_px": 16,
            "chrome": [],
            "tiers": {"T0": "frameless_text", "T1": "hairline_card", "T2": "tinted_panel", "T3": "single_focal_accent"},
            "boxed_max": 5,
            "t3_max": 1,
        }
    return palette, type_ladder, panel_grammar


_AVOID_EFFECTS = ("ban", "avoid_block", "demote")


def negative_constraints(prefs: dict[str, Any] | None) -> dict[str, Any] | None:
    """Source-free ``negative_constraints`` digest of a ``memoppt.prefs/1`` snapshot (``None`` if no rules)."""
    if not prefs:
        return None
    import prefs_contract
    prefs = prefs_contract.validate_prefs(prefs)
    if not prefs["rules"]:
        return None
    out: dict[str, Any] = {"prefs_sha256": prefs["prefs_sha256"], "avoid": [], "prefer": [], "hints": []}
    for r in prefs["rules"]:
        entry = {k: r[k] for k in ("rule_id", "target_kind", "target", "effect", "value", "support")}
        if r["status"] == "hint":
            out["hints"].append(entry)
        elif r["status"] == "banned" or r["effect"] in _AVOID_EFFECTS:
            out["avoid"].append(entry)
        else:
            out["prefer"].append(entry)
    return out


def _attach_prefs(recipe: dict[str, Any], prefs: dict[str, Any] | None) -> None:
    nc = negative_constraints(prefs)
    if nc:
        recipe["negative_constraints"] = nc


def _write_recipe(recipe, target, force_overwrite):
    if target.exists() and not force_overwrite:
        raise ValueError(f"target_recipe_exists: {target.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json(target, recipe)
    return str(target.resolve())


def build_recipe(
    library: Path | str | None,
    *,
    archetype_id: str | None = None,
    style_id: str | None = None,
    genre: str | None = None,
    bindings_path: str | Path | None = None,
    facts_path: str | Path | None = None,
    project: str | Path | None = None,
    out_path: str | Path | None = None,
    with_scaffold: bool = False,
    force_overwrite: bool = False,
    prefs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a read-only ``memoppt.design-recipe/1`` from personal library rules.

    ``prefs`` (``memoppt.prefs/1``) demotes / bans recalled archetypes and attaches ``negative_constraints``.
    """
    arc_rec = None
    dna_rec = None
    canon_genre = normalize_genre(genre) if genre and genre != "general" else genre

    if archetype_id:
        arc_rec = image_store.get_archetype(library, archetype_id)
    if style_id:
        dna_rec = style_dna_store.get_style_dna(library, style_id)

    if arc_rec is None and dna_rec is None:
        arcs = image_store.read_archetypes(library, canon_genre, prefs=prefs)
        dnas = style_dna_store.read_style_dnas(library, canon_genre)
        if arcs:
            arc_rec = image_store.get_archetype(library, arcs[0]["archetype_id"])
        if dnas:
            dna_rec = dnas[0]
        if arc_rec is None and dna_rec is None:
            raise ValueError("no_learned_archetype_or_style_dna")

    resolved_dna = style_dna.resolve_style_dna(dna_rec["dna"]) if dna_rec else None
    bp = arc_rec["blueprint"] if arc_rec else None

    if bp and bp.get("schema") == block_graph.SCHEMA_V2:
        v2_out = build_recipe_from_block_graph(
            bp,
            style_dna_rec=dna_rec,
            project=project,
            out_path=out_path
            or (
                Path(project) / "recipes" / f"{arc_rec['archetype_id']}.recipe.json"
                if project
                else None
            ),
            force_overwrite=force_overwrite,
            prefs=prefs,
        )
        v2_out["recipe"]["provenance"].update({
            "archetype_id": arc_rec["archetype_id"],
            "archetype": arc_rec["archetype"],
            "genre": arc_rec["genre"],
            "schema": block_graph.SCHEMA_V2,
        })
        if v2_out["recipe_file"]:
            write_json(Path(v2_out["recipe_file"]), v2_out["recipe"])
        if with_scaffold and project:
            if __package__:
                from . import block_compiler
            else:
                import block_compiler
            if bindings_path:
                b_file = Path(bindings_path)
                if not b_file.is_file():
                    raise ValueError(f"bindings_not_found: {bindings_path}")
                bindings = json.loads(b_file.read_text(encoding="utf-8"))
            else:
                bindings = block_compiler.synthetic_block_trial_cases(bp)[0]["bindings"]
            fact_values = None
            if facts_path and Path(facts_path).is_file():
                fact_values = html_fact_inject._normalize_facts(
                    json.loads(Path(facts_path).read_text(encoding="utf-8"))
                )
            compiled = block_compiler.compile_block_graph_html(
                bp,
                bindings,
                page_id=str(bindings.get("page_id") or "p01"),
                graph_id=arc_rec["archetype_id"],
                trial_mode=not bool(bindings_path),
                fact_values=fact_values,
                prefs=prefs,
            )
            sc_path = Path(project) / "recipes" / f"{arc_rec['archetype_id']}.scaffold.html"
            if sc_path.exists() and not force_overwrite:
                raise ValueError(f"target_scaffold_exists: {sc_path.name}")
            sc_path.parent.mkdir(parents=True, exist_ok=True)
            sc_path.write_text(compiled["html"], encoding="utf-8")
            v2_out["scaffold_file"] = str(sc_path.resolve())
        return v2_out

    # Provenance keeps evidence grades strictly separated
    if arc_rec and dna_rec:
        origin = "combined_ooxml_and_image"
        geom_basis = "ooxml_style_with_host_estimated_layout"
    elif dna_rec:
        origin = "ooxml_measured"
        geom_basis = "ooxml_measured"
    else:
        origin = arc_rec["origin"]
        geom_basis = arc_rec["geometry_basis"]

    palette, type_ladder, panel_grammar = _style_components(bp, resolved_dna)

    zones = archetype_compiler.solve_zones(bp) if bp else None
    space_budget = _space_budget_from_zones(zones) if zones else _space_budget_from_dna(resolved_dna)
    connectors = []
    if bp:
        for rel in bp.get("relations", []):
            connectors.append({
                "from": rel["from"],
                "to": rel["to"],
                "kind": rel["kind"],
                "motif": "elbow_leader" if rel["kind"] == "explains" else rel["kind"],
            })

    motifs = {k: v for k, v in archetype_compiler.MOTIF_TEMPLATES.items()}
    safe_box = {"l": 48, "t": 24, "r": 48, "b": 28}
    gutter_px = int(round(resolved_dna["space"]["gutter_px"])) if resolved_dna else 20

    recipe: dict[str, Any] = {
        "schema": RECIPE_SCHEMA,
        "provenance": {
            "archetype_id": arc_rec["archetype_id"] if arc_rec else None,
            "archetype": arc_rec["archetype"] if arc_rec else None,
            "style_id": dna_rec["style_id"] if dna_rec else None,
            "genre": (arc_rec or dna_rec)["genre"],
            "origin": origin,
            "geometry_basis": geom_basis,
            "source_content": "excluded",
            "compiler_version": archetype_compiler.COMPILER_VERSION,
        },
        "canvas": {"w": 1280, "h": 720, "safe": safe_box, "grid": {"cols": 12, "gutter": gutter_px, "baseline": 8}},
        "palette": palette,
        "panel_grammar": panel_grammar,
        "type_ladder": type_ladder,
        "space_budget": space_budget,
        "hierarchy": {
            "focal": "hero" if bp and bp["slots"].get("hero_visual_slot") else "metrics",
            "reading_order": [z["zone"] for z in space_budget],
            "tiers": {"T3_max": 1, "boxed_max": 5},
        },
        "connectors": connectors,
        "motifs": motifs,
        "anti_patterns": list(_ANTI_PATTERNS),
        "slot_contract": dict(bp["slots"]) if bp else {},
        "self_check": {
            "pipeline": ["html_fact_inject", "html_to_scene", "deck_lint", "ppt_gate"],
            "thresholds": {
                "native_char_ratio": 1.0,
                "rasterized_diagram_chars": 0,
                "boxed_max": 5,
                "hero_area_min": 0.20 if (bp and bp["slots"].get("hero_visual_slot")) else 0.0,
                "contrast_min": 4.5,
                "ssim_min": 0.88,
            },
        },
    }
    _attach_prefs(recipe, prefs)
    validate_recipe(recipe)

    recipe_file = None
    scaffold_file = None
    if out_path or project:
        target = Path(out_path) if out_path else Path(project) / "recipes" / f"{(arc_rec or dna_rec).get('archetype_id') or dna_rec['style_id']}.recipe.json"
        recipe_file = _write_recipe(recipe, target, force_overwrite)

    if with_scaffold and bp and project:
        bindings = None
        if bindings_path:
            b_file = Path(bindings_path)
            if not b_file.is_file():
                raise ValueError(f"bindings_not_found: {bindings_path}")
            bindings = json.loads(b_file.read_text(encoding="utf-8"))
        else:
            bindings = archetype_compiler.synthetic_trial_cases(bp)[0]["bindings"]
        fact_values = None
        if facts_path and Path(facts_path).is_file():
            fact_values = html_fact_inject._normalize_facts(json.loads(Path(facts_path).read_text(encoding="utf-8")))
        compiled = archetype_compiler.compile_archetype_html(
            bp,
            bindings,
            page_id=str(bindings.get("page_id") or "p01"),
            archetype_id=arc_rec["archetype_id"],
            trial_mode=not bool(bindings_path),
            profile="editorial",
            fact_values=fact_values,
        )
        sc_path = Path(project) / "recipes" / f"{arc_rec['archetype_id']}.scaffold.html"
        if sc_path.exists() and not force_overwrite:
            raise ValueError(f"target_scaffold_exists: {sc_path.name}")
        sc_path.parent.mkdir(parents=True, exist_ok=True)
        sc_path.write_text(compiled["html"], encoding="utf-8")
        scaffold_file = str(sc_path.resolve())

    return {
        "schema": RECIPE_SCHEMA,
        "recipe": recipe,
        "recipe_file": recipe_file,
        "scaffold_file": scaffold_file,
    }


def build_recipe_from_block_graph(
    graph_v2: dict[str, Any], *, style_dna_rec=None, project=None, out_path=None, force_overwrite=False,
    prefs: dict[str, Any] | None = None, safe_area_px=None,
) -> dict[str, Any]:
    """Preserve every node and directed edge. Return the same envelope as build_recipe."""
    import slot_solver

    graph = block_graph.validate_block_graph(graph_v2)
    if safe_area_px is None and project:
        prep = Path(project) / "prepare.json"
        if prep.is_file():
            safe_area_px = json.loads(prep.read_text(encoding="utf-8-sig")).get("safe_area_px")
    safe = slot_solver.safe_margins(safe_area_px)
    solved = {}
    if any(not b["slots"] and b["kind"] != "group" for b in graph["blocks"]):
        solved = slot_solver.solve_block_slots(graph, prefs=prefs, safe_area_px=safe)
    graph = slot_solver.fit_safe_area(graph, safe)
    style = graph["style"]
    dna = style_dna.resolve_style_dna(style_dna_rec["dna"]) if style_dna_rec else None
    palette, ladder, grammar = _style_components(graph, dna)
    density, target = style["density"], style["boxed_target"]
    pills, dark = style["pill_headers"], style["dark_fill_ratio"]
    boxed_max = {"sparse": max(2, target + 1), "balanced": max(4, target + 2),
                 "dense": max(8, target + 4)}[density]
    t3_max = max(1, ceil(dark * boxed_max), pills if density == "dense" else 0)
    grammar.update(density=density, boxed_target=target, pill_headers=pills,
                   dark_fill_ratio=dark, boxed_max=boxed_max, t3_max=t3_max)
    if t3_max > 1:
        grammar["tiers"]["T3"] = "focal_accent"
    anti = list(_ANTI_PATTERNS)
    if density == "dense":
        anti.remove("uniform_rounded_cards")
        anti.remove("boxed_every_bullet")

    budget = []
    tiers = {
        "none": "T0", "hairline": "T1", "elevated": "T1", "dashed": "T1",
        "ruled": "T2", "accent_left": "T2", "bracket": "T2",
        "solid": "T3", "chevron": "T3",
    }
    for node in graph["blocks"]:
        x, y, w, h = node["box"]
        entry = {k: node.get(k) for k in (
            "id", "kind", "parent", "frame", "header", "overlay_of", "straddle",
            "props", "required", "tail", "accent_role", "z", "editable",
        )}
        entry.update(zone=node["id"], box_px=[round(x*1280), round(y*720), round(w*1280), round(h*720)],
                     area_pct=round(w*h*100, 2), source=graph["geometry_basis"],
                     tier=tiers.get(node["frame"], "T2"))
        budget.append(entry)
    focal = max((b for b in budget if b["kind"] != "group"), key=lambda b: b["area_pct"], default=budget[0])
    gutter = round(dna["space"]["gutter_px"]) if dna else 20
    recipe = {
        "schema": RECIPE_SCHEMA,
        "provenance": {"origin": graph["origin"], "geometry_basis": graph["geometry_basis"],
                       "source_content": "excluded", "compiler_version": archetype_compiler.COMPILER_VERSION,
                       "style_id": style_dna_rec.get("style_id") if dna else None},
        "canvas": {"w": 1280, "h": 720, "safe": safe,
                   "grid": {"cols": 12, "gutter": gutter, "baseline": 8}},
        "palette": palette, "panel_grammar": grammar, "type_ladder": ladder,
        "space_budget": budget, "connectors": graph["relations"],
        "hierarchy": {"focal": focal["id"], "reading_order": graph["reading_order"],
                      "tiers": {"T3_max": t3_max, "boxed_max": boxed_max}},
        "motifs": dict(archetype_compiler.MOTIF_TEMPLATES), "anti_patterns": anti,
        "slot_contract": [{"id": b["id"], "slots": b["slots"] or solved.get(b["id"], {})}
                          for b in graph["blocks"]],
        "self_check": {
            "pipeline": ["html_fact_inject", "html_to_scene", "topology_lint", "deck_lint", "ppt_gate"],
            "thresholds": {"native_char_ratio": 1.0, "rasterized_diagram_chars": 0,
                           "boxed_max": boxed_max, "t3_max": t3_max, "hero_area_min": 0.0,
                           "contrast_min": 4.5, "ssim_min": 0.88},
        },
    }
    _attach_prefs(recipe, prefs)
    validate_recipe(recipe)
    recipe_file = None
    if out_path or project:
        target_path = Path(out_path) if out_path else Path(project) / "recipes" / "block_graph.recipe.json"
        recipe_file = _write_recipe(recipe, target_path, force_overwrite)
    return {"schema": RECIPE_SCHEMA, "recipe": recipe, "recipe_file": recipe_file, "scaffold_file": None}


def recipe_lint(scene_or_path: dict[str, Any] | str | Path, recipe: dict[str, Any]) -> dict[str, Any]:
    """Check an extracted ``scene.json`` against a ``memoppt.design-recipe/1`` contract."""
    validate_recipe(recipe)
    scene = (
        json.loads(Path(scene_or_path).read_text(encoding="utf-8"))
        if isinstance(scene_or_path, (str, Path))
        else scene_or_path
    )
    slides = scene.get("slides") or []
    thresholds = recipe["self_check"]["thresholds"]
    warnings: list[dict[str, Any]] = []
    slide_metrics: list[dict[str, Any]] = []

    for idx, slide in enumerate(slides, 1):
        elements = slide.get("elements") or []
        boxed = 0
        viewport = scene.get("viewport") or {}
        canvas_area = (viewport.get("width") or 1280) * (viewport.get("height") or 720)
        hero_area = 0.0
        for el in elements:
            bbox = el.get("bbox") or {}
            w = float(bbox.get("w", el.get("w")) or 0)
            h = float(bbox.get("h", el.get("h")) or 0)
            name = str(el.get("name") or el.get("id", "")).split("/")[-1]
            if el.get("kind") in ("card", "shape") and not name.startswith("dna_"):
                if (w > 0 and h > 0) or not (bbox or "w" in el or "h" in el):
                    boxed += 1
            if el.get("kind") == "image":
                hero_area = max(hero_area, (w * h) / canvas_area)
        if boxed > int(thresholds.get("boxed_max", 5)):
            warnings.append({"slide": idx, "code": "recipe_boxed_exceeded", "boxed": boxed, "max": thresholds["boxed_max"]})
        min_hero = float(thresholds.get("hero_area_min", 0.0))
        if min_hero > 0 and hero_area < min_hero:
            warnings.append({"slide": idx, "code": "recipe_hero_area_small", "hero_area": round(hero_area, 4), "min": min_hero})
        slide_metrics.append({"slide": idx, "boxed_count": boxed, "max_image_area_pct": round(hero_area, 4)})

    return {
        "status": "passed" if not warnings else "warnings",
        "warnings": warnings,
        "metrics": {"slides": slide_metrics, "warning_count": len(warnings)},
    }
