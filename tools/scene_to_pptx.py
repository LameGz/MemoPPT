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
import json
import sys
from pathlib import Path
from typing import Any

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    A,
    EXIT_ERROR,
    EXIT_PASSED,
    P,
    R,
    make_report,
    rpr_insert_index,
    write_json,
)

PX_TO_PT = 0.75
EMU_PER_PT = 12700
EMU_PER_PX = int(round(PX_TO_PT * EMU_PER_PT))  # 9525 EMU per CSS px on 1280x720 -> 13.333x7.5in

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
    return int(round(px * EMU_PER_PX))


def _css_align_to_pp(align: str) -> PP_ALIGN:
    a = (align or "left").lower()
    if a == "center":
        return PP_ALIGN.CENTER
    if a == "right":
        return PP_ALIGN.RIGHT
    return PP_ALIGN.LEFT


def _set_fill_alpha(fill_elem: etree._Element, hex_color: str, alpha: float) -> None:
    """Set a:solidFill with optional a:alpha (0..100000)."""
    for child in list(fill_elem):
        if child.tag in (
            f"{{{A}}}noFill",
            f"{{{A}}}solidFill",
            f"{{{A}}}gradFill",
            f"{{{A}}}blipFill",
        ):
            fill_elem.remove(child)
    sf = etree.Element(f"{{{A}}}solidFill")
    clr = etree.SubElement(sf, f"{{{A}}}srgbClr", val=hex_color.lstrip("#").upper())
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


def _set_border(sp_pr: etree._Element, border: dict[str, Any] | None) -> None:
    for child in list(sp_pr):
        if child.tag == f"{{{A}}}ln":
            sp_pr.remove(child)
    ln = etree.SubElement(sp_pr, f"{{{A}}}ln")
    if not border or float(border.get("width_px", 0)) <= 0:
        etree.SubElement(ln, f"{{{A}}}noFill")
        return
    ln.set("w", str(_px_to_emu(float(border["width_px"]))))
    sf = etree.SubElement(ln, f"{{{A}}}solidFill")
    clr = etree.SubElement(sf, f"{{{A}}}srgbClr", val=str(border.get("color", "#FFFFFF")).lstrip("#").upper())
    alpha = float(border.get("alpha", 1.0))
    if alpha < 0.999:
        etree.SubElement(clr, f"{{{A}}}alpha", val=str(int(round(max(0.0, min(1.0, alpha)) * 100000))))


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


def _populate_text_frame(
    tf: Any,
    text_el: dict[str, Any],
    fonts_cfg: dict[str, Any],
    insets_px: dict[str, float] | None = None,
    vertical_center: bool = False,
) -> None:
    """Populate a python-pptx text_frame according to docs/drawingml-rules.md."""
    ts = text_el["text_style"]
    role = text_el.get("role", "body")
    text = text_el.get("text", "")
    lines = text_el.get("lines") or [text]
    line_count = int(text_el.get("line_count", len(lines)))

    # Rule: wrap="none" + spAutoFit ONLY for single-line label/kpi <= 24 chars
    use_nowrap = role in ("label", "kpi") and line_count == 1 and len(text) <= 24
    tf.word_wrap = not use_nowrap
    tf.auto_size = MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT if use_nowrap else MSO_AUTO_SIZE.NONE

    pad = insets_px or {"top": 0, "right": 0, "bottom": 0, "left": 0}
    tf.margin_left = Emu(_px_to_emu(pad.get("left", 0)))
    tf.margin_right = Emu(_px_to_emu(pad.get("right", 0)))
    tf.margin_top = Emu(_px_to_emu(pad.get("top", 0)))
    tf.margin_bottom = Emu(_px_to_emu(pad.get("bottom", 0)))
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE if vertical_center else MSO_ANCHOR.TOP

    body_pr = tf._txBody.find(f"{{{A}}}bodyPr")
    if body_pr is not None:
        body_pr.set("wrap", "none" if use_nowrap else "square")
        # Never allow normAutofit
        norm = body_pr.find(f"{{{A}}}normAutofit")
        if norm is not None:
            body_pr.remove(norm)

    font_size_pt = max(6.0, float(ts.get("font_size_px", 16.0)) * PX_TO_PT)
    weight = int(ts.get("font_weight", 400))
    ls_px = float(ts.get("letter_spacing_px", 0.0))
    lh_px = float(ts.get("line_height_px", 0.0))
    color_hex = ts.get("color", "#FFFFFF")
    alpha = float(ts.get("alpha", 1.0))
    align = _css_align_to_pp(ts.get("align", "left"))

    # Use explicit paragraphs or <a:br/> for multi-line headings
    for p_idx, line in enumerate(lines):
        p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        if lh_px > 0 and line_count > 1:
            p.line_spacing = Pt(round(lh_px * PX_TO_PT, 2))
        run = p.add_run()
        run.text = line
        run.font.size = Pt(round(font_size_pt, 2))
        run.font.bold = weight >= 600
        run.font.italic = bool(ts.get("italic", False))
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

    return _px_to_emu(new_x), _px_to_emu(y_px), _px_to_emu(new_w), _px_to_emu(max(h_px, 12.0))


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

            ts = cell_spec.get("text_style") or {}
            tf = cell.text_frame
            tf.word_wrap = True
            tf.margin_left = Emu(_px_to_emu(ts.get("padding", {}).get("left", 10)))
            tf.margin_right = Emu(_px_to_emu(ts.get("padding", {}).get("right", 10)))
            tf.margin_top = Emu(_px_to_emu(ts.get("padding", {}).get("top", 6)))
            tf.margin_bottom = Emu(_px_to_emu(ts.get("padding", {}).get("bottom", 6)))

            p = tf.paragraphs[0]
            p.alignment = _css_align_to_pp(ts.get("align", "left"))
            run = p.add_run()
            run.text = cell_spec.get("text", "")
            run.font.size = Pt(round(max(8.0, float(ts.get("font_size_px", 14.0)) * PX_TO_PT), 2))
            run.font.bold = bool(cell_spec.get("is_header")) or int(ts.get("font_weight", 400)) >= 600
            run.font.color.rgb = _hex_to_rgb(ts.get("color", "#FFFFFF"))
            rpr = run._r.get_or_add_rPr()
            rpr.set("lang", "zh-CN")
            _set_run_font_slots(rpr, "body", int(ts.get("font_weight", 400)), fonts_cfg)


def _emit_chart(slide: Any, el: dict[str, Any], fonts_cfg: dict[str, Any]) -> None:
    chart_type_map = {
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
    }
    xl_type = chart_type_map.get(str(el.get("chart_type", "column")).lower(), XL_CHART_TYPE.COLUMN_CLUSTERED)
    chart_data = CategoryChartData()
    chart_data.categories = el.get("categories", [])
    for ser in el.get("series", []):
        chart_data.add_series(str(ser.get("name", "Series")), ser.get("values", []))

    bbox = el["bbox"]
    gf = slide.shapes.add_chart(
        xl_type,
        Emu(_px_to_emu(bbox["x"])),
        Emu(_px_to_emu(bbox["y"])),
        Emu(_px_to_emu(bbox["w"])),
        Emu(_px_to_emu(bbox["h"])),
        chart_data,
    )
    gf.name = el["id"]
    chart = gf.chart
    text_rgb = _hex_to_rgb((el.get("style") or {}).get("text_color", "#E8EEF5"))
    font_name = (fonts_cfg.get("minor") or {}).get("ea", "Microsoft YaHei")

    if el.get("title"):
        chart.has_title = True
        chart.chart_title.text_frame.text = str(el["title"])
        for p in chart.chart_title.text_frame.paragraphs:
            for r in p.runs:
                r.font.color.rgb = text_rgb
                r.font.size = Pt(12)
                r.font.bold = True
                r.font.name = font_name
    else:
        chart.has_title = False

    chart.has_legend = len(el.get("series", [])) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.color.rgb = text_rgb
        chart.legend.font.size = Pt(10)
        chart.legend.font.name = font_name

    # Style series colors
    for s_idx, ser_spec in enumerate(el.get("series", [])):
        if s_idx < len(chart.series) and ser_spec.get("color"):
            ser_obj = chart.series[s_idx]
            ser_obj.format.fill.solid()
            ser_obj.format.fill.fore_color.rgb = _hex_to_rgb(ser_spec["color"])

    # Style axes for readability on dark themes
    for axis_attr in ("category_axis", "value_axis"):
        try:
            ax = getattr(chart, axis_attr)
            ax.tick_labels.font.color.rgb = text_rgb
            ax.tick_labels.font.size = Pt(10)
            ax.tick_labels.font.name = font_name
            if axis_attr == "value_axis":
                ax.has_major_gridlines = True
                ax.major_gridlines.format.line.color.rgb = RGBColor(0x2B, 0x3D, 0x57)
        except Exception:
            pass


def build_pptx(
    scene_path: str | Path,
    output_pptx: str | Path,
    track: str = "b2",
    fonts_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scene_file = Path(scene_path)
    work_dir = scene_file.parent
    scene = json.loads(scene_file.read_text(encoding="utf-8"))
    cfg = fonts_cfg or DEFAULT_FONTS_CFG

    prs = Presentation()
    # Explicit 16:9 widescreen (12192000 x 6858000 EMU) + screen16x9 attribute
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    sld_sz = prs._element.find(f"{{{P}}}sldSz")
    if sld_sz is not None:
        sld_sz.set("type", "screen16x9")

    # Clean document metadata (avoid python-pptx 2013 template residue)
    prs.core_properties.author = "agent-to-ppt-kit v2"
    prs.core_properties.last_modified_by = "agent-to-ppt-kit v2"
    prs.core_properties.comments = f"Generated via track={track}"

    _configure_theme_fonts(prs, cfg)
    blank_layout = prs.slide_layouts[6]  # Blank layout
    media_cache: dict[str, Any] = {}

    emitted_shapes = 0
    emitted_tables = 0
    emitted_charts = 0

    for slide_spec in scene.get("slides", []):
        slide = prs.slides.add_slide(blank_layout)

        if track == "a":
            ref_img = work_dir / slide_spec["ref_image"]
            pic = slide.shapes.add_picture(str(ref_img), Emu(0), Emu(0), Emu(12192000), Emu(6858000))
            pic.name = f"s{slide_spec['page']:02d}/raster"
            emitted_shapes += 1
            continue

        # Track B2: baked atmosphere JPEG as non-draggable slide background (deduplicated)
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
                    _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)))
                else:
                    shp.fill.background()
                _set_border(sp_pr, bs.get("border"))
                emitted_shapes += 1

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
                baked_panel = bool(el.get("baked_panel"))

                # Case A: Native card with a single text block -> put text directly in card's txBody!
                if not baked_panel and len(children) == 1:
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
                        _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)))
                    else:
                        shp.fill.background()
                    _set_border(sp_pr, bs.get("border"))
                    pad = {
                        "left": max(0.0, child["bbox"]["x"] - bbox["x"]),
                        "top": max(0.0, child["bbox"]["y"] - bbox["y"]),
                        "right": max(0.0, (bbox["x"] + bbox["w"]) - (child["bbox"]["x"] + child["bbox"]["w"])),
                        "bottom": max(0.0, (bbox["y"] + bbox["h"]) - (child["bbox"]["y"] + child["bbox"]["h"])),
                    }
                    _populate_text_frame(shp.text_frame, child, cfg, insets_px=pad, vertical_center=True)
                    emitted_shapes += 1
                    continue

                # Case B: Multi-text native card (or glassmorphism baked panel with native text overlay)
                group_members: list[Any] = []
                if not baked_panel:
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
                        _set_fill_alpha(sp_pr, bs["fill"]["hex"], float(bs["fill"].get("alpha", 1.0)) * float(bs.get("opacity", 1.0)))
                    else:
                        card_shp.fill.background()
                    _set_border(sp_pr, bs.get("border"))
                    group_members.append(card_shp)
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
                _emit_chart(slide, el, cfg)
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

    out_file = Path(output_pptx)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_file))

    return make_report(
        "scene_to_pptx",
        "passed",
        metrics={
            "track": track,
            "output": str(out_file),
            "size_kb": round(out_file.stat().st_size / 1024.0, 1),
            "slides": len(scene.get("slides", [])),
            "shapes": emitted_shapes,
            "tables": emitted_tables,
            "charts": emitted_charts,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", help="Path to scene.json")
    ap.add_argument("-o", "--output", required=True, help="Output .pptx path")
    ap.add_argument("--track", choices=("a", "b2"), default="b2", help="Track A (raster) or B2 (hybrid native)")
    ap.add_argument("--fonts", help="Optional fonts.json config")
    ap.add_argument("--report", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        fonts_cfg = json.loads(Path(args.fonts).read_text(encoding="utf-8")) if args.fonts else None
        report = build_pptx(args.scene, args.output, track=args.track, fonts_cfg=fonts_cfg)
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
