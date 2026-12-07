#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Programmatic adversarial PPTX fixture builders for agent-to-ppt-kit v2 tests."""
from __future__ import annotations

import zipfile
from pathlib import Path
from PIL import Image
from pptx import Presentation
from pptx.util import Emu, Pt


def make_raster_pptx(path: Path, tmp_dir: Path) -> Path:
    """Create a minimal 1-slide raster-only PPTX (1 full-bleed PNG, 0 text)."""
    img_path = tmp_dir / "_fixture_raster.png"
    Image.new("RGB", (128, 72), (12, 24, 42)).save(img_path, format="PNG")
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_picture(str(img_path), Emu(0), Emu(0), Emu(12192000), Emu(6858000))
    prs.save(str(path))
    return path


def make_base_pptx(path: Path, texts: list[str] | None = None) -> Path:
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for idx, txt in enumerate(texts or ["Hello World"]):
        tb = slide.shapes.add_textbox(Emu(914400), Emu(457200 + idx * 600000), Emu(8000000), Emu(500000))
        tb.name = f"Box {idx + 1}"
        p = tb.text_frame.paragraphs[0]
        r = p.add_run()
        r.text = txt
        r.font.size = Pt(20)
    prs.save(str(path))
    return path


def rewrite_pptx_member(src: Path, dst: Path, replacements: dict[str, bytes | None]) -> Path:
    """Copy PPTX replacing or deleting (value=None) specific archive members."""
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.filename in replacements:
                val = replacements[info.filename]
                if val is not None:
                    zout.writestr(info, val)
            else:
                zout.writestr(info, zin.read(info.filename))
    return dst


def make_blank_slide_pptx(src: Path, dst: Path) -> Path:
    blank = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr/></p:spTree></p:cSld></p:sld>'
    ).encode("utf-8")
    return rewrite_pptx_member(src, dst, {"ppt/slides/slide1.xml": blank})


def make_rtl_and_table_and_bare_run_pptx(src: Path, dst: Path) -> Path:
    slide_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        # Shape 2: has <a:rtl/> with no <a:ea/>
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="RtlBox"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="914400" y="914400"/><a:ext cx="3000000" cy="500000"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>'
        '<a:rPr lang="zh-CN" sz="1800"><a:latin typeface="Arial"/><a:rtl val="0"/></a:rPr>'
        '<a:t>带RTL属性的中文</a:t></a:r></a:p></p:txBody></p:sp>'
        # Shape 3: bare <a:r> without <a:rPr>
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="BareRun"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="914400" y="1800000"/><a:ext cx="3000000" cy="500000"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>无rPr中文</a:t></a:r></a:p></p:txBody></p:sp>'
        # Shape 4: native table cell
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="DataTable"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
        '<p:xfrm><a:off x="914400" y="2800000"/><a:ext cx="4000000" cy="800000"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        '<a:tbl><a:tblGrid><a:gridCol w="4000000"/></a:tblGrid>'
        '<a:tr h="500000"><a:tc><a:txBody><a:bodyPr/><a:lstStyle/>'
        '<a:p><a:r><a:rPr lang="zh-CN" sz="1400"/><a:t>表格单元格中文</a:t></a:r></a:p>'
        '</a:txBody></a:tc></a:tr></a:tbl>'
        '</a:graphicData></a:graphic></p:graphicFrame>'
        '</p:spTree></p:cSld></p:sld>'
    ).encode("utf-8")
    return rewrite_pptx_member(src, dst, {"ppt/slides/slide1.xml": slide_xml})


def make_dup_id_and_tiny_mixed_sz_pptx(src: Path, dst: Path) -> Path:
    slide_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        # Duplicate id="2" AND 60pt + 8pt in a 4pt-tall box (50800 EMU < 25% of 60pt=190500 EMU)
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="TinyMixed"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="100000" y="100000"/><a:ext cx="2000000" cy="50800"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p>'
        '<a:r><a:rPr sz="6000"/><a:t>超大标题</a:t></a:r>'
        '<a:r><a:rPr sz="800"/><a:t>注</a:t></a:r>'
        '</a:p></p:txBody></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="DupIdShape"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="100000" y="900000"/><a:ext cx="2000000" cy="500000"/></a:xfrm></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr sz="1600"/><a:t>重复ID</a:t></a:r></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld></p:sld>'
    ).encode("utf-8")
    return rewrite_pptx_member(src, dst, {"ppt/slides/slide1.xml": slide_xml})
