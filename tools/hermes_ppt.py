#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified CLI for Hermes Agent PPT orchestration.

Personal layouts: status, inspect, learn, layout, prepare, fill, build, feedback.
The optional mark-final workflow archives source content separately.

Minimizes LLM round-trips and context bloat (golden path: 1 payload generation,
2-3 tool calls, 0 VLM calls unless unresolved media needs a contact sheet):
  1. prepare     Return canonical taxonomy, budgets, theme/safe-area, Top-3 rulings, exemplars, facts
  2. resolve     Validate payload intents & batch-resolve media slots (auto-bind or build #0..#6 contact sheets)
  3. build       Export immutable assets.json snapshot -> adaptive_render (FSM) -> ppt_gate
  4. mark-final  Diff generated vs boss-finalized PPTX, archive approved deck, log event

Exit codes: 0=passed, 1=failed, 2=error, 3=passed_smoke, 4=passed_unverified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    EXIT_PASSED_SMOKE,
    EXIT_PASSED_UNVERIFIED,
    make_report,
    write_json,
)
from _taxonomy import load_taxonomy, normalize_genre, normalize_intent  # noqa: E402
from adaptive_render import (  # noqa: E402
    compute_budget,
    derive_theme_and_safe_area,
    generate_tokens_css,
    render_adaptive_deck,
)
import outline_plan
import training_plan
import personal_library
import pattern_store
import image_handoff
from deck_diff import diff_decks  # noqa: E402
from html_fact_inject import inject_html_dir  # noqa: E402
from judgment_store import recall_judgments  # noqa: E402
from library_db import (  # noqa: E402
    _append_event,
    _cjk_bigram_text,
    asset_feedback_context,
    build_contact_sheet,
    ingest_pptx_archive,
    query_archive_exemplars,
    query_assets_db,
    record_asset_feedback,
)
from ppt_gate import run_pipeline  # noqa: E402
from template_store import (  # noqa: E402
    structure_fingerprint,
    structure_similarity,
    recall_templates,
    record_template_outcome,
    save_template,
)
from visual_critic import critique_html_dir  # noqa: E402

KIT_ROOT = Path(__file__).resolve().parent.parent

_GENRE_EXEMPLAR_MAP: dict[str, list[str]] = {
    "academic": ["01_research.html"],
    "bp": ["02_bp.html"],
    "executive_report": ["03_report.html"],
    "product_launch": ["04_promo.html"],
    "commercial": ["05_commercial.html"],
    "technical": ["06_tech.html"],
}
_TPL_META_RE = re.compile(r'<meta\s+name=["\']ppt-template-id["\']\s+content=["\']([^"\']+)["\']', re.I)
_INTENT_META_RE = re.compile(r'<meta\s+name=["\']ppt-intent["\']\s+content=["\']([^"\']+)["\']', re.I)


def _select_exemplar_htmls(canon_genre: str) -> list[str]:
    """Return genre-matched bundled HTML exemplars (avoid dumping all 8 unrelated genres into context)."""
    out: list[str] = []
    gs_dir = KIT_ROOT / "samples" / "genres_suite" / "html"
    for fname in _GENRE_EXEMPLAR_MAP.get(canon_genre, []):
        fp = gs_dir / fname
        if fp.is_file():
            out.append(str(fp))
    sc_dir = KIT_ROOT / "samples" / "showcase_svg" / "html"
    if sc_dir.is_dir():
        if canon_genre == "technical":
            for hf in sorted(sc_dir.glob("*.html")):
                out.append(str(hf))
        elif canon_genre in ("executive_report", "bp", "commercial"):
            first_sc = sorted(sc_dir.glob("*.html"))[:1]
            out.extend(str(hf) for hf in first_sc)
    return out


def _pptx_media_shas(pptx_path: str | Path) -> set[str]:
    """Return full SHA-256 hex digests of every media blob inside a PPTX archive."""
    shas: set[str] = set()
    p = Path(pptx_path)
    if not p.is_file():
        return shas
    try:
        with zipfile.ZipFile(p, "r") as zf:
            for name in zf.namelist():
                if name.startswith("ppt/media/") and not name.endswith("/"):
                    shas.add(hashlib.sha256(zf.read(name)).hexdigest())
    except Exception:
        pass
    return shas

COMPOSITION_RECIPES: list[dict[str, str]] = [
    {
        "id": "kpi_strip_plus_table",
        "when": "Executive status review / operational scorecard",
        "layout": "Full-bleed header band -> 4 compact top KPIs -> zebra-striped native <table> (55% height) -> bottom action banner",
    },
    {
        "id": "hybrid_architecture_diagram",
        "when": "Technical architecture, pipeline, or process roadmap",
        "layout": "Left 58% hybrid diagram (HTML <div> nodes with native editable text + text-free <svg> connectors/arrows) + Right 42% structured callouts/metrics",
    },
    {
        "id": "asymmetric_exhibit_insights",
        "when": "Product evidence, chart insight, or hardware verification",
        "layout": "Left 56% full-height grounded photo / native chart -> Right 44% open typographic breakdown (1 hero KPI + hairline-divided insights, minimal borders)",
    },
    {
        "id": "contrast_compare_plus_kpi",
        "when": "Before/After comparison or strategic options",
        "layout": "Asymmetric dark-vs-light (or muted-vs-accent) 2-column contrast + quantitative proof bar at bottom",
    },
    {
        "id": "editorial_verdict_and_actions",
        "when": "Decision / next-quarter action plan",
        "layout": "Compact left brand-tinted anchor callout (natural height, NEVER stretched) + open right numbered action rows separated by subtle hairlines",
    },
]


def _effective_store_mode(store_mode: str = "auto", no_local_store: bool = False) -> str:
    from prefs_contract import resolve_store_mode

    return resolve_store_mode(store_mode, no_local_store)


def _load_prefs_optional(
    *,
    prefs_path: str | Path | None = None,
    db_path: str | Path | None = None,
    store_mode: str = "auto",
    no_local_store: bool = False,
    scope_id: str = "global",
    genre: str | None = None,
) -> dict[str, Any] | None:
    if prefs_path is None and _effective_store_mode(store_mode, no_local_store) == "none":
        return None
    try:
        import prefs_contract

        return prefs_contract.load_prefs_snapshot(
            prefs_path=prefs_path,
            db_path=db_path,
            store_mode=store_mode,
            no_local_store=no_local_store,
            scope_id=scope_id,
            genre=genre,
        )
    except ImportError:
        if prefs_path:
            return json.loads(Path(prefs_path).read_text(encoding="utf-8"))
        return None


def cmd_prepare(
    project_dir: str | Path,
    genre: str,
    db_path: str | Path | None = None,
    judgments_path: str | Path | None = None,
    facts_path: str | Path | None = None,
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
    style: str | Path | None = None,
    pages: str | None = None,
    library: str | Path | None = None,
    mix_genres: bool = False,
    prefs_path: str | Path | None = None,
    no_local_store: bool = False,
    store_mode: str = "auto",
    scope_id: str = "global",
    training: bool = False,
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    eff_store = _effective_store_mode(store_mode, no_local_store or prefs_path is not None)
    if eff_store == "none" and (db_path or library):
        raise ValueError("no_local_store_conflicts_with_db_or_library")
    personal_lib = None if eff_store == "none" else personal_library.library_path(library)
    if db_path and personal_lib and Path(db_path).expanduser().resolve() == personal_lib.resolve():
        raise ValueError("personal_library_and_archive_must_be_separate")
    canon_genre = normalize_genre(genre, strict=True)
    tax = load_taxonomy()
    theme, safe_area = derive_theme_and_safe_area(theme_id, base_pptx=base_pptx)
    if pages:
        outline_plan.budget(pages)
    budgets = {intent: compute_budget(intent)["budget"] for intent in tax["intents"]}

    approved_rules: list[dict[str, Any]] = []
    avoid_rules: list[dict[str, Any]] = []
    outline_rules = []
    if eff_store != "none" and judgments_path and Path(judgments_path).is_file():
        deck_rules = recall_judgments(judgments_path, genre=canon_genre,page_type="deck_outline",top_k=3)
        outline_rules = sorted(deck_rules["approved_rules"]+deck_rules["avoid_rules"],key=lambda r:r["id"],reverse=True)[:3]
        rcl = recall_judgments(judgments_path, genre=canon_genre, top_k=3)
        approved_rules = rcl.get("approved_rules", [])
        avoid_rules = rcl.get("avoid_rules", [])

    exemplars: list[dict[str, Any]] = []
    self_built_templates: list[dict[str, Any]] = []
    if eff_store != "none" and db_path and Path(db_path).is_file():
        ex_rep = query_archive_exemplars(db_path, genre=canon_genre, top_k=3)
        exemplars = ex_rep.get("exemplars", [])
        tpl_rep = recall_templates(db_path, genre=canon_genre, top_k=8, per_intent=2)
        self_built_templates = tpl_rep.get("templates", [])

    for template in self_built_templates:
        template["reuse_meta_tag"] = f'<meta name="ppt-template-id" content="{template["tpl_id"]}"/>'

    facts_summary: dict[str, Any] = {}
    if facts_path is not None:
        if not Path(facts_path).is_file():
            return make_report("hermes_ppt", "error", problems=[f"facts file not found: {facts_path}"])
        f_doc = json.loads(Path(facts_path).read_text(encoding="utf-8"))
        facts_summary = f_doc.get("facts") if isinstance(f_doc, dict) and "facts" in f_doc else f_doc

    style_doc = None
    extra_css = ""
    overrides = []
    if style:
        from style_profile import prepare_style, read_profile
        style_doc = read_profile(Path(db_path).parent if db_path else pdir, style)
        extra_css, overrides = prepare_style(style_doc, theme, safe_area, bool(base_pptx))
    tokens_css_path = pdir / "tokens.css"
    tokens_css_path.write_text(generate_tokens_css(theme, safe_area) + extra_css, encoding="utf-8")

    # Recall genre-filtered bundled exemplars as fallback behind user's self-built HTML templates
    exemplar_htmls = _select_exemplar_htmls(canon_genre)

    wanted_genre = None if mix_genres else canon_genre
    prefs_snap = _load_prefs_optional(
        prefs_path=prefs_path,
        db_path=personal_lib,
        store_mode=eff_store,
        no_local_store=(eff_store == "none"),
        scope_id=scope_id,
        genre=canon_genre,
    )
    decoded_specs, decoded_layouts = {}, []
    if eff_store == "none":
        lib_p = None
        personal_profile = None
        layouts = []
        patterns = []
        image_styles = []
        image_archetypes = []
        pptx_styles = []
    else:
        lib_p = personal_lib
        personal_profile = pattern_store.identity(lib_p)
        layouts = personal_library.recall(wanted_genre, library, decoded_layouts=decoded_layouts)
        patterns = pattern_store.read_patterns(lib_p, wanted_genre)
        import image_store, style_dna_store
        image_styles = image_store.read_styles(lib_p, wanted_genre)
        arc_rows = image_store.read_archetypes(lib_p, wanted_genre, prefs=prefs_snap, decoded_specs=decoded_specs)
        image_archetypes = [
            {**a, "recipe_command": f"memoppt recipe --id {a['archetype_id']}"}
            for a in arc_rows
        ]
        pptx_styles = [
            {
                "style_id": s["style_id"],
                "genre": s["genre"],
                "tone": s["dna"]["tone"],
                "panel_mode": s["dna"]["panel"]["mode"],
                "chrome": [c["kind"] for c in s["dna"].get("chrome", [])],
                "support_pages": s["support_pages"],
                "recipe_command": f"memoppt recipe --style-id {s['style_id']}",
            }
            for s in style_dna_store.read_style_dnas(lib_p, wanted_genre)
        ]
    existing_prep_path = pdir / "prepare.json"
    delivery_group_id = None
    if existing_prep_path.is_file():
        try:
            old_prep = json.loads(existing_prep_path.read_text(encoding="utf-8"))
            if isinstance(old_prep, dict) and old_prep.get("delivery_group_id"):
                delivery_group_id = str(old_prep["delivery_group_id"])
        except Exception:
            delivery_group_id = None
    if not delivery_group_id:
        delivery_group_id = secrets.token_hex(8)
    prep = {
        "delivery_group_id": delivery_group_id,
        "store_mode": eff_store,
        "scope_id": scope_id,
        "prefs": prefs_snap,
        "personal_profile": personal_profile,
        "personal_layouts": layouts,
        "mix_genres": mix_genres,
        "personal_patterns": patterns,
        "personal_pptx_styles": pptx_styles,
        "personal_image_styles": image_styles,
        "personal_image_archetypes": image_archetypes,
        "genre": canon_genre,
        "style_profile": {k: style_doc[k] for k in ("id", "name", "version")} if style_doc else None,
        "rhythm_rule": style_doc["rhythm"]["value"] if style_doc else None,
        "style_overrides": overrides,
        "recommended_engine": "html",
        "outline_rules": {
            "pages": pages,
            "page_count": "Count cover, agenda, all chapter dividers, content pages and closing.",
            "claims": "State one conclusion per page and observe the intent-specific claim_max_chars budget.",
            "evidence": "Bind point facts to same-page supports. Supply a source or declare an evidence gap when no fact is available.",
            "approval": "Present the draft and wait for an explicit decision before running approve-plan.",
            "html_page_id": '<meta name="ppt-page-id" content="p03"/>',
        },
        "outline_schema": {"genre":"canonical genre", "governing_thought":"claim", "page_budget":{"min":5,"max":12}, "cover":{"page_id":"p01","claim":"title"}, "parts":[{"part_id":"A","part_title":"title","part_claim":"claim","pages":[{"page_id":"p03","intent":"metrics","claim":"claim","supports":["F1"],"points":[{"text":"evidence","fact":"F1"}],"evidence_gap":[]}]}], "closing":{"page_id":"end","intent":"summary","claim":"decision","supports":["F1"]}},
        "outline_rulings": outline_rules,
        "canonical_intents": sorted(tax["intents"].keys()),
        "budgets": budgets,
        "theme": theme,
        "safe_area_px": safe_area,
        "tokens_css": str(tokens_css_path),
        "composition_recipes": COMPOSITION_RECIPES,
        "hybrid_diagram_rule": "Use HTML <div> for all diagram node boxes & text (native editable DrawingML) and text-free <svg data-ppt='diagram'> strictly for connectors, arrows, curves, and visual frames (native_char_ratio=1.0).",
        "fact_injection_rule": "Use <span data-fact='F12' data-fact-mode='split'></span> in HTML and {\"fact\":\"F12\"} inside chart JSON scripts; never hardcode statistics.",
        "self_built_templates": self_built_templates,
        "judgments_path": str(Path(judgments_path).resolve()) if judgments_path else None,
        "template_reuse_rule": 'Use fill with new slots and facts for personal_layouts. Only self_built_templates use reuse_meta_tag. Omit it for original layouts. Include <meta name="ppt-intent" content="…"/> for every slide. For planned decks also copy the approved page_id into <meta name="ppt-page-id" content="p03"/>.',
        "exemplar_htmls": exemplar_htmls,
        "approved_rules": approved_rules,
        "avoid_rules": avoid_rules,
        "exemplars": exemplars,
        "facts_count": len(facts_summary),
        "facts": facts_summary,
    }
    from template_catalog import prepare_summary
    prep["catalog_summary"] = prepare_summary(prep, decoded_specs, decoded_layouts)
    if training:
        training_plan.prepare(prep)
    write_json(pdir / "prepare.json", prep)
    return make_report(
        "hermes_ppt",
        "passed",
        metrics={
            "action": "prepare",
            "catalog_summary": prep["catalog_summary"],
            **({"training_method": prep["training_method"],
                "prepare_file": str(pdir / "prepare.json")} if training else {}),
            "personal_layouts": len(layouts),
            "personal_patterns": len(patterns),
            "genre": canon_genre,
            "theme": theme["id"],
            "tokens_css": str(tokens_css_path),
            "self_built_templates": len(self_built_templates),
            "exemplar_htmls": len(exemplar_htmls),
            "approved_rules": len(approved_rules),
            "avoid_rules": len(avoid_rules),
            "exemplars": len(exemplars),
            "facts": len(facts_summary),
        },
        context=prep,
    )


def cmd_approve(project, outline, facts, by, allow_gaps=False, events=None, pages=None):
    from datetime import datetime, timezone
    pdir = Path(project)
    prepared = outline_plan.read(pdir/"prepare.json") if (pdir/"prepare.json").exists() else {}
    raw = Path(outline).read_bytes()
    doc = json.loads(raw)
    fact_map = outline_plan.project_facts(project, facts, prepared.get("facts", {}))
    report = outline_plan.lint(doc, fact_map, pages or prepared.get("outline_rules", {}).get("pages"), allow_gaps,
                               require_training="training_method" in prepared)
    if report["status"] != "passed":
        return report
    if by not in {"user", "waived"}:
        return make_report("hermes_ppt","failed",problems=["explicit approval required"])
    locked = outline_plan.inventory(doc)
    lock = dict(outline_path=str(Path(outline).resolve()), outline_sha256=hashlib.sha256(raw).hexdigest(),
                pages=locked, approved_by=by, approved_at=datetime.now(timezone.utc).isoformat())
    write_json(pdir/"plan_lock.json", lock)
    (pdir/"plan_pending.json").unlink(missing_ok=True)
    _append_event(Path(events or pdir/"events.jsonl"), "plan_approved", lock)
    return make_report("hermes_ppt","passed",metrics={"pages":len(locked),"approved_by":by})


def cmd_draft(project, payload, output, facts=None, allow_render_skip=False, force_overwrite=False):
    pdir = Path(project)
    pdir.mkdir(parents=True, exist_ok=True)
    # Retain one edit lock per destination while isolating each pass's inputs.
    key = hashlib.sha256(str(Path(output).resolve()).encode("utf-8")).hexdigest()[:16]
    work = pdir / f"draft_{key}"
    work.mkdir(exist_ok=True)
    draft_render = Path(tempfile.mkdtemp(prefix="render_", dir=work))
    doc = outline_plan.read(payload)
    doc["theme"] = "wireframe"
    prepared = outline_plan.read(pdir/"prepare.json") if (pdir/"prepare.json").exists() else {}
    fact_map = outline_plan.project_facts(project, facts, doc.get("facts", prepared.get("facts", {})))
    doc["facts"] = fact_map
    for slide in doc["slides"]:
        if slide.get("raw_html_file"):
            return make_report("hermes_ppt","failed",problems=["wireframe requires structured payload"])
        refs = slide.get("supports", [])
        sources = [str(p["source"]) for p in slide.get("points", []) if p.get("source")]
        sources.extend(str(fact_map[f]["source"]) for f in refs if isinstance(fact_map.get(f),dict) and fact_map[f].get("source"))
        media = slide.get("media") or {}
        if media:
            slide["media"] = {"subject":media.get("subject",""), "aspect":media.get("aspect","4:3"), "required":False}
        slide["notes"] = json.dumps(dict(page_id=slide["page_id"],supports=refs,sources=sources,
                                        **({"instructor": slide.get("notes", "")} if "training" in doc else {}),
                                        evidence_gap=slide.get("evidence_gap",[]),
                                        media={k:media[k] for k in ("subject","aspect","entity_id","required") if k in media}),ensure_ascii=False)
    rendered = render_adaptive_deck(write_json(work/"payload.json",doc), draft_render,facts_path=facts,theme_id="wireframe")
    if rendered["status"] != "passed":
        return rendered
    fl_path = Path(rendered["metrics"]["fact_lock"])
    if fl_path.is_file():
        fl_doc = outline_plan.read(fl_path)
        fl_doc["check_notes"] = False
        write_json(fl_path, fl_doc)
    gate = run_pipeline(rendered["metrics"]["html_dir"],work/"gate",output,track="b2",
                        fact_lock_path=str(fl_path),allow_render_skip=allow_render_skip,force_overwrite=force_overwrite)
    status = "draft" if gate["status"] in {"passed","passed_unverified","passed_smoke"} else gate["status"]
    return make_report("hermes_ppt",status,metrics=dict(gate["metrics"],work=str(work)),
                       problems=gate["problems"],warnings=gate["warnings"],gate=gate)


def cmd_resolve(
    project_dir: str | Path,
    payload_path: str | Path | None = None,
    db_path: str | Path | None = None,
    supplied_path: str | Path | None = None,
    *,
    requests_only: bool = False,
    provider: str | Path | None = None,
    max_images: int | None = None,
    no_local_store: bool = False,
    store_mode: str = "auto",
    scope: str | None = None,
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    eff_store = _effective_store_mode(store_mode, no_local_store)
    if eff_store == "none" and db_path:
        raise ValueError("no_local_store_conflicts_with_db")
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8")) if payload_path else {"slides": []}
    slides = payload.get("slides", [])
    media_reqs_v2 = image_handoff.collect_media_requests(pdir, slides)
    if requests_only:
        req_out = write_json(pdir / "media_requests.json", media_reqs_v2)
        return make_report(
            "hermes_ppt",
            "passed",
            metrics={
                "action": "resolve",
                "requests_only": True,
                "requests_file": str(req_out),
                "request_count": len(media_reqs_v2["requests"]),
                "media_requests": media_reqs_v2,
            },
        )
    if not payload_path:
        raise ValueError("resolve_requires_payload_unless_requests_only")
    canon_genre = normalize_genre(str(payload.get("genre") or "executive_report"), strict=True)

    used_shas: set[str] = set()
    auto_bound: list[dict[str, Any]] = []
    pending_sheets: list[dict[str, Any]] = []
    missing_assets: list[dict[str, Any]] = []
    requests = image_handoff.requests(pdir, slides)
    supplied = image_handoff.supplied(supplied_path, slides, requests_payload=media_reqs_v2)
    eff_scope = scope or payload.get("scope")
    from media_jobs import MediaJobs
    jobs = MediaJobs(pdir, media_reqs_v2, provider, max_images)
    req_by_slot = {r["slot_id"]: r for r in media_reqs_v2["requests"]}

    def _resolve_one_slot(idx: int, pid: str, slot_key: str, media: dict[str, Any]) -> None:
        if slot_key in requests or slot_key in supplied:
            for key in ("resolved_path", "_resolve_verified", "candidates", "sha256"):
                media.pop(key, None)
        if slot_key in supplied:
            media.update(supplied[slot_key])
            used_shas.add(media["sha256"])
            auto_bound.append({"page_id": pid, "slot_id": slot_key, "asset_id": media["asset_id"], "origin": "supplied"})
            return
        if media.get("_resolve_verified") and media.get("resolved_path") and Path(media["resolved_path"]).is_file():
            return
        media.pop("resolved_path", None)
        media.pop("_resolve_verified", None)

        entity_id = media.get("entity_id")
        query = str(media.get("subject") or media.get("query") or "")
        aspect = str(media.get("aspect") or "4:3")
        required = bool(media.get("required", True))

        cands: list[dict[str, Any]] = []
        if eff_store != "none" and db_path and Path(db_path).is_file():
            qrep = query_assets_db(
                db_path,
                query=query,
                require_entity=entity_id,
                aspect=aspect,
                used_shas=used_shas,
                top_k=6,
                genre=canon_genre,
                scope=eff_scope,
            )
            cands = qrep.get("candidates", [])

        if not cands:
            req = req_by_slot.get(slot_key)
            if req and req.get("allow_ai_generation"):
                generated, gen_err = jobs.resolve(req)
                if generated is not None:
                    media.update(generated)
                    used_shas.add(media["sha256"])
                    auto_bound.append({
                        "page_id": pid,
                        "slot_id": slot_key,
                        "asset_id": media["asset_id"],
                        "origin": "generated",
                    })
                    return
            else:
                gen_err = (req or {}).get("decision", "source_required")
            if required:
                missing_assets.append({
                    "page": idx,
                    "page_id": pid,
                    "slot_id": slot_key,
                    "entity_id": entity_id,
                    "subject": query,
                    "allow_ai_generation": bool((req or {}).get("allow_ai_generation", False)),
                    "reason": gen_err,
                })
            return

        req_aid = str(media.get("asset_id") or "").strip()
        cand_ok = len(cands) == 1 and bool(entity_id) and bool(cands[0].get("entity_verified"))
        if cand_ok and req_aid:
            chosen = cands[0]
            cand_ids = {f"lib_{chosen['sha256'][:10]}", Path(chosen["rel_path"]).stem, chosen["sha256"]}
            cand_ok = req_aid in cand_ids
        if cand_ok:
            chosen = cands[0]
            media["resolved_path"] = chosen["abs_path"]
            media["sha256"] = chosen["sha256"]
            media["asset_id"] = req_aid or f"lib_{chosen['sha256'][:10]}"
            media["license"] = chosen.get("license", "unknown")
            media["_resolve_verified"] = True
            used_shas.add(chosen["sha256"])
            auto_bound.append({"page_id": pid, "slot_id": slot_key, "asset_id": media["asset_id"], "rel_path": chosen["rel_path"]})
        else:
            cs_path = pdir / "contact_sheets" / f"cs_{slot_key}.png"
            cs_rep = build_contact_sheet([c["abs_path"] for c in cands], cs_path, aspect=aspect, cols=3, title_banner=f"{slot_key}: {query[:36]}")
            media["candidates"] = [
                {"pick": i, "sha256": c["sha256"], "abs_path": c["abs_path"], "rel_path": c["rel_path"], "license": c.get("license", "unknown")}
                for i, c in enumerate(cands, 1)
            ]
            idx_map = cs_rep.get("index_map") or []
            assert len(idx_map) == len(media["candidates"]), "contact sheet index_map drifted from candidates"
            pending_sheets.append({
                "page": idx,
                "page_id": pid,
                "slot_id": slot_key,
                "contact_sheet": str(cs_path),
                "candidate_count": len(cands),
            })

    for idx, sl in enumerate(slides, 1):
        pid = str(sl.get("page_id") or f"p{idx:02d}")
        if sl.get("intent"):
            sl["intent"] = normalize_intent(str(sl["intent"]), strict=True)
        mslots = sl.get("media_slots")
        if isinstance(mslots, dict):
            for bid, m in mslots.items():
                if isinstance(m, dict):
                    sid = str(m.get("slot_id") or f"{pid}_{bid}")
                    m.setdefault("slot_id", sid)
                    _resolve_one_slot(idx, pid, sid, m)
        media = sl.get("media")
        if isinstance(media, dict):
            sid = str(media.get("slot_id") or pid)
            _resolve_one_slot(idx, pid, sid, media)

    # Also auto-attach any supplied v2 slots targeting archetype media blocks not yet listed in payload
    slides_by_pid = {str(s.get("page_id") or f"p{i:02d}"): s for i, s in enumerate(slides, 1)}
    already_bound_slots = {a.get("slot_id") for a in auto_bound}
    for sid, entry in supplied.items():
        if sid in already_bound_slots:
            continue
        pid = str(entry["page_id"])
        sl = slides_by_pid.get(pid)
        if sl is None:
            continue
        mslots = sl.setdefault("media_slots", {})
        bid = str(entry.get("block_id") or sid)
        mslots[bid] = dict(entry)
        used_shas.add(entry["sha256"])
        auto_bound.append({"page_id": pid, "slot_id": sid, "asset_id": entry["asset_id"], "origin": "supplied"})

    image_handoff.record(pdir, requests, slides)
    resolved_path = write_json(pdir / "payload.resolved.json", payload)
    status = "passed" if not missing_assets else "missing_asset"
    return make_report(
        "hermes_ppt",
        status,
        metrics={
            "action": "resolve",
            "store_mode": eff_store,
            "resolved_payload": str(resolved_path),
            "auto_bound": len(auto_bound),
            "pending_contact_sheets": len(pending_sheets),
            "missing_required_assets": len(missing_assets),
            **({"generation_jobs": jobs.jobs} if jobs.jobs else {}),
        },
        auto_bound=auto_bound,
        pending_contact_sheets=pending_sheets,
        missing_assets=missing_assets,
    )


def cmd_build(
    project_dir: str | Path,
    payload_path: str | Path | None,
    output_pptx: str | Path,
    *,
    html_dir: str | Path | None = None,
    engine: str = "auto",
    selections_path: str | Path | None = None,
    facts_path: str | Path | None = None,
    db_path: str | Path | None = None,
    events_path: str | Path | None = None,
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
    de_ai: bool = False,
    allow_render_skip: bool = False,
    allow_overflow: bool = False,
    allow_placeholder: bool = False,
    allow_plan_deviation: bool = False,
    strict_claim: bool = False,
    outline: str | Path | None = None,
    skip_visual_critic: bool = False,
    force_overwrite: bool = False,
    no_local_store: bool = False,
    store_mode: str = "auto",
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    eff_store = _effective_store_mode(store_mode, no_local_store)
    if eff_store == "none" and db_path:
        raise ValueError("no_local_store_conflicts_with_db")

    if facts_path is not None and not Path(facts_path).is_file():
        return make_report("hermes_ppt", "error", problems=[f"facts file not found: {facts_path}"])

    # Determine active engine: 'html' (primary LLM HTML+SVG) vs 'adaptive' (fallback template FSM)
    eff_engine = engine
    if eff_engine == "auto":
        eff_engine = "html" if html_dir else "adaptive"
    if eff_engine == "html" and not html_dir:
        return make_report("hermes_ppt", "failed", problems=["--engine html requires --html-dir <dir>"])
    if eff_engine == "adaptive" and not payload_path:
        return make_report("hermes_ppt", "failed", problems=["--engine adaptive requires --payload <payload.json>"])

    # Capture raw source snapshot BEFORE reading payload or compiling so any mid-build edit is detected.
    import delivery_state
    pre_snapshot = delivery_state.capture_source_snapshot(
        pdir,
        html_dir=html_dir if eff_engine == "html" else None,
        facts_path=facts_path,
        payload_path=payload_path,
        design_plan_path=(pdir / "design_plan.json" if (pdir / "design_plan.json").is_file() else None),
        tokens_path=(pdir / "tokens.css" if (pdir / "tokens.css").is_file() else None),
        base_pptx=base_pptx,
    )

    payload = json.loads(Path(payload_path).read_text(encoding="utf-8")) if payload_path else {"slides": []}
    from plan_lock import check
    lock_errors, lock_warnings, locked_pages = check(pdir,payload,html_dir if eff_engine=="html" else None,strict_claim,outline)
    if lock_errors:
        return make_report("hermes_ppt","failed",problems=lock_errors,warnings=lock_warnings)
    render_dir = pdir/"render_work"
    if locked_pages or render_dir.exists():
        render_dir = Path(tempfile.mkdtemp(prefix="plan_render_" if locked_pages else "render_", dir=pdir))
    render_dir.mkdir(exist_ok=True)
    selections = json.loads(Path(selections_path).read_text(encoding="utf-8")) if selections_path else {}

    # Apply selections and snapshot every verified image into project delivery_assets/ + immutable assets.json
    snap_dir = pdir / "delivery_assets"
    snap_dir.mkdir(parents=True, exist_ok=True)
    assets_entries: list[dict[str, Any]] = []
    slot_asset_map: dict[str, dict[str, str]] = {}
    generated_asset_shas: list[str] = []
    build_problems: list[str] = []
    feedback_recorded = 0
    pending_feedback = []
    fb_db = None if eff_store == "none" else (Path(db_path) if db_path and Path(db_path).is_file() else None)
    fb_events = Path(events_path) if events_path else (fb_db.parent / "events.jsonl" if fb_db else None)

    def _process_build_media(pid: str, slot_key: str, media: dict[str, Any], *, also_pid: bool = False) -> None:
        sel_key = slot_key if slot_key in selections else (pid if also_pid and pid in selections else None)
        if sel_key is not None:
            raw_pick = selections[sel_key]
            try:
                pick = int(raw_pick)
            except (TypeError, ValueError):
                build_problems.append(f"{slot_key}: invalid selection pick {raw_pick!r} (expected integer)")
                return
            fb_ctx = asset_feedback_context(
                entity_id=media.get("entity_id"),
                genre=payload.get("genre"),
                query=media.get("subject") or media.get("query"),
            )
            ctx_key = fb_ctx["write_key"]
            candidates_key = [c.get("sha256") for c in media.get("candidates") or []]
            if pick == 0:
                if fb_db is not None:
                    for c in (media.get("candidates") or []):
                        if c.get("sha256"):
                            pending_feedback.append((slot_key, candidates_key, c["sha256"], ctx_key, "rejected"))
                media.pop("resolved_path", None)
                media.pop("candidates", None)
                media.pop("_resolve_verified", None)
            else:
                cands = media.get("candidates") or []
                matched = next((c for c in cands if int(c["pick"]) == pick), None)
                if matched is None:
                    valid_picks = [int(c["pick"]) for c in cands]
                    build_problems.append(f"{slot_key}: selection pick #{pick} not in resolved candidates {valid_picks}")
                    return
                if fb_db is not None and matched.get("sha256"):
                    pending_feedback.append((slot_key, candidates_key, matched["sha256"], ctx_key, "picked"))
                media["resolved_path"] = matched["abs_path"]
                media["sha256"] = matched["sha256"]
                media["asset_id"] = media.get("asset_id") or f"lib_{matched['sha256'][:10]}"
                media["license"] = matched.get("license", "unknown")
                media["_resolve_verified"] = True

        rpath = media.get("resolved_path")
        required = bool(media.get("required", True))
        if rpath:
            if not media.get("_resolve_verified"):
                build_problems.append(f"{slot_key}: unverified resolved_path {rpath!r} bypassed resolve/library provenance")
                return
            src_f = Path(rpath)
            if not src_f.is_file():
                build_problems.append(f"{slot_key}: resolved image file missing on disk: {rpath}")
                return
            real_sha = hashlib.sha256(src_f.read_bytes()).hexdigest()
            expected_sha = media.get("sha256")
            if expected_sha != real_sha:
                build_problems.append(f"{slot_key}: resolved image modified on disk since resolve (sha mismatch)")
                return
            dst_f = snap_dir / f"{real_sha[:12]}{src_f.suffix.lower()}"
            if not dst_f.is_file() or hashlib.sha256(dst_f.read_bytes()).hexdigest() != real_sha:
                shutil.copy2(src_f, dst_f)
            aid = media.get("asset_id") or f"lib_{real_sha[:10]}"
            media["resolved_path"] = str(dst_f.resolve())
            media["sha256"] = real_sha
            media["asset_id"] = aid
            provenance = media.get("provenance") if isinstance(media.get("provenance"), dict) else {}
            is_generated = media.get("source") == "generated"
            credit = "AI 生成示意图" if is_generated else (provenance.get("credit") or provenance.get("reference"))
            entry = {
                "path": str(dst_f.resolve()),
                "id": aid,
                "entity_id": media.get("entity_id"),
                "sha256": real_sha,
                **({"fit_mode": media["fit_mode"]} if media.get("fit_mode") else {}),
                **({"focal": media["focal"]} if media.get("focal") else {}),
                **({"credit": credit} if credit else {}),
            }
            slot_asset_map[slot_key] = entry
            if also_pid and pid != slot_key:
                slot_asset_map.setdefault(pid, entry)
            if real_sha not in generated_asset_shas:
                generated_asset_shas.append(real_sha)
            assets_entries.append({
                "id": aid,
                "kind": "generated" if is_generated else "supplied",
                "subject_type": "conceptual_diagram" if is_generated else "real_world_entity",
                "path": f"delivery_assets/{dst_f.name}",
                "sha256": real_sha,
                "license": media.get("license", "provider_terms" if is_generated else "internal_library"),
            })
        elif required and not allow_placeholder:
            build_problems.append(f"{slot_key}: required media slot has no resolved asset (pass --allow-placeholder for drafts)")

    for idx, sl in enumerate(payload.get("slides", []), 1):
        pid = str(sl.get("page_id") or f"p{idx:02d}")
        mslots = sl.get("media_slots")
        if isinstance(mslots, dict):
            for bid, m in mslots.items():
                if isinstance(m, dict):
                    sid = str(m.get("slot_id") or f"{pid}_{bid}")
                    _process_build_media(pid, sid, m, also_pid=False)
        media = sl.get("media")
        if isinstance(media, dict):
            sid = str(media.get("slot_id") or pid)
            _process_build_media(pid, sid, media, also_pid=True)

    if build_problems:
        return make_report("hermes_ppt", "failed", problems=build_problems)

    # The gate reads the candidate manifest. Keep the delivered manifest until success.
    staged_assets = [dict(a, path="../" + a["path"]) for a in assets_entries]
    assets_manifest_path = write_json(render_dir / "assets.json", {"assets": staged_assets})
    critic_rep: dict[str, Any] | None = None
    extra_warnings: list[Any] = lock_warnings

    if eff_engine == "html":
        # Primary visual-first LLM HTML+SVG engine: inject data-fact & verified assets -> visual_critic -> ppt_gate
        from plan_lock import ordered_html_files
        ordered = ordered_html_files(pdir, html_dir)
        fills = personal_library.check_fills(pdir, html_dir, slot_asset_map, facts_path)
        tokens_p = pdir / "tokens.css"
        if not tokens_p.is_file():
            thm, safe = derive_theme_and_safe_area(theme_id, base_pptx=base_pptx)
            tokens_p.write_text(generate_tokens_css(thm, safe), encoding="utf-8")
        st_render = inject_html_dir(
            html_dir,
            render_dir,
            facts_path=facts_path,
            resolved_assets=slot_asset_map,
            tokens_css_path=tokens_p,
            keep_sources=True,
            ordered_files=ordered,
            instructor_notes=({s["page_id"]: s.get("notes") for s in payload["slides"]}
                              if "training" in payload else None),
            strict_assets=bool(slot_asset_map or any(r.get("needs_image") for r in fills.values())) and not allow_placeholder,
        )
        if st_render["status"] != "passed":
            return make_report("hermes_ppt", "failed", problems=st_render["problems"], html_fact_inject=st_render)
        smap = st_render["metrics"].get("source_map") or {}
        if smap:
            fills = {out_n: fills[orig_n] for out_n, orig_n in smap.items() if orig_n in fills}
        rendered_html_dir = st_render["metrics"]["html_dir"]
        fact_lock_p = st_render["metrics"].get("fact_lock")
        slides_count = st_render["metrics"]["slides_processed"]
        needs_split_cnt = 0

        if not skip_visual_critic:
            critic_rep = critique_html_dir(rendered_html_dir)
            extra_warnings.extend(critic_rep.get("warnings", []))
            if critic_rep["status"] != "passed":
                return make_report(
                    "hermes_ppt",
                    "failed",
                    problems=[f"visual_critic failed ({len(critic_rep['problems'])} problems)"],
                    warnings=extra_warnings,
                    visual_critic=critic_rep,
                )
    else:
        # Fallback adaptive template FSM engine (for weak models / fast drafts)
        final_payload_path = write_json(pdir / "payload.build.json", payload)
        st_render = render_adaptive_deck(
            final_payload_path,
            render_dir,
            facts_path=facts_path,
            theme_id=theme_id,
            base_pptx=base_pptx,
            allow_overflow=allow_overflow,
        )
        extra_warnings.extend(st_render.get("warnings", []))
        if st_render["status"] != "passed":
            return make_report(
                "hermes_ppt",
                "failed",
                problems=st_render["problems"],
                needs_split=st_render.get("needs_split", []),
                adaptive_render=st_render,
            )
        rendered_html_dir = st_render["metrics"]["html_dir"]
        fact_lock_p = st_render["metrics"].get("fact_lock")
        slides_count = st_render["metrics"]["slides_rendered"]
        needs_split_cnt = st_render["metrics"]["needs_split_count"]

    design = None
    design_path = pdir / "design_plan.json"
    if eff_engine == "html" and design_path.is_file():
        from design_plan_lint import lineage as design_lineage, voting_archetype
        try:
            design = outline_plan.read(design_path)
            if not isinstance(design, dict):
                raise ValueError("invalid_design_plan")
        except (OSError, ValueError):
            return make_report("hermes_ppt", "failed", problems=["invalid_design_plan"])

    gate_rep = run_pipeline(
        rendered_html_dir,
        pdir / "gate_work",
        output_pptx,
        track="b2",
        assets_path=assets_manifest_path,
        fact_lock_path=fact_lock_p,
        de_ai=de_ai,
        base_pptx=base_pptx,
        force_overwrite=force_overwrite,
        allow_render_skip=allow_render_skip,
        **({"allow_plan_deviation": True} if allow_plan_deviation else {}),
        **({"design_plan": design} if design is not None else {}),
    )
    audit = gate_rep.get("stages", {}).get("design_plan_lint", {}).get("metrics")
    if gate_rep["status"] not in {"passed", "passed_smoke", "passed_unverified"}:
        return make_report(
            "hermes_ppt", gate_rep["status"], problems=gate_rep["problems"],
            warnings=extra_warnings + gate_rep.get("warnings", []), render=st_render,
            visual_critic=critic_rep, gate=gate_rep,
            **({"design_plan_lint": audit} if audit else {}),
            metrics={"feedback_recorded": 0, "visual_verified": False,
                     **({"design_plan_lint": audit} if audit else {})},
        )
    gate_dir = Path(gate_rep["metrics"]["work_dir"])
    write_json(pdir / "assets.json", {"assets": assets_entries})

    # Emit slot_map.json so mark-final can track template retention, auto-save approved HTML templates,
    # demote boss-replaced photos, and prevent trust-laundering of generated-deck media!
    slides_meta: list[dict[str, Any]] = []
    payload_slides = payload.get("slides") or []
    if eff_engine == "html" and html_dir:
        prepare_path = pdir / "prepare.json"
        prepared = json.loads(prepare_path.read_text(encoding="utf-8")) if prepare_path.is_file() else {}
        genre = prepared.get("genre") or payload.get("genre")
        candidates = recall_templates(fb_db, genre, top_k=None)["templates"] if fb_db and genre else []
        fingerprints = {
            t["tpl_id"]: structure_fingerprint(Path(t["html_path"]).read_text(encoding="utf-8"))
            for t in candidates if Path(t["html_path"]).is_file()
        }
        scene = outline_plan.read(gate_dir / "scene.json")
        native = {}
        if any(receipt.get("modules") for receipt in fills.values()):
            from element_inventory import inventory_pptx
            from pattern_feedback import verified_parts
            pages = [i for i,s in enumerate(scene["slides"],1)
                     if fills.get(Path(s["source_html"]).name,{}).get("modules")]
            if pages:
                native = {s["page"]:s for s in inventory_pptx(output_pptx,pages)["slides"]}
        for i, page in enumerate(scene["slides"], 1):
            hf = render_dir / "source" / page["source_html"]
            sl_p = payload_slides[i - 1] if i - 1 < len(payload_slides) else {}
            raw_h = hf.read_text(encoding="utf-8", errors="ignore")
            m_tpl = _TPL_META_RE.search(raw_h)
            m_int = _INTENT_META_RE.search(raw_h)
            tid = sl_p.get("template_id") or (m_tpl.group(1).strip() if m_tpl else None)
            lineage = "declared" if tid else None
            filled = fills.get(hf.name)
            parts = []
            archetype_id = None
            if filled and filled.get("archetype_id"):
                archetype_id = filled["archetype_id"]
                tid = tid or archetype_id
                lineage = "archetype"
            elif filled and filled.get("layout_id") == tid:
                if filled.get("modules"):
                    row = dict(page_num=i,template_id=tid,modules=filled["modules"])
                    page_id = (locked_pages[i-1] if locked_pages else sl_p).get("page_id") or hf.stem
                    if i in native and filled["page_id"] == page_id:
                        parts = verified_parts(row, native[i])
                    if parts:
                        lineage = "composed"
                    else:
                        extra_warnings.append({"code":"unverified_composition","page":i})
                else:
                    lineage = "filled"
            if not tid and fingerprints:
                fp = structure_fingerprint(raw_h)
                score, candidate = max((structure_similarity(fp, other), key) for key, other in fingerprints.items())
                if score >= 0.85:
                    tid, lineage = candidate, "inferred"
            stages = {}
            if audit:
                evidence = audit["pages"][i-1]
                stages = design_lineage(evidence)
                if lineage == "archetype":
                    tid, lineage = None, None
                archetype_id = voting_archetype(stages)
                if archetype_id and not lineage:
                    tid, lineage = archetype_id, "archetype"
            sl_intent = sl_p.get("intent") or (m_int.group(1).strip() if m_int else "metrics")
            ref_png = gate_dir / page["ref_image"]
            rend_h = Path(rendered_html_dir) / hf.name
            slides_meta.append({
                "page_num": i,
                "page_id": evidence["page_id"] if audit else str(sl_p.get("page_id") or hf.stem),
                **stages,
                "intent": sl_intent,
                "source_html": str(hf.resolve()),
                "rendered_html": str(rend_h.resolve()) if rend_h.is_file() else None,
                "template_id": tid,
                **({"archetype_id": archetype_id} if archetype_id else {}),
                "lineage": lineage,
                **({"profile":filled.get("profile")} if filled and lineage in ("filled","composed","archetype") else {}),
                **({"modules": parts} if parts else {}),
                "ref_png": str(ref_png.resolve()) if ref_png.is_file() else None,
            })
        if candidates and not any(sl["template_id"] for sl in slides_meta):
            extra_warnings.append({"code": "template_lineage_missing", "genre": genre})
    else:
        for i, sl_p in enumerate(payload_slides, 1):
            slides_meta.append({
                "page_num": i,
                "page_id": str(sl_p.get("page_id") or f"p{i:02d}"),
                "intent": str(sl_p.get("intent") or "metrics"),
                "source_html": None,
                "template_id": sl_p.get("template_id"),
                "ref_png": None,
            })

    for i, meta in enumerate(slides_meta):
        page = locked_pages[i] if locked_pages else (payload_slides[i] if i < len(payload_slides) else {})
        meta["part_id"] = page.get("part_id")
        if locked_pages:
            meta.update({k:page[k] for k in ("page_id","intent","claim")})
    all_gen_shas = sorted(set(generated_asset_shas) | _pptx_media_shas(output_pptx))
    prep_meta: dict[str, Any] = {}
    prep_file = pdir / "prepare.json"
    if prep_file.is_file():
        try:
            loaded_prep = json.loads(prep_file.read_text(encoding="utf-8"))
            if isinstance(loaded_prep, dict):
                prep_meta = loaded_prep
        except Exception:
            prep_meta = {}
    slot_genre = payload.get("genre") or prep_meta.get("genre") or (design or {}).get("genre")
    if slot_genre:
        try:
            slot_genre = normalize_genre(str(slot_genre), strict=False)
        except Exception:
            pass
    delivery_group_id = str(prep_meta.get("delivery_group_id") or "")
    if not delivery_group_id:
        delivery_group_id = hashlib.sha256(str(pdir.resolve()).encode("utf-8")).hexdigest()[:16]
    asset_entities = {
        v["sha256"]: v["entity_id"]
        for v in slot_asset_map.values()
        if v.get("sha256") and v.get("entity_id")
    }
    out_sha = gate_rep["metrics"]["pptx_sha256"] if "pptx_sha256" in gate_rep.get("metrics", {}) else gate_rep["stages"]["export_manifest"]["metrics"]["pptx_sha256"]
    slot_map_path = write_json(
        pdir / "slot_map.json",
        {
            "engine": eff_engine,
            "genre": slot_genre,
            "delivery_group_id": delivery_group_id,
            "output_pptx": str(Path(output_pptx).resolve()),
            "output_sha256": out_sha,
            "generated_asset_shas": all_gen_shas,
            "asset_entities": asset_entities,
            "slides": slides_meta,
        },
    )
    delivery_state.write_source_snapshot(
        pdir,
        assets_path=(pdir / "assets.json" if (pdir / "assets.json").is_file() else None),
        tokens_path=(pdir / "tokens.css" if (pdir / "tokens.css").is_file() else None),
        pptx_sha256=out_sha,
        slot_map_path=slot_map_path,
        pre_snapshot=pre_snapshot,
    )
    d_state = delivery_state.inspect_project(pdir)

    if eff_store != "none" and fb_db is not None:
        for decision in pending_feedback:
            _, _, sha, ctx_key, outcome = decision
            key = json.dumps([str(pdir.resolve()), *decision], ensure_ascii=False)
            result = record_asset_feedback(
                fb_db, fb_events, sha, ctx_key, outcome=outcome,
                decision_id=hashlib.sha256(key.encode("utf-8")).hexdigest(),
            )
            feedback_recorded += int(result["metrics"]["recorded"])

    return make_report(
        "hermes_ppt",
        gate_rep["status"],
        problems=gate_rep["problems"],
        warnings=extra_warnings + gate_rep.get("warnings", []),
        metrics={
            "action": "build",
            **({"design_plan_lint": audit} if audit else {}),
            "engine": eff_engine,
            "output_pptx": str(Path(output_pptx)),
            "slot_map": str(slot_map_path),
            "slides": slides_count,
            "needs_split_count": needs_split_cnt,
            "feedback_recorded": feedback_recorded,
            "visual_critic_passed": critic_rep["status"] == "passed" if critic_rep else None,
            "visual_verified": gate_rep["metrics"].get("visual_verified", False),
            "renderer": gate_rep["metrics"].get("renderer", "none"),
            "delivery_state": d_state,
            "next_action": d_state["next_action"],
            "blockers": d_state["blockers"],
            "limitations": d_state["limitations"],
            "artifacts": d_state["artifacts"],
            "requires_user": d_state["requires_user"],
        },
        render=st_render,
        visual_critic=critic_rep,
        **({"design_plan_lint": audit} if audit else {}),
        gate=gate_rep,
    )


def cmd_mark_final(
    generated_pptx: str | Path,
    finalized_pptx: str | Path,
    genre: str,
    db_path: str | Path,
    events_path: str | Path,
    curate_pages: list[int] | None = None,
    entities_path: str | Path | None = None,
    slot_map_path: str | Path | None = None,
    save_templates: bool = False,
    accepted_as_is: bool = False,
    judgments_path: str | Path | None = None,
) -> dict[str, Any]:
    d_rep = diff_decks(generated_pptx, finalized_pptx)
    if d_rep["status"] != "passed":
        return make_report("hermes_ppt", "failed", problems=d_rep["problems"])
    gen_sha = d_rep["metrics"]["generated_sha256"]
    fin_sha = d_rep["metrics"]["finalized_sha256"]

    # Load slot_map.json if passed or co-located beside generated_pptx
    smap: dict[str, Any] = {}
    sm_candidate = Path(slot_map_path) if slot_map_path else (Path(generated_pptx).parent / "slot_map.json")
    if sm_candidate.is_file():
        smap = json.loads(sm_candidate.read_text(encoding="utf-8"))
        if smap.get("output_sha256") and smap["output_sha256"] != gen_sha:
            return make_report("hermes_ppt", "failed", problems=["slot_map does not match generated PPTX"])

    # Anti-trust-laundering: NEVER upgrade images that were already in our generated deck to trusted pptx_context!
    gen_media_shas: set[str] = set(smap.get("generated_asset_shas") or []) | _pptx_media_shas(generated_pptx)

    arch_rep = ingest_pptx_archive(
        db_path,
        finalized_pptx,
        genre=genre,
        curate_pages=curate_pages,
        entities_path=entities_path,
        source_kind="boss_approved",
        parent_deck_sha=gen_sha,
        exclude_trust_upgrade_shas=gen_media_shas,
    )
    if arch_rep["status"] != "passed":
        return make_report("hermes_ppt", "failed", problems=arch_rep["problems"], diff=d_rep, archive=arch_rep)

    # Demote any image that boss explicitly replaced in finalized_pptx (scoped ranking-only negative signal)
    boss_image_demotions = 0
    canon_genre = normalize_genre(genre, strict=True)
    slot_asset_entities = smap.get("asset_entities") or {}
    for ch in d_rep.get("changes") or []:
        if ch.get("kind") == "image_replaced" and ch.get("from_sha"):
            pref = str(ch["from_sha"])
            full_matches = [s for s in gen_media_shas if s.startswith(pref)]
            for fsha in full_matches:
                ent_id = slot_asset_entities.get(fsha)
                res = record_asset_feedback(
                    db_path,
                    events_path,
                    fsha,
                    entity_id=ent_id,
                    genre=canon_genre,
                    outcome="rejected",
                    decision_id=f"swap:{gen_sha}:{fin_sha}:{fsha}",
                )
                boss_image_demotions += int(res["metrics"]["recorded"])

    # Update template retention outcomes & optionally admit boss-retained HTML slides into self-built template store
    retained_pages: list[int] = list(d_rep.get("retained_pages") or [])
    retained_set = set(retained_pages)
    templates_saved: list[dict[str, Any]] = []
    template_outcomes_updated = 0
    unconfirmed = d_rep["metrics"]["identical_file"] and not accepted_as_is
    for sl_m in ([] if unconfirmed else smap.get("slides") or []):
        pnum = int(sl_m.get("page_num") or 0)
        is_kept = pnum in retained_set
        tid = sl_m.get("template_id")
        if tid:
            res_out = record_template_outcome(db_path, events_path, str(tid), kept=is_kept)
            if res_out["status"] == "passed":
                template_outcomes_updated += 1
        src_html = sl_m.get("source_html")
        if save_templates and is_kept and src_html and Path(src_html).is_file():
            raw_int = str(sl_m.get("intent") or "metrics")
            try:
                canon_int = normalize_intent(raw_int, strict=True)
            except ValueError:
                canon_int = "metrics"
            sv_rep = save_template(
                db_path,
                events_path,
                src_html,
                genre,
                canon_int,
                name=str(sl_m.get("page_id") or Path(src_html).stem),
                preview_png=sl_m.get("ref_png"),
                critic_html_file=sl_m.get("rendered_html"),
                source_deck_sha=fin_sha,
                credited_template_id=tid if tid and res_out["status"] == "passed" else None,
            )
            if sv_rep["status"] == "passed":
                templates_saved.append(sv_rep["metrics"])

    style_changes = {}
    for change in d_rep["changes"]:
        if change.get("category") != "style":
            continue
        before = change.get("from", change.get("from_pt"))
        after = change.get("to", change.get("to_pt"))
        key = json.dumps([change["kind"], before, after], sort_keys=True)
        item = style_changes.setdefault(key, {"kind": change["kind"], "from": before, "to": after, "evidence": []})
        item["evidence"].append({"page": change["page"], "shape": change["name"]})

    from judgment_store import sync_memory_markdown
    prepare_file = sm_candidate.parent / "prepare.json"
    prepared = json.loads(prepare_file.read_text(encoding="utf-8")) if prepare_file.is_file() else {}
    ledger = judgments_path or prepared.get("judgments_path") or Path(events_path).parent / "judgments.jsonl"
    suggestion = sync_memory_markdown(ledger)
    from deck_diff import outline_signals
    from library_db import record_outline_outcome
    signals = outline_signals(d_rep,smap.get("slides",[]))
    actions = []
    if smap.get("slides") and not unconfirmed:
        n_slides = max(1, len(smap.get("slides") or []))
        def _band(pnum):
            ratio = float(pnum) / n_slides
            return "early" if ratio <= 0.34 else ("mid" if ratio <= 0.67 else "late")
        sanitized_signals = []
        d_group = smap.get("delivery_group_id") or gen_sha
        for sig in signals:
            kind = sig.get("kind")
            entry = {
                "genre": canon_genre,
                "delivery_group_id": d_group,
                "kind": kind,
                "intent": sig.get("intent"),
                "part_id": sig.get("part_id"),
            }
            if kind == "slide_moved":
                fp_n, tp_n = int(sig.get("from_page") or 0), int(sig.get("to_page") or 0)
                entry.update(
                    direction="earlier" if tp_n < fp_n else "later",
                    move_scope="within_part" if sig.get("move_scope") == "章内" else "cross_part",
                    from_band=_band(fp_n),
                    to_band=_band(tp_n),
                )
            sanitized_signals.append(entry)
        record_outline_outcome(
            db_path,
            events_path,
            dict(
                generated_sha256=gen_sha,
                finalized_sha256=fin_sha,
                genre=canon_genre,
                delivery_group_id=smap.get("delivery_group_id") or gen_sha,
                signals=sanitized_signals,
            ),
        )
    proposed_outline = []
    for signal in signals:
        page_id = signal["page_id"]
        if signal["kind"] == "slide_moved":
            rule = f"将页面 {page_id} 从第 {signal['from_page']} 页调至第 {signal['to_page']} 页（{signal['move_scope']}）"
        elif signal["kind"] == "slide_deleted":
            rule = f"审阅 {signal['part_id'] or '全篇'} 中 {signal['intent']} 页 {page_id} 的保留条件"
        else:
            rule = f"标题由「{signal['from']}」调整为「{signal['to']}」"
        proposed_outline.append(dict(page_type="deck_outline",rule_summary=rule,evidence=signal))
    if proposed_outline:
        actions.append("review_proposed_outline_rulings")
    if d_rep.get("proposed_rulings"):
        actions.append("review_proposed_rulings")
    if style_changes:
        actions.append("review_proposed_style_updates")
    actions.append("sync_memory_with_hermes")
    # Record ONLY factual finalization metadata to events.jsonl; unconfirmed proposed_rulings stay in report until human confirms!
    _append_event(
        Path(events_path),
        "deck_finalized",
        {
            "generated_sha256": gen_sha,
            "finalized_sha256": fin_sha,
            "genre": normalize_genre(genre, strict=True),
            "total_changes": d_rep["metrics"]["total_changes"],
            "retained_pages": retained_pages,
            "templates_saved": len(templates_saved),
        },
    )
    return make_report(
        "hermes_ppt",
        "passed",
        warnings=[{"code": "final_identical_to_generated"}] if unconfirmed else [],
        metrics={
            "action": "mark-final",
            "generated_sha256": gen_sha,
            "finalized_sha256": fin_sha,
            "total_changes": d_rep["metrics"]["total_changes"],
            "retained_pages_count": len(retained_pages),
            "curated_pages_saved": arch_rep["metrics"]["curated_pages_saved"],
            "templates_saved": len(templates_saved),
            "template_outcomes_updated": template_outcomes_updated,
            "boss_image_demotions": boss_image_demotions,
        },
        retained_pages=retained_pages,
        proposed_rulings=d_rep.get("proposed_rulings", []),
        proposed_style_updates=list(style_changes.values()),
        proposed_outline_rulings=proposed_outline,
        memory_entry_suggestion={k: suggestion[k] for k in ("memory_entry", "replace_hint")},
        next_actions=actions,
        saved_templates=templates_saved,
        diff=d_rep,
        archive=arch_rep,
    )


def create_parser():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    personal_library.register(sub)
    catalog = sub.add_parser("catalog", help="Browse content-free templates and built-in recipes")
    catalog.add_argument("--library", help="Read-only personal library")
    catalog.add_argument("--db", help="Optional read-only legacy HTML archive")
    catalog.add_argument("--genre", help="Canonical genre or alias, including universal recipes")
    catalog.add_argument("--intent", help="Primary or compatible intent")
    catalog.add_argument("--component", help="Component kind, e.g. chart, stat, flow or media")
    catalog.add_argument("--training-role", choices=("observe", "mechanism", "contrast", "evidence", "boundary", "action"))
    catalog.add_argument("--id", help="Exact catalog entry_id")
    catalog.add_argument("--html", help="Export a standalone SVG gallery to this HTML file")
    catalog.add_argument("--snapshot", help="Explicit JSON blueprint, personal layout or object with an assets array")
    catalog.add_argument("--origin", choices=("all", "learned", "builtin"), default="all")
    catalog.add_argument("--store", choices=("auto", "local", "none"), default="auto")
    catalog.add_argument("--no-local-store", action="store_true")

    lint = sub.add_parser("design-plan-lint", help="Verify HTML scene components against a design plan")
    lint.add_argument("--plan", required=True)
    lint.add_argument("--scene", required=True)
    lint.add_argument("--no-local-store", action="store_true", help="Always stateless")
    recommend = sub.add_parser("recommend", help="Write a content-free design_plan.json for HTML authoring")
    recommend.add_argument("--project", required=True)
    recommend.add_argument("--payload", required=True)
    recommend.add_argument("--library", help="Read-only personal library")
    recommend.add_argument("--db", help="Optional read-only HTML archive")
    recommend.add_argument("--mix-genres", action="store_true")
    recommend.add_argument("--prefs", help="Explicit preference rules instead of stored rules")
    recommend.add_argument("--scope", default="global")
    recommend.add_argument("--snapshot", help="Explicit blueprint or layout JSON")
    recommend.add_argument("--no-local-store", action="store_true")
    recommend.add_argument("--store", choices=("auto", "local", "none"), default="auto")

    p_p = sub.add_parser("prepare", help="Step 1: Load budgets, theme/safe-area, rulings, exemplars, facts")
    p_p.add_argument("--project", required=True)
    p_p.add_argument("--genre", required=True)
    p_p.add_argument("--db")
    p_p.add_argument("--library", help="Optional personal layouts.sqlite")
    p_p.add_argument("--mix-genres", action="store_true", help="Include reference designs from other genres")
    p_p.add_argument("--training", action="store_true", help="Plan a case-led lesson with teacher notes and a transfer question")
    p_p.add_argument("--judgments")
    p_p.add_argument("--facts")
    p_p.add_argument("--theme", default="executive_light")
    p_p.add_argument("--base-pptx")
    p_p.add_argument("--style", help="Style ID in the selected library or path to a style profile")
    p_p.add_argument("--prefs", help="External memoppt.prefs/1 JSON snapshot (ignores local store)")
    p_p.add_argument("--no-local-store", action="store_true", help="Disable all local SQLite reads/writes (Hermes external mode)")
    p_p.add_argument("--store", choices=("auto", "local", "none"), default="auto", help="Preference/memory store mode")
    p_p.add_argument("--scope", default="global", help="Scope ID for preference/asset isolation")

    p_p.add_argument("--pages")
    outline_plan.args_for(sub.add_parser("plan"))
    sync = sub.add_parser("plan-sync")
    for key in ("project","draft","edited","outline"):
        sync.add_argument("--"+key, required=True)
    sync.add_argument("--apply",action="store_true")
    approve = sub.add_parser("approve-plan")
    outline_plan.args_for(approve)
    approve.add_argument("--by", choices=["user","waived"], required=True)
    approve.add_argument("--events")
    draft = sub.add_parser("draft")
    draft.add_argument("--project", required=True)
    draft.add_argument("--payload", required=True)
    draft.add_argument("-o","--output", required=True)
    draft.add_argument("--facts")
    draft.add_argument("--allow-render-skip", action="store_true")
    draft.add_argument("--force-overwrite", action="store_true")
    p_r = sub.add_parser("resolve", help="Step 2: Validate payload & batch-resolve media slots")
    p_r.add_argument("--project", required=True)
    p_r.add_argument("--payload", help="Draft payload JSON (optional when using --requests-only)")
    p_r.add_argument("--db")
    p_r.add_argument("--supplied", help="Host-supplied memoppt.assets/1 or memoppt.assets/2 manifest")
    p_r.add_argument("--assets", help="Alias for --supplied (memoppt.assets/2 manifest)")
    p_r.add_argument("--requests-only", action="store_true", help="Emit memoppt.media-requests/2 JSON without querying any local DB")
    p_r.add_argument("--provider", help="Optional image generation adapter JSON config (HTTP or local script) for eligible illustration slots")
    p_r.add_argument("--max-images", type=int, help="Maximum number of generated illustration calls for this resolve run")
    p_r.add_argument("--no-local-store", action="store_true", help="Disable local asset DB lookup (Hermes external mode)")
    p_r.add_argument("--store", choices=("auto", "local", "none"), default="auto")
    p_r.add_argument("--scope", help="Asset scope filter (e.g. client:acme)")

    p_b = sub.add_parser("build", help="Step 3: Snapshot assets -> HTML+fact_inject+visual_critic (primary) or adaptive_render (fallback) -> ppt_gate")
    p_b.add_argument("--project", required=True)
    p_b.add_argument("--html-dir", help="Primary LLM-authored HTML+SVG slide directory (--engine html)")
    p_b.add_argument("--payload", help="Resolved payload JSON (for verified media slots and/or --engine adaptive)")
    p_b.add_argument("--engine", choices=("auto", "html", "adaptive"), default="auto")
    p_b.add_argument("-o", "--output", required=True)
    p_b.add_argument("--selections")
    p_b.add_argument("--facts")
    p_b.add_argument("--db", help="Optional library.sqlite to log contact-sheet pick/reject feedback")
    p_b.add_argument("--events", help="Optional events.jsonl for contact-sheet feedback audit log")
    p_b.add_argument("--theme", default="executive_light")
    p_b.add_argument("--base-pptx")
    p_b.add_argument("--de-ai", action="store_true")
    p_b.add_argument("--allow-render-skip", action="store_true")
    p_b.add_argument("--allow-overflow", action="store_true")
    p_b.add_argument("--allow-placeholder", action="store_true")
    p_b.add_argument("--allow-plan-deviation", action="store_true", help="Explicitly waive blocking design_plan_lint findings for this build")
    p_b.add_argument("--outline")
    p_b.add_argument("--strict-claim", action="store_true")
    p_b.add_argument("--skip-visual-critic", action="store_true")
    p_b.add_argument("--force-overwrite", action="store_true")
    p_b.add_argument("--no-local-store", action="store_true", help="Disable all local SQLite reads/writes")
    p_b.add_argument("--store", choices=("auto", "local", "none"), default="auto")

    p_doc = sub.add_parser("doctor", help="Diagnose Python, Playwright, Office renderer, CJK fonts, and optional project readiness")
    p_doc.add_argument("--project", help="Optional project directory to check delivery readiness")
    p_doc.add_argument("--skip-browser", action="store_true", help="Check Chromium executable without launching browser")
    p_doc.add_argument("--verbose", action="store_true", help="Include full local paths (disabled by default)")

    p_fin = sub.add_parser("finalize", help="Close project delivery honestly (formal exit 0, or --accept-draft exit 3/4)")
    p_fin.add_argument("--project", required=True, help="Project directory")
    p_fin.add_argument("--accept-draft", action="store_true", help="Explicitly accept smoke/unverified draft without faking PowerPoint verification")
    p_fin.add_argument("--note", help="Optional short note recorded in finalized.json")

    p_m = sub.add_parser("mark-final", help="Post-delivery: Diff boss-edited final vs generated, archive & update self-learning stores")
    p_m.add_argument("--generated", required=True)
    p_m.add_argument("--final", required=True)
    p_m.add_argument("--genre", required=True)
    p_m.add_argument("--db", required=True)
    p_m.add_argument("--events", required=True)
    p_m.add_argument("--curate-pages")
    p_m.add_argument("--entities")
    p_m.add_argument("--slot-map", help="Optional slot_map.json emitted by build (auto-detected if beside --generated)")
    p_m.add_argument("--judgments", help="Judgment ledger for the Hermes memory suggestion")
    p_m.add_argument("--accepted-as-is", action="store_true", help="Count an identical final as approved")
    p_m.add_argument("--save-templates", action="store_true", help="Admit boss-retained HTML slides into self-built template store")

    return ap, sub.choices


def execute(args):
    try:
        if getattr(args, "personal", False):
            report = personal_library.dispatch(args)
        elif args.cmd == "design-plan-lint":
            from design_plan_lint import lint_design_plan
            result = lint_design_plan(outline_plan.read(args.plan), outline_plan.read(args.scene))
            report = make_report("hermes_ppt", result["status"], metrics=result,
                                 problems=["design_plan_deviated"] if result["status"] == "failed" else [])
        elif args.cmd == "recommend":
            from design_planner import recommend_deck
            result = recommend_deck(args.project, args.payload, library=args.library, db=args.db,
                                    mix_genres=args.mix_genres, prefs_path=args.prefs, scope_id=args.scope,
                                    snapshot=args.snapshot, no_local_store=args.no_local_store, store=args.store)
            report = make_report("hermes_ppt", "passed", metrics=result)
        elif args.cmd == "catalog":
            from template_catalog import build_catalog, render_catalog_html
            result = build_catalog(args.library, args.db, genre=args.genre, intent=args.intent,
                                   component=args.component, training_role=args.training_role,
                                   origin=args.origin, entry_id=args.id, store=args.store,
                                   no_local_store=args.no_local_store, snapshot=args.snapshot)
            if args.html:
                output = Path(args.html)
                if output.suffix.lower() not in (".html", ".htm") or output.is_symlink():
                    raise ValueError("invalid_catalog_output")
                if output.exists():
                    with output.open("rb") as existing:
                        if output.stat().st_nlink > 1 or existing.read(15) == b"SQLite format 3":
                            raise ValueError("invalid_catalog_output")
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(render_catalog_html(result), encoding="utf-8")
            report = make_report("hermes_ppt", "passed", metrics=result)
        elif args.cmd == "prepare":
            report = cmd_prepare(
                args.project, args.genre, args.db, args.judgments, args.facts, args.theme, args.base_pptx,
                args.style, args.pages, args.library, args.mix_genres,
                training=args.training,
                prefs_path=getattr(args, "prefs", None),
                no_local_store=getattr(args, "no_local_store", False),
                store_mode=getattr(args, "store", "auto"),
                scope_id=getattr(args, "scope", "global"),
            )
        elif args.cmd == "plan":
            report = outline_plan.run(args.project, args.outline, args.facts, args.pages, args.allow_gaps)
        elif args.cmd == "plan-sync":
            from plan_sync import update
            report = update(args.project,args.draft,args.edited,args.outline,args.apply)
        elif args.cmd == "approve-plan":
            report = cmd_approve(args.project,args.outline,args.facts,args.by,args.allow_gaps,args.events,args.pages)
        elif args.cmd == "draft":
            report = cmd_draft(args.project,args.payload,args.output,args.facts,args.allow_render_skip,args.force_overwrite)
        elif args.cmd == "resolve":
            report = cmd_resolve(
                args.project, args.payload, args.db, getattr(args, "assets", None) or args.supplied,
                requests_only=getattr(args, "requests_only", False),
                provider=getattr(args, "provider", None),
                max_images=getattr(args, "max_images", None),
                no_local_store=getattr(args, "no_local_store", False),
                store_mode=getattr(args, "store", "auto"),
                scope=getattr(args, "scope", None),
            )
        elif args.cmd == "build":
            report = cmd_build(
                args.project, args.payload, args.output,
                html_dir=args.html_dir, engine=args.engine,
                selections_path=args.selections, facts_path=args.facts,
                db_path=args.db, events_path=args.events,
                theme_id=args.theme, base_pptx=args.base_pptx,
                de_ai=args.de_ai, allow_render_skip=args.allow_render_skip,
                allow_overflow=args.allow_overflow, allow_placeholder=args.allow_placeholder,
                allow_plan_deviation=getattr(args, "allow_plan_deviation", False),
                skip_visual_critic=args.skip_visual_critic,strict_claim=args.strict_claim,outline=args.outline,
                force_overwrite=args.force_overwrite,
                no_local_store=getattr(args, "no_local_store", False),
                store_mode=getattr(args, "store", "auto"),
            )
        elif args.cmd == "doctor":
            import doctor as doctor_mod
            rep = doctor_mod.run_doctor(
                project=args.project,
                skip_browser=args.skip_browser,
                verbose=getattr(args, "verbose", False),
            )
            return rep, (EXIT_PASSED if rep["status"] == "passed" else EXIT_FAILED)
        elif args.cmd == "finalize":
            import delivery_state
            return delivery_state.finalize_project(args.project, accept_draft=args.accept_draft, note=args.note)
        else:
            cpages = [int(x.strip()) for x in args.curate_pages.split(",") if x.strip()] if args.curate_pages else None
            report = cmd_mark_final(
                args.generated, args.final, args.genre, args.db, args.events,
                curate_pages=cpages, entities_path=args.entities,
                slot_map_path=args.slot_map, save_templates=args.save_templates, accepted_as_is=args.accepted_as_is, judgments_path=args.judgments,
            )
    except Exception as exc:
        problem = f"{args.cmd}_input_or_output_invalid" if args.cmd in ("catalog", "recommend", "design-plan-lint") else str(exc)
        if getattr(args, "personal", False) and isinstance(exc, (OSError, zipfile.BadZipFile)):
            problem = "personal_file_unavailable_or_invalid"
        report = make_report("hermes_ppt", "error", problems=[problem])
        if args.cmd == "feedback":
            for channel in ("layout_feedback", "module_feedback", "archetype_feedback", "pairing_feedback"):
                failed = channel in ("layout_feedback", "module_feedback") and not args.emit_only
                report["metrics"][channel] = dict(status="failed" if failed else "skipped", count=0,
                                                  reason=type(exc).__name__ if failed else "delivery_not_verified")
        return report, EXIT_ERROR

    summary = {k: report[k] for k in ("tool", "version", "status", "problems", "warnings", "metrics") if k in report}
    if report.get("visual_critic") and report["visual_critic"].get("problems"):
        summary["visual_problems"] = report["visual_critic"]["problems"]
    if args.cmd == "mark-final":
        for key in ("next_actions", "proposed_outline_rulings", "proposed_rulings",
                    "proposed_style_updates", "memory_entry_suggestion"):
            if key in report:
                summary[key] = report[key]
    st = report["status"]
    if st == "draft":
        st = report["gate"]["status"]
    code = {"passed":EXIT_PASSED,"passed_smoke":EXIT_PASSED_SMOKE,"passed_unverified":EXIT_PASSED_UNVERIFIED,
            "needs_evidence":6,"missing_asset":5,"error":EXIT_ERROR}.get(st,EXIT_FAILED)
    return summary, code


def main(argv=None) -> None:
    parser, _ = create_parser()
    summary, code = execute(parser.parse_args(argv))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
