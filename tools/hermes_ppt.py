#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified 3-step batch CLI for Hermes Agent PPT orchestration (v3.5).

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
import shutil
import sys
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
from adaptive_render import compute_budget, derive_theme_and_safe_area, render_adaptive_deck  # noqa: E402
from deck_diff import diff_decks  # noqa: E402
from judgment_store import recall_judgments  # noqa: E402
from library_db import (  # noqa: E402
    _append_event,
    build_contact_sheet,
    ingest_pptx_archive,
    query_archive_exemplars,
    query_assets_db,
)
from ppt_gate import run_pipeline  # noqa: E402


def cmd_prepare(
    project_dir: str | Path,
    genre: str,
    db_path: str | Path | None = None,
    judgments_path: str | Path | None = None,
    facts_path: str | Path | None = None,
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    canon_genre = normalize_genre(genre, strict=True)
    tax = load_taxonomy()
    theme, safe_area = derive_theme_and_safe_area(theme_id, base_pptx=base_pptx)
    budgets = {intent: compute_budget(intent)["budget"] for intent in tax["intents"]}

    approved_rules: list[dict[str, Any]] = []
    avoid_rules: list[dict[str, Any]] = []
    if judgments_path and Path(judgments_path).is_file():
        rcl = recall_judgments(judgments_path, genre=canon_genre, top_k=3)
        approved_rules = rcl.get("approved_rules", [])
        avoid_rules = rcl.get("avoid_rules", [])

    exemplars: list[dict[str, Any]] = []
    if db_path and Path(db_path).is_file():
        ex_rep = query_archive_exemplars(db_path, genre=canon_genre, top_k=3)
        exemplars = ex_rep.get("exemplars", [])

    facts_summary: dict[str, Any] = {}
    if facts_path and Path(facts_path).is_file():
        f_doc = json.loads(Path(facts_path).read_text(encoding="utf-8"))
        facts_summary = f_doc.get("facts") if isinstance(f_doc, dict) and "facts" in f_doc else f_doc

    prep = {
        "genre": canon_genre,
        "canonical_intents": sorted(tax["intents"].keys()),
        "budgets": budgets,
        "theme": theme,
        "safe_area_px": safe_area,
        "approved_rules": approved_rules,
        "avoid_rules": avoid_rules,
        "exemplars": exemplars,
        "facts_count": len(facts_summary),
        "facts": facts_summary,
    }
    write_json(pdir / "prepare.json", prep)
    return make_report(
        "hermes_ppt",
        "passed",
        metrics={
            "action": "prepare",
            "genre": canon_genre,
            "theme": theme["id"],
            "approved_rules": len(approved_rules),
            "avoid_rules": len(avoid_rules),
            "exemplars": len(exemplars),
            "facts": len(facts_summary),
        },
        context=prep,
    )


def cmd_resolve(
    project_dir: str | Path,
    payload_path: str | Path,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    normalize_genre(str(payload.get("genre") or "executive_report"), strict=True)

    used_shas: set[str] = set()
    auto_bound: list[dict[str, Any]] = []
    pending_sheets: list[dict[str, Any]] = []
    missing_assets: list[dict[str, Any]] = []

    for idx, sl in enumerate(payload.get("slides", []), 1):
        pid = str(sl.get("page_id") or f"p{idx:02d}")
        if sl.get("intent"):
            sl["intent"] = normalize_intent(str(sl["intent"]), strict=True)
        media = sl.get("media")
        if not isinstance(media, dict):
            continue
        # Never blindly trust raw payload resolved_path unless it was already verified by resolve!
        if media.get("_resolve_verified") and media.get("resolved_path") and Path(media["resolved_path"]).is_file():
            continue
        media.pop("resolved_path", None)
        media.pop("_resolve_verified", None)

        entity_id = media.get("entity_id")
        query = str(media.get("subject") or media.get("query") or "")
        aspect = str(media.get("aspect") or "4:3")
        required = bool(media.get("required", True))

        cands: list[dict[str, Any]] = []
        if db_path and Path(db_path).is_file():
            qrep = query_assets_db(
                db_path,
                query=query,
                require_entity=entity_id,
                aspect=aspect,
                used_shas=used_shas,
                top_k=6,
            )
            cands = qrep.get("candidates", [])

        if not cands:
            if required:
                missing_assets.append({
                    "page": idx,
                    "page_id": pid,
                    "entity_id": entity_id,
                    "subject": query,
                    "allow_ai_generation": False,
                })
            continue

        # Auto-bind ONLY when entity_id was hard-verified on a trusted source AND exactly 1 candidate exists!
        # Soft FTS text-only matches ALWAYS go through a contact sheet (with #0 reject) even when len==1!
        if len(cands) == 1 and entity_id and cands[0].get("entity_verified"):
            chosen = cands[0]
            media["resolved_path"] = chosen["abs_path"]
            media["sha256"] = chosen["sha256"]
            media["asset_id"] = media.get("asset_id") or f"lib_{chosen['sha256'][:10]}"
            media["license"] = chosen.get("license", "unknown")
            media["_resolve_verified"] = True
            used_shas.add(chosen["sha256"])
            auto_bound.append({"page_id": pid, "asset_id": media["asset_id"], "rel_path": chosen["rel_path"]})
        else:
            cs_path = pdir / "contact_sheets" / f"cs_{pid}.png"
            cs_rep = build_contact_sheet([c["abs_path"] for c in cands], cs_path, aspect=aspect, cols=3, title_banner=f"{pid}: {query[:36]}")
            media["candidates"] = [
                {"pick": i, "sha256": c["sha256"], "abs_path": c["abs_path"], "rel_path": c["rel_path"], "license": c.get("license", "unknown")}
                for i, c in enumerate(cands, 1)
            ]
            # Assert strict 1:1 numbering between contact sheet tiles and candidates[].pick!
            idx_map = cs_rep.get("index_map") or []
            assert len(idx_map) == len(media["candidates"]), "contact sheet index_map drifted from candidates"
            pending_sheets.append({
                "page": idx,
                "page_id": pid,
                "contact_sheet": str(cs_path),
                "candidate_count": len(cands),
            })

    resolved_path = write_json(pdir / "payload.resolved.json", payload)
    status = "passed" if not missing_assets else "missing_asset"
    return make_report(
        "hermes_ppt",
        status,
        metrics={
            "action": "resolve",
            "resolved_payload": str(resolved_path),
            "auto_bound": len(auto_bound),
            "pending_contact_sheets": len(pending_sheets),
            "missing_required_assets": len(missing_assets),
        },
        auto_bound=auto_bound,
        pending_contact_sheets=pending_sheets,
        missing_assets=missing_assets,
    )


def cmd_build(
    project_dir: str | Path,
    payload_path: str | Path,
    output_pptx: str | Path,
    selections_path: str | Path | None = None,
    facts_path: str | Path | None = None,
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
    de_ai: bool = False,
    allow_render_skip: bool = False,
    allow_overflow: bool = False,
    allow_placeholder: bool = False,
    force_overwrite: bool = False,
) -> dict[str, Any]:
    pdir = Path(project_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    selections = json.loads(Path(selections_path).read_text(encoding="utf-8")) if selections_path else {}

    # Apply selections and snapshot every verified image into project delivery_assets/ + immutable assets.json
    snap_dir = pdir / "delivery_assets"
    snap_dir.mkdir(parents=True, exist_ok=True)
    assets_entries: list[dict[str, Any]] = []
    build_problems: list[str] = []

    for idx, sl in enumerate(payload.get("slides", []), 1):
        pid = str(sl.get("page_id") or f"p{idx:02d}")
        media = sl.get("media")
        if not isinstance(media, dict):
            continue
        if pid in selections:
            raw_pick = selections[pid]
            try:
                pick = int(raw_pick)
            except (TypeError, ValueError):
                build_problems.append(f"{pid}: invalid selection pick {raw_pick!r} (expected integer)")
                continue
            if pick == 0:
                media.pop("resolved_path", None)
                media.pop("candidates", None)
                media.pop("_resolve_verified", None)
            else:
                cands = media.get("candidates") or []
                matched = next((c for c in cands if int(c["pick"]) == pick), None)
                if matched is None:
                    valid_picks = [int(c["pick"]) for c in cands]
                    build_problems.append(f"{pid}: selection pick #{pick} not in resolved candidates {valid_picks}")
                    continue
                media["resolved_path"] = matched["abs_path"]
                media["sha256"] = matched["sha256"]
                media["asset_id"] = media.get("asset_id") or f"lib_{matched['sha256'][:10]}"
                media["license"] = matched.get("license", "unknown")
                media["_resolve_verified"] = True

        rpath = media.get("resolved_path")
        required = bool(media.get("required", True))
        if rpath:
            if not media.get("_resolve_verified"):
                build_problems.append(f"{pid}: unverified resolved_path {rpath!r} bypassed resolve/library provenance")
                continue
            src_f = Path(rpath)
            if not src_f.is_file():
                build_problems.append(f"{pid}: resolved image file missing on disk: {rpath}")
                continue
            # Always recompute SHA-256 from live bytes (never trust payload sha256!)
            real_sha = hashlib.sha256(src_f.read_bytes()).hexdigest()
            expected_sha = media.get("sha256")
            if expected_sha and expected_sha != real_sha:
                build_problems.append(f"{pid}: resolved image modified on disk since resolve (sha mismatch)")
                continue
            dst_f = snap_dir / f"{real_sha[:12]}{src_f.suffix.lower()}"
            if not dst_f.is_file() or hashlib.sha256(dst_f.read_bytes()).hexdigest() != real_sha:
                shutil.copy2(src_f, dst_f)
            aid = media.get("asset_id") or f"lib_{real_sha[:10]}"
            media["resolved_path"] = str(dst_f.resolve())
            media["sha256"] = real_sha
            media["asset_id"] = aid
            assets_entries.append({
                "id": aid,
                "kind": "supplied",
                "subject_type": "real_world_entity",
                "path": f"delivery_assets/{dst_f.name}",
                "sha256": real_sha,
                "license": media.get("license", "internal_library"),
            })
        elif required and not allow_placeholder:
            build_problems.append(f"{pid}: required media slot has no resolved asset (pass --allow-placeholder for drafts)")

    if build_problems:
        return make_report("hermes_ppt", "failed", problems=build_problems)

    final_payload_path = write_json(pdir / "payload.build.json", payload)
    assets_manifest_path = write_json(pdir / "assets.json", {"assets": assets_entries}) if assets_entries else None

    st_render = render_adaptive_deck(
        final_payload_path,
        pdir / "render_work",
        facts_path=facts_path,
        theme_id=theme_id,
        base_pptx=base_pptx,
        allow_overflow=allow_overflow,
    )
    if st_render["status"] != "passed":
        return make_report(
            "hermes_ppt",
            "failed",
            problems=st_render["problems"],
            needs_split=st_render.get("needs_split", []),
            adaptive_render=st_render,
        )

    gate_rep = run_pipeline(
        st_render["metrics"]["html_dir"],
        pdir / "gate_work",
        output_pptx,
        track="b2",
        assets_path=assets_manifest_path,
        fact_lock_path=st_render["metrics"].get("fact_lock"),
        de_ai=de_ai,
        base_pptx=base_pptx,
        force_overwrite=force_overwrite,
        allow_render_skip=allow_render_skip,
    )
    return make_report(
        "hermes_ppt",
        gate_rep["status"],
        problems=gate_rep["problems"],
        warnings=st_render.get("warnings", []) + gate_rep.get("warnings", []),
        metrics={
            "action": "build",
            "output_pptx": str(Path(output_pptx)),
            "slides": st_render["metrics"]["slides_rendered"],
            "needs_split_count": st_render["metrics"]["needs_split_count"],
            "visual_verified": gate_rep["metrics"].get("visual_verified", False),
            "renderer": gate_rep["metrics"].get("renderer", "none"),
        },
        adaptive_render=st_render,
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
) -> dict[str, Any]:
    d_rep = diff_decks(generated_pptx, finalized_pptx)
    if d_rep["status"] != "passed":
        return make_report("hermes_ppt", "failed", problems=d_rep["problems"])
    gen_sha = d_rep["metrics"]["generated_sha256"]
    fin_sha = d_rep["metrics"]["finalized_sha256"]

    arch_rep = ingest_pptx_archive(
        db_path,
        finalized_pptx,
        genre=genre,
        curate_pages=curate_pages,
        entities_path=entities_path,
        source_kind="boss_approved",
        parent_deck_sha=gen_sha,
    )
    if arch_rep["status"] != "passed":
        return make_report("hermes_ppt", "failed", problems=arch_rep["problems"], diff=d_rep, archive=arch_rep)
    # Record ONLY factual finalization metadata to events.jsonl; unconfirmed candidate_insights stay in report until human confirms!
    _append_event(
        Path(events_path),
        "deck_finalized",
        {
            "generated_sha256": gen_sha,
            "finalized_sha256": fin_sha,
            "genre": normalize_genre(genre, strict=True),
            "total_changes": d_rep["metrics"]["total_changes"],
        },
    )
    return make_report(
        "hermes_ppt",
        "passed",
        metrics={
            "action": "mark-final",
            "generated_sha256": gen_sha,
            "finalized_sha256": fin_sha,
            "total_changes": d_rep["metrics"]["total_changes"],
            "curated_pages_saved": arch_rep["metrics"]["curated_pages_saved"],
        },
        diff=d_rep,
        archive=arch_rep,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_p = sub.add_parser("prepare", help="Step 1: Load budgets, theme/safe-area, rulings, exemplars, facts")
    p_p.add_argument("--project", required=True)
    p_p.add_argument("--genre", required=True)
    p_p.add_argument("--db")
    p_p.add_argument("--judgments")
    p_p.add_argument("--facts")
    p_p.add_argument("--theme", default="executive_light")
    p_p.add_argument("--base-pptx")

    p_r = sub.add_parser("resolve", help="Step 2: Validate payload & batch-resolve media slots")
    p_r.add_argument("--project", required=True)
    p_r.add_argument("--payload", required=True)
    p_r.add_argument("--db")

    p_b = sub.add_parser("build", help="Step 3: Snapshot assets -> adaptive_render -> ppt_gate")
    p_b.add_argument("--project", required=True)
    p_b.add_argument("--payload", required=True)
    p_b.add_argument("-o", "--output", required=True)
    p_b.add_argument("--selections")
    p_b.add_argument("--facts")
    p_b.add_argument("--theme", default="executive_light")
    p_b.add_argument("--base-pptx")
    p_b.add_argument("--de-ai", action="store_true")
    p_b.add_argument("--allow-render-skip", action="store_true")
    p_b.add_argument("--allow-overflow", action="store_true")
    p_b.add_argument("--allow-placeholder", action="store_true")
    p_b.add_argument("--force-overwrite", action="store_true")

    p_m = sub.add_parser("mark-final", help="Post-delivery: Diff boss-edited final vs generated & archive")
    p_m.add_argument("--generated", required=True)
    p_m.add_argument("--final", required=True)
    p_m.add_argument("--genre", required=True)
    p_m.add_argument("--db", required=True)
    p_m.add_argument("--events", required=True)
    p_m.add_argument("--curate-pages")
    p_m.add_argument("--entities")

    args = ap.parse_args()
    try:
        if args.cmd == "prepare":
            report = cmd_prepare(args.project, args.genre, args.db, args.judgments, args.facts, args.theme, args.base_pptx)
        elif args.cmd == "resolve":
            report = cmd_resolve(args.project, args.payload, args.db)
        elif args.cmd == "build":
            report = cmd_build(
                args.project, args.payload, args.output,
                selections_path=args.selections, facts_path=args.facts,
                theme_id=args.theme, base_pptx=args.base_pptx,
                de_ai=args.de_ai, allow_render_skip=args.allow_render_skip,
                allow_overflow=args.allow_overflow, allow_placeholder=args.allow_placeholder,
                force_overwrite=args.force_overwrite,
            )
        else:
            cpages = [int(x.strip()) for x in args.curate_pages.split(",") if x.strip()] if args.curate_pages else None
            report = cmd_mark_final(args.generated, args.final, args.genre, args.db, args.events, curate_pages=cpages, entities_path=args.entities)
    except Exception as exc:
        report = make_report("hermes_ppt", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    summary = {k: report[k] for k in ("tool", "version", "status", "problems", "warnings", "metrics") if k in report}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    st = report["status"]
    if st == "passed":
        raise SystemExit(EXIT_PASSED)
    if st == "missing_asset":
        raise SystemExit(5)
    if st == "passed_smoke":
        raise SystemExit(EXIT_PASSED_SMOKE)
    if st == "passed_unverified":
        raise SystemExit(EXIT_PASSED_UNVERIFIED)
    if st == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
