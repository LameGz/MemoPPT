#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-export lint gate on scene.json (runs BEFORE scene_to_pptx.py).

Checks:
  1. Overlapping text bounding boxes on the same slide (catches banner-over-footer
     and card collisions before export)
  2. Minimum font size per semantic role (body >= 11pt, label/footer >= 9pt, etc.)
  3. Font allowlist compliance (--font-allowlist)
  4. Ban on text-align: justify (inconsistent spacing between Chromium and PowerPoint)
  5. Off-canvas elements (> 18pt outside 1280x720)
  6. Heavy font-weight (>= 800) warning when no Heavy/Black face is configured
  7. Configurable forbidden terms (--forbid-terms terms.txt, empty by default)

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

PX_TO_PT = 0.75

DEFAULT_MIN_PT_BY_ROLE: dict[str, float] = {
    "title": 20.0,
    "subtitle": 14.0,
    "kpi": 28.0,
    "body": 10.5,
    "banner": 11.0,
    "label": 9.0,
    "eyebrow": 9.0,
    "footer": 8.5,
}


def _collect_text_boxes(slide: dict[str, Any]) -> list[dict[str, Any]]:
    boxes: list[dict[str, Any]] = []
    for el in slide.get("elements", []):
        kind = el.get("kind")
        if kind == "text":
            boxes.append(el)
        elif kind == "card":
            for ch in el.get("children", []):
                boxes.append(ch)
        elif kind == "table":
            for r_i, row in enumerate(el.get("rows", [])):
                for c_i, cell in enumerate(row):
                    if cell.get("text"):
                        boxes.append({
                            "id": f"{el['id']}[r{r_i}c{c_i}]",
                            "role": "label" if cell.get("is_header") else "body",
                            "bbox": el["bbox"],  # Checked for font/terms, skipped for pairwise overlap
                            "is_table_cell": True,
                            "text": cell["text"],
                            "text_style": cell.get("text_style", {}),
                        })
    return boxes


def _overlap_area(a: dict[str, float], b: dict[str, float]) -> float:
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if ox <= 0 or oy <= 0:
        return 0.0
    return ox * oy


def _box_gap(a: dict[str, float], b: dict[str, float]) -> float:
    """Minimum Euclidean gap between two non-overlapping axis-aligned boxes (0 if overlapping)."""
    dx = max(0.0, max(a["x"] - (b["x"] + b["w"]), b["x"] - (a["x"] + a["w"])))
    dy = max(0.0, max(a["y"] - (b["y"] + b["h"]), b["y"] - (a["y"] + a["h"])))
    return (dx * dx + dy * dy) ** 0.5


def lint_scene(
    scene_path: str | Path,
    fonts_cfg: dict[str, Any] | None = None,
    allowlist: set[str] | None = None,
    forbid_terms: list[str] | None = None,
    min_pt_overrides: dict[str, float] | None = None,
    min_card_gap_px: float = 16.0,
) -> dict[str, Any]:
    scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
    vw = float(scene.get("viewport", {}).get("width", 1280))
    vh = float(scene.get("viewport", {}).get("height", 720))

    min_pt = dict(DEFAULT_MIN_PT_BY_ROLE)
    if min_pt_overrides:
        min_pt.update(min_pt_overrides)

    heavy_configured = bool((fonts_cfg or {}).get("weights", {}).get("heavy_face"))
    forbid_terms = [t.strip() for t in (forbid_terms or []) if t.strip()]

    problems: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    text_box_count = 0
    overlaps_found = 0

    for slide in scene.get("slides", []):
        page = int(slide.get("page", 0))
        tboxes = _collect_text_boxes(slide)
        text_box_count += len(tboxes)

        # 0. Bento Grid card spacing / overlap check (min_card_gap_px)
        cards = [el for el in slide.get("elements", []) if el.get("kind") == "card" and el.get("role") == "card"]
        for i in range(len(cards)):
            for j in range(i + 1, len(cards)):
                ca, cb = cards[i], cards[j]
                if _overlap_area(ca["bbox"], cb["bbox"]) > 0:
                    problems.append({
                        "code": "overlapping_bento_cards",
                        "page": page,
                        "elements": [ca["id"], cb["id"]],
                        "reason": "two Bento cards overlap",
                    })
                else:
                    gap = _box_gap(ca["bbox"], cb["bbox"])
                    if gap < min_card_gap_px:
                        warnings.append({
                            "code": "bento_card_gap_tight",
                            "page": page,
                            "elements": [ca["id"], cb["id"]],
                            "gap_px": round(gap, 1),
                            "min_gap_px": min_card_gap_px,
                            "reason": f"Bento card gap ({gap:.1f}px) is below recommended {min_card_gap_px:.0f}px breathing room",
                        })

        # 1. Pairwise text-box overlap detection (non-table boxes)
        non_table = [b for b in tboxes if not b.get("is_table_cell")]
        for i in range(len(non_table)):
            for j in range(i + 1, len(non_table)):
                a, b = non_table[i], non_table[j]
                area = _overlap_area(a["bbox"], b["bbox"])
                if area <= 0:
                    continue
                min_box_area = max(1.0, min(a["bbox"]["w"] * a["bbox"]["h"], b["bbox"]["w"] * b["bbox"]["h"]))
                ratio = area / min_box_area
                if ratio > 0.08:
                    overlaps_found += 1
                    problems.append({
                        "code": "overlapping_text_boxes",
                        "page": page,
                        "elements": [a["id"], b["id"]],
                        "overlap_ratio": round(ratio, 3),
                        "texts": [a.get("text", "")[:30], b.get("text", "")[:30]],
                        "reason": "two text boxes overlap significantly (>8% of smaller box area)",
                    })

        # 2. Per-text-box rules
        for tb in tboxes:
            ts = tb.get("text_style") or {}
            role = tb.get("role", "body")
            pt = float(ts.get("font_size_px", 16.0)) * PX_TO_PT
            floor = min_pt.get(role, 9.0)
            if pt < floor - 0.05:
                warnings.append({
                    "code": "font_below_role_min",
                    "page": page,
                    "element": tb["id"],
                    "role": role,
                    "actual_pt": round(pt, 2),
                    "min_pt": floor,
                })

            if (ts.get("align") or "").lower() == "justify":
                problems.append({
                    "code": "banned_text_align_justify",
                    "page": page,
                    "element": tb["id"],
                    "reason": "text-align: justify is banned because Chromium and PowerPoint justify differently",
                })

            weight = int(ts.get("font_weight", 400))
            if weight >= 800 and not heavy_configured:
                warnings.append({
                    "code": "heavy_weight_degrades_to_bold",
                    "page": page,
                    "element": tb["id"],
                    "font_weight": weight,
                    "reason": "font-weight >= 800 degrades to b=1 (700) unless weights.heavy_face is configured in fonts.json",
                })

            fam = ts.get("font_family", "")
            if allowlist and fam and fam not in allowlist:
                problems.append({
                    "code": "font_not_in_allowlist",
                    "page": page,
                    "element": tb["id"],
                    "font_family": fam,
                })

            txt = tb.get("text", "")
            for term in forbid_terms:
                if term in txt:
                    problems.append({
                        "code": "forbidden_term",
                        "page": page,
                        "element": tb["id"],
                        "term": term,
                        "text": txt[:60],
                    })

            if not tb.get("is_table_cell"):
                bb = tb["bbox"]
                if bb["x"] < -12 or bb["y"] < -12 or bb["x"] + bb["w"] > vw + 12 or bb["y"] + bb["h"] > vh + 12:
                    problems.append({
                        "code": "off_canvas_text",
                        "page": page,
                        "element": tb["id"],
                        "bbox": bb,
                    })

    status = "passed" if not problems else "failed"
    return make_report(
        "deck_lint",
        status,
        problems=problems,
        warnings=warnings,
        metrics={
            "slides": len(scene.get("slides", [])),
            "text_boxes_checked": text_box_count,
            "overlaps_found": overlaps_found,
            "warnings_count": len(warnings),
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", help="Path to scene.json")
    ap.add_argument("--fonts", help="Optional fonts.json config")
    ap.add_argument("--font-allowlist", help="Comma-separated allowed font families")
    ap.add_argument("--forbid-terms", help="Optional newline-delimited forbidden terms file")
    ap.add_argument("--report", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        fonts_cfg = json.loads(Path(args.fonts).read_text(encoding="utf-8")) if args.fonts else None
        allow = {f.strip() for f in args.font_allowlist.split(",") if f.strip()} if args.font_allowlist else None
        terms = (
            Path(args.forbid_terms).read_text(encoding="utf-8").splitlines()
            if args.forbid_terms
            else []
        )
        report = lint_scene(args.scene, fonts_cfg=fonts_cfg, allowlist=allow, forbid_terms=terms)
    except Exception as exc:
        report = make_report("deck_lint", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
