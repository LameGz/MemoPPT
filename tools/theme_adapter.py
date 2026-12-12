"""Make re-bound text readable after omitting a source background.

Measure the solid color at the center of each text box in paint order. This
fast check complements, and cannot replace, the final rendered review.
"""

from __future__ import annotations

from copy import deepcopy

from adaptive_render import _safe_css_font


def _luminance(color):
    rgb = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


def _behind(node, panels, bg):
    x, y, w, h = node["box"]
    for (xx, yy, ww, hh), fill in reversed(panels):
        if xx <= x + w / 2 <= xx + ww and yy <= y + h / 2 <= yy + hh:
            return fill
    return bg


def _recolor(node, theme):
    if node["fill"]:
        _, _, w, h = node["box"]
        if node["kind"] == "text":
            key = "accent_soft"
        elif min(w, h) <= 10:
            key = "accent"
        elif w * h > 1280 * 720 * 0.8:
            key = "bg"
        else:
            key = "surface"
        node["fill"] = theme[key]
    if node.get("line"):
        node["line"] = theme["border"]
    role = node.get("role")
    for i, run in enumerate(node.get("runs", [])):
        major = role in ("title", "value", "banner") or run["bold"]
        run["font"] = _safe_css_font(theme["font_major" if major else "font_minor"])
        key = "text"
        if role == "value" and i == 0:
            key = "accent"
        elif role in ("footer", "source", "page_number", "unit") or (role == "text" and run["pt"] < 13):
            key = "muted"
        run["color"] = theme[key]


def adapt(layout, theme):
    result = deepcopy(layout)
    if theme:
        result["background"] = theme["bg"]
    fixes = 0
    panels = []
    for n in result["nodes"]:
        if n["kind"] == "group":
            continue
        if theme:
            _recolor(n, theme)
        if n.get("fill"):
            panels.append((n["box"], n["fill"]))
        if not n.get("runs"):
            continue
        bg = _behind(n, panels, result["background"])
        for run in n["runs"]:
            if contrast(run.get("color") or "#172033", bg) < 4.5:
                replacement = (theme or {}).get("text", "#172033")
                if contrast(replacement, bg) < 4.5:
                    replacement = max(("#FFFFFF", "#000000"), key=lambda c: contrast(c, bg))
                run["color"] = replacement
                fixes += 1
    return result, fixes
