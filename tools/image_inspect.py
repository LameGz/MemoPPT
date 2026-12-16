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


def _color_bins(pixels: np.ndarray):
    # Use the actual mean inside each RGB bin so flat brand colors survive unchanged.
    flat = pixels.reshape(-1, 3)
    bins = (flat // 16) @ np.array([256, 16, 1])
    counts = np.bincount(bins)
    top = np.argsort(-counts, kind="stable")[:64]
    top = top[counts[top] > 0]
    sums = np.stack([np.bincount(bins, weights=c) for c in flat.T], axis=1)
    colors = np.rint(sums[top] / counts[top, None]).astype(int)
    return bins, counts, top, colors


def _palette(pixels: np.ndarray, bg: np.ndarray, color_bins=None) -> dict[str, Any]:
    bins, counts, top, colors = color_bins or _color_bins(pixels)
    swatches = [
        {"hex": _hex(color), "share": round(int(counts[i]) / len(bins), 6)}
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


def connected_components(mask: np.ndarray, ink: np.ndarray | None = None):
    """Yield (x, y, width, height, ink pixels) for 8-connected horizontal runs.

    When mask is a closing, count only the original ink in each component.
    """
    edges = np.diff(mask, axis=1, prepend=False, append=False)
    ys, xs = np.nonzero(edges)
    spans = xs.reshape(-1, 2).tolist()
    rows = ys[::2].tolist()
    parent = list(range(len(rows)))

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    first = 0
    for i, (left, right) in enumerate(spans):
        prev = rows[i] - 1
        while rows[first] < prev or (rows[first] == prev and spans[first][1] < left):
            first += 1
        j = first
        while rows[j] == prev and spans[j][0] <= right:
            parent[root(j)] = root(i)
            j += 1

    bounds = {}
    for i, (left, right) in enumerate(spans):
        y = rows[i]
        n = right-left if ink is None else int(np.count_nonzero(ink[y, left:right]))
        key = root(i)
        x, top, end, _, count = bounds.get(key, (left, y, right, y, 0))
        bounds[key] = min(x, left), top, max(end, right), y+1, count+n
    for x, y, right, bottom, n in bounds.values():
        yield x, y, right-x, bottom-y, n


def _accent_components(pixels, bg):
    h, w = pixels.shape[:2]
    # Compression and antialiasing can scatter one badge across dozens of
    # low-share RGB bins. Group chromatic pixels by hue before thresholding.
    delta = (pixels-bg).astype(np.int32)
    valid = (np.ptp(pixels, axis=2) >= 36) & ((delta*delta).sum(axis=2) >= 65**2)
    r, g, b = pixels[valid].T
    angle = np.arctan2(np.sqrt(3)*(g-b), 2*r-g-b)
    hue = np.full((h, w), -1, dtype=np.int8)
    hue[valid] = np.rint(angle*6/np.pi).astype(np.int8) % 12
    components = []
    for index, count in enumerate(np.bincount(hue[valid])):
        if count < .0005*w*h:
            continue
        for x, y, a, b, n in connected_components(hue == index):
            if a >= 8 and b >= 6:
                components.append((n, index, x, y, a, b))
    components.sort(key=lambda item: -item[0])
    result = []
    for i, (_, index, x, y, a, b) in enumerate(components[:16], 1):
        aspect = a/b
        shape = "segment"
        if aspect >= 5 or aspect <= .2:
            shape = "strip"
        elif .5 <= aspect <= 2 and a*b < .015*w*h:
            shape = "badge"
        box = [round(v, 6) for v in (x/w, y/h, a/w, b/h)]
        selected = pixels[y:y+b, x:x+a][hue[y:y+b, x:x+a] == index]
        color = _hex(np.median(selected, axis=0))
        result.append({"id": f"A{i}", "hex": color, "box": box, "shape": shape})
    return result


def _layout(pixels: np.ndarray, bg: np.ndarray, color_bins=None) -> dict[str, Any]:
    pixels = pixels.astype(np.int16, copy=False)
    h, w = pixels.shape[:2]
    ink = np.abs(pixels - bg).max(axis=2) > 22
    body = ink[int(.16*h):int(.86*h)+1]
    body_cols = _runs(body.mean(axis=0))
    bins, counts, top, colors = color_bins or _color_bins(pixels)
    components = _accent_components(pixels, bg)
    accents = []
    for index, color in zip(top, colors):
        share = int(counts[index]) / (w*h)
        if share < .002:
            break
        if np.ptp(color) < 36 or dist(color, bg) < 65:
            continue
        ys, xs = np.nonzero(bins.reshape(h, w) == index)
        bbox = (xs.min()/w, ys.min()/h, (np.ptp(xs)+1)/w, (np.ptp(ys)+1)/h)
        accents.append({"hex": _hex(color), "share": round(share, 6),
                        "bbox": [round(float(n), 6) for n in bbox]})
        if len(accents) == 8:
            break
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
        "ink_grid": [[round(float(cell.mean()), 4) for cell in np.array_split(row, 12, axis=1)]
                     for row in np.array_split(ink, 8)],
        "detected_body_columns": sum(b-a >= .04*w for a, b in body_cols),
        "accent_color_coverage": accents,
        "accent_components": components,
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


def load_rgb_image(source_path: str | Path) -> tuple[Image.Image, bool]:
    """Decode at native resolution, orient, and composite transparency on white."""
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

    return rgb, alpha


def border_background(pixels: np.ndarray) -> np.ndarray:
    sy, sx = (max(1, n // 40) for n in pixels.shape[:2])
    border = np.concatenate([part.reshape(-1, 3) for part in (
        pixels[:sy], pixels[-sy:], pixels[:, :sx], pixels[:, -sx:],
    )])
    return np.median(border, axis=0).astype(np.int16)


def inspect_image(source_path: str | Path, *, grid_out: str | Path | None = None) -> dict[str, Any]:
    path = Path(source_path)
    rgb, alpha = load_rgb_image(path)
    w, h = rgb.size
    sample = rgb.copy()
    sample.thumbnail((1000, 1000), Image.Resampling.BOX)
    pixels = np.asarray(sample, dtype=np.int16)
    bg = border_background(pixels)
    dark = bg @ [0.299, 0.587, 0.114] < 110
    aspect = _aspect(w/h)
    grid = Path(grid_out).resolve() if grid_out is not None else None
    if grid:
        if grid == path.resolve() or (grid.exists() and grid.samefile(path)):
            raise ValueError("grid_overwrites_source")
        _grid(rgb, grid, dark)
    color_bins = _color_bins(pixels)
    return {
        "schema": OBSERVATION_SCHEMA,
        "dimensions": {
            "width": w, "height": h, "aspect_ratio": round(w/h, 4), "aspect_class": aspect,
            "whole_slide_eligible": aspect in ("16:9", "16:10", "4:3"),
        },
        "has_alpha": alpha, "tone": "dark" if dark else "light",
        "palette": _palette(pixels, bg, color_bins), "layout_hints": _layout(pixels, bg, color_bins),
        "provenance": {"geometry_basis": "pixel_measured", "vision_required": True, "source_stored": False},
        "supported_archetypes": list(SUPPORTED_ARCHETYPES),
        "grid_preview": str(grid) if grid else None,
    }


def _cell_weights(start, size, count, margin=0):
    pos = np.arange(count)
    return np.maximum(0, np.minimum(pos+1, (start+size+margin)*count)
                      - np.maximum(pos, (start-margin)*count))


def _grid_mean(grid, box, margin):
    """Area-weighted mean, including partial cells at the edges of the box."""
    x, y, w, h = box
    rows, cols = grid.shape
    wx, wy = _cell_weights(x, w, cols, margin), _cell_weights(y, h, rows, margin)
    return float(wy @ grid @ wx) / max(1e-9, wx.sum()*wy.sum())


def _reference_grid(hints):
    if hints.get("ink_grid"):
        return np.asarray(hints["ink_grid"], dtype=float)
    # Reconstruct approximate cell densities from older region-only observations.
    grid = np.zeros((8, 12))
    for region in hints.get("candidate_regions", []):
        x, y, w, h = region["box"]
        dx, dy = _cell_weights(x, w, 12), _cell_weights(y, h, 8)
        grid += np.outer(dy, dx) * region.get("ink_ratio", 1)
    return np.minimum(grid, 1)


def _body_columns(boxes):
    spans = sorted((x, x+w) for x, y, w, h in boxes if .16 <= y+h/2 <= .86 and w <= .55)
    count, right = 0, -1
    for left, end in spans:
        if left >= right - 1e-6:
            count += 1
        right = max(right, end)
    return count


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
    hints = observation.get("layout_hints", {})
    blocks = blueprint.get("blocks", [])
    parents = {b["parent"] for b in blocks if b.get("parent")}
    leaves = [b for b in blocks if b["kind"] != "group" or
              (b.get("id") not in parents and not b.get("children"))]
    boxes = [b["box"] for b in (leaves if blocks else blueprint.get("regions", []))]
    grid = _reference_grid(hints)
    rows, cols = grid.shape
    active = [((j+.5)/cols, (i+.5)/rows) for i, j in np.argwhere(grid >= .035).tolist()]
    covered = sum(any(x-.04 <= cx <= x+w+.04 and y-.04 <= cy <= y+h+.04
                      for x, y, w, h in boxes) for cx, cy in active)
    coverage = covered / max(1, len(active))
    large = [b for b in boxes if b[2]*b[3] >= .015]
    empty = sum(int(_grid_mean(grid, b, .03) < .012) for b in large) / max(1, len(large))
    bp_cols, obs_cols = _body_columns(boxes), hints.get("detected_body_columns", 0)
    delta = abs(bp_cols-obs_cols) if min(bp_cols, obs_cols) >= 2 else 0

    colors = [rgb(style[k]) for k in ("primary", "accent", "accent_2") if style.get(k)]
    colors.extend(rgb(c) for c in style.get("ladder", []))
    brand_swatches = [s for s in hints.get("accent_color_coverage", []) if s["share"] >= .004]
    brands = [rgb(s["hex"]) for s in brand_swatches]
    brand_share_total = sum(float(s["share"]) for s in brand_swatches)
    brand = sum(any(dist(b, c) <= 85 for c in colors) for b in brands)/len(brands) if brands else 1.0
    tone_mismatch = observation["tone"] != style["tone"]
    score = .30*coverage + .20*(1-empty) + .25*overlap + .25*brand
    if delta >= 2:
        score -= .15
    elif delta == 1:
        score -= .08
    if tone_mismatch:
        score -= .20
    score = round(max(0., min(1., score)), 6)
    eligible = observation["dimensions"]["whole_slide_eligible"]
    reasons = [] if eligible else ["aspect_not_slide_eligible"]
    if len(active) >= 3 and coverage < .35:
        reasons.append("low_layout_ink_coverage")
    if active and len(boxes) >= 3 and empty > .55:
        reasons.append("hallucinated_empty_blocks")
    if active and score < .50:
        reasons.append("reference_structure_mismatch")
    if eligible and tone_mismatch and overlap < .34:
        reasons.append("tone_and_palette_mismatch")
    if eligible and brands and brand_share_total >= .005 and brand == 0.0 and overlap < .67:
        reasons.append("brand_palette_mismatch")
    if eligible and delta >= 2 and brand < .5:
        reasons.append("column_structure_mismatch")
    warnings = []
    if tone_mismatch:
        warnings.append("tone_mismatch")
    if overlap < 0.5:
        warnings.append("low_palette_overlap")
    if delta:
        warnings.append("column_count_mismatch")
    if brand < .5:
        warnings.append("brand_accent_missing")
    body = [b for b in blocks if b["kind"] != "group"]
    if len(body) >= 5 and not blueprint.get("relations"):
        warnings.append("zero_relations_on_complex_graph")
    evidence = [b.get("evidence") or b for b in blocks]
    if evidence and all(e.get("confidence") == .8 and e.get("basis") == "host_inferred" for e in evidence):
        warnings.append("default_confidence_only")
    framed = [b for b in body if b.get("frame", "none") != "none" or .16 <= b["box"][1]+b["box"][3]/2 <= .86]
    if len(framed) >= 3 and all(b.get("header", "none") == "none" for b in framed):
        warnings.append("header_all_none")
    return {
        "supported": not reasons, "blocking_reasons": reasons,
        "warnings": warnings, "measured_palette_overlap": overlap,
        "layout_ink_coverage": coverage, "empty_block_ratio": empty, "body_column_count": bp_cols,
        "brand_color_match": brand, "column_count_delta": delta, "reference_alignment_score": score,
    }
