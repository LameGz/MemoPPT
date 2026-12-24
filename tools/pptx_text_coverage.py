#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PPTX deterministic text coverage gate (multiset unit consumption, v2).

Verifies that every authored text unit in the source appears in the exported
PPTX slide without substring-collision false passes or silent blank-slide passes.

Source modes (priority order):
  --scene scene.json   Primary v2 IR produced by html_to_scene.py (uses browser innerText)
  --src-json file      {"1": ["unit1", "unit2"]} or {"1": "single block"}
  --src-svg dir        SVG source directory (strictly .svg files)
  --src-html dir       HTML source directory (strictly .html/.htm; renders via Playwright
                       innerText by default, or static parser with --html-static)

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_policy import install_offline_policy  # noqa: E402
from delta_alignment import check_native_rows  # noqa: E402
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    count_slide_images,
    extract_slide_chart_values,
    extract_slide_notes,
    extract_slide_text_units,
    make_report,
    normalize_chart_number,
    normalize_text,
    ordered_slides,
    write_json,
)

SVG_TEXT = "{http://www.w3.org/2000/svg}text"
SVG_SKIP_TAGS = {"{http://www.w3.org/2000/svg}desc", "{http://www.w3.org/2000/svg}title"}
HTML_SKIP_TAGS = {"head", "title", "script", "style", "noscript", "template"}


class _StaticHTMLTextExtractor(HTMLParser):
    """Fallback static HTML text extractor that skips non-visible containers."""

    def __init__(self) -> None:
        super().__init__()
        self.units: list[str] = []
        self._buf: list[str] = []
        self._skip_stack: list[str] = []
        self._block_tags = {
            "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
            "li", "td", "th", "tr", "section", "article", "header", "footer", "br",
        }

    def _flush(self) -> None:
        text = "".join(self._buf).strip()
        self._buf.clear()
        if normalize_text(text):
            self.units.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        style = attr_map.get("style", "").lower().replace(" ", "")
        hidden = (
            t in HTML_SKIP_TAGS
            or "hidden" in attr_map
            or "display:none" in style
            or "visibility:hidden" in style
            or attr_map.get("data-ppt") == "ignore"
        )
        if hidden:
            self._skip_stack.append(t)
            return
        if t in self._block_tags:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_stack and self._skip_stack[-1] == t:
            self._skip_stack.pop()
            return
        if not self._skip_stack and t in self._block_tags:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip_stack:
            self._buf.append(data)

    def finish(self) -> list[str]:
        self._flush()
        return self.units


def _extract_svg_units(svg_path: Path) -> list[str]:
    root = ET.parse(svg_path).getroot()
    units: list[str] = []
    for node in root.iter(SVG_TEXT):
        parts: list[str] = []
        if node.text:
            parts.append(node.text)
        for child in node:
            if child.tag not in SVG_SKIP_TAGS:
                parts.append("".join(child.itertext()))
            if child.tail:
                parts.append(child.tail)
        raw = "".join(parts).strip()
        if normalize_text(raw):
            units.append(raw)
    return units


def _extract_html_units_playwright(html_files: dict[int, Path], *, warnings=None) -> dict[int, list[str]]:
    """Use Playwright Chromium rendered innerText so text-transform and CSS visibility match reality."""
    from playwright.sync_api import sync_playwright

    out: dict[int, list[str]] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720}, service_workers="block")
        offline = install_offline_policy(page.context)
        try:
            for num, path in sorted(html_files.items()):
                start = len(offline.blocked_urls)
                page.goto(path.resolve().as_uri(), wait_until="networkidle")
                page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                raw_text = page.evaluate(
                    """() => {
                        const clone = document.body.cloneNode(true);
                        clone.querySelectorAll('[data-ppt="ignore"]').forEach(el => el.remove());
                        return document.body.innerText || '';
                    }"""
                )
                lines = [ln.strip() for ln in (raw_text or "").splitlines() if normalize_text(ln)]
                out[num] = lines
                if warnings is not None:
                    warnings.extend(offline.warnings(page=num, since=start))
        finally:
            browser.close()
    return out


def discover_page_files(
    src_dir: Path,
    allowed_exts: tuple[str, ...],
    pattern: str | None = None,
) -> tuple[dict[int, Path], list[dict[str, str]]]:
    """Discover numbered source files strictly by extension; report all skipped files."""
    rx = re.compile(pattern) if pattern else None
    matched: list[tuple[int, str, Path]] = []
    skipped: list[dict[str, str]] = []

    for p in sorted(src_dir.iterdir()):
        if not p.is_file():
            continue
        if p.suffix.lower() not in allowed_exts:
            skipped.append({"file": p.name, "reason": f"extension {p.suffix!r} not in {allowed_exts}"})
            continue
        if rx is not None:
            m = rx.search(p.name)
            if not m:
                skipped.append({"file": p.name, "reason": f"did not match --pattern {pattern!r}"})
                continue
            num_str = m.group("page") if "page" in rx.groupindex else m.group(1)
            page_key = int(num_str)
        else:
            # Default: use the LAST numeric group in stem (so v8_page04.svg -> 4, not 8)
            nums = re.findall(r"\d+", p.stem)
            if not nums:
                skipped.append({"file": p.name, "reason": "no page number in filename"})
                continue
            page_key = int(nums[-1])
        matched.append((page_key, p.name, p))

    matched.sort(key=lambda item: (item[0], item[1]))
    return {idx + 1: item[2] for idx, item in enumerate(matched)}, skipped


def load_expectations(args: argparse.Namespace, *, warnings=None) -> tuple[dict[int, list[str]], list[dict[str, str]]]:
    """Return ({page_num: [raw_expected_units]}, skipped_files)."""
    skipped: list[dict[str, str]] = []

    if args.scene:
        scene = json.loads(Path(args.scene).read_text(encoding="utf-8"))
        pages: dict[int, list[str]] = {}
        for idx, slide in enumerate(scene.get("slides", []), 1):
            pnum = int(slide.get("page", idx))
            units: list[str] = []
            for el in slide.get("elements", []):
                kind = el.get("kind")
                if kind in ("text", "card"):
                    for ln in el.get("lines") or ([el["text"]] if el.get("text") else []):
                        if normalize_text(str(ln)):
                            units.append(str(ln))
                    for child in el.get("children", []):
                        for ln in child.get("lines") or ([child["text"]] if child.get("text") else []):
                            if normalize_text(str(ln)):
                                units.append(str(ln))
                elif kind == "table":
                    for row in el.get("rows", []):
                        for cell in row:
                            txt = cell.get("text", "") if isinstance(cell, dict) else str(cell)
                            if normalize_text(txt):
                                units.append(txt)
                elif kind == "chart":
                    if el.get("title") and normalize_text(str(el["title"])):
                        units.append(str(el["title"]))
                    target = el.get("target_line") or {}
                    if target.get("label") and el.get("chart_type") in ("bar", "bar_stacked", "column", "column_stacked"):
                        units.append(str(target["label"]))
                    for cat in el.get("categories", []):
                        if normalize_text(str(cat)):
                            units.append(str(cat))
                    for ser in el.get("series", []):
                        if ser.get("name") and normalize_text(str(ser["name"])):
                            units.append(str(ser["name"]))
            pages[pnum] = units
        return pages, skipped

    if args.src_json:
        data = json.loads(Path(args.src_json).read_text(encoding="utf-8"))
        pages = {}
        for k, val in data.items():
            pnum = int(k)
            if isinstance(val, list):
                pages[pnum] = [str(v) for v in val if normalize_text(str(v))]
            else:
                lines = [ln.strip() for ln in str(val).splitlines() if normalize_text(ln)]
                pages[pnum] = lines
        return pages, skipped

    if args.src_svg:
        files, skipped = discover_page_files(Path(args.src_svg), (".svg",), args.pattern)
        if not files:
            raise ValueError(f"no matching .svg files found in {args.src_svg}")
        return {n: _extract_svg_units(p) for n, p in files.items()}, skipped

    if args.src_html:
        files, skipped = discover_page_files(Path(args.src_html), (".html", ".htm"), args.pattern)
        if not files:
            raise ValueError(f"no matching .html/.htm files found in {args.src_html}")
        if not args.html_static:
            try:
                return _extract_html_units_playwright(files, warnings=warnings), skipped
            except Exception:
                # Fall back to static parser if Playwright/Chromium is unavailable
                pass
        pages = {}
        for n, p in files.items():
            parser = _StaticHTMLTextExtractor()
            parser.feed(p.read_text(encoding="utf-8"))
            pages[n] = parser.finish()
        return pages, skipped

    raise ValueError("one of --scene, --src-json, --src-svg, or --src-html is required")


def match_page_units(
    expected_raw: list[str],
    actual_units_raw: list[str],
) -> tuple[list[dict[str, Any]], list[str], int, int]:
    """Multiset unit-consumption matching.

    1. Exact unit match: each expected unit consumes one distinct PPTX unit.
    2. Longest-first non-overlapping span consumption inside remaining PPTX
       units (handles multi-line/merged paragraphs without allowing substring
       collisions with already-consumed titles/sentences).

    Returns (missing_items, unconsumed_actual_units, matched_chars, total_expected_chars).
    """
    exp_items = [(raw, normalize_text(raw)) for raw in expected_raw if normalize_text(raw)]
    act_pool = [
        {"raw": raw, "norm": normalize_text(raw), "rem": normalize_text(raw), "used": False}
        for raw in actual_units_raw
        if normalize_text(raw)
    ]

    total_expected_chars = sum(len(norm) for _, norm in exp_items)
    matched_chars = 0
    unmatched_phase1: list[tuple[str, str]] = []

    # Phase 1: exact unit-to-unit consumption
    for raw, norm in exp_items:
        found_idx = next(
            (i for i, a in enumerate(act_pool) if not a["used"] and a["rem"] == norm),
            None,
        )
        if found_idx is not None:
            act_pool[found_idx]["used"] = True
            act_pool[found_idx]["rem"] = ""
            matched_chars += len(norm)
        else:
            unmatched_phase1.append((raw, norm))

    # Phase 2: longest-first non-overlapping consumption inside remaining buffers
    unmatched_phase1.sort(key=lambda item: len(item[1]), reverse=True)
    missing: list[dict[str, Any]] = []
    for raw, norm in unmatched_phase1:
        # First try consuming from a single remaining PPTX unit
        hit = False
        for a in act_pool:
            if a["rem"] and norm in a["rem"]:
                pos = a["rem"].find(norm)
                a["rem"] = a["rem"][:pos] + "\x00" + a["rem"][pos + len(norm) :]
                a["used"] = True
                matched_chars += len(norm)
                hit = True
                break
        if hit:
            continue

        # Fallback: expected line may have been split across multiple PPTX lines/boxes
        # Check if remaining non-empty tokens concatenated in order contain `norm`,
        # consuming exact prefix/suffix slices without reusing already consumed text.
        rem_entries = [(i, a["rem"]) for i, a in enumerate(act_pool) if a["rem"].replace("\x00", "")]
        joined_segments: list[tuple[int, int, int]] = []  # (pool_idx, start_in_joined, end_in_joined)
        buf_parts: list[str] = []
        cursor = 0
        for pool_idx, rem in rem_entries:
            clean = rem.replace("\x00", "")
            buf_parts.append(clean)
            joined_segments.append((pool_idx, cursor, cursor + len(clean)))
            cursor += len(clean)
        joined = "".join(buf_parts)
        pos = joined.find(norm)
        if pos != -1:
            end_pos = pos + len(norm)
            for pool_idx, seg_s, seg_e in joined_segments:
                ov_s = max(pos, seg_s)
                ov_e = min(end_pos, seg_e)
                if ov_s < ov_e:
                    clean = act_pool[pool_idx]["rem"].replace("\x00", "")
                    ls = ov_s - seg_s
                    le = ov_e - seg_s
                    act_pool[pool_idx]["rem"] = clean[:ls] + "\x00" + clean[le:]
                    act_pool[pool_idx]["used"] = True
            matched_chars += len(norm)
        else:
            missing.append({"expected_text": raw[:80], "normalized": norm[:80]})

    unconsumed = [
        a["raw"][:80]
        for a in act_pool
        if not a["used"] and a["rem"].replace("\x00", "")
    ]
    return missing, unconsumed, matched_chars, total_expected_chars


def _extract_svg_markup_texts(svg_markup: str) -> list[str]:
    if not svg_markup:
        return []
    try:
        root = ET.fromstring(svg_markup)
    except ET.ParseError:
        return []
    texts: list[str] = []
    for node in root.iter():
        if node.tag == SVG_TEXT or node.tag == "text" or node.tag.endswith("}text"):
            raw = "".join(node.itertext()).strip()
            if normalize_text(raw):
                texts.append(raw)
    return texts


def load_scene_extras(
    scene_path: str | Path | None,
) -> tuple[dict[int, list[list[tuple[int, str]]]], dict[int, list[str]], dict[int, str]]:
    """Load ordered chart numeric series, rasterized diagram texts, and speaker notes from scene.json."""
    chart_vals: dict[int, list[list[tuple[int, str]]]] = {}
    diagram_texts: dict[int, list[str]] = {}
    expected_notes: dict[int, str] = {}
    if not scene_path:
        return chart_vals, diagram_texts, expected_notes
    scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
    for idx, slide in enumerate(scene.get("slides", []), 1):
        pnum = int(slide.get("page", idx))
        cseries: list[list[tuple[int, str]]] = []
        dtexts: list[str] = []
        for el in slide.get("elements", []):
            kind = el.get("kind")
            if kind == "chart":
                for ser in el.get("series", []):
                    pts: list[tuple[int, str]] = []
                    for pt_idx, v in enumerate(ser.get("values", [])):
                        nv = normalize_chart_number(v)
                        if nv:
                            pts.append((pt_idx, nv))
                    cseries.append(pts)
            elif kind == "diagram":
                dt = el.get("diagram_texts")
                if isinstance(dt, list) and dt:
                    dtexts.extend(str(t) for t in dt if normalize_text(str(t)))
                elif el.get("svg_markup"):
                    dtexts.extend(_extract_svg_markup_texts(str(el["svg_markup"])))
        if cseries:
            chart_vals[pnum] = cseries
        if dtexts:
            diagram_texts[pnum] = dtexts
        if slide.get("speaker_notes"):
            expected_notes[pnum] = str(slide["speaker_notes"])
    return chart_vals, diagram_texts, expected_notes


def check_coverage(
    pptx_path: str | Path,
    expected_pages: dict[int, list[str]],
    skipped_files: list[dict[str, str]],
    track: str = "b2",
    min_native_ratio: float | None = None,
    allow_blank: set[int] | None = None,
    strict_pages: bool = False,
    expected_chart_values: dict[int, list[list[tuple[int, str]]]] | None = None,
    rasterized_diagram_texts: dict[int, list[str]] | None = None,
    expected_notes: dict[int, str] | None = None,
    scene_path: str | Path | None = None,
) -> dict[str, Any]:
    allow_blank = allow_blank or set()
    expected_chart_values = expected_chart_values or {}
    rasterized_diagram_texts = rasterized_diagram_texts or {}
    expected_notes = expected_notes or {}
    if min_native_ratio is None:
        min_native_ratio = 1.0 if track == "b2" else 0.0

    p = Path(pptx_path)
    if not p.is_file():
        return make_report("pptx_text_coverage", "error", problems=[f"file not found: {p}"])

    problems: list[Any] = []
    delta_cells_checked = 0
    try:
        scene_slides = {}
        if scene_path and track == "b2":
            scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
            scene_slides = {int(s.get("page", i)): s for i, s in enumerate(scene["slides"], 1)}
        with zipfile.ZipFile(p, "r") as z:
            slides, order_errors = ordered_slides(z)
            if order_errors:
                return make_report("pptx_text_coverage", "failed", problems=order_errors)
            actual_units: dict[int, list[str]] = {}
            actual_images: dict[int, int] = {}
            actual_chart_vals: dict[int, list[list[tuple[int, str]]]] = {}
            actual_notes: dict[int, str] = {}
            for idx, part in enumerate(slides, 1):
                units = extract_slide_text_units(z, part, idx)
                actual_units[idx] = [u.raw_text for u in units]
                actual_images[idx] = count_slide_images(z, part)
                actual_chart_vals[idx] = extract_slide_chart_values(z, part)
                actual_notes[idx] = extract_slide_notes(z, part)
                if idx in scene_slides:
                    checked, row_problems = check_native_rows(z, part, scene_slides[idx])
                    delta_cells_checked += checked
                    problems.extend(row_problems)
    except Exception as exc:
        return make_report("pptx_text_coverage", "error", problems=[f"cannot inspect pptx: {exc}"])

    warnings: list[Any] = []
    missing_records: list[dict[str, Any]] = []
    missing_chart_values: list[dict[str, Any]] = []
    blank_pages: list[int] = []
    image_embedded_pages: list[int] = []
    partially_rasterized_pages: list[int] = []
    extra_pptx_texts: list[dict[str, Any]] = []

    total_source_chars = 0
    total_matched_chars = 0
    total_rasterized_diagram_chars = 0

    for page_num in sorted(expected_pages):
        exp_list = expected_pages[page_num]
        page_src_chars = sum(len(normalize_text(x)) for x in exp_list)
        total_source_chars += page_src_chars
        page_diag_chars = sum(len(normalize_text(x)) for x in rasterized_diagram_texts.get(page_num, []))
        total_rasterized_diagram_chars += page_diag_chars
        if page_diag_chars > 0:
            warnings.append({
                "code": "rasterized_diagram_text",
                "page": page_num,
                "rasterized_chars": page_diag_chars,
                "label_count": len(rasterized_diagram_texts.get(page_num, [])),
                "reason": "diagram/SVG text labels are rasterized as PNG and not natively editable in PowerPoint",
            })
            if page_diag_chars >= page_src_chars * 0.4 and page_diag_chars > 0:
                partially_rasterized_pages.append(page_num)

        if page_num not in actual_units:
            missing_records.append({"page": page_num, "error": "slide missing in PPTX"})
            continue

        act_list = actual_units[page_num]
        img_count = actual_images.get(page_num, 0)

        if not act_list:
            if img_count == 0:
                blank_pages.append(page_num)
                if page_num not in allow_blank:
                    problems.append(f"slide {page_num} is completely blank (0 text units, 0 images)")
            else:
                image_embedded_pages.append(page_num)
                if track == "b2" and page_src_chars > 0:
                    missing_records.append({
                        "page": page_num,
                        "error": f"slide {page_num} is raster-only ({img_count} image(s), 0 native text) on track b2",
                    })
            continue

        page_missing, unconsumed, matched_c, _ = match_page_units(exp_list, act_list)
        total_matched_chars += matched_c
        for item in page_missing:
            missing_records.append({"page": page_num, **item})
        if unconsumed:
            extra_pptx_texts.append({"page": page_num, "unconsumed_texts": unconsumed[:10]})
            warnings.append({
                "code": "extra_pptx_text",
                "page": page_num,
                "count": len(unconsumed),
                "samples": unconsumed[:5],
            })

        # Verify native chart numeric values (ordered per-series (pt_idx, val) equality on track b2)
        if track == "b2" and page_num in expected_chart_values:
            exp_series = expected_chart_values[page_num]
            act_series = actual_chart_vals.get(page_num, [])
            if exp_series != act_series:
                exp_flat = [v for s in exp_series for _, v in s]
                act_flat = [v for s in act_series for _, v in s]
                exp_c = Counter(exp_flat)
                act_c = Counter(act_flat)
                missing_v = list((exp_c - act_c).elements())
                extra_v = list((act_c - exp_c).elements())
                missing_chart_values.append({
                    "page": page_num,
                    "missing_values": missing_v,
                    "unexpected_values": extra_v,
                    "transposed_or_reordered": not missing_v and not extra_v,
                    "expected_series": exp_series,
                    "actual_series": act_series,
                })

        # Verify speaker notes if authored in scene.json
        if page_num in expected_notes:
            exp_n = normalize_text(expected_notes[page_num])
            act_n = normalize_text(actual_notes.get(page_num, ""))
            if exp_n and exp_n not in act_n:
                missing_records.append({
                    "page": page_num,
                    "expected_text": f"[speaker_notes] {expected_notes[page_num][:60]}",
                    "normalized": exp_n[:60],
                })

    extra_pages = sorted(set(actual_units) - set(expected_pages))
    if extra_pages:
        msg = f"PPTX contains {len(extra_pages)} slide(s) with no matching source: {extra_pages}"
        if strict_pages:
            problems.append(msg)
        else:
            warnings.append({"code": "pages_without_source", "pages": extra_pages, "reason": msg})

    char_coverage = round(total_matched_chars / total_source_chars, 4) if total_source_chars > 0 else 1.0
    native_char_ratio = char_coverage
    total_all_chars = total_source_chars + total_rasterized_diagram_chars
    effective_editable_char_ratio = (
        round(total_matched_chars / total_all_chars, 4) if total_all_chars > 0 else 1.0
    )

    if missing_records:
        problems.append(f"missing authored text items ({len(missing_records)})")
    if missing_chart_values:
        problems.append(f"chart numeric value mismatch on {len(missing_chart_values)} slide(s)")
    if native_char_ratio < min_native_ratio:
        problems.append(
            f"native_char_ratio {native_char_ratio:.4f} < required minimum {min_native_ratio:.4f} (track={track})"
        )

    status = "passed" if not problems else "failed"
    return make_report(
        "pptx_text_coverage",
        status,
        problems=problems,
        warnings=warnings,
        metrics={
            "track": track,
            "pages_checked": len(expected_pages),
            "delta_cells_checked": delta_cells_checked,
            "pptx_pages": len(actual_units),
            "total_source_chars": total_source_chars,
            "matched_native_chars": total_matched_chars,
            "rasterized_diagram_chars": total_rasterized_diagram_chars,
            "char_coverage": char_coverage,
            "native_char_ratio": native_char_ratio,
            "effective_editable_char_ratio": effective_editable_char_ratio,
            "min_native_ratio": min_native_ratio,
            "blank_pages": blank_pages,
            "image_embedded_pages": image_embedded_pages,
            "partially_rasterized_pages": partially_rasterized_pages,
            "pages_without_source": extra_pages,
        },
        missing=missing_records,
        missing_chart_values=missing_chart_values,
        extra_pptx_texts=extra_pptx_texts,
        skipped_files=skipped_files,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Path to exported .pptx")
    src_group = ap.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--scene", help="Primary v2 scene.json IR file")
    src_group.add_argument("--src-json", help="JSON mapping page -> text or list[text]")
    src_group.add_argument("--src-svg", help="Directory of .svg source slides")
    src_group.add_argument("--src-html", help="Directory of .html/.htm source slides")
    ap.add_argument("--pattern", help=r"Optional filename regex with (?P<page>\d+) or first capture group")
    ap.add_argument("--html-static", action="store_true", help="Force static HTML parser instead of Playwright innerText")
    ap.add_argument("--track", choices=("a", "b2"), default="b2", help="Delivery track (default: b2)")
    ap.add_argument("--min-native-ratio", type=float, help="Minimum native character ratio (default: 1.0 for b2, 0.0 for a)")
    ap.add_argument("--allow-blank", default="", help="Comma-separated slide numbers allowed to be blank, e.g. 3,7")
    ap.add_argument("--strict-pages", action="store_true", help="Fail if PPTX contains extra slides without source")
    ap.add_argument("--report", help="Write full JSON report to this path")
    args = ap.parse_args()

    try:
        resource_warnings = []
        expected_pages, skipped_files = load_expectations(args, warnings=resource_warnings)
        exp_chart_vals, diag_texts, exp_notes = load_scene_extras(args.scene)
        allow_blank = {int(x.strip()) for x in args.allow_blank.split(",") if x.strip()}
        report = check_coverage(
            args.pptx,
            expected_pages,
            skipped_files,
            track=args.track,
            min_native_ratio=args.min_native_ratio,
            allow_blank=allow_blank,
            strict_pages=args.strict_pages,
            expected_chart_values=exp_chart_vals,
            rasterized_diagram_texts=diag_texts,
            expected_notes=exp_notes,
            scene_path=args.scene,
        )
        report["warnings"].extend(resource_warnings)
    except Exception as exc:
        report = make_report("pptx_text_coverage", "error", problems=[str(exc)])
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
