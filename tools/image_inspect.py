"""Local pixel measurements for a host to interpret. No source pixels in observations."""

from __future__ import annotations

from math import dist
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

OBSERVATION_SCHEMA = "memoppt.image-observation/1"
SUPPORTED_ARCHETYPES = (
    "central_hero_infographic", "split_hero_cards", "kpi_dashboard_grid", "process_comparison",
)


def _aspect(ratio: float) -> str:
    if ratio > 1.88:
        return "ultrawide"
    if ratio >= 1.68:
        return "16:9"
    # The interval (1.45, 1.52) has no named class. Use the nearer band.
    if ratio >= (1.45 + 1.52) / 2:
        return "16:10"
    if ratio >= 1.24:
        return "4:3"
    if ratio >= 0.90:
        return "square"
    return "portrait" if ratio >= 0.60 else "tall_poster"


def _hex(rgb) -> str:
    return "#{:02X}{:02X}{:02X}".format(*map(int, rgb))


def _palette(pixels: np.ndarray, bg: np.ndarray) -> dict[str, Any]:
    # Use the actual mean inside each RGB bin so flat brand colors survive unchanged.
    flat = pixels.reshape(-1, 3)
    bins = (flat // 16) @ np.array([256, 16, 1])
    counts = np.bincount(bins)
    top = np.argsort(-counts, kind="stable")[:64]
    top = top[counts[top] > 0]
    sums = np.stack([np.bincount(bins, weights=c) for c in flat.T], axis=1)
    colors = np.rint(sums[top] / counts[top, None]).astype(int)
    swatches = [
        {"hex": _hex(color), "share": round(int(counts[i]) / len(flat), 6)}
        for i, color in zip(top[:12], colors)
    ]
    surface = next((c for c in colors if 6 <= dist(bg, c) <= 52 and np.ptp(c) < 50), bg)
    candidates = [c for c in colors if dist(c, bg) >= 65]
    ladder = []
    for color in candidates:
        if np.ptp(color) >= 36 and all(dist(color, prev) >= 45 for prev in ladder):
            ladder.append(color)
            if len(ladder) == 4:
                break
    if not ladder:
        ladder = candidates[:2] or [bg]
    # Prefer a readable dominant ink to a similarly common pale accent.
    primary = next((c for c in ladder if dist(c, bg) >= 145), ladder[0])
    ladder = [_hex(primary)] + [_hex(c) for c in ladder if not np.array_equal(c, primary)]
    return {
        "background": _hex(bg), "surface": _hex(surface), "primary": ladder[0],
        "accent": ladder[1] if len(ladder) > 1 else ladder[0],
        "accent_2": ladder[2] if len(ladder) > 2 else ladder[-1],
        "ladder": ladder, "swatches": swatches,
    }


def _runs(profile: np.ndarray) -> list[tuple[int, int]]:
    # Join nearby strokes within a line but keep broad gutters separate.
    active = np.flatnonzero(profile >= 0.015)
    if not active.size:
        return []
    runs = np.split(active, np.flatnonzero(np.diff(active) > max(2, len(profile) // 60)) + 1)
    return [(int(run[0]), int(run[-1]) + 1) for run in runs]


def _layout(pixels: np.ndarray, bg: np.ndarray) -> dict[str, Any]:
    h, w = pixels.shape[:2]
    ink = np.abs(pixels - bg).max(axis=2) > 22
    edges = np.zeros_like(ink)
    for axis in (0, 1):
        edges |= np.abs(np.diff(pixels, axis=axis, prepend=pixels.take([0], axis=axis))).max(axis=2) > 18
    rows = _runs(ink.mean(axis=1))
    cols = _runs(ink.mean(axis=0))
    regions = []
    for top, bottom in rows:
        for left, right in _runs(ink[top:bottom].mean(axis=0)):
            patch = ink[top:bottom, left:right]
            regions.append({
                "box": [round(v, 6) for v in (left/w, top/h, (right-left)/w, (bottom-top)/h)],
                "ink_ratio": round(float(patch.mean()), 4),
            })
    return {
        "whitespace_ratio": round(1 - float(ink.mean()), 5),
        "horizontal_bands": [{"y": a/h, "h": (b-a)/h} for a, b in rows],
        "vertical_columns": [{"x": a/w, "w": (b-a)/w} for a, b in cols],
        "edge_density_grid": [
            [round(float(cell.mean()), 5) for cell in np.array_split(row, min(10, w), axis=1)]
            for row in np.array_split(edges, min(10, h))
        ],
        "candidate_regions": regions,
    }


def _grid(rgb: Image.Image, path: Path, dark: bool) -> None:
    preview = rgb.copy()
    draw = ImageDraw.Draw(preview, "RGBA")
    w, h = rgb.size
    font = ImageFont.load_default(size=max(8, min(28, h // 38, w // 36)))
    color = (111, 222, 255, 145) if dark else (0, 65, 120, 130)
    width = max(1, min(w, h) // 600)
    for i in range(11):
        x, y = round(i*(w-1)/10), round(i*(h-1)/10)
        draw.line((x, 0, x, h-1), fill=color, width=width)
        draw.line((0, y, w-1, y), fill=color, width=width)

    def tick(x, y, label):
        l, t, r, b = draw.textbbox((0, 0), label, font=font)
        dx, dy = r-l+4, b-t+4
        x = min(max(0, x-dx//2), w-dx)
        y = min(max(0, y-dy//2), h-dy)
        draw.rounded_rectangle((x, y, x+dx-1, y+dy-1), radius=2, fill=(8, 29, 53, 202))
        draw.text((x+2-l, y+2-t), label, fill="white", font=font)

    for i in range(11):
        tick(round(i*(w-1)/10), 0, f"{i/10:.1f}")
        if i:
            tick(0, round(i*(h-1)/10), f"{i/10:.1f}")
    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path, format="PNG")


def inspect_image(source_path: str | Path, *, grid_out: str | Path | None = None) -> dict[str, Any]:
    path = Path(source_path)
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("unsupported_image")
    if not path.is_file():
        raise ValueError("missing_image")
    try:
        with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as source:
            image = ImageOps.exif_transpose(source)
            alpha = "A" in image.getbands() or "transparency" in image.info
            w, h = image.size
            if w < 200 or h < 120:
                raise ValueError("image_too_small")
            if alpha:
                rgba = image.convert("RGBA")
                rgb = Image.new("RGB", image.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = image.convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("unreadable_image") from exc

    sample = rgb.copy()
    sample.thumbnail((1000, 1000), Image.Resampling.BOX)
    pixels = np.asarray(sample, dtype=np.int16)
    sy, sx = (max(1, n // 40) for n in pixels.shape[:2])
    border = np.concatenate([part.reshape(-1, 3) for part in (
        pixels[:sy], pixels[-sy:], pixels[:, :sx], pixels[:, -sx:],
    )])
    bg = np.median(border, axis=0).astype(np.int16)
    dark = bg @ [0.299, 0.587, 0.114] < 110
    aspect = _aspect(w/h)
    grid = Path(grid_out).resolve() if grid_out is not None else None
    if grid:
        if grid == path.resolve() or (grid.exists() and grid.samefile(path)):
            raise ValueError("grid_overwrites_source")
        _grid(rgb, grid, dark)
    return {
        "schema": OBSERVATION_SCHEMA,
        "dimensions": {
            "width": w, "height": h, "aspect_ratio": round(w/h, 4), "aspect_class": aspect,
            "whole_slide_eligible": aspect in ("16:9", "16:10", "4:3"),
        },
        "has_alpha": alpha, "tone": "dark" if dark else "light",
        "palette": _palette(pixels, bg), "layout_hints": _layout(pixels, bg),
        "provenance": {"geometry_basis": "pixel_measured", "vision_required": True, "source_stored": False},
        "supported_archetypes": list(SUPPORTED_ARCHETYPES),
        "grid_preview": str(grid) if grid else None,
    }


def check_blueprint_pixel_support(blueprint: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    def rgb(color):
        return bytes.fromhex(color[1:])

    palette, style = observation["palette"], blueprint["style"]
    measured = [rgb(s["hex"]) for s in palette.get("swatches", [])]
    measured.extend(rgb(c) for c in palette.get("ladder", []))
    measured.extend(rgb(c) for c in palette.values() if isinstance(c, str))
    overlap = sum(
        any(dist(rgb(style[role]), color) <= 75 for color in measured)
        for role in ("background", "primary", "accent")
    ) / 3
    reasons = [] if observation["dimensions"]["whole_slide_eligible"] else ["aspect_not_slide_eligible"]
    warnings = []
    if observation["tone"] != style["tone"]:
        warnings.append("tone_mismatch")
    if overlap < 0.5:
        warnings.append("low_palette_overlap")
    return {
        "supported": not reasons, "blocking_reasons": reasons,
        "warnings": warnings, "measured_palette_overlap": overlap,
    }
