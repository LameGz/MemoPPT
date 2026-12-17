#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic visual diff between HTML reference PNGs and PPTX rendered PNGs.

Computes:
  - Global luminance SSIM (windowed structural similarity, numpy + PIL only)
  - Per-text-bbox SSIM (using scene.json bounding boxes, so typography drift is
    not diluted by large dark backgrounds)
  - Diff heatmap + top/bottom comparison image for human review

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    EXIT_PASSED_SMOKE,
    make_report,
    write_json,
)


def _compute_ssim_luma(img_a: np.ndarray, img_b: np.ndarray) -> float:
    """Compute SSIM on float32 2D luminance arrays (0..255) over 8x8 blocks."""
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    h, w = img_a.shape
    bh, bw = max(1, h // 8), max(1, w // 8)
    if h < 8 or w < 8:
        mu_x = float(img_a.mean())
        mu_y = float(img_b.mean())
        vx = float(img_a.var())
        vy = float(img_b.var())
        cov = float(((img_a - mu_x) * (img_b - mu_y)).mean())
        return float(((2 * mu_x * mu_y + c1) * (2 * cov + c2)) / ((mu_x**2 + mu_y**2 + c1) * (vx + vy + c2)))

    a = img_a[: bh * 8, : bw * 8].reshape(bh, 8, bw, 8)
    b = img_b[: bh * 8, : bw * 8].reshape(bh, 8, bw, 8)
    mu_x = a.mean(axis=(1, 3))
    mu_y = b.mean(axis=(1, 3))
    vx = ((a - mu_x[:, None, :, None]) ** 2).mean(axis=(1, 3))
    vy = ((b - mu_y[:, None, :, None]) ** 2).mean(axis=(1, 3))
    cov = ((a - mu_x[:, None, :, None]) * (b - mu_y[:, None, :, None])).mean(axis=(1, 3))
    num = (2 * mu_x * mu_y + c1) * (2 * cov + c2)
    den = (mu_x**2 + mu_y**2 + c1) * (vx + vy + c2)
    return float(np.mean(num / den))


def _save_heatmap(arr_a: np.ndarray, arr_b: np.ndarray, out_path: Path) -> None:
    """Write a visual diff image: left=ref, middle=rnd, right=amplified error heatmap."""
    diff = np.abs(arr_a.astype(np.float32) - arr_b.astype(np.float32)).mean(axis=2)
    amp = np.clip(diff * 4.0, 0, 255).astype(np.uint8)
    heat = np.zeros_like(arr_a)
    heat[:, :, 0] = amp
    heat[:, :, 1] = np.clip(amp.astype(np.int32) // 3, 0, 255).astype(np.uint8)
    heat[:, :, 2] = np.clip(255 - amp, 0, 120).astype(np.uint8)

    # Downscale to 640x360 panels for compact 1920x360 strip
    pw, ph = 640, 360
    im_a = Image.fromarray(arr_a).resize((pw, ph), Image.Resampling.LANCZOS)
    im_b = Image.fromarray(arr_b).resize((pw, ph), Image.Resampling.LANCZOS)
    im_h = Image.fromarray(heat).resize((pw, ph), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (pw * 3, ph))
    canvas.paste(im_a, (0, 0))
    canvas.paste(im_b, (pw, 0))
    canvas.paste(im_h, (pw * 2, 0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="PNG")


def compare_pair(
    ref_path: Path,
    rnd_path: Path,
    text_bboxes: list[dict[str, Any]] | None = None,
    viewport_w: float = 1280.0,
    viewport_h: float = 720.0,
    heatmap_out: Path | None = None,
) -> dict[str, Any]:
    im_ref = Image.open(ref_path).convert("RGB")
    im_rnd = Image.open(rnd_path).convert("RGB")
    if im_rnd.size != im_ref.size:
        im_rnd = im_rnd.resize(im_ref.size, Image.Resampling.LANCZOS)

    arr_ref = np.asarray(im_ref, dtype=np.uint8)
    arr_rnd = np.asarray(im_rnd, dtype=np.uint8)
    luma_ref = (0.299 * arr_ref[:, :, 0] + 0.587 * arr_ref[:, :, 1] + 0.114 * arr_ref[:, :, 2]).astype(np.float32)
    luma_rnd = (0.299 * arr_rnd[:, :, 0] + 0.587 * arr_rnd[:, :, 1] + 0.114 * arr_rnd[:, :, 2]).astype(np.float32)

    global_ssim = round(_compute_ssim_luma(luma_ref, luma_rnd), 4)
    mad = round(float(np.abs(arr_ref.astype(np.float32) - arr_rnd.astype(np.float32)).mean()), 3)

    bbox_scores: list[dict[str, Any]] = []
    if text_bboxes:
        img_h, img_w = luma_ref.shape
        sx = img_w / viewport_w
        sy = img_h / viewport_h
        for tb in text_bboxes:
            bb = tb["bbox"]
            x0 = max(0, int(round(bb["x"] * sx)))
            y0 = max(0, int(round(bb["y"] * sy)))
            x1 = min(img_w, max(x0 + 4, int(round((bb["x"] + bb["w"]) * sx))))
            y1 = min(img_h, max(y0 + 4, int(round((bb["y"] + bb["h"]) * sy))))
            score = round(_compute_ssim_luma(luma_ref[y0:y1, x0:x1], luma_rnd[y0:y1, x0:x1]), 4)
            bbox_scores.append({"id": tb["id"], "ssim": score})

    if heatmap_out is not None:
        _save_heatmap(arr_ref, arr_rnd, heatmap_out)

    min_bbox_ssim = min((b["ssim"] for b in bbox_scores), default=global_ssim)
    return {
        "global_ssim": global_ssim,
        "min_text_bbox_ssim": min_bbox_ssim,
        "mean_abs_diff": mad,
        "text_bboxes_checked": len(bbox_scores),
        "worst_bboxes": sorted(bbox_scores, key=lambda x: x["ssim"])[:5],
        "heatmap": str(heatmap_out) if heatmap_out else None,
    }


def run_diff(
    scene_path: str | Path,
    render_dir: str | Path,
    out_dir: str | Path,
    min_global_ssim: float = 0.88,
    min_bbox_ssim: float = 0.72,
    smoke_only: bool = False,
    renderer: str | None = None,
) -> dict[str, Any]:
    sfile = Path(scene_path)
    work_dir = sfile.parent
    rdir = Path(render_dir)
    odir = Path(out_dir)
    scene = json.loads(sfile.read_text(encoding="utf-8"))
    vw = float(scene.get("viewport", {}).get("width", 1280))
    vh = float(scene.get("viewport", {}).get("height", 720))

    problems: list[Any] = []
    warnings: list[Any] = []
    slide_results: list[dict[str, Any]] = []

    # A standalone image comparison keeps its original strict threshold and
    # exit code. It cannot certify PowerPoint without a render receipt.
    smoke_only = smoke_only or (renderer is not None and renderer != "powerpoint_com")
    renderer = renderer or "unspecified"
    effective_min_ssim = min(min_global_ssim, 0.70) if smoke_only else min_global_ssim
    if smoke_only:
        warnings.append({
            "code": f"{renderer}_smoke_only",
            "smoke_ssim_threshold": effective_min_ssim,
            "reason": f"{renderer} used the smoke-test threshold. Microsoft PowerPoint is required for visual_verified=true.",
        })

    for slide in scene.get("slides", []):
        page = int(slide["page"])
        ref_path = work_dir / slide["ref_image"]
        rnd_path = rdir / f"rnd_{page:02d}.png"
        if not ref_path.is_file() or not rnd_path.is_file():
            problems.append(f"slide {page}: missing ref ({ref_path.name}) or render ({rnd_path.name})")
            continue

        text_bboxes: list[dict[str, Any]] = []
        for el in slide.get("elements", []):
            if el["kind"] == "text":
                text_bboxes.append(el)
            elif el["kind"] == "card":
                text_bboxes.extend(el.get("children", []))

        res = compare_pair(
            ref_path,
            rnd_path,
            text_bboxes=text_bboxes,
            viewport_w=vw,
            viewport_h=vh,
            heatmap_out=odir / f"diff_{page:02d}.png",
        )
        res["page"] = page
        slide_results.append(res)

        if res["global_ssim"] < effective_min_ssim:
            problems.append(
                f"slide {page} global SSIM {res['global_ssim']} < threshold {effective_min_ssim}"
            )
        if res["min_text_bbox_ssim"] < min_bbox_ssim:
            warnings.append({
                "code": "low_text_bbox_ssim",
                "page": page,
                "min_text_bbox_ssim": res["min_text_bbox_ssim"],
                "worst_bboxes": res["worst_bboxes"],
            })

    avg_ssim = round(
        sum(s["global_ssim"] for s in slide_results) / max(1, len(slide_results)), 4
    )
    if problems:
        status = "failed"
    elif smoke_only:
        status = "passed_smoke"
    else:
        status = "passed"
    return make_report(
        "visual_diff",
        status,
        problems=problems,
        warnings=warnings,
        metrics={
            "slides_compared": len(slide_results),
            "avg_global_ssim": avg_ssim,
            "min_global_ssim_threshold": min_global_ssim,
            "min_bbox_ssim_threshold": min_bbox_ssim,
            "renderer": renderer,
            "smoke_only": smoke_only,
            "visual_verified": status == "passed" and renderer == "powerpoint_com" and bool(slide_results),
        },
        slides=slide_results,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scene", help="Path to scene.json")
    ap.add_argument("--render-dir", required=True, help="Directory containing rnd_XX.png")
    ap.add_argument("--out-dir", required=True, help="Directory to write diff_XX.png heatmaps")
    ap.add_argument("--min-global-ssim", type=float, default=0.88)
    ap.add_argument("--min-bbox-ssim", type=float, default=0.72)
    ap.add_argument("--smoke-only", action="store_true", help="Compare as a smoke test only (cannot pass visual gate)")
    ap.add_argument("--renderer", choices=["powerpoint_com", "wps_com", "unknown_com", "libreoffice"],
                    help="Provider in the render_pptx report. A fallback renderer forces smoke-only comparison.")
    ap.add_argument("--report", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        report = run_diff(
            args.scene,
            args.render_dir,
            args.out_dir,
            min_global_ssim=args.min_global_ssim,
            min_bbox_ssim=args.min_bbox_ssim,
            smoke_only=args.smoke_only,
            renderer=args.renderer,
        )
    except Exception as exc:
        report = make_report("visual_diff", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "passed_smoke":
        raise SystemExit(EXIT_PASSED_SMOKE)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
