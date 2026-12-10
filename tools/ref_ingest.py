#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only PPTX reference dissector for Hermes self-learning (v3).

Extracts objective, hallucination-free structural facts from any external `.pptx`
into `reference_profile.json` so Hermes can learn real layouts, grids, and brand
identities without guessing font names or colors from screenshots:
  1. Declared theme identity (`theme1.xml`: clrScheme, fontScheme incl. a:ea/Hans, txStyles)
  2. Observed slide identity (actual frequency-ranked fonts, font-size ladder, srgb vs scheme ratio)
  3. Slide Master & Layouts inventory (placeholders type/idx, normalized bbox, capacity)
  4. Per-slide background inheritance chain (`slide -> layout -> master`)
  5. Z-ordered visual layers (`sp`, `pic` with `srcRect` + `media_sha256`, `grpSp`, `table`, `chart`)
  6. Honest `raster_slide_only` detection (prevents learning screenshot-only slides as native layouts)

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    A,
    C,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    P,
    R,
    iter_effective_children,
    make_report,
    ordered_slides,
    rels_path_for,
    resolve_inherited_sz,
    resolve_opc_target,
    safe_read_xml,
    write_json,
)

EMU_PER_PT = 12700.0


def _rels_map(z: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """Return {rId: (rel_type_suffix, resolved_target)} for internal relationships."""
    rpath = rels_path_for(part)
    root, err = safe_read_xml(z, rpath)
    if err or root is None:
        return {}
    out: dict[str, tuple[str, str]] = {}
    for rel in root:
        if rel.get("TargetMode") == "External":
            continue
        rid = rel.get("Id")
        target = rel.get("Target")
        rtype = (rel.get("Type") or "").rsplit("/", 1)[-1]
        if rid and target:
            out[rid] = (rtype, resolve_opc_target(rpath, target))
    return out


def _extract_color_token(elem: ET.Element | None) -> tuple[str | None, str | None]:
    """Return (kind='srgb'|'scheme', value) from a fill/color container."""
    if elem is None:
        return None, None
    srgb = elem.find(f".//{{{A}}}srgbClr")
    if srgb is not None and srgb.get("val"):
        return "srgb", "#" + srgb.get("val", "").upper()
    scheme = elem.find(f".//{{{A}}}schemeClr")
    if scheme is not None and scheme.get("val"):
        return "scheme", scheme.get("val")
    sys_clr = elem.find(f".//{{{A}}}sysClr")
    if sys_clr is not None and sys_clr.get("lastClr"):
        return "srgb", "#" + sys_clr.get("lastClr", "").upper()
    return None, None


def _norm_bbox(xfrm: ET.Element | None, slide_cx: int, slide_cy: int) -> list[float] | None:
    if xfrm is None or slide_cx <= 0 or slide_cy <= 0:
        return None
    off = xfrm.find(f"{{{A}}}off")
    ext = xfrm.find(f"{{{A}}}ext")
    if off is None or ext is None:
        return None
    try:
        x = int(off.get("x", "0")) / slide_cx
        y = int(off.get("y", "0")) / slide_cy
        w = int(ext.get("cx", "0")) / slide_cx
        h = int(ext.get("cy", "0")) / slide_cy
    except ValueError:
        return None
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def _parse_theme(z: zipfile.ZipFile, theme_part: str) -> dict[str, Any]:
    root, err = safe_read_xml(z, theme_part)
    if err or root is None:
        return {"part": theme_part, "error": err}

    colors: dict[str, str] = {}
    clr_scheme = root.find(f".//{{{A}}}clrScheme")
    if clr_scheme is not None:
        for child in clr_scheme:
            slot = child.tag.split("}", 1)[-1]
            _, val = _extract_color_token(child)
            if val:
                colors[slot] = val

    fonts: dict[str, dict[str, str]] = {}
    for key, tag in (("major", "majorFont"), ("minor", "minorFont")):
        node = root.find(f".//{{{A}}}{tag}")
        if node is None:
            continue
        entry: dict[str, str] = {}
        for slot in ("latin", "ea", "cs"):
            el = node.find(f"{{{A}}}{slot}")
            if el is not None and el.get("typeface"):
                entry[slot] = el.get("typeface", "")
        for fnode in node.findall(f"{{{A}}}font"):
            if fnode.get("script") == "Hans" and fnode.get("typeface"):
                entry["Hans"] = fnode.get("typeface", "")
                break
        fonts[key] = entry

    return {
        "part": theme_part,
        "name": root.get("name", ""),
        "color_scheme": colors,
        "font_scheme": fonts,
    }


def _extract_bg(z: zipfile.ZipFile, part: str, rels: dict[str, tuple[str, str]]) -> dict[str, Any] | None:
    root, err = safe_read_xml(z, part)
    if err or root is None:
        return None
    bg_pr = root.find(f"{{{P}}}cSld/{{{P}}}bg/{{{P}}}bgPr")
    if bg_pr is None:
        bg_ref = root.find(f"{{{P}}}cSld/{{{P}}}bg/{{{P}}}bgRef")
        if bg_ref is not None:
            kind, val = _extract_color_token(bg_ref)
            return {"source": part, "kind": "bgRef", "color_kind": kind, "color": val}
        return None
    blip = bg_pr.find(f"{{{A}}}blipFill/{{{A}}}blip")
    if blip is not None:
        rid = blip.get(f"{{{R}}}embed")
        target = rels.get(rid or "", ("", ""))[1]
        sha = hashlib.sha256(z.read(target)).hexdigest()[:16] if target and target in z.namelist() else None
        return {"source": part, "kind": "blipFill", "media": target, "media_sha256_16": sha}
    sf = bg_pr.find(f"{{{A}}}solidFill")
    if sf is not None:
        kind, val = _extract_color_token(sf)
        return {"source": part, "kind": "solidFill", "color_kind": kind, "color": val}
    if bg_pr.find(f"{{{A}}}gradFill") is not None:
        return {"source": part, "kind": "gradFill"}
    return None


def _infer_layout_candidate(placeholders: list[dict[str, Any]], name: str) -> str:
    low = name.lower()
    types = {p.get("type") for p in placeholders}
    if "ctrTitle" in types or "title" in low and "content" not in low and "blank" not in low:
        return "cover"
    if "sechead" in low or "section" in low:
        return "section_divider"
    if "pic" in types and ("body" in types or "obj" in types):
        return "split_image_text"
    if len([p for p in placeholders if p.get("type") in ("body", "obj")]) >= 2:
        return "two_column_comparison"
    if not placeholders or "blank" in low:
        return "blank_freeform"
    return "title_and_content"


def _parse_layouts_and_master(
    z: zipfile.ZipFile,
    slide_cx: int,
    slide_cy: int,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Return (theme_info, layouts_inventory, master_tx_styles)."""
    names = set(z.namelist())
    pres_rels = _rels_map(z, "ppt/presentation.xml")
    master_parts = [t for rtype, t in pres_rels.values() if rtype == "slideMaster" and t in names]
    if not master_parts:
        master_parts = sorted(n for n in names if n.startswith("ppt/slideMasters/slideMaster") and n.endswith(".xml"))

    theme_info: dict[str, Any] = {}
    layouts: list[dict[str, Any]] = []
    tx_styles: dict[str, float] = {}

    for mpart in master_parts[:1]:
        mroot, merr = safe_read_xml(z, mpart)
        mrels = _rels_map(z, mpart)
        if not merr and mroot is not None:
            for st_name in ("titleStyle", "bodyStyle", "otherStyle"):
                st = mroot.find(f"{{{P}}}txStyles/{{{P}}}{st_name}/{{{A}}}lvl1pPr/{{{A}}}defRPr")
                if st is not None and (st.get("sz") or "").isdigit():
                    tx_styles[st_name] = round(int(st.get("sz", "0")) / 100.0, 1)

        for rtype, target in mrels.values():
            if rtype == "theme" and target in names and not theme_info:
                theme_info = _parse_theme(z, target)
            elif rtype == "slideLayout" and target in names:
                lroot, lerr = safe_read_xml(z, target)
                if lerr or lroot is None:
                    continue
                csld = lroot.find(f"{{{P}}}cSld")
                lname = csld.get("name", "") if csld is not None else Path(target).stem
                phs: list[dict[str, Any]] = []
                for sp in lroot.findall(f".//{{{P}}}sp"):
                    ph = sp.find(f"{{{P}}}nvSpPr/{{{P}}}nvPr/{{{P}}}ph")
                    if ph is None:
                        continue
                    bbox = _norm_bbox(sp.find(f"{{{P}}}spPr/{{{A}}}xfrm"), slide_cx, slide_cy)
                    phs.append({
                        "type": ph.get("type", "body"),
                        "idx": ph.get("idx"),
                        "bbox": bbox,
                    })
                layouts.append({
                    "part": target,
                    "name": lname,
                    "page_type_candidate": _infer_layout_candidate(phs, lname),
                    "placeholders": phs,
                })

    if not theme_info and "ppt/theme/theme1.xml" in names:
        theme_info = _parse_theme(z, "ppt/theme/theme1.xml")
    return theme_info, layouts, tx_styles


def _inspect_chart_type(z: zipfile.ZipFile, chart_part: str) -> str:
    croot, err = safe_read_xml(z, chart_part)
    if err or croot is None:
        return "unknown"
    plot = croot.find(f".//{{{C}}}plotArea")
    if plot is None:
        return "unknown"
    for child in plot:
        local = child.tag.split("}", 1)[-1]
        if local.endswith("Chart"):
            return local
    return "unknown"


def _infer_slide_page_type(
    layers: list[dict[str, Any]],
    raster_only: bool,
    page_idx: int,
) -> str:
    if raster_only:
        return "raster_only"
    kinds = Counter(layer["kind"] for layer in layers)
    if kinds["table"] > 0:
        return "table_data"
    if kinds["chart"] > 0:
        return "chart_insight"
    if page_idx == 1 and kinds["text_shape"] <= 4 and kinds["group"] == 0:
        return "cover"
    if kinds["pic"] >= 1 and (kinds["text_shape"] >= 1 or kinds["group"] >= 1):
        # Check for left/right split photo
        for layer in layers:
            if layer["kind"] == "pic" and layer.get("bbox"):
                w, h = layer["bbox"][2], layer["bbox"][3]
                if 0.25 <= w <= 0.60 and h >= 0.40:
                    return "split_image_text"
    if kinds["group"] >= 2 or kinds["text_shape"] >= 6:
        return "multi_card_bento"
    if kinds["text_shape"] <= 2 and kinds["pic"] == 0:
        return "section_divider"
    return "generic_content"


def dissect_pptx(pptx_path: str | Path, pages: set[int] | None = None) -> dict[str, Any]:
    p = Path(pptx_path)
    if not p.is_file():
        return make_report("ref_ingest", "error", problems=[f"file not found: {p}"])

    try:
        z = zipfile.ZipFile(p, "r")
    except Exception as exc:
        return make_report("ref_ingest", "error", problems=[f"cannot open zip/pptx: {exc}"])

    with z:
        slides, order_errors = ordered_slides(z)
        if order_errors:
            return make_report("ref_ingest", "failed", problems=order_errors)

        pres, _ = safe_read_xml(z, "ppt/presentation.xml")
        sld_sz = pres.find(f"{{{P}}}sldSz") if pres is not None else None
        slide_cx = int(sld_sz.get("cx", "12192000")) if sld_sz is not None else 12192000
        slide_cy = int(sld_sz.get("cy", "6858000")) if sld_sz is not None else 6858000
        aspect = round(slide_cx / max(1, slide_cy), 3)

        theme_info, layouts, master_tx_styles = _parse_layouts_and_master(z, slide_cx, slide_cy)
        names = set(z.namelist())

        obs_latin: Counter[str] = Counter()
        obs_ea: Counter[str] = Counter()
        obs_sizes: Counter[float] = Counter()
        color_kinds: Counter[str] = Counter()
        media_usage: Counter[str] = Counter()
        slide_profiles: list[dict[str, Any]] = []
        raster_pages: list[int] = []

        for idx, spart in enumerate(slides, 1):
            if pages and idx not in pages:
                continue
            sroot, serr = safe_read_xml(z, spart)
            if serr or sroot is None:
                continue
            srels = _rels_map(z, spart)

            # Resolve slide -> layout -> master background chain
            bg_chain: list[dict[str, Any]] = []
            s_bg = _extract_bg(z, spart, srels)
            if s_bg:
                bg_chain.append({"level": "slide", **s_bg})
            layout_part = next((t for rt, t in srels.values() if rt == "slideLayout"), None)
            if layout_part and layout_part in names:
                lrels = _rels_map(z, layout_part)
                l_bg = _extract_bg(z, layout_part, lrels)
                if l_bg:
                    bg_chain.append({"level": "layout", **l_bg})
                master_part = next((t for rt, t in lrels.values() if rt == "slideMaster"), None)
                if master_part and master_part in names:
                    m_bg = _extract_bg(z, master_part, _rels_map(z, master_part))
                    if m_bg:
                        bg_chain.append({"level": "master", **m_bg})

            layers: list[dict[str, Any]] = []
            native_chars = 0
            max_pic_coverage = 0.0

            def record_run_stats(tx_body: ET.Element, ph_type: str | None = None) -> tuple[str, list[float]]:
                nonlocal native_chars
                texts: list[str] = []
                pts: list[float] = []
                fallback_pt = (
                    master_tx_styles.get("titleStyle")
                    if ph_type in ("title", "ctrTitle")
                    else master_tx_styles.get("bodyStyle")
                ) or 18.0
                inherited_szs = resolve_inherited_sz(tx_body, default_sz=int(round(fallback_pt * 100)))
                sz_iter = iter(inherited_szs)
                for r_el in tx_body.findall(f".//{{{A}}}r"):
                    t = r_el.find(f"{{{A}}}t")
                    txt = (t.text or "").strip() if t is not None else ""
                    if txt:
                        texts.append(txt)
                        native_chars += len(txt)
                    rpr = r_el.find(f"{{{A}}}rPr")
                    explicit_pt = None
                    if rpr is not None:
                        if (rpr.get("sz") or "").isdigit():
                            explicit_pt = round(int(rpr.get("sz", "0")) / 100.0, 1)
                        lat = rpr.find(f"{{{A}}}latin")
                        if lat is not None and lat.get("typeface"):
                            obs_latin[lat.get("typeface", "")] += 1
                        ea = rpr.find(f"{{{A}}}ea")
                        if ea is not None and ea.get("typeface"):
                            obs_ea[ea.get("typeface", "")] += 1
                        ck, _ = _extract_color_token(rpr.find(f"{{{A}}}solidFill"))
                        if ck:
                            color_kinds[ck] += 1
                    if txt:
                        inh_sz = next(sz_iter, int(round(fallback_pt * 100)))
                        eff_pt = explicit_pt if explicit_pt is not None else round(inh_sz / 100.0, 1)
                        pts.append(eff_pt)
                        obs_sizes[eff_pt] += 1
                return " ".join(texts)[:80], sorted(set(pts))

            sp_tree = sroot.find(f"{{{P}}}cSld/{{{P}}}spTree")
            if sp_tree is not None:
                for z_idx, el in enumerate(iter_effective_children(sp_tree)):
                    if el.tag == f"{{{P}}}sp":
                        cnv = el.find(f"{{{P}}}nvSpPr/{{{P}}}cNvPr")
                        ph = el.find(f"{{{P}}}nvSpPr/{{{P}}}nvPr/{{{P}}}ph")
                        sp_pr = el.find(f"{{{P}}}spPr")
                        bbox = _norm_bbox(sp_pr.find(f"{{{A}}}xfrm") if sp_pr is not None else None, slide_cx, slide_cy)
                        ck, cv = _extract_color_token(sp_pr.find(f"{{{A}}}solidFill") if sp_pr is not None else None)
                        if ck:
                            color_kinds[ck] += 1
                        tx = el.find(f"{{{P}}}txBody")
                        ph_t = ph.get("type", "body") if ph is not None else None
                        preview, pts = record_run_stats(tx, ph_type=ph_t) if tx is not None else ("", [])
                        layers.append({
                            "z": z_idx,
                            "kind": "text_shape" if preview else "shape",
                            "id": cnv.get("id") if cnv is not None else None,
                            "name": cnv.get("name", "") if cnv is not None else "",
                            "placeholder": ph.get("type", "body") if ph is not None else None,
                            "bbox": bbox,
                            "fill": cv,
                            "font_sizes_pt": pts,
                            "text_preview": preview,
                        })
                    elif el.tag == f"{{{P}}}pic":
                        cnv = el.find(f"{{{P}}}nvPicPr/{{{P}}}cNvPr")
                        sp_pr = el.find(f"{{{P}}}spPr")
                        bbox = _norm_bbox(sp_pr.find(f"{{{A}}}xfrm") if sp_pr is not None else None, slide_cx, slide_cy)
                        if bbox:
                            max_pic_coverage = max(max_pic_coverage, bbox[2] * bbox[3])
                        blip_fill = el.find(f"{{{P}}}blipFill")
                        blip = blip_fill.find(f"{{{A}}}blip") if blip_fill is not None else None
                        rid = blip.get(f"{{{R}}}embed") if blip is not None else None
                        target = srels.get(rid or "", ("", ""))[1]
                        sha16 = None
                        if target and target in names:
                            sha16 = hashlib.sha256(z.read(target)).hexdigest()[:16]
                            media_usage[sha16] += 1
                        src_rect_el = blip_fill.find(f"{{{A}}}srcRect") if blip_fill is not None else None
                        src_rect = (
                            {k: round(int(v) / 100000.0, 4) for k, v in src_rect_el.attrib.items() if v.lstrip("-").isdigit()}
                            if src_rect_el is not None and src_rect_el.attrib
                            else None
                        )
                        layers.append({
                            "z": z_idx,
                            "kind": "pic",
                            "id": cnv.get("id") if cnv is not None else None,
                            "name": cnv.get("name", "") if cnv is not None else "",
                            "bbox": bbox,
                            "media": target,
                            "media_sha256_16": sha16,
                            "src_rect": src_rect,
                        })
                    elif el.tag == f"{{{P}}}grpSp":
                        cnv = el.find(f"{{{P}}}nvGrpSpPr/{{{P}}}cNvPr")
                        bbox = _norm_bbox(el.find(f"{{{P}}}grpSpPr/{{{A}}}xfrm"), slide_cx, slide_cy)
                        g_previews: list[str] = []
                        for sub_tx in el.findall(f".//{{{P}}}txBody"):
                            pv, _ = record_run_stats(sub_tx)
                            if pv:
                                g_previews.append(pv)
                        # Inspect nested p:pic inside groups for media SHA reuse and full-bleed raster detection
                        g_media_shas: list[str] = []
                        for sub_pic in el.findall(f".//{{{P}}}pic"):
                            p_bbox = _norm_bbox(sub_pic.find(f"{{{P}}}spPr/{{{A}}}xfrm"), slide_cx, slide_cy)
                            if p_bbox:
                                max_pic_coverage = max(max_pic_coverage, p_bbox[2] * p_bbox[3])
                            elif bbox:
                                max_pic_coverage = max(max_pic_coverage, bbox[2] * bbox[3])
                            sblip = sub_pic.find(f"{{{P}}}blipFill/{{{A}}}blip")
                            srid = sblip.get(f"{{{R}}}embed") if sblip is not None else None
                            starget = srels.get(srid or "", ("", ""))[1]
                            if starget and starget in names:
                                ssha = hashlib.sha256(z.read(starget)).hexdigest()[:16]
                                media_usage[ssha] += 1
                                g_media_shas.append(ssha)
                        layers.append({
                            "z": z_idx,
                            "kind": "group",
                            "id": cnv.get("id") if cnv is not None else None,
                            "name": cnv.get("name", "") if cnv is not None else "",
                            "bbox": bbox,
                            "child_shapes": len(el.findall(f"{{{P}}}sp")) + len(el.findall(f"{{{P}}}pic")),
                            "nested_media_sha256_16": g_media_shas,
                            "text_preview": " | ".join(g_previews)[:100],
                        })
                    elif el.tag == f"{{{P}}}graphicFrame":
                        cnv = el.find(f"{{{P}}}nvGraphicFramePr/{{{P}}}cNvPr")
                        bbox = _norm_bbox(el.find(f"{{{P}}}xfrm"), slide_cx, slide_cy)
                        tbl = el.find(f".//{{{A}}}tbl")
                        chart_el = el.find(f".//{{{C}}}chart")
                        if tbl is not None:
                            rows = tbl.findall(f"{{{A}}}tr")
                            cols = len(rows[0].findall(f"{{{A}}}tc")) if rows else 0
                            for tc_tx in tbl.findall(f".//{{{A}}}tc/{{{A}}}txBody"):
                                record_run_stats(tc_tx)
                            layers.append({
                                "z": z_idx,
                                "kind": "table",
                                "id": cnv.get("id") if cnv is not None else None,
                                "name": cnv.get("name", "") if cnv is not None else "",
                                "bbox": bbox,
                                "rows": len(rows),
                                "cols": cols,
                            })
                        elif chart_el is not None:
                            rid = chart_el.get(f"{{{R}}}id")
                            cpart = srels.get(rid or "", ("", ""))[1]
                            ctype = _inspect_chart_type(z, cpart) if cpart in names else "unknown"
                            layers.append({
                                "z": z_idx,
                                "kind": "chart",
                                "id": cnv.get("id") if cnv is not None else None,
                                "name": cnv.get("name", "") if cnv is not None else "",
                                "bbox": bbox,
                                "chart_xml_type": ctype,
                            })

            raster_only = (max_pic_coverage >= 0.80 and native_chars < 10)
            if raster_only:
                raster_pages.append(idx)
            slide_profiles.append({
                "page": idx,
                "layout_part": layout_part,
                "raster_slide_only": raster_only,
                "native_chars": native_chars,
                "inferred_page_type": _infer_slide_page_type(layers, raster_only, idx),
                "background_chain": bg_chain,
                "visual_layers": layers,
            })

        total_colors = sum(color_kinds.values())
        profile = {
            "source_file": p.name,
            "source_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "canvas": {
                "width_emu": slide_cx,
                "height_emu": slide_cy,
                "width_in": round(slide_cx / 914400.0, 3),
                "height_in": round(slide_cy / 914400.0, 3),
                "aspect_ratio": aspect,
            },
            "declared_identity": {
                "theme": theme_info,
                "master_tx_styles_pt": master_tx_styles,
            },
            "observed_identity": {
                "top_latin_fonts": [{"typeface": k, "runs": v} for k, v in obs_latin.most_common(6)],
                "top_ea_fonts": [{"typeface": k, "runs": v} for k, v in obs_ea.most_common(6)],
                "font_size_ladder_pt": [{"pt": k, "runs": v} for k, v in obs_sizes.most_common(12)],
                "hardcoded_srgb_ratio": round(color_kinds["srgb"] / total_colors, 3) if total_colors else 0.0,
                "scheme_color_ratio": round(color_kinds["scheme"] / total_colors, 3) if total_colors else 0.0,
                "reused_media_sha256_16": [k for k, v in media_usage.items() if v > 1],
            },
            "layouts_inventory": layouts,
            "slides": slide_profiles,
        }

    warnings: list[dict[str, Any]] = []
    if raster_pages:
        warnings.append({
            "code": "raster_only_reference_slides",
            "pages": raster_pages,
            "reason": "these slides are full-bleed images with <10 native chars; do NOT infer native fonts or editable slots from pixels",
        })

    return make_report(
        "ref_ingest",
        "passed",
        warnings=warnings,
        metrics={
            "total_slides": len(slides),
            "slides_inspected": len(slide_profiles),
            "layouts_found": len(layouts),
            "raster_only_slides": len(raster_pages),
            "page_types": dict(Counter(s["inferred_page_type"] for s in slide_profiles)),
        },
        profile=profile,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Path to external reference .pptx")
    ap.add_argument("--pages", help="Optional comma-separated 1-based page numbers, e.g. 1,2,5")
    ap.add_argument("-o", "--output", help="Optional path to write full reference_profile JSON")
    args = ap.parse_args()

    try:
        page_set = {int(x.strip()) for x in args.pages.split(",") if x.strip()} if args.pages else None
        report = dissect_pptx(args.pptx, pages=page_set)
    except Exception as exc:
        report = make_report("ref_ingest", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.output:
        write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
