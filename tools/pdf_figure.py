#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Source-document PDF figure indexer, gridded previewer, and 300 DPI cropper (v3).

Absorbs zhuzhu-ppt-skill's figure-caption workflow into agent-ppt's provenance
pipeline so Hermes extracts real charts/figures from PDFs instead of redrawing
them from scratch (preventing data transcription errors):
  index    Scan PDF for EN/ZH figure captions (Fig. N / Figure N / 图 N)
  preview  Render target page at 200 DPI with normalized [0..1] coordinate grid
  crop     Extract normalized bbox [x0,y0,x1,y1] at 300 DPI lossless PNG,
           optionally trim white margins, and register `pdf_crop` in assets.json

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)

# Match EN/ZH report & paper captions: Figure/Fig./Exhibit/Table/图表/图/表 with compound numbers like 3-1 or 3.2
# Reject inline prose sentences like "Figure 2 shows that..." by requiring separator or CJK/Title start
_CAPTION_RE = re.compile(
    r"^\s*((?:图表|图|表|Figure|Fig\.?|Exhibit|Table)\s*[A-Za-z]?\d+(?:[.\-]\d+)?[a-z]?)"
    r"(?:\s*[:：.\-—]\s*(.*)|\s+(?!(?:shows?|illustrates?|demonstrates?|presents?|depicts?|is|are|was|were|summarizes?|compares?|lists?)\b)(.*))$",
    re.IGNORECASE,
)


def _require_fitz() -> Any:
    try:
        from _pdf_compat import fitz
        return fitz
    except ImportError as exc:
        raise RuntimeError("PyMuPDF (`pip install pymupdf`) is required for pdf_figure.py") from exc


def index_pdf_figures(pdf_path: str | Path) -> dict[str, Any]:
    fitz = _require_fitz()
    p = Path(pdf_path)
    if not p.is_file():
        return make_report("pdf_figure", "error", problems=[f"PDF not found: {p}"])

    figures: list[dict[str, Any]] = []
    doc = fitz.open(str(p))
    try:
        total_pages = len(doc)
        for p_idx, page in enumerate(doc, 1):
            pw = max(1.0, float(page.rect.width))
            ph = max(1.0, float(page.rect.height))
            img_count = len(page.get_images(full=False))
            blocks = page.get_text("blocks")
            for b in blocks:
                x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], str(b[4] or "").strip()
                if not text:
                    continue
                first_line = " ".join(text.splitlines()).strip()
                m = _CAPTION_RE.match(first_line)
                if not m:
                    continue
                figures.append({
                    "page": p_idx,
                    "label": m.group(1).strip(),
                    "caption": first_line[:240],
                    "bbox": [
                        round(max(0.0, x0 / pw), 4),
                        round(max(0.0, y0 / ph), 4),
                        round(min(1.0, x1 / pw), 4),
                        round(min(1.0, y1 / ph), 4),
                    ],
                    "page_images": img_count,
                })
    finally:
        doc.close()

    return make_report(
        "pdf_figure",
        "passed",
        metrics={
            "action": "index",
            "pdf": p.name,
            "total_pages": total_pages,
            "figures_found": len(figures),
        },
        figures=figures,
    )


def preview_pdf_page(
    pdf_path: str | Path,
    page_num: int,
    out_path: str | Path,
    dpi: int = 200,
) -> dict[str, Any]:
    fitz = _require_fitz()
    p = Path(pdf_path)
    if not p.is_file():
        return make_report("pdf_figure", "error", problems=[f"PDF not found: {p}"])

    doc = fitz.open(str(p))
    try:
        if page_num < 1 or page_num > len(doc):
            return make_report("pdf_figure", "failed", problems=[f"page {page_num} out of range 1..{len(doc)}"])
        page = doc[page_num - 1]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    finally:
        doc.close()

    # Draw 0.1-increment normalized coordinate grid so Hermes VLM reads exact crop coords
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for step in range(1, 10):
        frac = step / 10.0
        gx = int(round(w * frac))
        gy = int(round(h * frac))
        draw.line([(gx, 0), (gx, h)], fill=(220, 60, 60), width=1)
        draw.line([(0, gy), (w, gy)], fill=(220, 60, 60), width=1)
        draw.text((gx + 3, 4), f"{frac:.1f}", fill=(200, 20, 20))
        draw.text((4, gy + 3), f"{frac:.1f}", fill=(200, 20, 20))

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, format="PNG")
    return make_report(
        "pdf_figure",
        "passed",
        metrics={
            "action": "preview",
            "pdf": p.name,
            "page": page_num,
            "dpi": dpi,
            "width": w,
            "height": h,
            "output": str(dst),
        },
    )


def _trim_white_margin(img: Image.Image, pad_px: int = 8) -> Image.Image:
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg).convert("L")
    # Threshold minor anti-aliasing noise (<12) as white
    mask = diff.point(lambda v: 255 if v > 12 else 0)
    bbox = mask.getbbox()
    if not bbox:
        return rgb
    x0 = max(0, bbox[0] - pad_px)
    y0 = max(0, bbox[1] - pad_px)
    x1 = min(rgb.size[0], bbox[2] + pad_px)
    y1 = min(rgb.size[1], bbox[3] + pad_px)
    return rgb.crop((x0, y0, x1, y1))


def crop_pdf_figure(
    pdf_path: str | Path,
    page_num: int,
    bbox_norm: tuple[float, float, float, float],
    out_path: str | Path,
    dpi: int = 300,
    trim_white: bool = False,
    caption: str = "",
    manifest_path: str | Path | None = None,
    asset_id: str | None = None,
) -> dict[str, Any]:
    fitz = _require_fitz()
    p = Path(pdf_path)
    if not p.is_file():
        return make_report("pdf_figure", "error", problems=[f"PDF not found: {p}"])

    x0, y0, x1, y1 = bbox_norm
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        return make_report(
            "pdf_figure",
            "failed",
            problems=[f"invalid normalized bbox {bbox_norm}: require 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1"],
        )

    doc = fitz.open(str(p))
    try:
        if page_num < 1 or page_num > len(doc):
            return make_report("pdf_figure", "failed", problems=[f"page {page_num} out of range 1..{len(doc)}"])
        page = doc[page_num - 1]
        r = page.rect
        clip = fitz.Rect(r.x0 + r.width * x0, r.y0 + r.height * y0, r.x0 + r.width * x1, r.y0 + r.height * y1)
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    finally:
        doc.close()

    if trim_white:
        img = _trim_white_margin(img)

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst, format="PNG")
    sha = hashlib.sha256(dst.read_bytes()).hexdigest()
    pdf_sha = hashlib.sha256(p.read_bytes()).hexdigest()
    w, h = img.size

    if manifest_path:
        mp = Path(manifest_path)
        if mp.is_file():
            doc_m = json.loads(mp.read_text(encoding="utf-8"))
        else:
            doc_m = {"assets": []}
        assets_list = doc_m.setdefault("assets", [])
        aid = asset_id or f"pdf_p{page_num}_{sha[:8]}"
        try:
            rel_out = dst.resolve().relative_to(mp.parent.resolve()).as_posix()
        except ValueError:
            rel_out = str(dst.resolve())
        entry = {
            "id": aid,
            "kind": "pdf_crop",
            "subject_type": "real_world_entity",
            "path": rel_out,
            "sha256": sha,
            "width": w,
            "height": h,
            "source_pdf": p.name,
            "source_pdf_sha256": pdf_sha,
            "source_page": page_num,
            "crop_bbox_norm": [round(v, 4) for v in bbox_norm],
            "caption": caption,
            "license": "source_document",
        }
        assets_list = [a for a in assets_list if a.get("id") != aid]
        assets_list.append(entry)
        doc_m["assets"] = assets_list
        write_json(mp, doc_m)

    return make_report(
        "pdf_figure",
        "passed",
        metrics={
            "action": "crop",
            "pdf": p.name,
            "page": page_num,
            "dpi": dpi,
            "width": w,
            "height": h,
            "sha256": sha,
            "output": str(dst),
            "trimmed": trim_white,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index", help="Index figure captions in a PDF")
    p_idx.add_argument("pdf")
    p_idx.add_argument("-o", "--output", help="Optional JSON output path")

    p_pre = sub.add_parser("preview", help="Render a PDF page with [0..1] coordinate grid")
    p_pre.add_argument("pdf")
    p_pre.add_argument("--page", type=int, required=True)
    p_pre.add_argument("-o", "--output", required=True)
    p_pre.add_argument("--dpi", type=int, default=200)

    p_crp = sub.add_parser("crop", help="Crop a normalized bbox from a PDF page at 300 DPI")
    p_crp.add_argument("pdf")
    p_crp.add_argument("--page", type=int, required=True)
    p_crp.add_argument("--bbox", required=True, help="Normalized x0,y0,x1,y1 in [0,1]")
    p_crp.add_argument("-o", "--output", required=True)
    p_crp.add_argument("--dpi", type=int, default=300)
    p_crp.add_argument("--trim-white", action="store_true")
    p_crp.add_argument("--caption", default="")
    p_crp.add_argument("--manifest", help="Optional assets.json to register provenance entry")
    p_crp.add_argument("--asset-id", help="Optional asset ID for manifest entry")

    args = ap.parse_args()
    try:
        if args.cmd == "index":
            report = index_pdf_figures(args.pdf)
            if args.output:
                write_json(args.output, report)
        elif args.cmd == "preview":
            report = preview_pdf_page(args.pdf, args.page, args.output, dpi=args.dpi)
        else:
            parts = [float(x.strip()) for x in args.bbox.split(",")]
            if len(parts) != 4:
                raise ValueError("--bbox must have exactly 4 comma-separated floats x0,y0,x1,y1")
            report = crop_pdf_figure(
                args.pdf,
                args.page,
                (parts[0], parts[1], parts[2], parts[3]),
                args.output,
                dpi=args.dpi,
                trim_white=args.trim_white,
                caption=args.caption,
                manifest_path=args.manifest,
                asset_id=args.asset_id,
            )
    except Exception as exc:
        report = make_report("pdf_figure", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
