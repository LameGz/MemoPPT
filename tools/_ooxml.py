#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared OOXML helpers for agent-to-ppt-kit v3 (stdlib read-only core).

Provides:
- Unified CLI exit codes (0=passed, 1=failed, 2=error, 3=passed_smoke, 4=passed_unverified)
  and JSON report envelope.
- Safe OPC relationship and [Content_Types].xml resolution.
- Slide ordering, dependency-closure visual fingerprints, full text-unit extraction
  (shapes, groups, tables, AlternateContent, charts), chart numeric value extraction,
  and speaker-notes extraction.
- Inherited font-size resolution and ECMA-376 CT_TextCharacterProperties XSD
  element ordering for safe lxml writes.
"""
from __future__ import annotations

import hashlib
import json
import posixpath
import re
import sys
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


def configure_utf8_stdio() -> None:
    """Force UTF-8 stdout/stderr so JSON output never crashes on Windows GBK consoles."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


configure_utf8_stdio()

KIT_VERSION = "3.6.0"

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

# Full ECMA-376 CT_TextCharacterProperties child element sequence (dml-main.xsd)
RPR_CHILD_ORDER: tuple[str, ...] = (
    "ln",
    "noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill",
    "effectLst", "effectDag",
    "highlight",
    "uLnTx", "uLn",
    "uFillTx", "uFill",
    "latin",
    "ea",
    "cs",
    "sym",
    "hlinkClick",
    "hlinkMouseOver",
    "rtl",
    "extLst",
)
RPR_ORDER_INDEX: dict[str, int] = {f"{{{A}}}{name}": idx for idx, name in enumerate(RPR_CHILD_ORDER)}

# Zero-width & invisible formatting characters to strip during text normalization
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")
_WS_RE = re.compile(r"\s+")

EXIT_PASSED = 0
EXIT_FAILED = 1
EXIT_ERROR = 2
EXIT_PASSED_SMOKE = 3
EXIT_PASSED_UNVERIFIED = 4


def normalize_chart_number(val: Any) -> str:
    """Normalize numeric chart values so 42 and 42.0 compare identically; skip None/empty."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, (int, float)):
        f = float(val)
        if f != f:  # NaN
            return ""
        if f.is_integer():
            return str(int(f))
        return f"{f:.6f}".rstrip("0").rstrip(".")
    s = str(val).strip()
    if not s:
        return ""
    try:
        f = float(s)
        if f != f:
            return ""
        if f.is_integer():
            return str(int(f))
        return f"{f:.6f}".rstrip("0").rstrip(".")
    except ValueError:
        return normalize_text(s)


def normalize_text(value: str) -> str:
    """NFKC normalize, strip zero-width chars, and collapse/remove whitespace."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = _ZERO_WIDTH_RE.sub("", text)
    return _WS_RE.sub("", text)


def make_report(
    tool: str,
    status: str,
    problems: list[Any] | None = None,
    warnings: list[Any] | None = None,
    metrics: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Create the uniform JSON envelope shared by all kit tools."""
    doc: dict[str, Any] = {
        "tool": tool,
        "version": KIT_VERSION,
        "status": status,
        "problems": problems if problems is not None else [],
        "warnings": warnings if warnings is not None else [],
        "metrics": metrics if metrics is not None else {},
    }
    doc.update(extra)
    return doc


def write_json(path: str | Path, data: Any) -> Path:
    """Write UTF-8 LF JSON deterministically across OSes, creating parent directories."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, ensure_ascii=False, indent=2))
    return p


def rels_path_for(part: str) -> str:
    """Return the OPC .rels path corresponding to a package part."""
    if not part:
        return "_rels/.rels"
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


def resolve_opc_target(rels_part: str, target: str) -> str:
    """Resolve an internal OPC Relationship Target to a normalized zip member name."""
    # Strip URL fragment (#...) and percent-decode (%20, etc.)
    clean = target.split("#", 1)[0].replace("\\", "/")
    clean = urllib.parse.unquote(clean)
    if clean.startswith("/"):
        return posixpath.normpath(clean).lstrip("/")
    # rels_part is e.g. "_rels/.rels" -> base "", or "ppt/slides/_rels/slide1.xml.rels" -> "ppt/slides"
    rels_dir = posixpath.dirname(rels_part)
    base_dir = posixpath.dirname(rels_dir) if posixpath.basename(rels_dir) == "_rels" else rels_dir
    return posixpath.normpath(posixpath.join(base_dir, clean)).lstrip("/")


def safe_read_xml(z: zipfile.ZipFile, part: str) -> tuple[ET.Element | None, str | None]:
    """Read and parse an XML member without crashing on missing or corrupt parts."""
    try:
        raw = z.read(part)
    except KeyError:
        return None, f"missing part: {part}"
    except Exception as exc:
        return None, f"read failed for {part}: {exc}"
    try:
        return ET.fromstring(raw), None
    except ET.ParseError as exc:
        return None, f"XML parse error in {part}: {exc}"


def ordered_slides(z: zipfile.ZipFile) -> tuple[list[str], list[str]]:
    """Return (slide_parts_in_order, errors) without raising on broken packages."""
    errors: list[str] = []
    pres_rels, err = safe_read_xml(z, "ppt/_rels/presentation.xml.rels")
    if err or pres_rels is None:
        return [], [err or "missing ppt/_rels/presentation.xml.rels"]
    pres, err = safe_read_xml(z, "ppt/presentation.xml")
    if err or pres is None:
        return [], [err or "missing ppt/presentation.xml"]

    rel_map: dict[str, str] = {}
    for rel in pres_rels:
        rid = rel.get("Id")
        target = rel.get("Target")
        if rid and target and rel.get("TargetMode") != "External":
            rel_map[rid] = resolve_opc_target("ppt/_rels/presentation.xml.rels", target)

    slides: list[str] = []
    names = set(z.namelist())
    for sld_id in pres.findall(f".//{{{P}}}sldId"):
        rid = sld_id.get(f"{{{R}}}id")
        if not rid or rid not in rel_map:
            errors.append(f"presentation.xml sldId references unknown r:id={rid!r}")
            continue
        target = rel_map[rid]
        if target not in names:
            errors.append(f"slide target missing from archive: {target}")
            continue
        slides.append(target)
    return slides, errors


def validate_content_types(z: zipfile.ZipFile) -> list[str]:
    """Verify every non-rels/non-Content_Types part has an Override or Default entry."""
    ct_root, err = safe_read_xml(z, "[Content_Types].xml")
    if err or ct_root is None:
        return [err or "missing [Content_Types].xml"]

    defaults: set[str] = set()
    overrides: set[str] = set()
    for el in ct_root:
        tag = el.tag
        if tag.endswith("Default"):
            ext = (el.get("Extension") or "").lower().lstrip(".")
            if ext:
                defaults.add(ext)
        elif tag.endswith("Override"):
            pn = (el.get("PartName") or "").lstrip("/")
            if pn:
                overrides.add(pn)

    problems: list[str] = []
    for name in z.namelist():
        if name.endswith("/") or name == "[Content_Types].xml":
            continue
        if name in overrides:
            continue
        base = posixpath.basename(name)
        if base.startswith(".") and base.count(".") == 1:
            ext = base.lstrip(".").lower()
        else:
            ext = posixpath.splitext(base)[1].lower().lstrip(".")
        if ext not in defaults:
            problems.append(f"[Content_Types].xml missing Override or Default(.{ext}) for {name}")
    return problems


def slide_fingerprints(z: zipfile.ZipFile, slides: list[str]) -> list[str]:
    """Dependency-closure SHA-256 visual fingerprint per slide (safe on broken rels)."""
    names = set(z.namelist())
    cache: dict[str, str] = {}

    def dependencies(part: str, seen: set[str]) -> None:
        if part in seen:
            return
        seen.add(part)
        rpath = rels_path_for(part)
        if rpath not in names:
            return
        rel_root, err = safe_read_xml(z, rpath)
        if err or rel_root is None:
            cache[rpath] = f"ERR:{err}"
            seen.add(rpath)
            return
        values: list[bytes] = []
        for e in rel_root:
            if (e.get("Type") or "").endswith("/notesSlide"):
                continue
            values.append(ET.tostring(e))
            if e.get("TargetMode") != "External" and e.get("Target"):
                resolved = resolve_opc_target(rpath, e.get("Target", ""))
                dependencies(resolved, seen)
        cache[rpath] = hashlib.sha256(b"".join(values)).hexdigest()
        seen.add(rpath)

    out: list[str] = []
    for part in slides:
        seen: set[str] = set()
        dependencies(part, seen)
        for p in seen:
            if p not in cache:
                if p in names:
                    cache[p] = hashlib.sha256(z.read(p)).hexdigest()
                else:
                    cache[p] = "MISSING"
        digest = hashlib.sha256(
            "".join(f"{p}:{cache[p]}\n" for p in sorted(seen)).encode("utf-8")
        ).hexdigest()
        out.append(digest)
    return out


def iter_effective_children(parent: ET.Element) -> Iterator[ET.Element]:
    """Yield children, unwrapping mc:AlternateContent (preferring mc:Choice)."""
    for el in parent:
        if el.tag == f"{{{MC}}}AlternateContent":
            choice = el.find(f"{{{MC}}}Choice")
            branch = choice if choice is not None else el.find(f"{{{MC}}}Fallback")
            if branch is not None:
                yield from iter_effective_children(branch)
        else:
            yield el


@dataclass
class TextUnit:
    """One logical text unit extracted from a PPTX slide (paragraph, cell, or chart text)."""
    page: int
    source_kind: str  # "shape" | "table_cell" | "chart"
    shape_name: str
    raw_text: str
    norm_text: str


def _default_font_size_hundredths(z: zipfile.ZipFile) -> int:
    """Resolve presentation-level default font size in hundredths of a point (fallback 1800)."""
    pres, _ = safe_read_xml(z, "ppt/presentation.xml")
    if pres is not None:
        for def_rpr in pres.findall(f".//{{{P}}}defaultTextStyle//{{{A}}}defRPr"):
            sz = def_rpr.get("sz")
            if sz and sz.isdigit():
                return int(sz)
    return 1800


def _collect_chart_parts_for_slide(z: zipfile.ZipFile, slide_part: str) -> list[str]:
    """Return chart XML parts referenced by slide_part."""
    rpath = rels_path_for(slide_part)
    rel_root, err = safe_read_xml(z, rpath)
    if err or rel_root is None:
        return []
    names = set(z.namelist())
    charts: list[str] = []
    for e in rel_root:
        if e.get("TargetMode") == "External":
            continue
        if (e.get("Type") or "").endswith("/chart") and e.get("Target"):
            target = resolve_opc_target(rpath, e.get("Target", ""))
            if target in names:
                charts.append(target)
    return charts


def extract_slide_text_units(z: zipfile.ZipFile, slide_part: str, page: int) -> list[TextUnit]:
    """Extract logical text units from shapes, groups, tables, AlternateContent, and charts."""
    root, err = safe_read_xml(z, slide_part)
    if err or root is None:
        return []
    units: list[TextUnit] = []

    def emit_txbody(tx_body: ET.Element, kind: str, name: str) -> None:
        # Emit per-paragraph units so distinct lines/cards stay separate
        for p_el in tx_body.findall(f"{{{A}}}p"):
            chunks: list[str] = []
            for child in p_el:
                if child.tag in (f"{{{A}}}r", f"{{{A}}}fld"):
                    t = child.find(f"{{{A}}}t")
                    if t is not None and t.text:
                        chunks.append(t.text)
                elif child.tag == f"{{{A}}}br":
                    chunks.append("\n")
            raw = "".join(chunks).strip()
            norm = normalize_text(raw)
            if norm:
                units.append(TextUnit(page, kind, name, raw, norm))

    def walk(container: ET.Element) -> None:
        for el in iter_effective_children(container):
            if el.tag == f"{{{P}}}grpSp":
                walk(el)
            elif el.tag == f"{{{P}}}sp":
                cnv = el.find(f"{{{P}}}nvSpPr/{{{P}}}cNvPr")
                name = cnv.get("name", "") if cnv is not None else ""
                tx = el.find(f"{{{P}}}txBody")
                if tx is not None:
                    emit_txbody(tx, "shape", name)
            elif el.tag == f"{{{P}}}graphicFrame":
                cnv = el.find(f"{{{P}}}nvGraphicFramePr/{{{P}}}cNvPr")
                gname = cnv.get("name", "") if cnv is not None else ""
                for r_idx, tr in enumerate(el.findall(f".//{{{A}}}tbl/{{{A}}}tr")):
                    for c_idx, tc in enumerate(tr.findall(f"{{{A}}}tc")):
                        tx = tc.find(f"{{{A}}}txBody")
                        if tx is not None:
                            emit_txbody(tx, "table_cell", f"{gname}[r{r_idx}c{c_idx}]")

    sp_tree = root.find(f"{{{P}}}cSld/{{{P}}}spTree")
    if sp_tree is not None:
        walk(sp_tree)

    # Include native chart titles / category labels / series names from chart XML parts
    for chart_part in _collect_chart_parts_for_slide(z, slide_part):
        croot, cerr = safe_read_xml(z, chart_part)
        if cerr or croot is None:
            continue
        # Chart rich-text titles / labels (<a:t>)
        for p_el in croot.findall(f".//{{{A}}}p"):
            raw = "".join(t.text or "" for t in p_el.iter(f"{{{A}}}t")).strip()
            norm = normalize_text(raw)
            if norm:
                units.append(TextUnit(page, "chart", posixpath.basename(chart_part), raw, norm))
        # Chart cached string values (<c:strCache>/<c:pt>/<c:v>) e.g. series names & category labels
        # Deduplicate repeated category caches emitted per-series by PowerPoint/python-pptx
        seen_cat_vals: set[str] = set()
        for ser_el in croot.findall(f".//{{{C}}}ser"):
            for tx_v in ser_el.findall(f".//{{{C}}}tx//{{{C}}}strCache/{{{C}}}pt/{{{C}}}v"):
                raw = (tx_v.text or "").strip()
                norm = normalize_text(raw)
                if norm:
                    units.append(TextUnit(page, "chart", posixpath.basename(chart_part), raw, norm))
            for cat_v in ser_el.findall(f".//{{{C}}}cat//{{{C}}}strCache/{{{C}}}pt/{{{C}}}v"):
                raw = (cat_v.text or "").strip()
                norm = normalize_text(raw)
                if norm and norm not in seen_cat_vals:
                    seen_cat_vals.add(norm)
                    units.append(TextUnit(page, "chart", posixpath.basename(chart_part), raw, norm))

    return units


def extract_slide_chart_values(z: zipfile.ZipFile, slide_part: str) -> list[list[tuple[int, str]]]:
    """Extract ordered per-series [(pt_idx, normalized_val)] from native chart <c:numCache> parts."""
    series_list: list[list[tuple[int, str]]] = []
    for chart_part in _collect_chart_parts_for_slide(z, slide_part):
        croot, cerr = safe_read_xml(z, chart_part)
        if cerr or croot is None:
            continue
        for ser_el in croot.findall(f".//{{{C}}}ser"):
            pts: list[tuple[int, str]] = []
            for pt_el in ser_el.findall(f".//{{{C}}}val//{{{C}}}numCache/{{{C}}}pt"):
                idx_str = pt_el.get("idx", "")
                val_el = pt_el.find(f"{{{C}}}v")
                norm = normalize_chart_number(val_el.text if val_el is not None else None)
                if norm and idx_str.isdigit():
                    pts.append((int(idx_str), norm))
            pts.sort(key=lambda item: item[0])
            series_list.append(pts)
    return series_list


def extract_slide_notes(z: zipfile.ZipFile, slide_part: str) -> str:
    """Extract plain speaker-notes text from a slide's notesSlide part if present."""
    rpath = rels_path_for(slide_part)
    rel_root, err = safe_read_xml(z, rpath)
    if err or rel_root is None:
        return ""
    names = set(z.namelist())
    for e in rel_root:
        if e.get("TargetMode") == "External":
            continue
        if (e.get("Type") or "").endswith("/notesSlide") and e.get("Target"):
            npart = resolve_opc_target(rpath, e.get("Target", ""))
            if npart not in names:
                continue
            nroot, nerr = safe_read_xml(z, npart)
            if nerr or nroot is None:
                continue
            # Notes body placeholder (skip slide number field <a:fld>)
            lines: list[str] = []
            for sp in nroot.findall(f".//{{{P}}}sp"):
                ph = sp.find(f".//{{{P}}}ph")
                if ph is not None and ph.get("type") == "sldNum":
                    continue
                tx = sp.find(f"{{{P}}}txBody")
                if tx is None:
                    continue
                for p_el in tx.findall(f"{{{A}}}p"):
                    raw = "".join(t.text or "" for r_el in p_el.findall(f"{{{A}}}r") for t in r_el.findall(f"{{{A}}}t")).strip()
                    if raw:
                        lines.append(raw)
            return "\n".join(lines).strip()
    return ""


def count_slide_images(z: zipfile.ZipFile, slide_part: str) -> int:
    """Count visual images on a slide, including both p:pic and p:bg/p:bgPr/a:blipFill."""
    root, err = safe_read_xml(z, slide_part)
    if err or root is None:
        return 0
    count = len(root.findall(f".//{{{P}}}pic"))
    if root.find(f"{{{P}}}cSld/{{{P}}}bg/{{{P}}}bgPr/{{{A}}}blipFill/{{{A}}}blip") is not None:
        count += 1
    # Also check referenced slideLayout for a baked background blip
    rpath = rels_path_for(slide_part)
    rel_root, _ = safe_read_xml(z, rpath)
    if rel_root is not None:
        for e in rel_root:
            if (e.get("Type") or "").endswith("/slideLayout") and e.get("Target"):
                layout_part = resolve_opc_target(rpath, e.get("Target", ""))
                lroot, _ = safe_read_xml(z, layout_part)
                if lroot is not None and lroot.find(
                    f"{{{P}}}cSld/{{{P}}}bg/{{{P}}}bgPr/{{{A}}}blipFill/{{{A}}}blip"
                ) is not None:
                    count += 1
    return count


def rpr_insert_index(rpr_elem: Any, tag: str) -> int:
    """Return the ECMA-376 XSD-valid insertion index for `tag` inside an rPr/defRPr/endParaRPr."""
    target_rank = RPR_ORDER_INDEX.get(tag, len(RPR_CHILD_ORDER))
    for i, child in enumerate(rpr_elem):
        child_rank = RPR_ORDER_INDEX.get(child.tag, len(RPR_CHILD_ORDER))
        if child_rank > target_rank:
            return i
    return len(rpr_elem)


def resolve_inherited_sz(tx_body: ET.Element, default_sz: int = 1800) -> list[int]:
    """Return all effective font sizes (in hundredths of a point) in a txBody."""
    lst_default = default_sz
    for def_rpr in tx_body.findall(f"{{{A}}}lstStyle//{{{A}}}defRPr"):
        sz = def_rpr.get("sz")
        if sz and sz.isdigit():
            lst_default = int(sz)
            break

    sizes: list[int] = []
    for p_el in tx_body.findall(f"{{{A}}}p"):
        p_default = lst_default
        p_def = p_el.find(f"{{{A}}}pPr/{{{A}}}defRPr")
        if p_def is not None and (p_def.get("sz") or "").isdigit():
            p_default = int(p_def.get("sz"))
        for r_el in p_el.findall(f"{{{A}}}r"):
            t = r_el.find(f"{{{A}}}t")
            if t is None or not (t.text or "").strip():
                continue
            rpr = r_el.find(f"{{{A}}}rPr")
            if rpr is not None and (rpr.get("sz") or "").isdigit():
                sizes.append(int(rpr.get("sz")))
            else:
                sizes.append(p_default)
    return sizes
