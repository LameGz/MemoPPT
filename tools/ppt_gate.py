#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified end-to-end PPTX production and quality gate orchestrator (v2).

Enforces the immutable gate sequence:
  1. html_to_scene  (Playwright DOM -> scene.json + JPEG backgrounds + ref PNGs)
  2. deck_lint      (pre-export overlap, min-pt, allowlist, forbidden terms)
  3. scene_to_pptx  (emit Track A raster or Track B2 hybrid editable PPTX)
  4. package_guard  (ZIP, XML, rels, Content_Types, dup IDs, media budget, overflow)
  5. text_coverage  (multiset unit consumption + native_char_ratio + blank-page guard)
  6. render_pptx    (PowerPoint COM -> LibreOffice smoke fallback -> optional skip)
  7. visual_diff    (deterministic SSIM vs ref PNG + heatmap, when rendered)
  8. export_manifest (tamper-evident SHA-256 manifest)

Writes a consolidated `audit/gate.json`.
Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)
from deck_lint import lint_scene  # noqa: E402
from export_manifest import write_manifest  # noqa: E402
from html_to_scene import extract_deck  # noqa: E402
from pptx_package_guard import verify as guard_verify  # noqa: E402
from pptx_text_coverage import check_coverage, load_expectations  # noqa: E402
from render_pptx import render_pptx  # noqa: E402
from scene_to_pptx import build_pptx  # noqa: E402
from visual_diff import run_diff  # noqa: E402


def run_pipeline(
    html_input: str | Path,
    work_dir: str | Path,
    output_pptx: str | Path,
    track: str = "b2",
    fonts_path: str | Path | None = None,
    forbid_terms_path: str | Path | None = None,
    allow_render_skip: bool = False,
    min_global_ssim: float = 0.88,
) -> dict[str, Any]:
    wdir = Path(work_dir)
    audit_dir = wdir / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    out_pptx = Path(output_pptx)
    fonts_cfg = json.loads(Path(fonts_path).read_text(encoding="utf-8")) if fonts_path else None
    forbid_terms = (
        Path(forbid_terms_path).read_text(encoding="utf-8").splitlines()
        if forbid_terms_path
        else []
    )

    stages: dict[str, Any] = {}
    problems: list[str] = []

    # 1. HTML -> scene.json
    st_extract = extract_deck(html_input, wdir)
    stages["html_to_scene"] = st_extract
    write_json(audit_dir / "extract.json", st_extract)
    scene_file = wdir / "scene.json"
    expected_slides = st_extract["metrics"]["slides_extracted"]

    # 2. Pre-export lint
    st_lint = lint_scene(scene_file, fonts_cfg=fonts_cfg, forbid_terms=forbid_terms)
    stages["deck_lint"] = st_lint
    write_json(audit_dir / "lint.json", st_lint)
    if st_lint["status"] != "passed":
        problems.append(f"deck_lint failed ({len(st_lint['problems'])} problems)")

    # 3. Emit PPTX
    st_emit = build_pptx(scene_file, out_pptx, track=track, fonts_cfg=fonts_cfg)
    stages["scene_to_pptx"] = st_emit
    write_json(audit_dir / "emit.json", st_emit)

    # 4. Package guard
    st_guard = guard_verify(out_pptx, expected=expected_slides, canvas_ratio="16:9")
    stages["pptx_package_guard"] = {
        k: st_guard[k] for k in ("tool", "version", "status", "problems", "warnings", "metrics")
    }
    write_json(audit_dir / "guard.json", st_guard)
    if st_guard["status"] != "passed":
        problems.append(f"pptx_package_guard failed ({len(st_guard['problems'])} problems)")

    # 5. Text coverage gate
    cov_args = argparse.Namespace(scene=str(scene_file), src_json=None, src_svg=None, src_html=None, pattern=None, html_static=False)
    exp_pages, skipped = load_expectations(cov_args)
    st_cov = check_coverage(out_pptx, exp_pages, skipped, track=track)
    stages["pptx_text_coverage"] = st_cov
    write_json(audit_dir / "coverage.json", st_cov)
    if st_cov["status"] != "passed":
        problems.append(f"pptx_text_coverage failed ({len(st_cov['problems'])} problems)")

    # 6. Render PPTX (COM -> LibreOffice smoke -> optional skip)
    render_dir = wdir / "rendered"
    st_render = render_pptx(out_pptx, render_dir, allow_skip=allow_render_skip)
    stages["render_pptx"] = st_render
    write_json(audit_dir / "render.json", st_render)

    # 7. Deterministic visual diff (only if slides were rendered)
    if st_render["status"] == "passed" and st_render["metrics"].get("slides_rendered", 0) > 0:
        st_diff = run_diff(
            scene_file,
            render_dir,
            wdir / "diff",
            min_global_ssim=min_global_ssim,
            smoke_only=bool(st_render["metrics"].get("smoke_only")),
        )
        stages["visual_diff"] = st_diff
        write_json(audit_dir / "visual_diff.json", st_diff)
        if st_diff["status"] != "passed":
            problems.append(f"visual_diff failed ({len(st_diff['problems'])} problems)")
    elif st_render["status"] == "skipped":
        stages["visual_diff"] = make_report(
            "visual_diff",
            "skipped",
            warnings=[{"code": "visual_gate_unverified", "reason": "no desktop PPTX renderer available in this environment"}],
        )
    else:
        problems.append("render_pptx failed; visual gate not satisfied")

    # 8. Tamper-evident export manifest
    html_dir = Path(html_input) if Path(html_input).is_dir() else Path(html_input).parent
    st_manifest = write_manifest(
        audit_dir / "manifest.json",
        out_pptx,
        scene_path=scene_file,
        html_dir=html_dir,
        fonts_path=fonts_path,
    )
    stages["export_manifest"] = st_manifest

    overall_status = "passed" if not problems else "failed"
    gate = make_report(
        "ppt_gate",
        overall_status,
        problems=problems,
        metrics={
            "track": track,
            "output_pptx": out_pptx.name,
            "slides": expected_slides,
            "pptx_size_kb": st_emit["metrics"]["size_kb"],
            "native_char_ratio": st_cov["metrics"]["native_char_ratio"],
            "renderer": st_render["metrics"].get("renderer", "none"),
            "visual_verified": stages.get("visual_diff", {}).get("status") == "passed",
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
    ap.add_argument("--allow-render-skip", action="store_true", help="Allow skipping render/visual_diff when PowerPoint COM is not installed")
    ap.add_argument("--min-global-ssim", type=float, default=0.88)
    args = ap.parse_args()

    try:
        report = run_pipeline(
            args.html,
            args.work_dir,
            args.output,
            track=args.track,
            fonts_path=args.fonts,
            forbid_terms_path=args.forbid_terms,
            allow_render_skip=args.allow_render_skip,
            min_global_ssim=args.min_global_ssim,
        )
    except Exception as exc:
        report = make_report("ppt_gate", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    summary = {k: report[k] for k in ("tool", "version", "status", "problems", "metrics")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
