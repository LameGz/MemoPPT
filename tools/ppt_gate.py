#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified end-to-end PPTX production and quality gate orchestrator (v3).

Enforces the immutable gate sequence:
  1. html_to_scene    (Playwright DOM -> scene.json + native images + movable glass panels + JPEG bg)
  2. asset_provenance (optional/auto assets.json DAG & real-world anti-fabrication gate)
  3. deck_lint        (pre-export overlap, min-pt, image res, allowlist, forbidden terms)
  4. scene_to_pptx    (emit Track A raster or Track B2 hybrid editable PPTX, strict charts)
  5. package_guard    (ZIP, XML, rels, Content_Types, dup IDs, media budget, overflow)
  6. text_coverage    (multiset text + chart numeric values + speaker notes + diagram disclosure)
  7. render_pptx      (identify COM provider, then LibreOffice fallback or optional skip)
  8. visual_diff      (deterministic SSIM vs ref PNG + heatmap, when rendered)
  9. export_manifest  (tamper-evident SHA-256 manifest)

Writes a consolidated `audit/gate.json`.
Honest tiered exit codes:
  0 = passed (PowerPoint COM visual gate verified)
  1 = failed (hard gate failure)
  2 = error  (unexpected runtime/CLI error)
  3 = passed_smoke (non-visual gates and fallback renderer SSIM passed, visual_verified=false)
  4 = passed_unverified (all non-visual gates passed; render skipped via --allow-render-skip)
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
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
from asset_find import verify_assets_manifest  # noqa: E402
from contact_sheet import build_contact_sheets  # noqa: E402
from deck_lint import lint_scene  # noqa: E402
from export_manifest import write_manifest  # noqa: E402
from html_to_scene import extract_deck  # noqa: E402
from pptx_package_guard import verify as guard_verify  # noqa: E402
from pptx_text_coverage import check_coverage, load_expectations, load_scene_extras  # noqa: E402
from render_pptx import render_pptx  # noqa: E402
from scene_to_pptx import ManualEditOverwriteError, _check_manual_edit_lock, build_pptx  # noqa: E402
from visual_diff import run_diff  # noqa: E402


def _review_slides(wdir, scene, render_status, diff):
    """Use this run's page numbers, never leftover PNGs from a longer deck."""
    preview = render_status == "skipped"
    source = "ref_preview" if preview else "rendered_pptx"
    images = {}
    for slide in scene.get("slides", []):
        page = slide["page"]
        path = (wdir / slide["ref_image"] if preview else
                wdir / "rendered" / f"rnd_{page:02d}.png")
        if path.is_file():
            images[page] = path
    if not images:
        return make_report("contact_sheets", "skipped", warnings=[{"code": "no_review_images"}])
    index = build_contact_sheets(images, wdir / "review", diff_report=diff, source_kind=source)
    return make_report("contact_sheets", "passed", metrics={
        "review_index": "review/review_index.json",
        "contact_sheets": ["review/" + sheet["path"] for sheet in index["sheets"]],
        "review_source": source,
        "high_risk_slides": index["high_risk_slides"],
    })


def run_pipeline(
    html_input: str | Path,
    work_dir: str | Path,
    output_pptx: str | Path,
    track: str = "b2",
    fonts_path: str | Path | None = None,
    forbid_terms_path: str | Path | None = None,
    assets_path: str | Path | None = None,
    fact_lock_path: str | Path | None = None,
    layout_contract_path: str | Path | None = None,
    de_ai: bool = False,
    max_cards: int | None = None,
    base_pptx: str | Path | None = None,
    layout_name: str | None = None,
    layout_idx: int | None = None,
    override_master_bg: bool = False,
    force_overwrite: bool = False,
    allow_unregistered_images: bool = False,
    allow_render_skip: bool = False,
    min_global_ssim: float = 0.88,
    design_plan: dict[str, Any] | None = None,
    allow_plan_deviation: bool = False,
) -> dict[str, Any]:
    wdir = Path(work_dir)
    audit_dir = wdir / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    out_pptx = Path(output_pptx)
    manifest = audit_dir / "manifest.json"
    # Keep the last approved scene, backgrounds and previews intact on a failed retry.
    if manifest.exists():
        wdir = Path(tempfile.mkdtemp(prefix="run_", dir=wdir))
    fonts_cfg = json.loads(Path(fonts_path).read_text(encoding="utf-8")) if fonts_path else None
    forbid_terms = (
        Path(forbid_terms_path).read_text(encoding="utf-8").splitlines()
        if forbid_terms_path
        else []
    )
    fact_lock = json.loads(Path(fact_lock_path).read_text(encoding="utf-8")) if fact_lock_path else None
    layout_contract = json.loads(Path(layout_contract_path).read_text(encoding="utf-8")) if layout_contract_path else None

    stages: dict[str, Any] = {}
    problems: list[str] = []
    warnings: list[dict[str, Any]] = []

    # 1. HTML -> scene.json (fail fast if chart JSON or <img> resolution failed!)
    st_extract = extract_deck(html_input, wdir)
    stages["html_to_scene"] = st_extract
    write_json(audit_dir / "extract.json", st_extract)
    scene_file = wdir / "scene.json"
    expected_slides = st_extract["metrics"]["slides_extracted"]
    if st_extract["status"] != "passed":
        problems.append(f"html_to_scene failed ({len(st_extract['problems'])} problems)")

    # 2. Asset provenance gate: ALWAYS reconcile scene <img> elements against assets.json!
    html_dir = Path(html_input) if Path(html_input).is_dir() else Path(html_input).parent
    resolved_assets = Path(assets_path) if assets_path else (
        Path(work_dir) / "assets.json" if (Path(work_dir) / "assets.json").is_file() else (
            html_dir / "assets.json" if (html_dir / "assets.json").is_file() else None
        )
    )
    scene_obj = json.loads(scene_file.read_text(encoding="utf-8")) if scene_file.is_file() else {}
    has_scene_images = any(
        el.get("kind") == "image"
        for s in scene_obj.get("slides", [])
        for el in s.get("elements", [])
    )
    if resolved_assets is not None:
        st_assets = verify_assets_manifest(resolved_assets, scene_path=scene_file)
        stages["asset_provenance"] = st_assets
        write_json(audit_dir / "asset_provenance.json", st_assets)
        if st_assets["status"] != "passed":
            problems.append(f"asset_provenance failed ({len(st_assets['problems'])} problems)")
    elif has_scene_images and track == "b2" and not allow_unregistered_images:
        st_assets = make_report(
            "asset_provenance",
            "failed",
            problems=[{
                "code": "missing_assets_manifest",
                "reason": "slide contains <img> element(s) on track b2 but no assets.json provenance manifest was provided; supply --assets or pass --allow-unregistered-images only for local drafts",
            }],
        )
        stages["asset_provenance"] = st_assets
        write_json(audit_dir / "asset_provenance.json", st_assets)
        problems.append("asset_provenance failed (missing assets.json for slide <img> elements)")

    # Preserve diagnostics even when a later export or coverage gate fails.
    if design_plan is not None:
        from design_plan_lint import _elements, lint_design_plan
        supplied = set()
        if resolved_assets and st_assets["status"] == "passed":
            manifest_assets = json.loads(resolved_assets.read_text(encoding="utf-8"))
            supplied = {a["id"] for a in manifest_assets["assets"] if a.get("kind") == "supplied"}
        for slide in scene_obj.get("slides", []):
            for el in _elements(slide.get("elements", [])):
                if el.get("kind") == "image":
                    el["original_verified"] = el.get("asset_id") in supplied
        try:
            audit = lint_design_plan(design_plan, scene_obj)
        except (ValueError, KeyError, TypeError, AttributeError):
            problems.append("invalid_design_plan")
        else:
            for number, evidence in enumerate(audit["pages"], 1):
                warnings.extend(dict(code="design_plan_" + issue, page=number)
                                for issue in evidence["advisory_findings"])
                for issue in evidence["blocking_findings"]:
                    if allow_plan_deviation:
                        warnings.append(dict(code="design_plan_blocking_waived_" + issue, page=number))
                    else:
                        problems.append(f"design_plan_{issue} (page {number})")
            stages["design_plan_lint"] = make_report("design_plan_lint", audit["status"], metrics=audit)

    # 3. Pre-export lint
    st_lint = lint_scene(
        scene_file,
        fonts_cfg=fonts_cfg,
        forbid_terms=forbid_terms,
        fact_lock=fact_lock,
        de_ai=de_ai,
        max_cards=max_cards,
        layout_contract=layout_contract,
    )
    stages["deck_lint"] = st_lint
    write_json(audit_dir / "lint.json", st_lint)
    if st_lint["status"] != "passed":
        problems.append(f"deck_lint failed ({len(st_lint['problems'])} problems)")

    # No failed stage may overwrite a previous delivery.
    if problems:
        gate = make_report(
            "ppt_gate",
            "failed",
            problems=problems,
            warnings=warnings,
            metrics={"track": track, "output_pptx": out_pptx.name, "slides": expected_slides, "visual_verified": False},
            stages=stages,
        )
        write_json(audit_dir / "gate.json", gate)
        return gate

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ppt_stage_", dir=out_pptx.parent) as temp:
        candidate = Path(temp) / out_pptx.name
        # 4. Emit PPTX (with optional corporate --base-pptx and manual-edit overwrite lock)
        try:
            _check_manual_edit_lock(out_pptx, wdir, manifest, force_overwrite, require_manifest=True)
            st_emit = build_pptx(
                scene_file,
                candidate,
                track=track,
                fonts_cfg=fonts_cfg,
                base_pptx=base_pptx,
                layout_name=layout_name,
                layout_idx=layout_idx,
                override_master_bg=override_master_bg,
                # Request embedded delivery/page anchors even for freehand HTML.
                # Only the staged sidecar is temporary. The anchors survive export.
                **({"edit_map_path": candidate.with_suffix(".edit_map.json")} if design_plan is not None else {}),
                force_overwrite=True,  # private staging path only
            )
        except ManualEditOverwriteError as exc:
            st_emit = make_report("scene_to_pptx", "failed", problems=[str(exc)])
            stages["scene_to_pptx"] = st_emit
            write_json(audit_dir / "emit.json", st_emit)
            problems.append(str(exc))
            gate = make_report(
                "ppt_gate",
                "failed",
                problems=problems,
                warnings=warnings,
                metrics={"track": track, "output_pptx": out_pptx.name, "slides": expected_slides, "visual_verified": False},
                stages=stages,
            )
            write_json(audit_dir / "gate.json", gate)
            return gate
        stages["scene_to_pptx"] = st_emit
        write_json(audit_dir / "emit.json", st_emit)

        if st_emit["status"] != "passed":
            problems.append("scene_to_pptx failed")

        # 5. Package guard
        st_guard = guard_verify(candidate, expected=expected_slides, canvas_ratio="16:9")
        stages["pptx_package_guard"] = {
            k: st_guard[k] for k in ("tool", "version", "status", "problems", "warnings", "metrics")
        }
        write_json(audit_dir / "guard.json", st_guard)
        if st_guard["status"] != "passed":
            problems.append(f"pptx_package_guard failed ({len(st_guard['problems'])} problems)")

        # 6. Text + chart-value + speaker-notes coverage gate
        cov_args = argparse.Namespace(scene=str(scene_file), src_json=None, src_svg=None, src_html=None, pattern=None, html_static=False)
        exp_pages, skipped = load_expectations(cov_args)
        exp_chart_vals, diag_texts, exp_notes = load_scene_extras(scene_file)
        st_cov = check_coverage(
            candidate,
            exp_pages,
            skipped,
            track=track,
            expected_chart_values=exp_chart_vals,
            rasterized_diagram_texts=diag_texts,
            expected_notes=exp_notes,
            scene_path=scene_file,
        )
        stages["pptx_text_coverage"] = st_cov
        write_json(audit_dir / "coverage.json", st_cov)
        if st_cov["status"] != "passed":
            problems.append(f"pptx_text_coverage failed ({len(st_cov['problems'])} problems)")

        # 7. Render PPTX (COM -> LibreOffice smoke -> optional skip)
        render_dir = wdir / "rendered"
        st_render = render_pptx(candidate, render_dir, allow_skip=allow_render_skip)
        stages["render_pptx"] = st_render
        write_json(audit_dir / "render.json", st_render)

        # 8. Deterministic visual diff (when slides were rendered)
        visual_status = "skipped"
        if st_render["status"] == "passed" and st_render["metrics"].get("slides_rendered", 0) > 0:
            st_diff = run_diff(
                scene_file,
                render_dir,
                wdir / "diff",
                min_global_ssim=min_global_ssim,
                smoke_only=bool(st_render["metrics"].get("smoke_only")),
                renderer=st_render["metrics"].get("renderer", "unknown"),
            )
            stages["visual_diff"] = st_diff
            write_json(audit_dir / "visual_diff.json", st_diff)
            visual_status = st_diff["status"]
            if visual_status not in ("passed", "passed_smoke"):
                problems.append(f"visual_diff failed ({len(st_diff['problems'])} problems)")
        elif st_render["status"] == "skipped":
            stages["visual_diff"] = make_report(
                "visual_diff",
                "skipped",
                warnings=[{"code": "visual_gate_unverified", "reason": "no desktop PPTX renderer available in this environment"}],
            )
            warnings.append({
                "code": "visual_gate_unverified",
                "reason": "render skipped via --allow-render-skip; status is passed_unverified (exit 4), not production-verified passed (exit 0)",
            })
        else:
            problems.append("render_pptx failed; visual gate not satisfied")

        # Preserve the inspection evidence even when visual_diff rejects the deck.
        try:
            review = _review_slides(wdir, scene_obj, st_render["status"], stages.get("visual_diff"))
        except (OSError, ValueError) as exc:
            review = make_report("contact_sheets", "failed",
                                 warnings=[{"code": "contact_sheets_failed", "reason": str(exc)}])
        stages["contact_sheets"] = review
        warnings.extend(review["warnings"])

        # 9. Build the manifest with final relative paths, then publish the verified
        # file by same-volume replacement. Recheck for edits made during rendering.
        if not problems:
            pending = audit_dir / f"{candidate.parent.name}.json"
            try:
                st_manifest = write_manifest(
                    pending, candidate, scene_path=scene_file, html_dir=html_dir,
                    fonts_path=fonts_path, published_pptx=out_pptx,
                )
                stages["export_manifest"] = st_manifest
                if st_manifest["status"] != "passed":
                    problems.append("export_manifest failed")
                else:
                    _check_manual_edit_lock(out_pptx, wdir, manifest, force_overwrite, require_manifest=True)
                    previous = manifest.read_bytes() if manifest.exists() else None
                    pending.replace(manifest)
                    try:
                        candidate.replace(out_pptx)
                    except OSError:
                        if previous is None:
                            manifest.unlink()
                        else:
                            manifest.write_bytes(previous)
                        raise
                    st_manifest["metrics"]["manifest"] = manifest.name
            except (ManualEditOverwriteError, OSError) as exc:
                problems.append(str(exc))
            finally:
                pending.unlink(missing_ok=True)

    if problems:
        overall_status = "failed"
    elif visual_status == "passed":
        overall_status = "passed"
    elif visual_status == "passed_smoke":
        overall_status = "passed_smoke"
        warnings.append({
            "code": f"{st_render['metrics']['renderer']}_smoke_only",
            "reason": "Visual comparison passed on a fallback renderer. Microsoft PowerPoint is required for exit 0.",
        })
    else:
        overall_status = "passed_unverified"

    gate = make_report(
        "ppt_gate",
        overall_status,
        problems=problems,
        warnings=warnings,
        metrics={
            "track": track,
            "output_pptx": out_pptx.name,
            "slides": expected_slides,
            "work_dir": str(wdir),
            "pptx_size_kb": st_emit["metrics"]["size_kb"],
            "images": st_emit["metrics"].get("images", 0),
            "native_char_ratio": st_cov["metrics"]["native_char_ratio"],
            "rasterized_diagram_chars": st_cov["metrics"].get("rasterized_diagram_chars", 0),
            "effective_editable_char_ratio": st_cov["metrics"].get("effective_editable_char_ratio", 1.0),
            "renderer": st_render["metrics"].get("renderer", "none"),
            "visual_verified": overall_status == "passed",
            **review["metrics"],
        },
        stages=stages,
    )
    write_json(audit_dir / "gate.json", gate)
    return gate


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("html", help="HTML slide file or directory of HTML slides")
    ap.add_argument("--work-dir", required=True, help="Intermediate work + audit directory")
    ap.add_argument("-o", "--output", required=True, help="Output .pptx file")
    ap.add_argument("--track", choices=("a", "b2"), default="b2")
    ap.add_argument("--fonts", help="Optional fonts.json config")
    ap.add_argument("--forbid-terms", help="Optional forbidden terms file")
    ap.add_argument("--assets", help="Optional assets.json provenance manifest")
    ap.add_argument("--fact-lock", help="Optional fact_lock.json numeric whitelist")
    ap.add_argument("--layout-contract", help="Optional declarative positive spatial layout_contract.json")
    ap.add_argument("--de-ai", action="store_true", help="Enable genre-scoped De-AI text & anti-box-itis checks")
    ap.add_argument("--max-cards", type=int, help="Optional max cards per slide cap")
    ap.add_argument("--base-pptx", help="Optional corporate template .pptx to inherit slide master/logo/theme")
    ap.add_argument("--layout-name", help="Layout name to select from --base-pptx")
    ap.add_argument("--layout-idx", type=int, help="0-based layout index to select from --base-pptx")
    ap.add_argument("--override-master-bg", action="store_true", help="Write baked HTML p:bg even when using --base-pptx")
    ap.add_argument("--force-overwrite", action="store_true", help="Allow overwriting a PPTX modified outside the pipeline")
    ap.add_argument("--allow-unregistered-images", action="store_true", help="Allow <img> elements without assets.json provenance (local draft only)")
    ap.add_argument("--allow-render-skip", action="store_true", help="Allow skipping render/visual_diff when no renderer is installed (exits 4 passed_unverified)")
    ap.add_argument("--min-global-ssim", type=float, default=0.88)
    ap.add_argument("--design-plan", help="Design plan JSON to check against extracted slides")
    ap.add_argument("--allow-plan-deviation", action="store_true",
                    help="Explicitly waive blocking design plan findings for this export")
    args = ap.parse_args()

    try:
        report = run_pipeline(
            args.html,
            args.work_dir,
            args.output,
            track=args.track,
            fonts_path=args.fonts,
            forbid_terms_path=args.forbid_terms,
            assets_path=args.assets,
            fact_lock_path=args.fact_lock,
            layout_contract_path=args.layout_contract,
            de_ai=args.de_ai,
            max_cards=args.max_cards,
            base_pptx=args.base_pptx,
            layout_name=args.layout_name,
            layout_idx=args.layout_idx,
            override_master_bg=args.override_master_bg,
            force_overwrite=args.force_overwrite,
            allow_unregistered_images=args.allow_unregistered_images,
            allow_render_skip=args.allow_render_skip,
            min_global_ssim=args.min_global_ssim,
            design_plan=json.loads(Path(args.design_plan).read_text(encoding="utf-8")) if args.design_plan else None,
            allow_plan_deviation=args.allow_plan_deviation,
        )
    except Exception as exc:
        report = make_report("ppt_gate", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    summary = {k: report[k] for k in ("tool", "version", "status", "problems", "warnings", "metrics")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    status = report["status"]
    if status == "passed":
        raise SystemExit(EXIT_PASSED)
    if status == "passed_smoke":
        raise SystemExit(EXIT_PASSED_SMOKE)
    if status == "passed_unverified":
        raise SystemExit(EXIT_PASSED_UNVERIFIED)
    if status == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
