#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Emit Track A (raster) or Track B2 (hybrid native DrawingML) PPTX from scene.json.

Implements docs/drawingml-rules.md:
  - True 16:9 canvas (12192000 x 6858000 EMU, screen16x9) and clean docProps.
  - Background baked JPEG placed in slide p:bg/p:bgPr/a:blipFill (non-draggable)
    and deduplicated by SHA-256 across slides sharing identical atmospheres.
  - Theme majorFont/minorFont written from fonts.json; runs bind +mj-*/+mn-* or
    weight-specific Heavy/Light faces.
  - Single-text native cards put text directly in the card's own txBody.
  - Multi-text native cards group shape + child text boxes in a p:grpSp.
  - Default wrap="square" with width slack (1.06x + 2pt); wrap="none" + spAutoFit
    ONLY for single-line label/kpi <= 24 chars; never normAutofit.
  - Native tables (a:tbl) and native charts (python-pptx ChartData).

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from copy import deepcopy
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_AUTO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    A,
    C,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    KIT_VERSION,
    P,
    R,
    make_report,
    rpr_insert_index,
    write_json,
)


class ManualEditOverwriteError(RuntimeError):
    """Raised when refusing to overwrite a PPTX that was hand-edited outside the pipeline."""

PX_TO_PT = 0.75
EMU_PER_PT = 12700
EMU_PER_PX = int(round(PX_TO_PT * EMU_PER_PT))  # 9525 EMU per CSS px on 1280x720 -> 13.333x7.5in

# Dynamic scaling state updated per build_pptx() call (supports non-13.333in --base-pptx templates!)
_CUR_EMU_PER_PX_X: float = float(EMU_PER_PX)
_CUR_EMU_PER_PX_Y: float = float(EMU_PER_PX)
_CUR_PT_SCALE: float = 1.0

DEFAULT_FONTS_CFG: dict[str, Any] = {
    "major": {"latin": "Microsoft YaHei", "ea": "Microsoft YaHei", "cs": "Microsoft YaHei"},
    "minor": {"latin": "Microsoft YaHei", "ea": "Microsoft YaHei", "cs": "Microsoft YaHei"},
    "weights": {
        "heavy_face": None,
        "light_face": None,
    },
}


def _hex_to_rgb(hex_str: str) -> RGBColor:
    s = (hex_str or "#FFFFFF").lstrip("#")
    if len(s) != 6:
        s = "FFFFFF"
    return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _px_to_emu(px: float) -> int:
    return int(round(px * _CUR_EMU_PER_PX_X))


def _px_to_emu_y(px: float) -> int:
    return int(round(px * _CUR_EMU_PER_PX_Y))


def _css_align_to_pp(align: str) -> PP_ALIGN:
    a = (align or "left").lower()
    if a == "center":
        return PP_ALIGN.CENTER
    if a == "right":
        return PP_ALIGN.RIGHT
    return PP_ALIGN.LEFT


def _make_color_el(parent: etree._Element, hex_color: str, scheme_map: dict[str, str] | None = None) -> etree._Element:
    """Create <a:schemeClr> if hex matches a corporate theme slot, else <a:srgbClr>."""
    norm = hex_color.lstrip("#").upper()
    if scheme_map and norm in scheme_map:
        return etree.SubElement(parent, f"{{{A}}}schemeClr", val=scheme_map[norm])
    return etree.SubElement(parent, f"{{{A}}}srgbClr", val=norm)


def _read_theme_color_map(prs: Presentation) -> dict[str, str]:
    """Return {'RRGGBB': 'accent1', ...} from the presentation's theme1.xml."""
    mapping: dict[str, str] = {}
    master = prs.slide_masters[0]
    theme_part = None
    for rel in master.part.rels.values():
        if rel.reltype == RT.THEME:
            theme_part = rel.target_part
            break
    if theme_part is None:
        return mapping
    root = etree.fromstring(theme_part.blob)
    clr_scheme = root.find(f".//{{{A}}}clrScheme")
    if clr_scheme is None:
        return mapping
    for child in clr_scheme:
        slot = etree.QName(child).localname
        srgb = child.find(f"{{{A}}}srgbClr")
        if srgb is not None and srgb.get("val"):
            mapping.setdefault(srgb.get("val", "").upper(), slot)
        else:
            sys_clr = child.find(f"{{{A}}}sysClr")
            if sys_clr is not None and sys_clr.get("lastClr"):
                mapping.setdefault(sys_clr.get("lastClr", "").upper(), slot)
    return mapping


def _clear_template_slides(prs: Presentation) -> int:
    """Remove pre-existing sample slides and stale section/custShow references cleanly."""
    sld_id_lst = prs.slides._sldIdLst
    removed = 0
    for sld_id in list(sld_id_lst):
        rid = sld_id.get(f"{{{R}}}id")
        sld_id_lst.remove(sld_id)
        if rid:
            try:
                prs.part.drop_rel(rid)
            except Exception:
                pass
        removed += 1
    # Clean stale sectionLst (p14:sectionLst) and custShowLst referencing deleted template slide IDs
    for el in list(prs._element.iter()):
        local = etree.QName(el).localname
        if local in ("sectionLst", "custShowLst"):
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
    return removed


def _select_slide_layout(
    prs: Presentation,
    layout_name: str | None = None,
    layout_idx: int | None = None,
) -> Any:
    layouts = list(prs.slide_layouts)
    if not layouts:
        raise ValueError("base PPTX template has no slide layouts")
    if layout_idx is not None:
        if layout_idx < 0 or layout_idx >= len(layouts):
            raise ValueError(f"--layout-idx {layout_idx} out of range 0..{len(layouts) - 1}")
        return layouts[layout_idx]
    if layout_name:
        target = layout_name.strip().lower()
        for ly in layouts:
            if (ly.name or "").strip().lower() == target:
                return ly
        for ly in layouts:
            if target in (ly.name or "").strip().lower():
                return ly
        raise ValueError(f"layout matching {layout_name!r} not found in template (available: {[l.name for l in layouts]})")
    # Auto-pick Blank / 空白 layout if present, else layout with fewest non-chrome placeholders
    for ly in layouts:
        nm = (ly.name or "").strip().lower()
        if nm in ("blank", "空白", "空白版式"):
            return ly
    return min(layouts, key=lambda ly: len(list(ly.placeholders)))


def _strip_empty_content_placeholders(slide: Any) -> None:
    """Remove empty 'Click to add...' placeholders while keeping footer/date/slide-number chrome."""
    keep_types = {
        PP_PLACEHOLDER.FOOTER,
        PP_PLACEHOLDER.DATE,
        PP_PLACEHOLDER.SLIDE_NUMBER,
        PP_PLACEHOLDER.HEADER,
    }
    for ph in list(slide.placeholders):
        try:
            ptype = ph.placeholder_format.type
        except Exception:
            ptype = None
        if ptype in keep_types:
            continue
        el = ph._element
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def _check_manual_edit_lock(
    out_file: Path,
    work_dir: Path,
    manifest_path: Path | None,
    force_overwrite: bool,
    *,
    require_manifest: bool = False,
) -> None:
    """Refuse to silently overwrite a PPTX that a user edited outside the pipeline."""
    if force_overwrite or not out_file.is_file():
        return
    mfile = manifest_path if manifest_path is not None else (work_dir / "audit" / "manifest.json")
    try:
        manifest = json.loads(mfile.read_text(encoding="utf-8"))
        expected_sha = (manifest.get("pptx") or {}).get("sha256")
    except (OSError, ValueError, AttributeError):
        expected_sha = None
    if not isinstance(expected_sha, str) or not expected_sha:
        if require_manifest:
            raise ManualEditOverwriteError(
                f"output_pptx_untracked: no valid export manifest for {out_file.name}. "
                "Choose a new output path or pass --force-overwrite."
            )
        return
    h = hashlib.sha256()
    with out_file.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    actual_sha = h.hexdigest()
    if actual_sha != expected_sha:
        raise ManualEditOverwriteError(
            f"output_pptx_manually_modified: {out_file.name} was modified outside the pipeline "
            f"(expected sha256={expected_sha[:12]}, actual={actual_sha[:12]}). "
            f"Refusing to clobber manual PowerPoint edits; pass --force-overwrite to override."
        )


def _set_fill_alpha(
    fill_elem: etree._Element,
    hex_color: str,
    alpha: float,
    scheme_map: dict[str, str] | None = None,
) -> None:
    """Set a:solidFill with optional a:alpha (0..100000) and optional schemeClr binding."""
    for child in list(fill_elem):
        if child.tag in (
            f"{{{A}}}noFill",
            f"{{{A}}}solidFill",
            f"{{{A}}}gradFill",
            f"{{{A}}}blipFill",
        ):
            fill_elem.remove(child)
    sf = etree.Element(f"{{{A}}}solidFill")
    clr = _make_color_el(sf, hex_color, scheme_map)
    if alpha < 0.999:
        etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))
    # Insert solidFill right after prstGeom/custGeom or xfrm
    insert_at = 0
    for i, ch in enumerate(fill_elem):
        if ch.tag in (f"{{{A}}}xfrm", f"{{{A}}}prstGeom", f"{{{A}}}custGeom"):
            insert_at = i + 1
    fill_elem.insert(insert_at, sf)


def _set_linear_gradient(sp_pr: etree._Element, grad: dict[str, Any]) -> None:
    """Write DrawingML a:gradFill from CSS linear-gradient angle and stops."""
    for child in list(sp_pr):
        if child.tag in (f"{{{A}}}noFill", f"{{{A}}}solidFill", f"{{{A}}}gradFill"):
            sp_pr.remove(child)
    gf = etree.Element(f"{{{A}}}gradFill")
    gs_lst = etree.SubElement(gf, f"{{{A}}}gsLst")
    for stop in grad.get("stops", []):
        pos = int(round(max(0.0, min(1.0, float(stop.get("pos", 0.0)))) * 100000))
        gs = etree.SubElement(gs_lst, f"{{{A}}}gs", pos=str(pos))
        clr = etree.SubElement(gs, f"{{{A}}}srgbClr", val=str(stop.get("hex", "#FFFFFF")).lstrip("#").upper())
        alpha = float(stop.get("alpha", 1.0))
        if alpha < 0.999:
            etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))
    # CSS angle: 0deg=up, 90deg=left->right; DrawingML lin@ang: 0=left->right, clockwise in 60000ths deg
    css_deg = float(grad.get("angle", 180))
    dml_deg = (css_deg - 90.0) % 360.0
    etree.SubElement(gf, f"{{{A}}}lin", ang=str(int(round(dml_deg * 60000))), scaled="1")

    insert_at = 0
    for i, ch in enumerate(sp_pr):
        if ch.tag in (f"{{{A}}}xfrm", f"{{{A}}}prstGeom", f"{{{A}}}custGeom"):
            insert_at = i + 1
    sp_pr.insert(insert_at, gf)


def _set_border(
    sp_pr: etree._Element,
    border: dict[str, Any] | None,
    scheme_map: dict[str, str] | None = None,
) -> None:
    for child in list(sp_pr):
        if child.tag == f"{{{A}}}ln":
            sp_pr.remove(child)
    ln = etree.SubElement(sp_pr, f"{{{A}}}ln")
    if not border or float(border.get("width_px", 0)) <= 0:
        etree.SubElement(ln, f"{{{A}}}noFill")
        return
    ln.set("w", str(_px_to_emu(float(border["width_px"]))))
    sf = etree.SubElement(ln, f"{{{A}}}solidFill")
    clr = _make_color_el(sf, str(border.get("color", "#FFFFFF")), scheme_map)
    alpha = float(border.get("alpha", 1.0))
    if alpha < 0.999:
        etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))
    bstyle = str(border.get("style") or "").lower()
    if bstyle == "dashed":
        etree.SubElement(ln, f"{{{A}}}prstDash", val="dash")
    elif bstyle == "dotted":
        etree.SubElement(ln, f"{{{A}}}prstDash", val="sysDot")


def _set_outer_shadow(sp_pr: etree._Element, shadow: dict[str, Any] | None) -> None:
    """Emit DrawingML <a:effectLst> (explicitly empty when no shadow to block theme effectRef inheritance)."""
    for child in list(sp_pr):
        if child.tag == f"{{{A}}}effectLst":
            sp_pr.remove(child)
    eff = etree.SubElement(sp_pr, f"{{{A}}}effectLst")
    if not shadow or shadow.get("inset"):
        return
    ox = float(shadow.get("offset_x_px", 0.0))
    oy = float(shadow.get("offset_y_px", 0.0))
    blur = max(0.0, float(shadow.get("blur_px", 0.0)))
    dist_px = math.hypot(ox, oy)
    if blur <= 0.1 and dist_px <= 0.1:
        return
    # DrawingML dir: 0 = right, 90deg = down, in 60000ths of a degree
    deg = math.degrees(math.atan2(oy, ox)) % 360.0 if dist_px > 1e-4 else 90.0
    shdw = etree.SubElement(
        eff,
        f"{{{A}}}outerShdw",
        blurRad=str(_px_to_emu(blur)),
        dist=str(_px_to_emu(dist_px)),
        dir=str(int(round(deg * 60000))),
        algn="tl",
        rotWithShape="0",
    )
    clr = etree.SubElement(shdw, f"{{{A}}}srgbClr", val=str(shadow.get("color", "#000000")).lstrip("#").upper())
    alpha = float(shadow.get("alpha", 0.25))
    etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))


def _emit_image(slide: Any, el: dict[str, Any], work_dir: Path) -> None:
    """Emit a native editable/replaceable p:pic with optional object-fit cover/contain crop."""
    img_rel = el.get("image_path")
    if not img_rel:
        raise ValueError(f"image element {el.get('id')} missing resolved image_path")
    img_file = work_dir / img_rel
    if not img_file.is_file():
        raise FileNotFoundError(f"image asset not found: {img_file}")

    bbox = el["bbox"]
    bx, by, bw, bh = float(bbox["x"]), float(bbox["y"]), max(1.0, float(bbox["w"])), max(1.0, float(bbox["h"]))
    nw = float(el.get("natural_width") or 0)
    nh = float(el.get("natural_height") or 0)
    fit = str(el.get("object_fit") or "fill").lower()

    dst_x, dst_y, dst_w, dst_h = bx, by, bw, bh
    crop_l = crop_t = crop_r = crop_b = 0.0

    if nw > 0 and nh > 0:
        img_ratio = nw / nh
        box_ratio = bw / bh
        if fit == "contain" or fit == "scale-down":
            # Chromium resolves object-position keywords to percentages. Keep
            # caption alignment when a different image ratio leaves blank space.
            position = str(el.get("object_position", "")).split()
            fx, fy = .5, .5
            if len(position) == 2 and all(part.endswith("%") for part in position):
                try:
                    fx, fy = [max(0., min(1., float(part[:-1]) / 100)) for part in position]
                except ValueError:
                    pass
            if img_ratio > box_ratio:
                dst_h = bw / img_ratio
                dst_y = by + (bh - dst_h) * fy
            else:
                dst_w = bh * img_ratio
                dst_x = bx + (bw - dst_w) * fx
        elif fit == "cover":
            if img_ratio > box_ratio:
                # Image wider than slot -> crop left & right evenly
                keep = box_ratio / img_ratio
                crop_l = crop_r = max(0.0, (1.0 - keep) / 2.0)
            elif img_ratio < box_ratio:
                # Image taller than slot -> crop top & bottom evenly
                keep = img_ratio / box_ratio
                crop_t = crop_b = max(0.0, (1.0 - keep) / 2.0)

    pic = slide.shapes.add_picture(
        str(img_file),
        Emu(_px_to_emu(dst_x)),
        Emu(_px_to_emu(dst_y)),
        Emu(_px_to_emu(dst_w)),
        Emu(_px_to_emu(dst_h)),
    )
    pic.name = el["id"]

    # Apply non-destructive DrawingML crop (user can re-crop in PowerPoint!)
    if crop_l > 0.0005 or crop_t > 0.0005 or crop_r > 0.0005 or crop_b > 0.0005:
        blip_fill = pic._element.find(f"{{{P}}}blipFill")
        if blip_fill is not None:
            for old in list(blip_fill.findall(f"{{{A}}}srcRect")):
                blip_fill.remove(old)
            src_rect = etree.Element(f"{{{A}}}srcRect")
            if crop_l > 0.0005:
                src_rect.set("l", str(int(round(crop_l * 100000))))
            if crop_t > 0.0005:
                src_rect.set("t", str(int(round(crop_t * 100000))))
            if crop_r > 0.0005:
                src_rect.set("r", str(int(round(crop_r * 100000))))
            if crop_b > 0.0005:
                src_rect.set("b", str(int(round(crop_b * 100000))))
            # XSD order inside blipFill: blip -> srcRect -> stretch/tile
            blip_idx = 0
            for i, ch in enumerate(blip_fill):
                if ch.tag == f"{{{A}}}blip":
                    blip_idx = i + 1
                    break
            blip_fill.insert(blip_idx, src_rect)

    bs = el.get("box_style") or {}
    sp_pr = pic._element.spPr
    if bs.get("radius_px", 0) > 0.5:
        _set_round_rect_radius(sp_pr, float(bs["radius_px"]), dst_w, dst_h)
    if bs.get("border"):
        _set_border(sp_pr, bs.get("border"))
    if bs.get("shadow"):
        _set_outer_shadow(sp_pr, bs.get("shadow"))


def _set_round_rect_radius(sp_pr: etree._Element, radius_px: float, w_px: float, h_px: float) -> None:
    prst = sp_pr.find(f"{{{A}}}prstGeom")
    if prst is None:
        return
    if radius_px <= 0.5:
        prst.set("prst", "rect")
        av = prst.find(f"{{{A}}}avLst")
        if av is not None:
            for ch in list(av):
                av.remove(ch)
        return
    prst.set("prst", "roundRect")
    short_side = max(1.0, min(w_px, h_px))
    adj = int(round(min(0.5, radius_px / short_side) * 100000))
    av = prst.find(f"{{{A}}}avLst")
    if av is None:
        av = etree.SubElement(prst, f"{{{A}}}avLst")
    for ch in list(av):
        av.remove(ch)
    etree.SubElement(av, f"{{{A}}}gd", name="adj", fmla=f"val {adj}")


def _set_run_font_slots(
    rpr: etree._Element,
    role: str,
    weight: int,
    fonts_cfg: dict[str, Any],
) -> None:
    """Bind run to theme (+mj-*/+mn-*) or explicit Heavy/Light face in XSD order."""
    weights = fonts_cfg.get("weights", {})
    heavy_face = weights.get("heavy_face")
    light_face = weights.get("light_face")

    if weight >= 800 and heavy_face:
        latin_tf = ea_tf = cs_tf = heavy_face
    elif weight <= 300 and light_face:
        latin_tf = ea_tf = cs_tf = light_face
    elif role in ("title", "kpi", "subtitle"):
        latin_tf, ea_tf, cs_tf = "+mj-lt", "+mj-ea", "+mj-cs"
    else:
        latin_tf, ea_tf, cs_tf = "+mn-lt", "+mn-ea", "+mn-cs"

    for slot, tf in (("latin", latin_tf), ("ea", ea_tf), ("cs", cs_tf)):
        tag = f"{{{A}}}{slot}"
        el = rpr.find(tag)
        if el is None:
            el = etree.Element(tag)
            rpr.insert(rpr_insert_index(rpr, tag), el)
        el.set("typeface", tf)


def _configure_theme_fonts(prs: Presentation, fonts_cfg: dict[str, Any]) -> None:
    """Write majorFont and minorFont slots into the presentation's theme1.xml."""
    master = prs.slide_masters[0]
    theme_part = None
    for rel in master.part.rels.values():
        if rel.reltype == RT.THEME:
            theme_part = rel.target_part
            break
    if theme_part is None:
        return
    root = etree.fromstring(theme_part.blob)
    for key, tag in (("major", "majorFont"), ("minor", "minorFont")):
        cfg = fonts_cfg.get(key) or {}
        node = root.find(f".//{{{A}}}{tag}")
        if node is None:
            continue
        latin = cfg.get("latin") or "Microsoft YaHei"
        ea = cfg.get("ea") or latin
        cs = cfg.get("cs") or latin
        for slot, face in (("latin", latin), ("ea", ea), ("cs", cs)):
            el = node.find(f"{{{A}}}{slot}")
            if el is None:
                el = etree.SubElement(node, f"{{{A}}}{slot}")
            el.set("typeface", face)
        hans = node.find(f"{{{A}}}font[@script='Hans']")
        if hans is None:
            hans = etree.SubElement(node, f"{{{A}}}font")
            hans.set("script", "Hans")
        hans.set("typeface", ea)
    theme_part._blob = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def _set_slide_background_image(slide: Any, image_path: Path, media_cache: dict[str, Any]) -> None:
    """Place baked atmosphere JPEG into slide p:bg/p:bgPr/a:blipFill (non-draggable)."""
    key = str(image_path.resolve())
    if key in media_cache:
        image_part = media_cache[key]
        r_id = slide.part.relate_to(image_part, RT.IMAGE)
    else:
        image_part, r_id = slide.part.get_or_add_image_part(str(image_path))
        media_cache[key] = image_part

    c_sld = slide._element.find(f"{{{P}}}cSld")
    old_bg = c_sld.find(f"{{{P}}}bg")
    if old_bg is not None:
        c_sld.remove(old_bg)

    bg = etree.Element(f"{{{P}}}bg")
    bg_pr = etree.SubElement(bg, f"{{{P}}}bgPr")
    blip_fill = etree.SubElement(bg_pr, f"{{{A}}}blipFill", dpi="0", rotWithShape="1")
    etree.SubElement(blip_fill, f"{{{A}}}blip", {f"{{{R}}}embed": r_id})
    stretch = etree.SubElement(blip_fill, f"{{{A}}}stretch")
    etree.SubElement(stretch, f"{{{A}}}fillRect")
    etree.SubElement(bg_pr, f"{{{A}}}effectLst")
    c_sld.insert(0, bg)


def _add_styled_run(
    p: Any,
    run_text: str,
    run_style: dict[str, Any],
    base_ts: dict[str, Any],
    role: str,
    fonts_cfg: dict[str, Any],
    *,
    force_bold: bool = False,
    min_pt: float = 6.0,
) -> None:
    """Emit one <a:r> with explicit size, weight, italic, color/alpha, letter-spacing, and font slots."""
    fs_px = float(run_style.get("font_size_px", base_ts.get("font_size_px", 16.0)))
    font_size_pt = max(min_pt, fs_px * PX_TO_PT * _CUR_PT_SCALE)
    weight = int(run_style.get("font_weight", base_ts.get("font_weight", 400)))
    ls_px = float(run_style.get("letter_spacing_px", base_ts.get("letter_spacing_px", 0.0)))
    color_hex = str(run_style.get("color", base_ts.get("color", "#FFFFFF")))
    alpha = float(run_style.get("alpha", base_ts.get("alpha", 1.0)))
    italic = bool(run_style.get("italic", base_ts.get("italic", False)))

    run = p.add_run()
    run.text = run_text
    run.font.size = Pt(round(font_size_pt, 2))
    run.font.bold = force_bold or weight >= 600
    run.font.italic = italic
    run.font.color.rgb = _hex_to_rgb(color_hex)

    rpr = run._r.get_or_add_rPr()
    rpr.set("lang", "zh-CN")
    if abs(ls_px) > 0.05:
        rpr.set("spc", str(int(round(ls_px * PX_TO_PT * 100))))
    if alpha < 0.999:
        srgb = rpr.find(f".//{{{A}}}srgbClr")
        if srgb is not None:
            etree.SubElement(srgb, f"{{{A}}}alpha", val=str(int(round(alpha * 100000))))
    _set_run_font_slots(rpr, role, weight, fonts_cfg)


def _populate_text_frame(
    tf: Any,
    text_el: dict[str, Any],
    fonts_cfg: dict[str, Any],
    insets_px: dict[str, float] | None = None,
    vertical_center: bool = False,
    preserve_shape_size: bool = False,
) -> None:
    """Populate a python-pptx text_frame according to docs/drawingml-rules.md."""
    ts = text_el["text_style"]
    role = text_el.get("role", "body")
    text = text_el.get("text", "")
    lines = text_el.get("lines") or [text]
    runs_by_line = text_el.get("runs_by_line")
    line_count = int(text_el.get("line_count", len(lines)))

    # Rule: wrap="none" + spAutoFit ONLY for single-line label/kpi <= 24 chars
    # (never resize a styled card shape itself via SHAPE_TO_FIT_TEXT)
    use_nowrap = role in ("label", "kpi") and line_count == 1 and len(text) <= 24
    tf.word_wrap = not use_nowrap
    tf.auto_size = MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT if (use_nowrap and not preserve_shape_size) else MSO_AUTO_SIZE.NONE

    pad = insets_px if insets_px is not None else (ts.get("padding") or {"top": 0, "right": 0, "bottom": 0, "left": 0})
    tf.margin_left = Emu(_px_to_emu(pad.get("left", 0)))
    tf.margin_right = Emu(_px_to_emu(pad.get("right", 0)))
    tf.margin_top = Emu(_px_to_emu_y(pad.get("top", 0)))
    tf.margin_bottom = Emu(_px_to_emu_y(pad.get("bottom", 0)))
    # Balance leftover space if a naturally sized paragraph reflows to fewer
    # lines. Preserve top alignment for explicit breaks and oversized frames.
    lh_px = float(ts.get("line_height_px", 0.0))
    inner_h = float((text_el.get("bbox") or {}).get("h", 0)) - pad.get("top", 0) - pad.get("bottom", 0)
    fitted_body = (
        role == "body" and line_count > 1 and len(runs_by_line or lines) == 1
        and lh_px > 0 and abs(inner_h - line_count * lh_px) <= 1
    )
    use_middle = vertical_center or line_count == 1 or fitted_body
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE if use_middle else MSO_ANCHOR.TOP

    body_pr = tf._txBody.find(f"{{{A}}}bodyPr")
    if body_pr is not None:
        body_pr.set("wrap", "none" if use_nowrap else "square")
        # Never allow normAutofit
        norm = body_pr.find(f"{{{A}}}normAutofit")
        if norm is not None:
            body_pr.remove(norm)

    align = _css_align_to_pp(ts.get("align", "left"))

    # Only explicit breaks create paragraphs. A Chromium soft wrap must
    # remain free to reflow, with the same line-height/font-size ratio even
    # on a smaller corporate master. DrawingML percentages use font metrics,
    # not the CSS em, so keep the measured CSS pitch in scaled points.
    for p_idx, line in enumerate(runs_by_line or lines):
        p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        if lh_px > 0 and line_count > 1:
            p.line_spacing = Pt(round(lh_px * PX_TO_PT * _CUR_PT_SCALE, 2))
        if runs_by_line:
            for r_spec in line:
                _add_styled_run(p, str(r_spec.get("text", "")), r_spec, ts, role, fonts_cfg)
        else:
            _add_styled_run(p, str(line), ts, ts, role, fonts_cfg)


def _adjusted_text_bbox(el: dict[str, Any]) -> tuple[int, int, int, int]:
    """Compute (x, y, w, h) in EMU with +6% + 2pt width slack, preserving center alignment."""
    bbox = el["bbox"]
    ts = el["text_style"]
    x_px = float(bbox["x"])
    y_px = float(bbox["y"])
    w_px = float(bbox["w"])
    h_px = float(bbox["h"])
    align = (ts.get("align") or "left").lower()

    # Add 6% + 2pt (~2.67px) horizontal slack for Chromium <-> PowerPoint font-metric delta
    extra_px = w_px * 0.06 + (2.0 / PX_TO_PT)
    if int(el.get('line_count', 1)) > 1:
        extra_px = 0.0
    new_w = w_px + extra_px
    if align == "center":
        cx = x_px + w_px / 2.0
        new_x = cx - new_w / 2.0
    elif align == "right":
        new_x = (x_px + w_px) - new_w
    else:
        new_x = x_px

    # Keep inside canvas horizontally
    new_x = max(0.0, new_x)
    if new_x + new_w > 1280.0:
        new_w = max(w_px, 1280.0 - new_x)

    # Compensate for Chromium vs PowerPoint vertical glyph baseline/leading offset
    fs_px = float(ts.get("font_size_px", 16.0))
    lh_px = float(ts.get("line_height_px", fs_px * 1.25))
    line_count = int(el.get("line_count", len(el.get("lines") or [el.get("text", "")])))
    if line_count == 1:
        y_px = max(0.0, y_px + fs_px * 0.07)
    else:
        y_px = max(0.0, y_px - min(2.0, max(0.0, (lh_px - fs_px) * 0.18)))

    return _px_to_emu(new_x), _px_to_emu_y(y_px), _px_to_emu(new_w), _px_to_emu_y(max(h_px, 12.0))


def _group_shapes(slide: Any, shapes: list[Any], group_name: str) -> None:
    """Wrap existing slide shapes into a DrawingML p:grpSp with exact coordinate framing."""
    if len(shapes) < 2:
        return
    sp_tree = slide.shapes._spTree
    elems = [s._element for s in shapes]

    # Compute bounding box in EMU
    xs, ys, x2s, y2s = [], [], [], []
    for el in elems:
        xf = el.find(f"{{{P}}}spPr/{{{A}}}xfrm")
        if xf is None:
            continue
        off = xf.find(f"{{{A}}}off")
        ext = xf.find(f"{{{A}}}ext")
        if off is not None and ext is not None:
            x, y = int(off.get("x", "0")), int(off.get("y", "0"))
            w, h = int(ext.get("cx", "0")), int(ext.get("cy", "0"))
            xs.append(x)
            ys.append(y)
            x2s.append(x + w)
            y2s.append(y + h)
    if not xs:
        return
    gx, gy = min(xs), min(ys)
    gw, gh = max(x2s) - gx, max(y2s) - gy

    # Allocate unique cNvPr@id
    used_ids = {
        int(e.get("id"))
        for e in sp_tree.iter(f"{{{P}}}cNvPr")
        if (e.get("id") or "").isdigit()
    }
    gid = max(used_ids, default=1) + 1

    grp = etree.Element(f"{{{P}}}grpSp")
    nv = etree.SubElement(grp, f"{{{P}}}nvGrpSpPr")
    etree.SubElement(nv, f"{{{P}}}cNvPr", id=str(gid), name=group_name)
    etree.SubElement(nv, f"{{{P}}}cNvGrpSpPr")
    etree.SubElement(nv, f"{{{P}}}nvPr")
    grp_pr = etree.SubElement(grp, f"{{{P}}}grpSpPr")
    xfrm = etree.SubElement(grp_pr, f"{{{A}}}xfrm")
    etree.SubElement(xfrm, f"{{{A}}}off", x=str(gx), y=str(gy))
    etree.SubElement(xfrm, f"{{{A}}}ext", cx=str(gw), cy=str(gh))
    etree.SubElement(xfrm, f"{{{A}}}chOff", x=str(gx), y=str(gy))
    etree.SubElement(xfrm, f"{{{A}}}chExt", cx=str(gw), cy=str(gh))

    insert_pos = list(sp_tree).index(elems[0])
    for el in elems:
        sp_tree.remove(el)
        grp.append(el)
    sp_tree.insert(insert_pos, grp)


def _set_table_cell_borders(tc_pr: etree._Element, bottom_border: dict[str, Any] | None, is_header: bool) -> None:
    """Explicitly set cell borders in ECMA-376 tcPr order (lnL, lnR, lnT, lnB) to override default white gridlines."""
    border_tags = (f"{{{A}}}lnL", f"{{{A}}}lnR", f"{{{A}}}lnT", f"{{{A}}}lnB")
    for ch in list(tc_pr):
        if ch.tag in border_tags:
            tc_pr.remove(ch)
    nodes: list[etree._Element] = []
    for tag in border_tags:
        ln = etree.Element(tag)
        if tag == f"{{{A}}}lnB" and bottom_border and not is_header:
            ln.set("w", str(_px_to_emu(1.0)))
            sf = etree.SubElement(ln, f"{{{A}}}solidFill")
            clr = etree.SubElement(sf, f"{{{A}}}srgbClr", val=str(bottom_border.get("hex", "#E2E8F0")).lstrip("#").upper())
            alpha = float(bottom_border.get("alpha", 1.0))
            if alpha < 0.999:
                etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))
        else:
            etree.SubElement(ln, f"{{{A}}}noFill")
        nodes.append(ln)
    for idx, node in enumerate(nodes):
        tc_pr.insert(idx, node)


def _emit_table(slide: Any, el: dict[str, Any], fonts_cfg: dict[str, Any]) -> None:
    rows = el.get("rows", [])
    if not rows:
        return
    n_rows = len(rows)
    n_cols = max(len(r) for r in rows)
    bbox = el["bbox"]
    gf = slide.shapes.add_table(
        n_rows,
        n_cols,
        Emu(_px_to_emu(bbox["x"])),
        Emu(_px_to_emu(bbox["y"])),
        Emu(_px_to_emu(bbox["w"])),
        Emu(_px_to_emu(bbox["h"])),
    )
    gf.name = el["id"]
    tbl = gf.table

    col_ws = el.get("col_widths_px") or []
    for c_idx in range(n_cols):
        if c_idx < len(col_ws) and col_ws[c_idx] > 0:
            tbl.columns[c_idx].width = Emu(_px_to_emu(col_ws[c_idx]))
    row_hs = el.get("row_heights_px") or []
    for r_idx in range(n_rows):
        if r_idx < len(row_hs) and row_hs[r_idx] > 0:
            tbl.rows[r_idx].height = Emu(_px_to_emu(row_hs[r_idx]))

    for r_idx, row in enumerate(rows):
        for c_idx, cell_spec in enumerate(row):
            cell = tbl.cell(r_idx, c_idx)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tc_pr = cell._tc.get_or_add_tcPr()
            fill = cell_spec.get("fill")
            if fill:
                _set_fill_alpha(tc_pr, fill["hex"], float(fill.get("alpha", 1.0)))
            else:
                cell.fill.background()
            _set_table_cell_borders(tc_pr, cell_spec.get("border"), bool(cell_spec.get("is_header")))

            ts = cell_spec.get("text_style") or {}
            tf = cell.text_frame
            tf.word_wrap = True
            pad = ts.get("padding") or {}
            cell.margin_left = Emu(_px_to_emu(pad.get('left', 10)))
            cell.margin_right = Emu(_px_to_emu(pad.get('right', 10)))
            cell.margin_top = Emu(_px_to_emu_y(pad.get('top', 6)))
            cell.margin_bottom = Emu(_px_to_emu_y(pad.get('bottom', 6)))

            runs_by_line = cell_spec.get("runs_by_line")
            is_header = bool(cell_spec.get("is_header"))
            align = _css_align_to_pp(ts.get("align", "left"))
            if runs_by_line:
                for p_idx, line_runs in enumerate(runs_by_line):
                    p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
                    p.alignment = align
                    for r_spec in line_runs:
                        _add_styled_run(
                            p,
                            str(r_spec.get("text", "")),
                            r_spec,
                            ts,
                            "body",
                            fonts_cfg,
                            force_bold=is_header,
                            min_pt=8.0,
                        )
            else:
                p = tf.paragraphs[0]
                p.alignment = align
                _add_styled_run(
                    p,
                    str(cell_spec.get("text", "")),
                    ts,
                    ts,
                    "body",
                    fonts_cfg,
                    force_bold=is_header,
                    min_pt=8.0,
                )


def _emit_styled_rect(
    slide: Any,
    name: str,
    bbox: dict[str, Any],
    bs: dict[str, Any],
    scheme_map: dict[str, str] | None = None,
) -> Any:
    shp = slide.shapes.add_shape(
        MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE,
        Emu(_px_to_emu(bbox["x"])),
        Emu(_px_to_emu_y(bbox["y"])),
        Emu(_px_to_emu(max(1.0, bbox["w"]))),
        Emu(_px_to_emu_y(max(1.0, bbox["h"]))),
    )
    shp.name = name
    sp_pr = shp._element.spPr
    _set_round_rect_radius(sp_pr, float(bs.get("radius_px", 0)), bbox["w"], bbox["h"])
    if bs.get("gradient"):
        _set_linear_gradient(sp_pr, bs["gradient"])
    elif bs.get("fill"):
        _set_fill_alpha(
            sp_pr,
            bs["fill"]["hex"],
            float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)),
            scheme_map=scheme_map,
        )
    else:
        shp.fill.background()
    _set_border(sp_pr, bs.get("border"), scheme_map=scheme_map)
    _set_outer_shadow(sp_pr, bs.get("shadow"))
    return shp


def _is_light(rgb: RGBColor) -> bool:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b >= 128


def _chart_text_rgb(slide: Any, el: dict[str, Any]) -> RGBColor:
    color = (el.get("style") or {}).get("text_color")
    if color:
        return _hex_to_rgb(color)
    fill = (el.get("box_style") or {}).get("fill") or {}
    bg = fill.get("hex") if fill.get("alpha", 1) >= 0.5 else None
    if not bg:
        # Read existing slide XML without creating a fill on inherited masters.
        bg_pr = slide._element.find("p:cSld/p:bg/p:bgPr", slide._element.nsmap)
        if bg_pr is not None:
            solid = bg_pr.find(f"{{{A}}}solidFill/{{{A}}}srgbClr")
            blip = bg_pr.find(f"{{{A}}}blipFill/{{{A}}}blip")
            if solid is not None:
                bg = solid.get("val")
            elif blip is not None and blip.get(qn("r:embed")):
                from io import BytesIO
                from PIL import Image

                image = slide.part.related_part(blip.get(qn("r:embed")))
                with Image.open(BytesIO(image.blob)) as im:
                    box = el["bbox"]
                    x = (box["x"] + box["w"] / 2) / 1280
                    y = (box["y"] + box["h"] / 2) / 720
                    rgb = im.convert("RGB").getpixel((
                        max(0, min(im.width - 1, int(x * im.width))),
                        max(0, min(im.height - 1, int(y * im.height))),
                    ))
                    bg = str(RGBColor(*rgb))
    return _hex_to_rgb("#1E293B" if not bg or _is_light(_hex_to_rgb(bg)) else "#E8EEF5")


def _sanitize_chart_axis_ids(chart_space: Any) -> None:
    """Keep axis declarations, plot references and cross-links in the same ID space."""
    entries = []
    for node in chart_space.iter(f"{{{C}}}axId", f"{{{C}}}crossAx"):
        try:
            entries.append((node, int(node.get("val", ""))))
        except ValueError:
            continue
    reserved = {value for _, value in entries if 0 < value < 2**31}
    replacements = {}
    candidate = 100000001
    for node, value in entries:
        if value in reserved:
            continue
        if value not in replacements:
            while candidate in reserved:
                candidate += 1
            replacements[value] = str(candidate)
            candidate += 1
        node.set("val", replacements[value])


def _split_combo(chart, el):
    from html_fact_inject import combo_axes, _DEFAULT_CHART_COLORS

    specs = el["series"]
    split, secondary = combo_axes(specs, el.get("line_series_count", 1))
    if split >= len(specs):
        raise ValueError("combo_column_line requires both column and line series")
    area = chart._chartSpace.find(".//" + qn("c:plotArea"))
    bars = area.find(qn("c:barChart"))
    lines = etree.Element(qn("c:lineChart"))
    bars.addnext(lines)

    def child(parent, tag, **attrs):
        return etree.SubElement(parent, qn(tag), **attrs)

    child(lines, "c:grouping", val="standard")
    child(lines, "c:varyColors", val="0")
    for i, ser in enumerate(bars.findall(qn("c:ser"))[split:], split):
        lines.append(ser)
        for tag in ("c:spPr", "c:invertIfNegative", "c:shape"):
            for old in ser.findall(qn(tag)):
                ser.remove(old)
        color = str(_hex_to_rgb(specs[i].get("color") or _DEFAULT_CHART_COLORS[i % len(_DEFAULT_CHART_COLORS)]))
        style = etree.Element(qn("c:spPr"))
        ser.find(qn("c:tx")).addnext(style)
        stroke = child(style, "a:ln", w=str(Pt(2.25)))
        child(child(stroke, "a:solidFill"), "a:srgbClr", val=color)
        marker = etree.Element(qn("c:marker"))
        style.addnext(marker)
        child(marker, "c:symbol", val="circle")
        child(marker, "c:size", val="6")
        dot = child(marker, "c:spPr")
        child(child(dot, "a:solidFill"), "a:srgbClr", val=color)
        child(child(child(dot, "a:ln", w=str(Pt(1))), "a:solidFill"), "a:srgbClr", val="FFFFFF")
    labels = bars.find(qn("c:dLbls"))
    if labels is not None:
        labels = deepcopy(labels)
        pos = labels.find(qn("c:dLblPos"))
        if pos is not None:
            pos.set("val", "t")
        lines.append(labels)
    child(lines, "c:marker", val="1")
    child(lines, "c:smooth", val="0")
    cat, val = [node.get("val") for node in bars.findall(qn("c:axId"))]
    if secondary:
        axis = deepcopy(area.find(qn("c:valAx")))
        val = str(max(0, int(cat), int(val)) + 1)
        for tag, value in (("axId", val), ("axPos", "r"), ("crossAx", cat), ("crosses", "max")):
            axis.find(qn("c:" + tag)).set("val", value)
        for grid in axis.findall(qn("c:majorGridlines")):
            axis.remove(grid)
        area.find(qn("c:catAx")).find(qn("c:crosses")).set("val", "autoZero")
        area.find(qn("c:valAx")).addnext(axis)
    child(lines, "c:axId", val=cat)
    child(lines, "c:axId", val=val)


_DLBL_CHILD_ORDER = (
    "idx", "layout", "tx", "numFmt", "spPr", "txPr", "dLblPos",
    "showLegendKey", "showVal", "showCatName", "showSerName", "showPercent", "showBubbleSize", "separator",
)


def _apply_chart_label_layout(chart, el, raw_type):
    """Apply per-series label_pos, explicit label_offsets, and close-value line label de-collision."""
    if el.get("data_labels") is not True:
        return
    from html_fact_inject import compute_chart_label_layout

    series = el.get("series") or []
    is_combo = raw_type == "combo_column_line"
    has_explicit = bool(el.get("label_offsets") or el.get("data_label_position")
                        or any(isinstance(s, dict) and s.get("label_pos") for s in series))
    if raw_type not in ("line", "area", "combo_column_line") and not has_explicit:
        return

    bbox = el.get("bbox") or {}
    chart_w = max(120.0, float((el.get("line_plot") or {}).get("width") or bbox.get("w") or 560.0))
    chart_h = max(80.0, float((el.get("line_plot") or {}).get("height") or bbox.get("h") or 300.0))
    plot_h = chart_h * 0.72
    split = max(0, len(series) - int(el.get("line_series_count") or 1)) if is_combo else 0
    vals = [
        float(v) for s in series[split:] if isinstance(s, dict)
        for v in (s.get("values") or []) if isinstance(v, (int, float))
    ]
    if el.get("line_plot") and el["line_plot"].get("maximum"):
        y_min, y_max = 0.0, float(el["line_plot"]["maximum"])
    elif vals:
        y_min, y_max = min(0.0, min(vals)), max(vals) or 1.0
    else:
        y_min, y_max = 0.0, 1.0

    label_pt = float(el.get("data_label_size_pt") or 9.5)
    ser_pos, point_adj = compute_chart_label_layout(
        dict(el, type=raw_type),
        plot_h=plot_h,
        y_min=y_min,
        y_max=y_max,
        label_size=label_pt * 1.1,
        start_series=split,
    )
    if not ser_pos and not point_adj:
        return

    chart_space = chart._chartSpace
    # Target lineChart for line / combo, areaChart for area, barChart for bar/column
    plot_tags = (
        [("c:lineChart", split)] if is_combo else
        [("c:lineChart", 0)] if raw_type == "line" else
        [("c:areaChart", 0)] if raw_type == "area" else
        [("c:barChart", 0)]
    )
    if is_combo and has_explicit:
        plot_tags.append(("c:barChart", 0))

    for tag, idx_offset in plot_tags:
        plot_el = chart_space.find(".//" + qn(tag))
        if plot_el is None:
            continue
        base_dlbls = plot_el.find(qn("c:dLbls"))
        if base_dlbls is None:
            continue
        for local_i, ser_node in enumerate(plot_el.findall(qn("c:ser"))):
            s_idx = idx_offset + local_i
            pts_for_ser = sorted((p_i, adj) for (si, p_i), adj in point_adj.items() if si == s_idx)
            s_pos = ser_pos.get(s_idx)
            if not s_pos and not pts_for_ser:
                continue
            existing = ser_node.find(qn("c:dLbls"))
            labels = existing if existing is not None else deepcopy(base_dlbls)
            if s_pos:
                pos_el = labels.find(qn("c:dLblPos"))
                if pos_el is None:
                    pos_el = etree.Element(qn("c:dLblPos"))
                    # Insert c:dLblPos before showLegendKey/showVal
                    ins_before = next((c for c in labels if c.tag.split("}")[-1] in
                                       ("showLegendKey", "showVal", "showCatName", "showSerName", "showPercent")), None)
                    if ins_before is not None:
                        ins_before.addprevious(pos_el)
                    else:
                        labels.append(pos_el)
                pos_el.set("val", s_pos)
            # Clone formatting children (excluding showLeaderLines and existing dLbl nodes)
            fmt_children = [
                c for c in labels
                if c.tag not in (qn("c:dLbl"), qn("c:showLeaderLines"), qn("c:dLblPos"))
            ]
            for insert_pos, (p_idx, adj) in enumerate(pts_for_ser):
                point = etree.Element(qn("c:dLbl"))
                etree.SubElement(point, qn("c:idx"), val=str(p_idx))
                dx, dy = float(adj.get("dx", 0.0)), float(adj.get("dy", 0.0))
                if abs(dx) >= 0.5 or abs(dy) >= 0.5:
                    manual = etree.SubElement(etree.SubElement(point, qn("c:layout")), qn("c:manualLayout"))
                    for key, val in (("xMode", "factor"), ("yMode", "factor"),
                                     ("x", round(dx / chart_w, 5)), ("y", round(dy / chart_h, 5))):
                        etree.SubElement(manual, qn("c:" + key), val=str(val))
                for child in fmt_children:
                    point.append(deepcopy(child))
                p_pos = adj.get("pos") or s_pos
                if p_pos and tag != "c:areaChart":
                    p_pos_el = etree.Element(qn("c:dLblPos"), val=p_pos)
                    point.append(p_pos_el)
                # Enforce ECMA-376 CT_DLbl child order
                ordered = sorted(
                    list(point),
                    key=lambda c: _DLBL_CHILD_ORDER.index(c.tag.split("}")[-1])
                    if c.tag.split("}")[-1] in _DLBL_CHILD_ORDER else 99,
                )
                for c in list(point):
                    point.remove(c)
                for c in ordered:
                    point.append(c)
                labels.insert(insert_pos, point)
            if existing is None:
                anchor = ser_node.find(qn("c:cat"))
                if anchor is None:
                    anchor = ser_node.find(qn("c:val"))
                if anchor is not None:
                    anchor.addprevious(labels)
                else:
                    ser_node.append(labels)


def _offset_stack_labels(labels, plot, shifts, ink):
    """Move data-linked labels, keeping point-specific units and display flags in WPS."""
    labels.find(qn("c:showLeaderLines")).set("val", "0")
    labels.find(".//" + qn("a:srgbClr")).set("val", str(ink))
    formatting = [child for child in labels if child.tag != qn("c:showLeaderLines")]
    for idx, dx in enumerate(shifts):
        point = etree.Element(qn("c:dLbl"))
        etree.SubElement(point, qn("c:idx"), val=str(idx))
        manual = etree.SubElement(etree.SubElement(point, qn("c:layout")), qn("c:manualLayout"))
        for key, val in (("xMode", "factor"), ("yMode", "factor"), ("x", dx / plot["width"]), ("y", 0)):
            etree.SubElement(manual, qn("c:" + key), val=str(val))
        point.extend(deepcopy(child) for child in formatting)
        labels.insert(idx, point)


def _pin_inner_plot(chart, plot, legend):
    """Express the shared SVG plot in fractions of its native chart frame."""
    if plot:
        left, right = plot["left"] / plot["width"], plot["right"] / plot["width"]
        top, bottom = plot["top"] / plot["height"], plot["bottom"] / plot["height"]
    else:
        left, top = .13, .18 if chart.has_title else .09
        right = .78 if chart.has_legend and legend == "right" else .96
        bottom = .79 if chart.has_legend and right == .96 else .88
    area = chart._chartSpace.find(".//" + qn("c:plotArea"))
    layout = area.find(qn("c:layout"))
    if layout is None:
        layout = etree.Element(qn("c:layout"))
        area.insert(0, layout)
    manual = etree.SubElement(layout, qn("c:manualLayout"))
    for key, value in (("layoutTarget", "inner"), ("xMode", "edge"), ("yMode", "edge"),
                       ("wMode", "factor"), ("hMode", "factor"), ("x", left), ("y", top),
                       ("w", right-left), ("h", bottom-top)):
        etree.SubElement(manual, qn("c:" + key), val=str(value))
    return left, top, right, bottom


def _position_bar_plot(slide, frame, el, kind):
    """Use one inner plot for native rows, any external delta strip and the target."""
    from html_fact_inject import bar_bounds

    chart = frame.chart
    low, high, target = bar_bounds(el["series"], kind.endswith("_stacked"), el.get("target_line"))
    chart.value_axis.minimum_scale = low
    chart.value_axis.maximum_scale = high
    left, top, right, bottom = _pin_inner_plot(chart, el.get("bar_plot"), el.get("legend"))
    if target is None:
        return
    frac = (target - low) / (high - low)
    x1, x2 = [frame.left + round(frame.width * f) for f in (left, right)]
    y1, y2 = [frame.top + round(frame.height * f) for f in (top, bottom)]
    if kind.startswith("bar"):
        x1 = x2 = x1 + round(frac * (x2-x1))
    else:
        y1 = y2 = y2 - round(frac * (y2-y1))
    shape = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, x1, y1, x2, y2)
    shape.name = frame.name + "/target"
    color = _hex_to_rgb("#BE123C")
    shape.line.color.rgb = color
    shape.line.width = Pt(1.5)
    shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    label = el["target_line"].get("label")
    if label:
        width = min(Pt(100), frame.width)
        box = slide.shapes.add_textbox(max(frame.left, x2-width), max(frame.top, y1-Pt(15)), width, Pt(15))
        box.name = shape.name + "/label"
        tf = box.text_frame
        tf.margin_top = tf.margin_bottom = tf.margin_left = tf.margin_right = 0
        tf.text = str(label)
        para = tf.paragraphs[0]
        para.alignment = PP_ALIGN.RIGHT
        para.font.size = Pt(10)
        para.font.color.rgb = color


def _emit_chart(
    slide: Any,
    el: dict[str, Any],
    fonts_cfg: dict[str, Any],
    scheme_map: dict[str, str] | None = None,
) -> None:
    if el.get("parse_error"):
        raise ValueError(f"chart {el.get('id')} has parse_error: {el['parse_error']}")
    chart_type_map = {
        "bar_stacked": XL_CHART_TYPE.BAR_STACKED,
        "column_stacked": XL_CHART_TYPE.COLUMN_STACKED,
        "combo_column_line": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
        "area": XL_CHART_TYPE.AREA,
        "doughnut": XL_CHART_TYPE.DOUGHNUT,
    }
    raw_type = str(el.get("chart_type") or "").lower()
    if raw_type not in chart_type_map:
        raise ValueError(
            f"chart {el.get('id')} has unsupported chart_type={raw_type!r}; "
            f"valid types: {sorted(chart_type_map)} (no silent fallback allowed)"
        )
    categories = el.get("categories") or []
    series = el.get("series") or []
    if not categories or not series:
        raise ValueError(f"chart {el.get('id')} requires non-empty categories and series")

    bbox = el["bbox"]
    bs = el.get("box_style") or {}
    has_card_bg = bool(bs.get("fill") or bs.get("gradient") or bs.get("border") or bs.get("shadow"))
    if has_card_bg:
        _emit_styled_rect(slide, f"{el['id']}/bg", bbox, bs, scheme_map=scheme_map)
    for ae in el.get("accent_shapes") or []:
        _emit_styled_rect(slide, ae["id"], ae["bbox"], ae.get("box_style") or {}, scheme_map=scheme_map)

    pad = el.get("padding") or {}
    pad_l = float(pad.get("left", 0.0)) if has_card_bg else 0.0
    pad_r = float(pad.get("right", 0.0)) if has_card_bg else 0.0
    pad_t = float(pad.get("top", 0.0)) if has_card_bg else 0.0
    pad_b = float(pad.get("bottom", 0.0)) if has_card_bg else 0.0
    cx = float(bbox["x"]) + pad_l * 0.5
    cy = float(bbox["y"]) + pad_t * 0.5
    cw = max(40.0, float(bbox["w"]) - (pad_l + pad_r) * 0.5)
    ch = max(40.0, float(bbox["h"]) - (pad_t + pad_b) * 0.5)

    xl_type = chart_type_map[raw_type]
    chart_data = CategoryChartData()
    chart_data.categories = categories
    for ser in series:
        chart_data.add_series(str(ser.get("name", "Series")), ser.get("values", []))

    gf = slide.shapes.add_chart(
        xl_type,
        Emu(_px_to_emu(cx)),
        Emu(_px_to_emu_y(cy)),
        Emu(_px_to_emu(cw)),
        Emu(_px_to_emu_y(ch)),
        chart_data,
    )
    gf.name = el["id"]
    chart = gf.chart
    text_rgb = _chart_text_rgb(slide, el)
    is_light_slide = not _is_light(text_rgb)
    axis_hex = el.get("axis_color") or ("#94A3B8" if is_light_slide else "#475569")
    font_name = (fonts_cfg.get("minor") or {}).get("ea", "Microsoft YaHei")
    # Override python-pptx's 18pt chartSpace default so labels/axes never inherit oversized 18pt text
    chart.font.size = Pt(10)
    chart.font.name = font_name
    chart.font.color.rgb = text_rgb

    if el.get("title"):
        chart.has_title = True
        chart.chart_title.text_frame.text = str(el["title"])
        for p in chart.chart_title.text_frame.paragraphs:
            for r in p.runs:
                r.font.color.rgb = text_rgb
                r.font.size = Pt(11.5)
                r.font.bold = True
                r.font.name = font_name
    else:
        chart.has_title = False

    legend = el.get("legend") or ("bottom" if len(series) > 1 else "none")
    if len(series) == 1:
        chart.has_legend = raw_type in ("pie", "doughnut") and legend in ("bottom", "right")
    else:
        chart.has_legend = legend != "none"
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.RIGHT if legend == "right" else XL_LEGEND_POSITION.BOTTOM
        if legend == "right":
            # python-pptx omits the default value. Make the requested side explicit.
            chart.legend._element.get_or_add_legendPos().set("val", "r")
        # python-pptx maps this directly to c:overlay. False reserves plot space.
        chart.legend.include_in_layout = False
        chart.legend.font.color.rgb = text_rgb
        chart.legend.font.size = Pt(10)
        chart.legend.font.name = font_name

    # Optional gap_width & data_labels on primary plot
    stacked = raw_type.endswith("_stacked")
    has_bars = stacked or raw_type in ("column", "bar", "combo_column_line")
    plot = chart.plots[0] if chart.plots else None
    if plot is not None:
        if el.get("gap_width") is not None and has_bars:
            try:
                plot.gap_width = max(0, min(500, int(el["gap_width"])))
            except Exception:
                pass
        overlap = 100 if stacked else el.get("overlap")
        if has_bars and type(overlap) is int and -100 <= overlap <= 100:
            plot.overlap = overlap
        if el.get("data_labels") is True:
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.show_value = True
            dl.font.color.rgb = text_rgb
            if el.get("number_format"):
                dl.number_format = str(el["number_format"])
                dl.number_format_is_linked = False
            default_pt = 8.5 if len(categories) * len(series) >= 12 else 9.5
            dl.font.size = Pt(float(el.get("data_label_size_pt") or default_pt))
            dl.font.bold = el.get("data_label_bold", False)
            dl.font.name = font_name
            if stacked:
                dl.font.color.rgb = RGBColor(255, 255, 255)
            if has_bars:
                try:
                    dl.position = XL_LABEL_POSITION.CENTER if stacked else XL_LABEL_POSITION.OUTSIDE_END
                except Exception:
                    pass

    # Style series colors and optional per-point point_colors (emits <c:dPt>)
    top_point_colors = el.get("point_colors") if isinstance(el.get("point_colors"), list) else None
    for s_idx, ser_spec in enumerate(el.get("series", [])):
        if s_idx >= len(chart.series):
            continue
        ser_obj = chart.series[s_idx]
        if ser_spec.get("color"):
            ser_rgb = _hex_to_rgb(ser_spec["color"])
            if raw_type == "line":
                ser_obj.format.line.color.rgb = ser_rgb
                ser_obj.format.line.width = Pt(2.25)
                marker = ser_obj.marker.format
                marker.fill.solid()
                marker.fill.fore_color.rgb = ser_rgb
                marker.line.color.rgb = ser_rgb
            else:
                ser_obj.format.fill.solid()
                ser_obj.format.fill.fore_color.rgb = ser_rgb
        pt_colors = ser_spec.get("point_colors") if isinstance(ser_spec.get("point_colors"), list) else (top_point_colors if s_idx == 0 else None)
        if pt_colors:
            if plot is not None:
                try:
                    plot.vary_by_categories = False
                except Exception:
                    pass
            for pt_idx, pt_hex in enumerate(pt_colors):
                if pt_hex and pt_idx < len(ser_obj.points):
                    pt = ser_obj.points[pt_idx]
                    pt.format.fill.solid()
                    pt.format.fill.fore_color.rgb = _hex_to_rgb(str(pt_hex))

    # Style axes (respecting optional gridlines and value_axis booleans, defaulting to True)
    show_gridlines = el.get("gridlines", True)
    show_value_axis = el.get("value_axis", True)
    if raw_type not in ("pie", "doughnut"):
        for ax in (chart.category_axis, chart.value_axis):
            ax.tick_labels.font.color.rgb = text_rgb
            ax.tick_labels.font.size = Pt(10)
            ax.tick_labels.font.name = font_name
            ax.major_tick_mark = XL_TICK_MARK.NONE
        baseline = chart.category_axis.format.line
        baseline.color.rgb = _hex_to_rgb(axis_hex)
        baseline.width = Pt(0.75)
        ax = chart.value_axis
        if raw_type in ("bar", "bar_stacked"):
            # Horizontal charts otherwise display category zero at the bottom.
            # Reverse the display axis only, preserving the workbook and cache order.
            chart.category_axis.reverse_order = True
            ax._element.find(qn("c:crosses")).set("val", "max")
        ax.has_major_gridlines = bool(show_gridlines)
        if show_gridlines:
            from block_graph import _luminance

            grid_rgb = _hex_to_rgb(el.get("gridline_color") or "#DCE3EC")
            # The legacy gray is conspicuous even slightly below the luminance cutoff.
            dim = not is_light_slide and (str(grid_rgb) == "595B5B" or _luminance(f"#{grid_rgb}") > .12)
            ax.major_gridlines.format.line.color.rgb = _hex_to_rgb("#334155") if dim else grid_rgb
            if dim:
                color = ax._element.find("c:majorGridlines/c:spPr/a:ln/a:solidFill/a:srgbClr",
                                         {"c": C, "a": A})
                etree.SubElement(color, f"{{{A}}}alpha", val="35000")
        ax.visible = bool(show_value_axis)
        if not show_value_axis:
            ax.tick_label_position = XL_TICK_LABEL_POSITION.NONE
            ax.format.line.fill.background()
            # Keep the deletion flag explicit for desktop PowerPoint.
            ax._element.get_or_add_delete_().set("val", "1")

    if stacked and el.get("data_labels") is True:
        # Desktop PowerPoint may override plot-level label colors with its theme.
        from block_graph import _luminance
        from html_fact_inject import stacked_label_offsets

        bars = chart._chartSpace.find(".//" + qn("c:barChart"))
        shifts = stacked_label_offsets(el) if raw_type == "bar_stacked" else []
        for spec, node in zip(series, bars.findall(qn("c:ser"))):
            labels = deepcopy(bars.find(qn("c:dLbls")))
            color = _hex_to_rgb(spec.get("color") or "#2563EB")
            ink = "FFFFFF" if _luminance(f"#{color}") < .18 else "101828"
            labels.find(".//" + qn("a:srgbClr")).set("val", ink)
            if shifts and spec is series[-1]:
                _offset_stack_labels(labels, el["bar_plot"], shifts, text_rgb)
            node.find(qn("c:cat")).addprevious(labels)

    if el.get("line_plot"):
        layout = el["line_plot"]
        chart.value_axis.minimum_scale = 0
        chart.value_axis.maximum_scale = layout["maximum"]
        chart.value_axis.major_unit = layout["maximum"] / layout["intervals"]
        _pin_inner_plot(chart, layout, el.get("legend"))
    if raw_type == "combo_column_line":
        _split_combo(chart, el)
    elif has_bars and (el.get("target_line") or el.get("bar_plot")):
        _position_bar_plot(slide, gf, el, raw_type)

    _apply_chart_label_layout(chart, el, raw_type)

    # Bind East-Asian typeface on chart text runs/defaults so CJK matches HTML Microsoft YaHei
    for rpr_el in chart._chartSpace.iter(f"{{{A}}}rPr", f"{{{A}}}defRPr"):
        if rpr_el.find(f"{{{A}}}ea") is None:
            ea_el = etree.Element(f"{{{A}}}ea", typeface=font_name)
            rpr_el.insert(rpr_insert_index(rpr_el, f"{{{A}}}ea"), ea_el)
    _sanitize_chart_axis_ids(chart._chartSpace)


from edit_events import ANCHOR_EXT_URI, attach_edit_map


def build_pptx(
    scene_path: str | Path,
    output_pptx: str | Path,
    track: str = "b2",
    fonts_cfg: dict[str, Any] | None = None,
    base_pptx: str | Path | None = None,
    layout_name: str | None = None,
    layout_idx: int | None = None,
    override_master_bg: bool = False,
    manifest_path: str | Path | None = None,
    force_overwrite: bool = False,
    edit_map_path: str | Path | None = None,
) -> dict[str, Any]:
    scene_file = Path(scene_path)
    work_dir = scene_file.parent
    out_file = Path(output_pptx)
    _check_manual_edit_lock(
        out_file,
        work_dir,
        Path(manifest_path) if manifest_path else None,
        force_overwrite=force_overwrite,
    )

    global _CUR_EMU_PER_PX_X, _CUR_EMU_PER_PX_Y, _CUR_PT_SCALE
    scene = json.loads(scene_file.read_text(encoding="utf-8"))
    cfg = fonts_cfg or DEFAULT_FONTS_CFG
    vw = float((scene.get("viewport") or {}).get("width", 1280))
    vh = float((scene.get("viewport") or {}).get("height", 720))

    using_template = base_pptx is not None
    if using_template:
        bp = Path(base_pptx)
        if not bp.is_file():
            raise FileNotFoundError(f"base template PPTX not found: {bp}")
        prs = Presentation(str(bp))
        tpl_ratio = float(prs.slide_width) / max(1.0, float(prs.slide_height))
        src_ratio = vw / max(1.0, vh)
        if abs(tpl_ratio - src_ratio) > 0.08:
            raise ValueError(
                f"base template aspect ratio ({tpl_ratio:.3f}) mismatches HTML scene aspect ratio ({src_ratio:.3f}); "
                f"author HTML at matching aspect ratio or use a 16:9 template"
            )
        _clear_template_slides(prs)
        target_layout = _select_slide_layout(prs, layout_name=layout_name, layout_idx=layout_idx)
        scheme_map = _read_theme_color_map(prs)
        if fonts_cfg is not None:
            _configure_theme_fonts(prs, cfg)
    else:
        prs = Presentation()
        # Explicit 16:9 widescreen (12192000 x 6858000 EMU) + screen16x9 attribute
        prs.slide_width = Emu(12192000)
        prs.slide_height = Emu(6858000)
        sld_sz = prs._element.find(f"{{{P}}}sldSz")
        if sld_sz is not None:
            sld_sz.set("type", "screen16x9")
        _configure_theme_fonts(prs, cfg)
        target_layout = prs.slide_layouts[6]  # Blank layout
        scheme_map = None

    _CUR_EMU_PER_PX_X = float(prs.slide_width) / vw
    _CUR_EMU_PER_PX_Y = float(prs.slide_height) / vh
    _CUR_PT_SCALE = _CUR_EMU_PER_PX_X / float(EMU_PER_PX)

    # Clean document metadata (avoid python-pptx 2013 template residue)
    prs.core_properties.author = f"MemoPPT {KIT_VERSION}"
    prs.core_properties.last_modified_by = prs.core_properties.author
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    prs.core_properties.created = now
    prs.core_properties.modified = now
    prs.core_properties.comments = f"Generated via track={track}" + (f" base={Path(base_pptx).name}" if using_template else "")

    media_cache: dict[str, Any] = {}

    emitted_shapes = 0
    emitted_images = 0
    emitted_tables = 0
    emitted_charts = 0

    for slide_spec in scene.get("slides", []):
        slide = prs.slides.add_slide(target_layout)
        if using_template:
            _strip_empty_content_placeholders(slide)
        if slide_spec.get("speaker_notes"):
            slide.notes_slide.notes_text_frame.text = str(slide_spec["speaker_notes"])

        if track == "a":
            ref_img = work_dir / slide_spec["ref_image"]
            pic = slide.shapes.add_picture(str(ref_img), Emu(0), Emu(0), prs.slide_width, prs.slide_height)
            pic.name = f"s{slide_spec['page']:02d}/raster"
            emitted_shapes += 1
            continue

        # Track B2: write baked atmosphere JPEG into p:bg unless preserving corporate master background
        if (not using_template) or override_master_bg:
            bg_path = work_dir / slide_spec["background"]["path"]
            _set_slide_background_image(slide, bg_path, media_cache)

        for el in slide_spec.get("elements", []):
            kind = el["kind"]

            if kind == "shape":
                bbox = el["bbox"]
                bs = el.get("box_style") or {}
                shp = slide.shapes.add_shape(
                    MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE,
                    Emu(_px_to_emu(bbox["x"])),
                    Emu(_px_to_emu(bbox["y"])),
                    Emu(_px_to_emu(max(1.0, bbox["w"]))),
                    Emu(_px_to_emu(max(1.0, bbox["h"]))),
                )
                shp.name = el["id"]
                sp_pr = shp._element.spPr
                _set_round_rect_radius(sp_pr, float(bs.get("radius_px", 0)), bbox["w"], bbox["h"])
                if bs.get("gradient"):
                    _set_linear_gradient(sp_pr, bs["gradient"])
                elif bs.get("fill"):
                    _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)), scheme_map=scheme_map)
                else:
                    shp.fill.background()
                _set_border(sp_pr, bs.get("border"), scheme_map=scheme_map)
                _set_outer_shadow(sp_pr, bs.get("shadow"))
                emitted_shapes += 1

            elif kind == "image":
                _emit_image(slide, el, work_dir)
                emitted_images += 1

            elif kind == "text":
                x, y, w, h = _adjusted_text_bbox(el)
                tb = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
                tb.name = el["id"]
                _populate_text_frame(tb.text_frame, el, cfg)
                emitted_shapes += 1

            elif kind == "card":
                bbox = el["bbox"]
                bs = el.get("box_style") or {}
                children = el.get("children") or []
                child_shapes = el.get("child_shapes") or []
                baked_panel = bool(el.get("baked_panel"))
                panel_image = el.get("panel_image")

                # Case A: Native card with a single text block and NO child decorative shapes -> text inside card txBody!
                if not baked_panel and len(children) == 1 and not child_shapes:
                    child = children[0]
                    shp = slide.shapes.add_shape(
                        MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE,
                        Emu(_px_to_emu(bbox["x"])),
                        Emu(_px_to_emu(bbox["y"])),
                        Emu(_px_to_emu(bbox["w"])),
                        Emu(_px_to_emu(bbox["h"])),
                    )
                    shp.name = el["id"]
                    sp_pr = shp._element.spPr
                    _set_round_rect_radius(sp_pr, float(bs.get("radius_px", 0)), bbox["w"], bbox["h"])
                    if bs.get("gradient"):
                        _set_linear_gradient(sp_pr, bs["gradient"])
                    elif bs.get("fill"):
                        _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)), scheme_map=scheme_map)
                    else:
                        shp.fill.background()
                    _set_border(sp_pr, bs.get("border"), scheme_map=scheme_map)
                    _set_outer_shadow(sp_pr, bs.get("shadow"))
                    radius_px = float(bs.get("radius_px", 0))
                    # Compensate for DrawingML roundRect preset text-rect inset (~0.2929 * radius)
                    rr_inset = min(radius_px, min(bbox["w"], bbox["h"]) * 0.5) * 0.2929 if radius_px > 0.5 else 0.0
                    same_box = (
                        abs(child["bbox"]["x"] - bbox["x"]) < 0.5
                        and abs(child["bbox"]["w"] - bbox["w"]) < 0.5
                    )
                    if same_box and (child.get("text_style") or {}).get("padding"):
                        cp = child["text_style"]["padding"]
                        pad = {
                            "left": max(0.0, float(cp.get("left", 0.0)) - rr_inset),
                            "top": max(0.0, float(cp.get("top", 0.0)) - rr_inset),
                            "right": max(0.0, float(cp.get("right", 0.0)) - rr_inset),
                            "bottom": max(0.0, float(cp.get("bottom", 0.0)) - rr_inset),
                        }
                    else:
                        pad = {
                            "left": max(0.0, (child["bbox"]["x"] - bbox["x"]) - rr_inset),
                            "top": max(0.0, (child["bbox"]["y"] - bbox["y"]) - rr_inset),
                            "right": max(0.0, ((bbox["x"] + bbox["w"]) - (child["bbox"]["x"] + child["bbox"]["w"])) - rr_inset),
                            "bottom": max(0.0, ((bbox["y"] + bbox["h"]) - (child["bbox"]["y"] + child["bbox"]["h"])) - rr_inset),
                        }
                    _populate_text_frame(shp.text_frame, child, cfg, insets_px=pad, vertical_center=True, preserve_shape_size=True)
                    emitted_shapes += 1
                    continue

                # Case B: Multi-text native card OR glassmorphism card with movable localized panel PNG
                group_members: list[Any] = []
                has_card_surface = bool(bs.get("fill") or bs.get("gradient") or bs.get("border") or bs.get("shadow"))
                if not baked_panel and has_card_surface:
                    card_shp = slide.shapes.add_shape(
                        MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE,
                        Emu(_px_to_emu(bbox["x"])),
                        Emu(_px_to_emu(bbox["y"])),
                        Emu(_px_to_emu(bbox["w"])),
                        Emu(_px_to_emu(bbox["h"])),
                    )
                    card_shp.name = f"{el['id']}/bg"
                    sp_pr = card_shp._element.spPr
                    _set_round_rect_radius(sp_pr, float(bs.get("radius_px", 0)), bbox["w"], bbox["h"])
                    if bs.get("gradient"):
                        _set_linear_gradient(sp_pr, bs["gradient"])
                    elif bs.get("fill"):
                        _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)), scheme_map=scheme_map)
                    else:
                        card_shp.fill.background()
                    _set_border(sp_pr, bs.get("border"), scheme_map=scheme_map)
                    _set_outer_shadow(sp_pr, bs.get("shadow"))
                    group_members.append(card_shp)
                    emitted_shapes += 1
                elif panel_image:
                    # Movable localized glass panel PNG grouped with native text (rounded + shadow preserved!)
                    panel_pic = slide.shapes.add_picture(
                        str(work_dir / panel_image),
                        Emu(_px_to_emu(bbox["x"])),
                        Emu(_px_to_emu_y(bbox["y"])),
                        Emu(_px_to_emu(bbox["w"])),
                        Emu(_px_to_emu_y(bbox["h"])),
                    )
                    panel_pic.name = f"{el['id']}/panel"
                    p_sp_pr = panel_pic._element.spPr
                    if bs.get("radius_px", 0) > 0.5:
                        _set_round_rect_radius(p_sp_pr, float(bs["radius_px"]), bbox["w"], bbox["h"])
                    _set_outer_shadow(p_sp_pr, bs.get("shadow"))
                    group_members.append(panel_pic)
                    emitted_shapes += 1

                # Emit native decorative shapes inside card (progress bars, accent pills, color badges)
                for cs_el in child_shapes:
                    cbb = cs_el["bbox"]
                    cbs = cs_el.get("box_style") or {}
                    cshp = slide.shapes.add_shape(
                        MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE,
                        Emu(_px_to_emu(cbb["x"])),
                        Emu(_px_to_emu_y(cbb["y"])),
                        Emu(_px_to_emu(max(1.0, cbb["w"]))),
                        Emu(_px_to_emu_y(max(1.0, cbb["h"]))),
                    )
                    cshp.name = cs_el["id"]
                    csp_pr = cshp._element.spPr
                    _set_round_rect_radius(csp_pr, float(cbs.get("radius_px", 0)), cbb["w"], cbb["h"])
                    if cbs.get("gradient"):
                        _set_linear_gradient(csp_pr, cbs["gradient"])
                    elif cbs.get("fill"):
                        _set_fill_alpha(csp_pr, cbs["fill"]["hex"], float(cbs["fill"].get("alpha", 1.0)) * float(cbs.get("opacity", 1.0)), scheme_map=scheme_map)
                    else:
                        cshp.fill.background()
                    _set_border(csp_pr, cbs.get("border"), scheme_map=scheme_map)
                    _set_outer_shadow(csp_pr, cbs.get("shadow"))
                    group_members.append(cshp)
                    emitted_shapes += 1

                for ch in children:
                    x, y, w, h = _adjusted_text_bbox(ch)
                    tb = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
                    tb.name = ch["id"]
                    _populate_text_frame(tb.text_frame, ch, cfg)
                    group_members.append(tb)
                    emitted_shapes += 1

                if len(group_members) >= 2:
                    _group_shapes(slide, group_members, el["id"])

            elif kind == "table":
                _emit_table(slide, el, cfg)
                emitted_tables += 1

            elif kind == "chart":
                _emit_chart(slide, el, cfg, scheme_map=scheme_map)
                emitted_charts += 1

            elif kind == "diagram" and el.get("image_path"):
                bbox = el["bbox"]
                pic = slide.shapes.add_picture(
                    str(work_dir / el["image_path"]),
                    Emu(_px_to_emu(bbox["x"])),
                    Emu(_px_to_emu(bbox["y"])),
                    Emu(_px_to_emu(bbox["w"])),
                    Emu(_px_to_emu(bbox["h"])),
                )
                pic.name = el["id"]
                emitted_shapes += 1

    out_file.parent.mkdir(parents=True, exist_ok=True)
    mapping = attach_edit_map(prs, scene, requested=edit_map_path is not None)
    destination = Path(edit_map_path) if edit_map_path else out_file.with_suffix(".edit_map.json")
    if mapping and destination.resolve() in (out_file.resolve(), scene_file.resolve()):
        raise ValueError("edit map must have its own destination")
    prs.save(str(out_file))
    if mapping:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    return make_report(
        "scene_to_pptx",
        "passed",
        metrics={
            "track": track,
            "output": out_file.name,
            "size_kb": round(out_file.stat().st_size / 1024.0, 1),
            "slides": len(scene.get("slides", [])),
            "shapes": emitted_shapes,
            "images": emitted_images,
            "tables": emitted_tables,
            "charts": emitted_charts,
            "base_template": Path(base_pptx).name if using_template else None,
            "layout_used": target_layout.name,
            "master_bg_preserved": bool(using_template and not override_master_bg),
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", help="Path to scene.json")
    ap.add_argument("-o", "--output", required=True, help="Output .pptx path")
    ap.add_argument("--track", choices=("a", "b2"), default="b2", help="Track A (raster) or B2 (hybrid native)")
    ap.add_argument("--fonts", help="Optional fonts.json config")
    ap.add_argument("--base-pptx", help="Optional corporate template .pptx to inherit slide master/logo/theme")
    ap.add_argument("--layout-name", help="Layout name to select from --base-pptx")
    ap.add_argument("--layout-idx", type=int, help="0-based layout index to select from --base-pptx")
    ap.add_argument("--override-master-bg", action="store_true", help="Write baked HTML p:bg even when using --base-pptx")
    ap.add_argument("--manifest", help="Optional manifest.json path for manual-edit overwrite protection")
    ap.add_argument("--force-overwrite", action="store_true", help="Allow overwriting a PPTX modified outside the pipeline")
    ap.add_argument("--report", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        fonts_cfg = json.loads(Path(args.fonts).read_text(encoding="utf-8")) if args.fonts else None
        report = build_pptx(
            args.scene,
            args.output,
            track=args.track,
            fonts_cfg=fonts_cfg,
            base_pptx=args.base_pptx,
            layout_name=args.layout_name,
            layout_idx=args.layout_idx,
            override_master_bg=args.override_master_bg,
            manifest_path=args.manifest,
            force_overwrite=args.force_overwrite,
        )
    except ManualEditOverwriteError as exc:
        report = make_report("scene_to_pptx", "failed", problems=[str(exc)])
        if args.report:
            write_json(args.report, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_FAILED)
    except Exception as exc:
        report = make_report("scene_to_pptx", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(EXIT_PASSED)


if __name__ == "__main__":
    main()
