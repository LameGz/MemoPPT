"""Create review sheets from existing slide images without covering slide pixels."""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import shutil

from PIL import Image, ImageDraw, ImageFont, ImageOps

from _ooxml import write_json


def _diff_evidence(report):
    metrics = report.get("metrics", {})
    threshold = metrics.get("min_global_ssim_threshold", 0.88)
    scores = {row["page"]: row["global_ssim"] for row in report.get("slides", [])}
    reasons = {}
    for item in report.get("warnings", []):
        if not isinstance(item, dict):
            continue
        # visual_diff records the effective smoke threshold in a warning.
        threshold = item.get("smoke_ssim_threshold", threshold)
        if item.get("code") == "low_text_bbox_ssim":
            reasons.setdefault(item["page"], []).append("low_text_bbox_ssim")
    for page, score in scores.items():
        if score < threshold:
            reasons.setdefault(page, []).append("low_global_ssim")
    for issue in report.get("problems", []):
        # Do not transfer paths or free-form diagnostics into a portable index.
        match = re.match(r"slide (\d+)\b", issue) if isinstance(issue, str) else None
        page = int(match[1]) if match else issue.get("page") if isinstance(issue, dict) else None
        if page is not None and "low_global_ssim" not in reasons.get(page, []):
            reasons.setdefault(page, []).append("visual_diff")
    return scores, reasons


def _relative_image(path, out, page):
    path = Path(path).resolve()
    if not path.is_relative_to(out.parent):
        # Keep unrelated user directories (including other drives) out of the index.
        local = out / "images" / f"slide_{page:02d}{path.suffix}"
        local.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, local)
        path = local
    return Path(os.path.relpath(path, out)).as_posix()


def build_contact_sheets(slide_images, out_dir, *, diff_report=None, source_kind="rendered_pptx",
                         grid=(2, 2), sheet_size=(1280, 720)):
    """Accept ordered image paths or a page-to-path map for partial render output.

    Paths in the returned index are relative to review_index.json.
    """
    if source_kind not in {"rendered_pptx", "ref_preview"}:
        raise ValueError("Invalid review source")
    cols, rows = grid
    width, height = sheet_size
    gap, header = 8, 26
    if min(cols, rows) < 1:
        raise ValueError("Review grid dimensions must be positive")
    cell_w = (width - gap * (cols + 1)) // cols
    cell_h = (height - gap * (rows + 1)) // rows
    if cell_w < 1 or cell_h <= header:
        raise ValueError("Review grid does not fit the sheet")
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    images = (sorted(slide_images.items()) if isinstance(slide_images, Mapping)
              else list(enumerate(slide_images, 1)))
    scores, flags = _diff_evidence(diff_report or {})
    sheets, slides, high_risk = [], [], []
    font = ImageFont.load_default(size=16)
    per_sheet = cols * rows
    for start in range(0, len(images), per_sheet):
        name = f"contact_{len(sheets) + 1:02d}.png"
        batch = images[start:start + per_sheet]
        canvas = Image.new("RGB", sheet_size, "#101824")
        for i, (page, path) in enumerate(batch):
            x = gap + (i % cols) * (cell_w + gap)
            y = gap + (i // cols) * (cell_h + gap)
            score, reasons = scores.get(page), flags.get(page, [])
            risk = "high" if reasons else "low" if score is not None else "unknown"
            if reasons:
                high_risk.append(page)
            label = f"P{page:02d}"
            if score is not None:
                label += f"     SSIM {score:.4f}"
            if reasons:
                label += "     LOW SSIM" if "low_global_ssim" in reasons else "     DIFF"
            # Separate header bitmap clips even unusually long labels to the strip.
            strip = Image.new("RGB", (cell_w, header), "#852D24" if reasons else "#26384C")
            ImageDraw.Draw(strip).text((10, 4), label, font=font, fill="white")
            canvas.paste(strip, (x, y))
            with Image.open(path) as image:
                tile = ImageOps.contain(image.convert("RGB"), (cell_w, cell_h - header),
                                        method=Image.Resampling.LANCZOS)
            canvas.paste(tile, (x + (cell_w - tile.width) // 2,
                                y + header + (cell_h - header - tile.height) // 2))
            slides.append(dict(page=page, image=_relative_image(path, out, page), sheet=name,
                               ssim=score, risk_level=risk, reasons=reasons))
        canvas.save(out / name)
        sheets.append(dict(path=name, slides=[page for page, _ in batch]))
    index = dict(schema="memoppt.review-index/1", source_kind=source_kind,
                 slide_count=len(slides), sheet_count=len(sheets), sheets=sheets,
                 slides=slides, high_risk_slides=high_risk)
    write_json(out / "review_index.json", index)
    return index
