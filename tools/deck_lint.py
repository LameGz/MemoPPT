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
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from delta_alignment import check_rows  # noqa: E402
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    normalize_chart_number,
    write_json,
)

PX_TO_PT = 0.75

DEFAULT_DE_AI_CLICHES: tuple[str, ...] = (
    "赋能", "抓手", "颠覆性", "重塑行业", "史无前例", "引爆", "全面革新", "划时代",
)
_VERSION_STRIP_RE = re.compile(r"\bv\d+(?:\.\d+)+\b", re.IGNORECASE)
_MODEL_CODE_STRIP_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,8}-\d+(?:[A-Za-z][A-Za-z0-9]*)?(?![\d.%])")
_PAGE_COUNTER_STRIP_RE = re.compile(r"第\s*\d+\s*(?:/\s*\d+\s*)?页")
_ASCII_UNIT_LOOKAHEAD = (
    r"(?:(?![A-Za-z0-9_.])|"
    r"(?=(?:um|nm|mm|cm|km|ms|us|ns|ps|hz|khz|mhz|ghz|kb|mb|gb|tb|kw|mw|kwh|mv|kv|ma|fps|ppm|ppb|db|tops|px|pt)(?![A-Za-z0-9_.])))"
)
_NUMBER_TOKEN_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_.%％])([-−])?|(?<=[A-Za-z])([-−]))"
    r"(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(%|％)?"
    + _ASCII_UNIT_LOOKAHEAD,
    re.IGNORECASE,
)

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


def _norm_num_token(sign: str, raw_num: str, pct: str = "") -> str:
    clean = raw_num.replace(",", "")
    norm = normalize_chart_number(clean)
    prefix = "-" if sign in ("-", "−") and norm not in ("", "0") else ""
    return f"{prefix}{norm}%" if pct else f"{prefix}{norm}"


def _extract_fact_numbers(text: str, ignore_years: bool = True) -> list[str]:
    cleaned = _VERSION_STRIP_RE.sub(" ", text or "")
    cleaned = _MODEL_CODE_STRIP_RE.sub(" ", cleaned)
    cleaned = _PAGE_COUNTER_STRIP_RE.sub(" ", cleaned)
    out: list[str] = []
    for m in _NUMBER_TOKEN_RE.finditer(cleaned):
        sign = m.group(1) or m.group(2) or ""
        raw_num = m.group(3)
        pct = m.group(4) or ""
        tok = _norm_num_token(sign, raw_num, pct)
        if not tok:
            continue
        if ignore_years and not sign and not pct and "," not in raw_num and re.fullmatch(r"20\d{2}", tok):
            continue
        out.append(tok)
    return out


def _load_allowed_numbers(fact_lock: dict[str, Any]) -> tuple[set[str], set[str], bool]:
    allowed: set[str] = set()
    for val in fact_lock.get("allowed_numbers", []):
        s = str(val).strip()
        if not s:
            continue
        sign = "-" if s[0] in ("-", "−") else ""
        body = s[1:].strip() if sign else s
        is_pct = body.endswith("%") or body.endswith("％")
        core = body.rstrip("%％").replace(",", "")
        try:
            f_val = float(core)
            is_pure_num = f_val == f_val  # reject NaN
        except ValueError:
            is_pure_num = False
        if is_pure_num:
            n = normalize_chart_number(f_val)
            if n:
                tok = f"{sign}{n}%" if is_pct else f"{sign}{n}"
                allowed.add(tok)
        else:
            for tok in _extract_fact_numbers(s, ignore_years=False):
                allowed.add(tok)
    for fact in fact_lock.get("facts", []):
        if not isinstance(fact, dict):
            continue
        for tok in _extract_fact_numbers(str(fact.get("value", "")), ignore_years=False):
            allowed.add(tok)
    ignore_roles = {str(r).lower() for r in fact_lock.get("ignore_roles", ["footer"])}
    ignore_years = bool(fact_lock.get("ignore_years", True))
    return allowed, ignore_roles, ignore_years


def _resolve_slide_el(el_map: dict[str, dict[str, Any]], ref: str, page: int) -> dict[str, Any] | None:
    if ref in el_map:
        return el_map[ref]
    prefixed = f"s{page:02d}/{ref}"
    if prefixed in el_map:
        return el_map[prefixed]
    for k, v in el_map.items():
        if k.endswith(f"/{ref}"):
            return v
    return None


def _check_layout_contract(
    slide: dict[str, Any],
    page: int,
    rules: list[dict[str, Any]],
    problems: list[dict[str, Any]],
) -> int:
    el_map: dict[str, dict[str, Any]] = {}
    for el in slide.get("elements", []):
        el_map[el["id"]] = el
        for ch in el.get("children", []):
            el_map[ch["id"]] = ch

    checked = 0
    for rule in rules:
        op = str(rule.get("op") or "").lower()
        tol = float(rule.get("tol", 6.0))
        if op in ("align_top", "align_left", "equal_width", "equal_gap_x"):
            checked += 1
            ids = rule.get("ids") or []
            resolved = [_resolve_slide_el(el_map, i, page) for i in ids]
            if any(r is None for r in resolved) or len(resolved) < 2:
                problems.append({
                    "code": "layout_contract_missing_element",
                    "page": page,
                    "op": op,
                    "ids": ids,
                })
                continue
            resolved_ids = [r["id"] for r in resolved if r is not None]
            if len(set(resolved_ids)) < len(resolved_ids):
                problems.append({
                    "code": "layout_contract_duplicate_element",
                    "page": page,
                    "op": op,
                    "ids": ids,
                    "resolved_ids": resolved_ids,
                })
                continue
            bboxes = [r["bbox"] for r in resolved if r is not None]
            if op == "align_top":
                ys = [b["y"] for b in bboxes]
                if max(ys) - min(ys) > tol:
                    problems.append({"code": "layout_contract_failed", "page": page, "op": op, "ids": ids, "delta_px": round(max(ys) - min(ys), 2), "tol_px": tol})
            elif op == "align_left":
                xs = [b["x"] for b in bboxes]
                if max(xs) - min(xs) > tol:
                    problems.append({"code": "layout_contract_failed", "page": page, "op": op, "ids": ids, "delta_px": round(max(xs) - min(xs), 2), "tol_px": tol})
            elif op == "equal_width":
                ws = [b["w"] for b in bboxes]
                if max(ws) - min(ws) > tol:
                    problems.append({"code": "layout_contract_failed", "page": page, "op": op, "ids": ids, "delta_px": round(max(ws) - min(ws), 2), "tol_px": tol})
            elif op == "equal_gap_x":
                ordered = sorted(bboxes, key=lambda b: b["x"])
                gaps = [ordered[k + 1]["x"] - (ordered[k]["x"] + ordered[k]["w"]) for k in range(len(ordered) - 1)]
                if len(gaps) >= 2 and (max(gaps) - min(gaps) > tol):
                    problems.append({"code": "layout_contract_failed", "page": page, "op": op, "ids": ids, "gaps_px": [round(g, 2) for g in gaps], "tol_px": tol})
        elif op == "inside":
            checked += 1
            ch = _resolve_slide_el(el_map, str(rule.get("child", "")), page)
            ct = _resolve_slide_el(el_map, str(rule.get("container", "")), page)
            if ch is None or ct is None:
                problems.append({"code": "layout_contract_missing_element", "page": page, "op": op, "rule": rule})
                continue
            a, b = ch["bbox"], ct["bbox"]
            if (a["x"] < b["x"] - tol or a["y"] < b["y"] - tol or a["x"] + a["w"] > b["x"] + b["w"] + tol or a["y"] + a["h"] > b["y"] + b["h"] + tol):
                problems.append({"code": "layout_contract_failed", "page": page, "op": op, "child": ch["id"], "container": ct["id"]})
        elif op == "avoid":
            checked += 1
            ids = rule.get("ids") or []
            resolved = [_resolve_slide_el(el_map, i, page) for i in ids]
            if len(resolved) == 2 and all(r is not None for r in resolved):
                if _overlap_area(resolved[0]["bbox"], resolved[1]["bbox"]) > 0:
                    problems.append({"code": "layout_contract_failed", "page": page, "op": op, "ids": ids})
        else:
            problems.append({"code": "layout_contract_unknown_op", "page": page, "op": op})
    return checked


def lint_scene(
    scene_path: str | Path,
    fonts_cfg: dict[str, Any] | None = None,
    allowlist: set[str] | None = None,
    forbid_terms: list[str] | None = None,
    min_pt_overrides: dict[str, float] | None = None,
    min_card_gap_px: float = 16.0,
    fact_lock: dict[str, Any] | None = None,
    de_ai: bool = False,
    max_cards: int | None = None,
    layout_contract: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
    vw = float(scene.get("viewport", {}).get("width", 1280))
    vh = float(scene.get("viewport", {}).get("height", 720))

    min_pt = dict(DEFAULT_MIN_PT_BY_ROLE)
    if min_pt_overrides:
        min_pt.update(min_pt_overrides)

    heavy_configured = bool((fonts_cfg or {}).get("weights", {}).get("heavy_face"))
    forbid_terms = [t.strip() for t in (forbid_terms or []) if t.strip()]
    allowed_nums, fact_ignore_roles, fact_ignore_years = (
        _load_allowed_numbers(fact_lock) if fact_lock is not None else (set(), set(), True)
    )
    effective_max_cards = max_cards if max_cards is not None else (4 if de_ai else None)

    problems: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    text_box_count = 0
    overlaps_found = 0
    contract_rules_checked = 0
    delta_cells_checked = 0

    if layout_contract is not None:
        slides_rules = layout_contract.get("slides") if isinstance(layout_contract, dict) else None
        if not slides_rules or not any(slides_rules.values()):
            problems.append({
                "code": "empty_layout_contract",
                "reason": "layout_contract.json must declare at least one positive spatial rule",
            })

    for slide in scene.get("slides", []):
        page = int(slide.get("page", 0))
        if fact_lock and "numbers_by_source" in fact_lock:
            # Legacy hand-authored locks use a single deck-wide allowlist.
            page_values = fact_lock["numbers_by_source"].get(slide.get("source_html"), [])
            allowed_nums, _, _ = _load_allowed_numbers({"allowed_numbers": page_values})
        tboxes = _collect_text_boxes(slide)
        text_box_count += len(tboxes)
        checked, row_problems = check_rows(slide)
        delta_cells_checked += checked
        problems.extend(row_problems)

        # 0. Bento Grid card spacing / overlap check (min_card_gap_px) + optional anti-box-itis cap
        cards = [el for el in slide.get("elements", []) if el.get("kind") == "card" and el.get("role") == "card"]
        if effective_max_cards is not None and len(cards) > effective_max_cards:
            problems.append({
                "code": "de_ai_too_many_cards",
                "page": page,
                "card_count": len(cards),
                "max_cards": effective_max_cards,
                "reason": f"slide has {len(cards)} cards exceeding anti-box-itis limit {effective_max_cards}",
            })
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
            if ts.get("min_font_size_px") is not None:
                min_run_pt = float(ts["min_font_size_px"]) * PX_TO_PT
                run_floor = min(floor, min_pt.get("label", 9.0))
                if min_run_pt < run_floor - 0.05:
                    warnings.append({
                        "code": "run_font_below_min",
                        "page": page,
                        "element": tb["id"],
                        "role": role,
                        "min_run_pt": round(min_run_pt, 2),
                        "min_pt": run_floor,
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

            # Optional fact-lock numeric whitelist guard (preserves +/- sign & % unit!)
            if fact_lock is not None and role.lower() not in fact_ignore_roles:
                for tok in _extract_fact_numbers(txt, ignore_years=fact_ignore_years):
                    if tok not in allowed_nums:
                        problems.append({
                            "code": "ungrounded_number",
                            "page": page,
                            "element": tb["id"],
                            "number": tok,
                            "text": txt[:60],
                            "reason": "number not found in fact_lock whitelist",
                        })

            # Optional genre-scoped De-AI text hygiene guard
            if de_ai:
                if "!" in txt or "！" in txt:
                    problems.append({"code": "de_ai_exclamation", "page": page, "element": tb["id"], "text": txt[:60]})
                if txt.rstrip().endswith("...") or txt.rstrip().endswith("…"):
                    problems.append({"code": "de_ai_trailing_ellipsis", "page": page, "element": tb["id"], "text": txt[:60]})
                if role in ("title", "subtitle") and (txt.rstrip().endswith("?") or txt.rstrip().endswith("？")):
                    problems.append({"code": "de_ai_rhetorical_heading", "page": page, "element": tb["id"], "text": txt[:60]})
                for cliche in DEFAULT_DE_AI_CLICHES:
                    if cliche in txt:
                        problems.append({"code": "de_ai_cliche", "page": page, "element": tb["id"], "term": cliche, "text": txt[:60]})

            if not tb.get("is_table_cell"):
                bb = tb["bbox"]
                if bb["x"] < -12 or bb["y"] < -12 or bb["x"] + bb["w"] > vw + 12 or bb["y"] + bb["h"] > vh + 12:
                    problems.append({
                        "code": "off_canvas_text",
                        "page": page,
                        "element": tb["id"],
                        "bbox": bb,
                    })

        # 3. Native image resolution / resolution floor checks
        for el in slide.get("elements", []):
            if el.get("kind") != "image":
                continue
            if not el.get("image_path"):
                problems.append({
                    "code": "unresolved_image_asset",
                    "page": page,
                    "element": el["id"],
                    "src": el.get("raw_src") or el.get("src"),
                })
                continue
            nw = int(el.get("natural_width") or 0)
            nh = int(el.get("natural_height") or 0)
            bb = el.get("bbox") or {}
            bw = float(bb.get("w") or 0)
            bh = float(bb.get("h") or 0)
            is_full_bleed = (bw >= vw * 0.75 and bh >= vh * 0.75)
            min_w, min_h = (1920, 1080) if is_full_bleed else (400, 300)
            if nw > 0 and nh > 0 and (nw < min_w or nh < min_h):
                warnings.append({
                    "code": "low_image_resolution",
                    "page": page,
                    "element": el["id"],
                    "natural_size": [nw, nh],
                    "recommended_min": [min_w, min_h],
                    "full_bleed": is_full_bleed,
                })

        # 4. Fact-lock verification on native chart values, diagram texts, AND speaker notes
        if fact_lock is not None:
            for el in slide.get("elements", []):
                if el.get("kind") == "chart":
                    for ser in el.get("series", []):
                        for v in ser.get("values", []):
                            tok = normalize_chart_number(v)
                            if tok and tok not in allowed_nums:
                                problems.append({
                                    "code": "ungrounded_chart_number",
                                    "page": page,
                                    "element": el["id"],
                                    "series": ser.get("name", ""),
                                    "number": tok,
                                })
                elif el.get("kind") == "diagram":
                    for dtxt in el.get("diagram_texts") or []:
                        for tok in _extract_fact_numbers(str(dtxt), ignore_years=fact_ignore_years):
                            if tok not in allowed_nums:
                                problems.append({
                                    "code": "ungrounded_diagram_number",
                                    "page": page,
                                    "element": el["id"],
                                    "number": tok,
                                    "text": str(dtxt)[:60],
                                })
            if fact_lock.get("check_notes", True) and slide.get("speaker_notes"):
                for tok in _extract_fact_numbers(str(slide["speaker_notes"]), ignore_years=fact_ignore_years):
                    if tok not in allowed_nums:
                        problems.append({
                            "code": "ungrounded_notes_number",
                            "page": page,
                            "element": f"s{page:02d}/speaker_notes",
                            "number": tok,
                        })

        # 5. Optional declarative positive spatial layout contract (every slide must have rules!)
        if layout_contract is not None and isinstance(layout_contract.get("slides"), dict):
            page_rules = layout_contract["slides"].get(str(page)) or []
            if page_rules:
                contract_rules_checked += _check_layout_contract(slide, page, page_rules, problems)
            else:
                problems.append({
                    "code": "layout_contract_missing_slide",
                    "page": page,
                    "reason": f"slide {page} has no rules in layout_contract.json",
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
            "delta_cells_checked": delta_cells_checked,
            "overlaps_found": overlaps_found,
            "contract_rules_checked": contract_rules_checked,
            "warnings_count": len(warnings),
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", help="Path to scene.json")
    ap.add_argument("--fonts", help="Optional fonts.json config")
    ap.add_argument("--font-allowlist", help="Comma-separated allowed font families")
    ap.add_argument("--forbid-terms", help="Optional newline-delimited forbidden terms file")
    ap.add_argument("--fact-lock", help="Optional fact_lock.json numeric whitelist")
    ap.add_argument("--de-ai", action="store_true", help="Enable genre-scoped De-AI text & anti-box-itis checks")
    ap.add_argument("--max-cards", type=int, help="Optional max cards per slide cap")
    ap.add_argument("--layout-contract", help="Optional declarative positive spatial layout_contract.json")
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
        fact_lock = json.loads(Path(args.fact_lock).read_text(encoding="utf-8")) if args.fact_lock else None
        layout_contract = json.loads(Path(args.layout_contract).read_text(encoding="utf-8")) if args.layout_contract else None
        report = lint_scene(
            args.scene,
            fonts_cfg=fonts_cfg,
            allowlist=allow,
            forbid_terms=terms,
            fact_lock=fact_lock,
            de_ai=args.de_ai,
            max_cards=args.max_cards,
            layout_contract=layout_contract,
        )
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
