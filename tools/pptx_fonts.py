#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PPTX theme and per-shape East Asian / Latin font manager (requires lxml).

Why lxml is required:
  Python's stdlib xml.etree.ElementTree strips namespace prefixes only
  referenced inside mc:Ignorable="p14 ...", causing PowerPoint repair prompts.
  All XML-mutating tools in agent-to-ppt-kit v2 use lxml.

Capabilities:
  --theme fonts.json   Update ppt/theme/theme1.xml majorFont & minorFont
                       (latin / ea / cs / Hans script slots).
  --map   map.json     Override fonts on specific slides/shapes (supports p:sp,
                       p:grpSp, a:tbl cells, a:lstStyle, defRPr, endParaRPr,
                       and creates missing a:rPr on bare a:r runs).
                       Validates 1 <= page <= N; inserts elements in strict
                       ECMA-376 CT_TextCharacterProperties XSD order.
  --sync-latin         Also set a:latin when applying --map (off by default to
                       respect DrawingML's intentional latin/ea split).
  -o OUT / --in-place  Writes to -o by default; refuses silent in-place overwrite
                       unless --in-place is explicitly specified.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    A,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    P,
    R,
    make_report,
    ordered_slides,
    rpr_insert_index,
    write_json,
)

try:
    from lxml import etree
except ImportError as exc:  # pragma: no cover
    print(
        json.dumps(
            make_report(
                "pptx_fonts",
                "error",
                problems=[f"lxml is required for XML writes: {exc}. Run: pip install lxml"],
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
    raise SystemExit(EXIT_ERROR)

NS = {"p": P, "a": A, "r": R}


def _set_or_insert_font_slot(rpr: etree._Element, slot_local: str, typeface: str) -> None:
    tag = f"{{{A}}}{slot_local}"
    el = rpr.find(tag)
    if el is None:
        el = etree.Element(tag)
        pos = rpr_insert_index(rpr, tag)
        rpr.insert(pos, el)
    el.set("typeface", typeface)


def _apply_theme_fonts(theme_bytes: bytes, theme_cfg: dict[str, Any]) -> tuple[bytes, int]:
    """Update majorFont and minorFont slots in theme1.xml."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(theme_bytes, parser)
    changes = 0

    for role_key, xml_tag in (("major", "majorFont"), ("minor", "minorFont")):
        cfg = theme_cfg.get(role_key)
        if not cfg:
            continue
        node = root.find(f".//{{{A}}}{xml_tag}")
        if node is None:
            continue

        latin = cfg.get("latin") or cfg.get("ea")
        ea = cfg.get("ea") or cfg.get("latin")
        cs = cfg.get("cs") or latin

        for slot, face in (("latin", latin), ("ea", ea), ("cs", cs)):
            if not face:
                continue
            el = node.find(f"{{{A}}}{slot}")
            if el is None:
                el = etree.SubElement(node, f"{{{A}}}{slot}")
            el.set("typeface", face)
            changes += 1

        if ea:
            hans = node.find(f"{{{A}}}font[@script='Hans']")
            if hans is None:
                hans = etree.SubElement(node, f"{{{A}}}font")
                hans.set("script", "Hans")
            hans.set("typeface", ea)
            changes += 1

    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True), changes


def _find_target_txbodies(slide: etree._Element, selector: str) -> list[etree._Element]:
    """Find txBody nodes across p:sp (including inside groups) and a:tbl cells."""
    if selector == "*":
        sp_bodies = slide.xpath(".//p:sp/p:txBody", namespaces=NS)
        tbl_bodies = slide.xpath(".//a:tbl//a:tc/a:txBody", namespaces=NS)
        return list(sp_bodies) + list(tbl_bodies)

    sp_bodies = slide.xpath(
        ".//p:sp[p:nvSpPr/p:cNvPr/@name=$name]/p:txBody",
        namespaces=NS,
        name=selector,
    )
    tbl_bodies = slide.xpath(
        ".//p:graphicFrame[p:nvGraphicFramePr/p:cNvPr/@name=$name]//a:tbl//a:tc/a:txBody",
        namespaces=NS,
        name=selector,
    )
    return list(sp_bodies) + list(tbl_bodies)


def _apply_font_to_txbody(
    body: etree._Element,
    ea_face: str,
    latin_face: str | None = None,
) -> int:
    """Apply font slots to every run (creating missing a:rPr) plus style defaults.

    Returns the count of actual text runs (<a:r>) modified.
    """
    runs_modified = 0

    # 1. Ensure every <a:r> has an <a:rPr> as its first child (before <a:t>)
    for run in body.findall(".//a:r", NS):
        rpr = run.find(f"{{{A}}}rPr")
        if rpr is None:
            rpr = etree.Element(f"{{{A}}}rPr")
            run.insert(0, rpr)
        _set_or_insert_font_slot(rpr, "ea", ea_face)
        if latin_face:
            _set_or_insert_font_slot(rpr, "latin", latin_face)
        runs_modified += 1

    # 2. Also update paragraph/list defaults so newly typed text inherits the font
    for tag in (f"{{{A}}}defRPr", f"{{{A}}}endParaRPr"):
        for props in body.iter(tag):
            _set_or_insert_font_slot(props, "ea", ea_face)
            if latin_face:
                _set_or_insert_font_slot(props, "latin", latin_face)

    return runs_modified


def apply_fonts(
    pptx_in: str | Path,
    pptx_out: str | Path,
    theme_cfg: dict[str, Any] | None = None,
    mapping: dict[str, dict[str, Any]] | None = None,
    sync_latin: bool = False,
) -> dict[str, Any]:
    src_path = Path(pptx_in)
    dst_path = Path(pptx_out)
    if not src_path.is_file():
        return make_report("pptx_fonts", "error", problems=[f"file not found: {src_path}"])

    total_runs = 0
    theme_slots_updated = 0
    slides_modified: list[int] = []
    replacements: dict[str, bytes] = {}
    tmp_path: Path | None = None

    try:
        with ZipFile(src_path, "r") as src:
            slides, order_errors = ordered_slides(src)
            if order_errors:
                return make_report("pptx_fonts", "failed", problems=order_errors)

            if theme_cfg:
                theme_part = "ppt/theme/theme1.xml"
                if theme_part not in src.namelist():
                    return make_report("pptx_fonts", "failed", problems=[f"missing {theme_part}"])
                new_theme, theme_slots_updated = _apply_theme_fonts(src.read(theme_part), theme_cfg)
                replacements[theme_part] = new_theme

            if mapping:
                parser = etree.XMLParser(resolve_entities=False, no_network=True)
                for page_s, sel_map in mapping.items():
                    try:
                        page = int(page_s)
                    except ValueError:
                        return make_report("pptx_fonts", "failed", problems=[f"invalid page key: {page_s!r}"])
                    if page < 1 or page > len(slides):
                        return make_report(
                            "pptx_fonts",
                            "failed",
                            problems=[f"page {page} out of valid range 1..{len(slides)}"],
                        )
                    part = slides[page - 1]
                    slide_xml = etree.fromstring(src.read(part), parser)
                    page_runs = 0
                    for selector, spec in sel_map.items():
                        if isinstance(spec, dict):
                            ea_face = spec.get("ea") or spec.get("family") or ""
                            latin_face = spec.get("latin") or (ea_face if sync_latin else None)
                        else:
                            ea_face = str(spec)
                            latin_face = ea_face if sync_latin else None
                        if not ea_face:
                            return make_report(
                                "pptx_fonts",
                                "failed",
                                problems=[f"empty font family for page {page} selector {selector!r}"],
                            )
                        bodies = _find_target_txbodies(slide_xml, selector)
                        if not bodies:
                            return make_report(
                                "pptx_fonts",
                                "failed",
                                problems=[f"page {page}: no matching shape/table for selector {selector!r}"],
                            )
                        for body in bodies:
                            page_runs += _apply_font_to_txbody(body, ea_face, latin_face)
                    total_runs += page_runs
                    slides_modified.append(page)
                    replacements[part] = etree.tostring(
                        slide_xml, encoding="UTF-8", xml_declaration=True, standalone=True
                    )

            dst_path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=dst_path.parent, suffix=".pptx", delete=False) as tf:
                tmp_path = Path(tf.name)

            with ZipFile(tmp_path, "w") as dst:
                dst.comment = src.comment
                for info in src.infolist():
                    if info.filename in replacements:
                        dst.writestr(info, replacements[info.filename])
                    else:
                        with src.open(info) as rd, dst.open(info, "w") as wr:
                            shutil.copyfileobj(rd, wr)

        tmp_path.replace(dst_path)
        tmp_path = None
    except Exception as exc:
        return make_report("pptx_fonts", "error", problems=[f"font update failed: {exc}"])
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return make_report(
        "pptx_fonts",
        "passed",
        metrics={
            "output": str(dst_path),
            "runs_modified": total_runs,
            "slides_modified": sorted(set(slides_modified)),
            "theme_slots_updated": theme_slots_updated,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Input .pptx path")
    ap.add_argument("--theme", help="JSON with major/minor theme font config")
    ap.add_argument("--map", help="JSON mapping page -> {shape_name|*: font_family|{ea,latin}}")
    ap.add_argument("--sync-latin", action="store_true", help="Also set a:latin to match a:ea in --map mode")
    out_group = ap.add_mutually_exclusive_group(required=True)
    out_group.add_argument("-o", "--output", help="Output .pptx path (safe default)")
    out_group.add_argument("--in-place", action="store_true", help="Atomically overwrite input .pptx")
    ap.add_argument("--report", help="Write JSON report to this path")
    args = ap.parse_args()

    if not args.theme and not args.map:
        ap.error("provide at least one of --theme or --map")

    try:
        theme_cfg = json.loads(Path(args.theme).read_text(encoding="utf-8")) if args.theme else None
        mapping = json.loads(Path(args.map).read_text(encoding="utf-8")) if args.map else None
        out_path = args.pptx if args.in_place else args.output
        report = apply_fonts(args.pptx, out_path, theme_cfg=theme_cfg, mapping=mapping, sync_latin=args.sync_latin)
    except Exception as exc:
        report = make_report("pptx_fonts", "error", problems=[str(exc)])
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
