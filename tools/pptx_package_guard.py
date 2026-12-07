#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PPTX package-level integrity and layout guard (stdlib-only, read-only).

Checks:
  1. ZIP integrity (testzip) and duplicate archive member names
  2. All .xml / .rels parseable without errors
  3. Internal OPC relationship integrity (URL-decoded, fragment-stripped)
  4. [Content_Types].xml coverage for every package part
  5. Duplicate cNvPr@id within each slide
  6. Slide count (--expected) and canvas aspect ratio (--canvas-ratio, 1e-4 tol)
  7. Media size budget (--max-media-mb, per-image --warn-image-kb)
  8. Text overflow / clipping heuristics across shapes, groups, tables, and
     mc:AlternateContent (with inherited font-size resolution)
  9. Off-canvas shape detection and fonts_used[] inventory
 10. Per-slide SHA-256 and dependency-closure visual fingerprints

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

# Allow running both as `python tools/pptx_package_guard.py` and imported as module
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    A,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    P,
    _default_font_size_hundredths,
    count_slide_images,
    extract_slide_text_units,
    iter_effective_children,
    make_report,
    ordered_slides,
    rels_path_for,
    resolve_inherited_sz,
    resolve_opc_target,
    safe_read_xml,
    slide_fingerprints,
    validate_content_types,
    write_json,
)

EMU_PER_PT = 12700


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
        or 0xAC00 <= code <= 0xD7AF
    )


def _estimate_line_width_emu(text: str, sz_hundredths: int, spc_hundredths: int = 0) -> float:
    """Estimate single-line text width in EMU (CJK ~1.0em, Latin/digit ~0.55em)."""
    pt = sz_hundredths / 100.0
    em_emu = pt * EMU_PER_PT
    spc_emu = (spc_hundredths / 100.0) * EMU_PER_PT
    width = 0.0
    for ch in text:
        if ch == " ":
            width += em_emu * 0.33
        elif _is_cjk(ch):
            width += em_emu * 1.0
        else:
            width += em_emu * 0.56
        width += spc_emu
    return max(0.0, width - spc_emu) if text else 0.0


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read pixel dimensions from PNG or JPEG header without external dependencies."""
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 9 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                    return int(w), int(h)
                break
            if seg_len < 2:
                break
            i += seg_len
    return None


def _collect_theme_fonts(z: zipfile.ZipFile) -> dict[str, dict[str, str]]:
    """Extract major/minor latin/ea/cs/Hans font mappings from ppt/theme/theme1.xml."""
    out: dict[str, dict[str, str]] = {"major": {}, "minor": {}}
    root, err = safe_read_xml(z, "ppt/theme/theme1.xml")
    if err or root is None:
        return out
    for key, tag in (("major", "majorFont"), ("minor", "minorFont")):
        node = root.find(f".//{{{A}}}{tag}")
        if node is None:
            continue
        for slot in ("latin", "ea", "cs"):
            el = node.find(f"{{{A}}}{slot}")
            if el is not None and el.get("typeface"):
                out[key][slot] = el.get("typeface", "")
        for f_el in node.findall(f"{{{A}}}font"):
            if f_el.get("script") == "Hans" and f_el.get("typeface"):
                out[key]["Hans"] = f_el.get("typeface", "")
    return out


def _resolve_theme_alias(face: str, theme_fonts: dict[str, dict[str, str]]) -> str:
    mapping = {
        "+mj-lt": theme_fonts["major"].get("latin", ""),
        "+mj-ea": theme_fonts["major"].get("ea") or theme_fonts["major"].get("Hans", ""),
        "+mj-cs": theme_fonts["major"].get("cs", ""),
        "+mn-lt": theme_fonts["minor"].get("latin", ""),
        "+mn-ea": theme_fonts["minor"].get("ea") or theme_fonts["minor"].get("Hans", ""),
        "+mn-cs": theme_fonts["minor"].get("cs", ""),
    }
    return mapping.get(face, face)


def _check_txbody_overflow(
    tx_body: ET.Element,
    box_w: float,
    box_h: float,
    default_sz: int,
    page: int,
    shape_name: str,
    problems: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    """Heuristic overflow / clipping check for a single txBody (shape or table cell)."""
    sizes = resolve_inherited_sz(tx_body, default_sz)
    if not sizes:
        return
    max_sz = max(sizes)
    max_em = (max_sz / 100.0) * EMU_PER_PT

    body_pr = tx_body.find(f"{{{A}}}bodyPr")
    wrap_mode = (body_pr.get("wrap", "square") if body_pr is not None else "square")
    has_sp_autofit = body_pr is not None and body_pr.find(f"{{{A}}}spAutoFit") is not None
    has_norm_autofit = body_pr is not None and body_pr.find(f"{{{A}}}normAutofit") is not None

    l_ins = int(body_pr.get("lIns", "91440")) if body_pr is not None and (body_pr.get("lIns") or "").lstrip("-").isdigit() else 91440
    r_ins = int(body_pr.get("rIns", "91440")) if body_pr is not None and (body_pr.get("rIns") or "").lstrip("-").isdigit() else 91440
    t_ins = int(body_pr.get("tIns", "45720")) if body_pr is not None and (body_pr.get("tIns") or "").lstrip("-").isdigit() else 45720
    b_ins = int(body_pr.get("bIns", "45720")) if body_pr is not None and (body_pr.get("bIns") or "").lstrip("-").isdigit() else 45720

    usable_w = max(0.0, box_w - l_ins - r_ins)
    usable_h = max(0.0, box_h - t_ins - b_ins)

    # Collect text lines and estimate required height/width
    paragraphs = tx_body.findall(f"{{{A}}}p")
    total_lines = 0
    max_line_w = 0.0
    sample_text = ""

    for p_el in paragraphs:
        p_text_parts: list[str] = []
        p_max_sz = max_sz
        p_spc = 0
        line_breaks = 0
        p_sizes: list[int] = []
        for child in p_el:
            if child.tag == f"{{{A}}}r":
                t = child.find(f"{{{A}}}t")
                if t is not None and t.text:
                    p_text_parts.append(t.text)
                    rpr = child.find(f"{{{A}}}rPr")
                    if rpr is not None:
                        if (rpr.get("sz") or "").isdigit():
                            p_sizes.append(int(rpr.get("sz")))
                        if (rpr.get("spc") or "").lstrip("-").isdigit():
                            p_spc = max(p_spc, int(rpr.get("spc")))
            elif child.tag == f"{{{A}}}br":
                p_text_parts.append("\n")
                line_breaks += 1
        raw = "".join(p_text_parts).strip()
        if not raw:
            continue
        if not sample_text:
            sample_text = raw[:40]
        if p_sizes:
            p_max_sz = max(p_sizes)

        explicit_lines = raw.split("\n")
        for seg in explicit_lines:
            lw = _estimate_line_width_emu(seg, p_max_sz, p_spc)
            max_line_w = max(max_line_w, lw)
            if wrap_mode == "none" or usable_w <= 0:
                total_lines += 1
            else:
                wrapped = max(1, int((lw / max(1.0, usable_w)) + 0.999))
                total_lines += wrapped

    if total_lines == 0:
        return

    if has_norm_autofit:
        warnings.append({
            "code": "norm_autofit",
            "page": page,
            "shape": shape_name,
            "text": sample_text,
            "reason": "uses a:normAutofit which silently shrinks font size in PowerPoint",
        })

    # Severe tiny-box / clipping check (hard failure)
    if box_w < max_em * 0.25 or box_h < max_em * 0.25:
        problems.append({
            "code": "tiny_text_frame",
            "page": page,
            "shape": shape_name,
            "text": sample_text,
            "reason": f"box dimension ({box_w/EMU_PER_PT:.1f}x{box_h/EMU_PER_PT:.1f}pt) < 25% of max font size ({max_sz/100:.1f}pt)",
        })
        return

    # Height overflow check (for non-spAutoFit boxes)
    est_h = total_lines * max_em * 1.15
    if not has_sp_autofit and usable_h > 0 and est_h > usable_h * 1.25:
        warnings.append({
            "code": "height_overflow_risk",
            "page": page,
            "shape": shape_name,
            "text": sample_text,
            "reason": f"estimated text height ({est_h/EMU_PER_PT:.1f}pt for {total_lines} lines) exceeds box usable height ({usable_h/EMU_PER_PT:.1f}pt)",
        })

    # Horizontal overflow check for wrap="none"
    if wrap_mode == "none" and not has_sp_autofit and usable_w > 0 and max_line_w > usable_w * 1.18:
        warnings.append({
            "code": "width_overflow_risk",
            "page": page,
            "shape": shape_name,
            "text": sample_text,
            "reason": f"wrap=none estimated width ({max_line_w/EMU_PER_PT:.1f}pt) exceeds box usable width ({usable_w/EMU_PER_PT:.1f}pt)",
        })


def verify(
    file: str | Path,
    expected: int | None = None,
    canvas_ratio: str | None = None,
    max_media_mb: float = 25.0,
    warn_image_kb: float = 600.0,
) -> dict[str, Any]:
    problems: list[Any] = []
    warnings: list[Any] = []
    pptx_path = Path(file)
    if not pptx_path.is_file():
        return make_report(
            "pptx_package_guard",
            "error",
            problems=[f"file not found: {pptx_path}"],
        )

    try:
        zf = zipfile.ZipFile(pptx_path, "r")
    except Exception as exc:
        return make_report(
            "pptx_package_guard",
            "error",
            problems=[f"cannot open zip archive: {exc}"],
        )

    with zf as z:
        bad_member = z.testzip()
        if bad_member is not None:
            problems.append(f"zip CRC/integrity failure at member: {bad_member}")

        all_names = z.namelist()
        dup_entries = [name for name, cnt in Counter(all_names).items() if cnt > 1]
        if dup_entries:
            problems.append(f"duplicate zip archive entries ({len(dup_entries)}): {dup_entries[:5]}")

        names = set(all_names)

        # 1. Validate XML & .rels in a single parse pass
        xml_count = 0
        missing_rels: list[dict[str, str]] = []
        parsed_cache: dict[str, ET.Element] = {}
        for name in sorted(names):
            if not name.endswith((".xml", ".rels")):
                continue
            root, err = safe_read_xml(z, name)
            if err or root is None:
                problems.append(err or f"XML parse error in {name}")
                continue
            xml_count += 1
            parsed_cache[name] = root
            if name.endswith(".rels"):
                for rel in root:
                    if rel.get("TargetMode") == "External":
                        continue
                    target = rel.get("Target") or ""
                    if not target:
                        missing_rels.append({"part": name, "target": ""})
                        continue
                    resolved = resolve_opc_target(name, target)
                    if resolved not in names:
                        missing_rels.append({"part": name, "target": target, "resolved": resolved})

        if missing_rels:
            problems.append(f"broken internal relationships ({len(missing_rels)}): {missing_rels[:5]}")

        # 2. Validate [Content_Types].xml
        ct_problems = validate_content_types(z)
        problems.extend(ct_problems)

        # 3. Presentation canvas & slide count
        pres = parsed_cache.get("ppt/presentation.xml")
        size_attrib: dict[str, str] = {}
        cx = cy = 0
        declared_count = 0
        if pres is None:
            problems.append("missing or unparseable ppt/presentation.xml")
        else:
            declared_count = len(pres.findall(f".//{{{P}}}sldId"))
            sld_sz = pres.find(f"{{{P}}}sldSz")
            if sld_sz is None:
                problems.append("ppt/presentation.xml missing p:sldSz")
            else:
                size_attrib = dict(sld_sz.attrib)
                cx = int(size_attrib.get("cx", "0")) if (size_attrib.get("cx") or "").lstrip("-").isdigit() else 0
                cy = int(size_attrib.get("cy", "0")) if (size_attrib.get("cy") or "").lstrip("-").isdigit() else 0
                if cx <= 0 or cy <= 0:
                    problems.append(f"invalid canvas size: {size_attrib}")
                elif canvas_ratio:
                    try:
                        rw, rh = (float(x) for x in canvas_ratio.split(":"))
                        if rw <= 0 or rh <= 0:
                            raise ValueError("non-positive ratio")
                        # 1e-4 relative tolerance accounts for ppt-master's 305-EMU width quirk
                        if abs((cx / cy) - (rw / rh)) / (rw / rh) > 1e-4:
                            problems.append(f"canvas ratio mismatch: {cx}/{cy} != {canvas_ratio}")
                    except ValueError as exc:
                        problems.append(f"invalid --canvas-ratio {canvas_ratio!r}: {exc}")

            if expected is not None and declared_count != expected:
                problems.append(f"slide count mismatch: actual {declared_count} != expected {expected}")

        # 4. Media size budget & resolution audit
        media_bytes = 0
        media_files: list[dict[str, Any]] = []
        for info in z.infolist():
            if not info.filename.startswith("ppt/media/") or info.filename.endswith("/"):
                continue
            media_bytes += info.file_size
            kb = round(info.file_size / 1024.0, 1)
            dims = _image_dimensions(z.read(info.filename))
            entry: dict[str, Any] = {"part": info.filename, "kb": kb}
            if dims:
                entry["width"], entry["height"] = dims
            media_files.append(entry)
            if kb > warn_image_kb:
                warnings.append({
                    "code": "large_media_file",
                    "part": info.filename,
                    "kb": kb,
                    "reason": f"media file exceeds {warn_image_kb:.0f} KB budget (consider JPEG Q88 4:4:4 for opaque backgrounds)",
                })

        media_mb = round(media_bytes / (1024.0 * 1024.0), 3)
        if max_media_mb > 0 and media_mb > max_media_mb:
            problems.append(f"total media size {media_mb:.2f} MB exceeds limit {max_media_mb:.2f} MB")

        # 5. Slide-level structural checks
        slides, order_errors = ordered_slides(z)
        problems.extend(order_errors)
        fingerprints = slide_fingerprints(z, slides)
        default_sz = _default_font_size_hundredths(z)
        theme_fonts = _collect_theme_fonts(z)

        pages: list[dict[str, Any]] = []
        overflow_problems: list[dict[str, Any]] = []
        notes_count = 0
        fonts_used: set[str] = set()

        for idx, part in enumerate(slides, 1):
            s_root = parsed_cache.get(part)
            if s_root is None:
                problems.append(f"slide {idx} ({part}) could not be parsed")
                continue

            rpath = rels_path_for(part)
            rel_root = parsed_cache.get(rpath)
            if rel_root is not None:
                notes_count += sum(
                    1 for e in rel_root if (e.get("Type") or "").endswith("/notesSlide")
                )

            # Check duplicate cNvPr@id within the slide (common PowerPoint repair trigger)
            id_counts = Counter(
                el.get("id")
                for el in s_root.iter(f"{{{P}}}cNvPr")
                if el.get("id") is not None
            )
            dup_ids = [cid for cid, cnt in id_counts.items() if cnt > 1]
            if dup_ids:
                problems.append(f"slide {idx} has duplicate cNvPr@id values: {dup_ids[:5]}")

            # Collect fonts referenced in slide runs
            for tag_name in ("latin", "ea", "cs"):
                for f_el in s_root.iter(f"{{{A}}}{tag_name}"):
                    tf = f_el.get("typeface")
                    if tf:
                        resolved = _resolve_theme_alias(tf, theme_fonts)
                        if resolved:
                            fonts_used.add(resolved)

            # Walk shapes, groups, tables, and AlternateContent for overflow + off-canvas
            def scan_container(
                container: ET.Element,
                ox: float = 0.0,
                oy: float = 0.0,
                sx: float = 1.0,
                sy: float = 1.0,
            ) -> None:
                for el in iter_effective_children(container):
                    if el.tag == f"{{{P}}}grpSp":
                        xf = el.find(f"{{{P}}}grpSpPr/{{{A}}}xfrm")
                        nx, ny, nsx, nsy = ox, oy, sx, sy
                        if xf is not None:
                            off = xf.find(f"{{{A}}}off")
                            ext = xf.find(f"{{{A}}}ext")
                            ch_off = xf.find(f"{{{A}}}chOff")
                            ch_ext = xf.find(f"{{{A}}}chExt")
                            if off is not None and ext is not None and ch_ext is not None:
                                g_cx = int(ext.get("cx", "0"))
                                g_cy = int(ext.get("cy", "0"))
                                c_cx = max(1, int(ch_ext.get("cx", "1")))
                                c_cy = max(1, int(ch_ext.get("cy", "1")))
                                sub_sx = g_cx / c_cx
                                sub_sy = g_cy / c_cy
                                g_ox = int(off.get("x", "0"))
                                g_oy = int(off.get("y", "0"))
                                c_ox = int(ch_off.get("x", "0")) if ch_off is not None else 0
                                c_oy = int(ch_off.get("y", "0")) if ch_off is not None else 0
                                nx = ox + (g_ox - c_ox * sub_sx) * sx
                                ny = oy + (g_oy - c_oy * sub_sy) * sy
                                nsx = sx * sub_sx
                                nsy = sy * sub_sy
                        scan_container(el, nx, ny, nsx, nsy)
                    elif el.tag == f"{{{P}}}sp":
                        cnv = el.find(f"{{{P}}}nvSpPr/{{{P}}}cNvPr")
                        sname = cnv.get("name", "") if cnv is not None else ""
                        xf = el.find(f"{{{P}}}spPr/{{{A}}}xfrm")
                        tx = el.find(f"{{{P}}}txBody")
                        if xf is not None:
                            off = xf.find(f"{{{A}}}off")
                            ext = xf.find(f"{{{A}}}ext")
                            if ext is not None:
                                w = int(ext.get("cx", "0")) * sx
                                h = int(ext.get("cy", "0")) * sy
                                if off is not None and cx > 0 and cy > 0:
                                    x = ox + int(off.get("x", "0")) * sx
                                    y = oy + int(off.get("y", "0")) * sy
                                    margin = EMU_PER_PT * 18  # 18pt tolerance for intentional bleed
                                    if x + w < -margin or y + h < -margin or x > cx + margin or y > cy + margin:
                                        warnings.append({
                                            "code": "off_canvas_shape",
                                            "page": idx,
                                            "shape": sname,
                                            "reason": "shape lies completely outside slide bounds",
                                        })
                                if tx is not None:
                                    _check_txbody_overflow(
                                        tx, w, h, default_sz, idx, sname, overflow_problems, warnings
                                    )
                    elif el.tag == f"{{{P}}}graphicFrame":
                        cnv = el.find(f"{{{P}}}nvGraphicFramePr/{{{P}}}cNvPr")
                        gname = cnv.get("name", "") if cnv is not None else ""
                        tbl = el.find(f".//{{{A}}}tbl")
                        if tbl is not None:
                            col_widths = [
                                int(gc.get("w", "0")) * sx
                                for gc in tbl.findall(f"{{{A}}}tblGrid/{{{A}}}gridCol")
                            ]
                            for r_i, tr in enumerate(tbl.findall(f"{{{A}}}tr")):
                                row_h = int(tr.get("h", "0")) * sy
                                for c_i, tc in enumerate(tr.findall(f"{{{A}}}tc")):
                                    cell_w = col_widths[c_i] if c_i < len(col_widths) else 0.0
                                    tx = tc.find(f"{{{A}}}txBody")
                                    if tx is not None and cell_w > 0 and row_h > 0:
                                        _check_txbody_overflow(
                                            tx,
                                            cell_w,
                                            row_h,
                                            default_sz,
                                            idx,
                                            f"{gname}[r{r_i}c{c_i}]",
                                            overflow_problems,
                                            warnings,
                                        )

            sp_tree = s_root.find(f"{{{P}}}cSld/{{{P}}}spTree")
            if sp_tree is not None:
                scan_container(sp_tree)

            units = extract_slide_text_units(z, part, idx)
            pages.append({
                "page": idx,
                "part": part,
                "visual_fingerprint": fingerprints[idx - 1] if idx - 1 < len(fingerprints) else "",
                "sha256": hashlib.sha256(z.read(part)).hexdigest(),
                "text_shapes": len(s_root.findall(f".//{{{P}}}sp/{{{P}}}txBody")),
                "tables": len(s_root.findall(f".//{{{A}}}tbl")),
                "images": count_slide_images(z, part),
                "text_units": [u.raw_text for u in units],
                "text": " ".join(u.raw_text for u in units),
            })

        if overflow_problems:
            problems.append(
                f"tiny/clipped text frames ({len(overflow_problems)}): "
                + "; ".join(f"p{t['page']}:{t['shape']}:{t['text'][:20]}" for t in overflow_problems[:5])
            )

        status = "passed" if not problems else "failed"
        return make_report(
            "pptx_package_guard",
            status,
            problems=problems,
            warnings=warnings,
            metrics={
                "slides": declared_count,
                "notes": notes_count,
                "size": size_attrib,
                "xml_parsed": xml_count,
                "media_mb": media_mb,
                "media_count": len(media_files),
                "fonts_used": sorted(fonts_used),
            },
            missing_relationships=missing_rels,
            tiny_text_frames=overflow_problems,
            media_files=media_files,
            pages=pages,
            visual_review_required=True,
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", type=str, help="Path to .pptx file")
    ap.add_argument("--expected", type=int, help="Expected slide count")
    ap.add_argument("--canvas-ratio", help="Expected canvas ratio, e.g. 16:9")
    ap.add_argument("--max-media-mb", type=float, default=25.0, help="Fail if total media exceeds MB (default 25)")
    ap.add_argument("--warn-image-kb", type=float, default=600.0, help="Warn if any single image exceeds KB (default 600)")
    ap.add_argument("--report", help="Write full JSON report to this path")
    ap.add_argument("--pages-text", help="Write per-page extracted text JSON to this path")
    args = ap.parse_args()

    try:
        report = verify(
            args.pptx,
            expected=args.expected,
            canvas_ratio=args.canvas_ratio,
            max_media_mb=args.max_media_mb,
            warn_image_kb=args.warn_image_kb,
        )
    except Exception as exc:
        report = make_report("pptx_package_guard", "error", problems=[f"unexpected error: {exc}"])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    if args.pages_text and "pages" in report:
        write_json(
            args.pages_text,
            {str(p["page"]): p["text_units"] for p in report["pages"]},
        )

    summary = {
        "tool": report["tool"],
        "version": report["version"],
        "status": report["status"],
        "metrics": report["metrics"],
        "problems": report["problems"],
        "warnings_count": len(report["warnings"]),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
