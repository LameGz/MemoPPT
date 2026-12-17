"""Native-resolution visual coverage audit. Only geometry and counts leave the detectors."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

if __package__:
    from .image_inspect import border_background, connected_components, load_rgb_image
else:
    from image_inspect import border_background, connected_components, load_rgb_image

AUDIT_SCHEMA = "memoppt.blueprint-audit/1"


def _rect(box, size, pad=0):
    x, y, w, h = box
    width, height = size
    return (max(0, round(x*width)-pad), max(0, round(y*height)-pad),
            min(width, round((x+w)*width)+pad), min(height, round((y+h)*height)+pad))


def _box(rect, size):
    x, y, r, b = rect
    w, h = size
    return [round(v, 6) for v in (x/w, y/h, (r-x)/w, (b-y)/h)]


def _runs(active, gap=0):
    positions = np.flatnonzero(active)
    cuts = np.flatnonzero(np.diff(positions) > gap+1) + 1
    return [(int(s[0]), int(s[-1])+1) for s in np.split(positions, cuts) if s.size]


def _morph(mask, width, height, *, dilate):
    """Separable flat rectangular kernel with neutral boundary values."""
    op = np.logical_or if dilate else np.logical_and
    for axis, radius in ((1, width//2), (0, height//2)):
        source = mask if axis else mask.T
        result = source.copy()
        for d in range(1, radius+1):
            op(result[:, d:], source[:, :-d], out=result[:, d:])
            op(result[:, :-d], source[:, d:], out=result[:, :-d])
        mask = result if axis else result.T
    return mask


def _smooth_edge_ramp(pixels, x, y, a, d):
    # A linear ramp separates into two edge bands around the border median.
    # Require a continuous tone change, so a solid sidebar stays reviewable.
    h, w = pixels.shape[:2]
    if d == h and (x == 0 or x+a == w):
        profile = np.median(pixels[:, x:x+a], axis=0)
    elif a == w and (y == 0 or y+d == h):
        profile = np.median(pixels[y:y+d], axis=1)
    else:
        return False
    return np.ptp(profile, axis=0).max() >= 8 and np.abs(np.diff(profile, axis=0)).max() <= 3


def _outer(pixels, leaves, omissions, size):
    w, h = size
    ink = np.abs(pixels-border_background(pixels)).max(axis=2) > 22
    total = int(ink.sum())
    skipped = [o for o in omissions if o["status"] in ("omitted", "ignored")]
    for block in leaves + skipped:
        x, y, r, b = _rect(block["box"], size, 4)
        ink[y:b, x:r] = False
    closed = _morph(_morph(ink, 13, 5, dilate=True), 13, 5, dilate=False)
    regions = []
    suppressed = False
    residual = int(ink.sum())
    for x, y, a, d, n in connected_components(closed, ink):
        if a < 18 or d < 6 or n < 80:
            continue
        if a*d > .40*w*h or (a > .85*w and d > .70*h) or _smooth_edge_ramp(pixels, x, y, a, d):
            suppressed = True
            residual -= n
            continue
        regions.append(dict(scope="outer", detector="outer_residual_ink", severity="warning",
                            box=_box((x, y, x+a, y+d), size), ink_px=n))
    regions.sort(key=lambda item: -item["ink_px"])
    return regions[:12], round(residual/max(1, total), 6), suppressed


def _card(p, props, emit):
    h, w = p.shape[:2]
    # Look above the search boundary so a strip crossing it isn't truncated.
    start = max(0, round(.72*h)-36)
    saturated = np.ptp(p[start:], axis=2) >= 35
    strips = [(x, y+start, x+a, y+start+d)
              for x, y, a, d, n in connected_components(saturated)
              if y+start+d > .72*h and a >= .50*w and 8 <= d <= 36 and n >= .45*a*d]
    body = p[:min((s[1] for s in strips), default=h), w//5:]
    ink = np.abs(body-border_background(body)).max(axis=2) > 35
    bands = sum(b-y >= 2 for y, b in _runs(ink.mean(axis=1) >= .05, gap=1))
    if strips and props.get("bottom_strip"):
        return
    if strips:
        emit("card_bottom_strip_and_bands", max(strips, key=lambda s: s[2]-s[0]), bands=bands)
    elif bands >= 4 and props.get("variant") == "prose" and not (props.get("bullets") or props.get("bullet_style")):
        emit("card_bottom_strip_and_bands", severity="warning", bands=bands)


def _flow(p, props, emit, normalize):
    if props.get("alert_markers"):
        return
    red = (p[:, :, 0] >= 140) & (p[:, :, 0]-p[:, :, 1:].max(axis=2) >= 45)
    badges = [(x, y, x+w, y+h) for x, y, w, h, n in connected_components(red)
              if 12 <= w <= 42 and 12 <= h <= 42 and .5 <= w/h <= 1.9 and n >= .25*w*h]
    # Join markers along a common horizontal or vertical axis.
    for axis in (1, 0):
        while len(badges) >= 2:
            def aligned(rect):
                center = (rect[axis]+rect[axis+2])/2
                return [b for b in badges if b[axis] <= center < b[axis+2]]

            group = max(map(aligned, badges), key=len)
            if len(group) < 2:
                break
            group.sort(key=lambda b: b[1-axis])
            xs, ys, rs, bs = zip(*group)
            emit("flow_alert_markers", (min(xs), min(ys), max(rs), max(bs)),
                 badge_boxes=[normalize(b) for b in group], count=len(group))
            badges = [b for b in badges if b not in group]


def _stat(p, props, emit):
    if props.get("sparkline"):
        return
    ink = np.abs(p-border_background(p)).max(axis=2) > 22
    for x, y, w, h, n in connected_components(ink):
        if w < .24*p.shape[1] or not 8 <= h <= 34 or not .04 <= n/(w*h) <= .36:
            continue
        stroke = ink[y:y+h, x:x+w]
        if np.var(stroke.argmax(axis=0)) > 0:
            emit("stat_mini_sparkline", (x, y, x+w, y+h))


def _line_bars(p, emit):
    solid = (np.ptp(p, axis=2) >= 35) & (np.abs(p-border_background(p)).max(axis=2) > 22)
    # Use a 5-pixel kernel so a qualifying 6-pixel bar survives erosion.
    opened = _morph(_morph(solid, 5, 9, dilate=False), 5, 9, dilate=True)
    bars = sorted((x, y, x+w, y+h) for x, y, w, h, n in connected_components(opened)
                  if w >= 6 and h >= 18 and h >= 1.2*w and n >= .55*w*h)
    # A crossing line can split a column into two pieces at the same x.
    columns = []
    for x, y, r, b in bars:
        if columns and x < columns[-1][2]:
            l, t, end, bottom = columns[-1]
            columns[-1] = l, min(t, y), max(end, r), max(bottom, b)
        else:
            columns.append((x, y, r, b))
    if len(columns) >= 4:
        xs, ys, rs, bs = zip(*columns)
        gaps = np.diff([(l+r)/2 for l, r in zip(xs, rs)])
        if np.count_nonzero(np.abs(gaps-np.median(gaps)) <= .3*np.median(gaps)) >= max(3, .7*len(gaps)):
            emit("line_chart_has_bars", (min(xs), min(ys), max(rs), max(bs)), count=len(columns))


def _delta_columns(ink, emit):
    h, w = ink.shape
    x, y = int(.74*w), int(.15*h)
    zone = ink[y:int(.90*h), x:]
    columns = []
    for l, r in _runs(zone.mean(axis=0) > .02, gap=4):
        if r-l < 6:
            continue
        bands = _runs(zone[:, l:r].mean(axis=1) >= .10, gap=2)
        rows = [(t, b) for t, b in bands if 4 <= b-t <= .12*h]
        if len(rows) >= 4:
            columns.append((l, r, rows))
    for i, (left, _, rows) in enumerate(columns):
        for _, right, other in columns[i+1:]:
            aligned = [(a, b) for a, b in rows if any(a < d and c < b for c, d in other)]
            if len(aligned) >= 4:
                emit("chart_adjacent_delta_columns",
                     (x+left, y+aligned[0][0], x+right, y+aligned[-1][1]),
                     severity="warning", columns=2, rows=len(aligned))
                return


def _horizontal_bars(p, props, emit):
    h, w = p.shape[:2]
    bg = border_background(p)
    ink = np.abs(p-bg).max(axis=2) > 65
    # The detector requires two aligned columns. One reconstructed comparison
    # must not account for a second baseline that the binding cannot supply.
    if w >= 360 and props.get("delta_cols", 0) < 2:
        _delta_columns(ink, emit)
    declared = props.get("count", props.get("categories_count"))
    if not declared:
        return
    # Measure contiguous solid ink, including neutral bars. Join nearby series
    # within a group, but exclude full-width headers touching the plot edge.
    zone = ink[:, int(.18*w):int(.55*w)]
    solid = _morph(zone, 15, 1, dilate=False)
    gap = max(4, round(.015*h)) if props.get("series_count", 1) > 1 else 1
    bands = [(a, b) for a, b in _runs(solid.mean(axis=1) > .12, gap)
             if b-a >= 5 and not (a == 0 and ink[a:b].mean() > .90)]
    if len(bands) >= 2 and len(bands) != declared:
        emit("chart_bar_count_mismatch", severity="warning",
             observed_count=len(bands), declared_count=declared)


def _table(p, props, emit):
    rows, cols = props.get("rows"), props.get("cols")
    if not rows or not cols:
        return

    def rules(axis, threshold):
        gradient = np.abs(np.diff(p, axis=axis)).max(axis=2)
        long = (gradient >= threshold).mean(axis=1-axis) >= .60
        return [(a+b)/2 for a, b in _runs(long, gap=3)]

    horizontal, vertical = rules(0, 5), rules(1, 8)
    h, w = p.shape[:2]
    if len(horizontal) < 3 or len(vertical) < 2:
        return
    # A filled header may lack a top rule. A cropped right edge may lack a
    # closing rule. Count the intervals inside the box, excluding the header.
    open_top = horizontal[0] > .18*h
    open_right = vertical[-1] < .94*w
    observed_rows = len(horizontal)-2+int(open_top)
    observed_cols = len(vertical)-1+int(open_right)
    if (observed_rows, observed_cols) != (rows, cols):
        emit("table_grid_count_mismatch", severity="warning",
             confidence="medium" if open_top or open_right else "high",
             observed_grid={"rows": observed_rows, "cols": observed_cols},
             declared_grid={"rows": rows, "cols": cols})


def _intra(pixels, size, block, findings):
    kind = block["kind"]
    props = block.get("props", {})
    x, y, r, b = _rect(block["box"], size, 6 if kind == "table" else 0)
    if kind == "flow":
        y = max(0, y-round(.05*size[1]))
    p = pixels[y:b, x:r]
    if not p.size:
        return

    def normalize(rect):
        l, t, right, bottom = rect
        return _box((l+x, t+y, right+x, bottom+y), size)

    def emit(detector, rect=None, severity="high", **details):
        findings.append(dict(scope="intra", block_id=block["id"], detector=detector,
                             severity=severity, box=normalize(rect) if rect else block["box"], **details))

    if (kind == "text" and props.get("variant") in ("prose", "note")
            and block.get("frame") not in ("solid", "chevron") and b-y >= size[1]*90/720):
        _card(p, props, emit)
    elif kind == "flow":
        _flow(p, props, emit, normalize)
    elif kind == "stat":
        _stat(p, props, emit)
    elif kind == "chart":
        if props.get("chart_kind") == "line_series":
            _line_bars(p, emit)
        elif props.get("chart_kind") in ("bar_grouped", "hbar_compare"):
            _horizontal_bars(p, props, emit)
    elif kind == "table":
        _table(p, props, emit)


def _matches(box, omitted):
    x, y, w, h = box
    l, t, a, b = omitted
    if l <= x+w/2 <= l+a and t <= y+h/2 <= t+b:
        return True
    intersection = max(0, min(x+w, l+a)-max(x, l))*max(0, min(y+h, t+b)-max(y, t))
    return intersection >= .25*(w*h+a*b-intersection)


def _overlay(image, path, leaves, omissions, findings):
    w, h = image.size
    canvas = Image.new("RGB", (w, h+34), "#0F172A")
    canvas.paste(image, (0, 34))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=9 if w < 260 else 11)
    colors = {"block": "#16A34A", "outer": "#DC2626", "intra": "#EA580C", "omission": "#64748B"}
    x = 8
    for name, color in colors.items():
        draw.rectangle((x, 5, x+8, 13), fill=color)
        draw.text((x+12, 3), name, fill="white", font=font)
        x += 18 + round(draw.textlength(name, font=font))

    def mark(box, category, label):
        x, y, r, b = _rect(box, image.size)
        color = colors[category]
        width = 3 if category in ("outer", "intra") else 2
        draw.rectangle((x, y+34, max(x, r-1), max(y, b-1)+34), outline=color, width=width)
        length = round(draw.textlength(label, font=font))+8
        left, top = max(0, min(x, w-length)), y+19
        draw.rounded_rectangle((left, top, left+length-1, top+14), radius=4, fill=color)
        draw.text((left+4, top+1), label, font=font, fill="white")

    for block in leaves:
        mark(block["box"], "block", f"{block['id']}:{block['kind']}")
    for item in omissions:
        mark(item["box"], "omission", f"{item['id']}:{item['status']}")
    for item in findings:
        if "accounted_by" in item:
            continue
        label = item["id"] if item["scope"] == "outer" else f"{item['id']}:{item['detector']}"
        for box in item.get("badge_boxes", [item["box"]]):
            mark(box, item["scope"], label)
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, format="PNG")


def audit_blueprint(source_path: str | Path, blueprint: dict[str, Any], *,
                    overlay_out: str | Path | None = None) -> dict[str, Any]:
    """Find unexplained ink and structural discrepancies without recognizing text."""
    overlay = Path(overlay_out).resolve() if overlay_out is not None else None
    if overlay and (overlay == Path(source_path).resolve()
                    or (overlay.exists() and overlay.samefile(source_path))):
        raise ValueError("overlay_overwrites_source")
    image, _ = load_rgb_image(source_path)
    pixels = np.asarray(image, dtype=np.int16)
    blocks = blueprint.get("blocks", [])
    omissions = blueprint.get("omitted_elements", [])
    parents = {b["parent"] for b in blocks if b.get("parent")}
    leaves = [b for b in blocks if not b.get("children") and b.get("id") not in parents]
    findings, ratio, suppressed = _outer(pixels, leaves, omissions, image.size)
    for block in leaves:
        _intra(pixels, image.size, block, findings)
    for index, finding in enumerate(findings, 1):
        finding["id"] = f"F{index:02}"
        for item in omissions:
            if item["status"] in ("omitted", "approximated", "ignored") and _matches(finding["box"], item["box"]):
                finding["accounted_by"] = item["id"]
                break
    pending = [f for f in findings if "accounted_by" not in f]
    ignored = sum(o["status"] == "ignored" for o in omissions)
    metrics = {
        "declared_blocks": len(blocks),
        "outer_residual_ink_ratio": ratio,
        "unaccounted_outer_count": sum(f["scope"] == "outer" for f in pending),
        "unaccounted_intra_count": sum(f["scope"] == "intra" for f in pending),
        "accounted_finding_count": len(findings)-len(pending),
        "omitted_count": len(omissions)-ignored,
        "omitted_critical_count": sum(o.get("importance") == "critical" and o["status"] != "ignored"
                                      for o in omissions),
        "ignored_count": ignored,
        "background_gradient_suppressed": suppressed,
    }
    if overlay:
        _overlay(image, overlay, leaves, omissions, findings)
    return {
        "schema": AUDIT_SCHEMA,
        "completeness_status": "needs_review" if pending else "partial_explicit" if omissions else "complete",
        "metrics": metrics,
        "findings": findings,
        "overlay_path": str(overlay) if overlay else None,
    }
