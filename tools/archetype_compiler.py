"""Validate source-free visual blueprints and reflow new bindings into editable slides.

Compiler 2.0 adds the ``editorial`` profile (default):

* the hero visual sits on a text-free SVG halo (radial glow, dashed orbit ring,
  radially fading dot field) instead of a grey mat;
* ``regions`` are solved into 1280x720 safe-area zones (:func:`solve_zones`) and
  ``relations`` become text-free SVG leader lines that end on the hero outline;
* surfaces follow a four-tier grammar - T0 frameless text, T1 hairline cards,
  T2 tinted panels and a single solid T3 emphasis - with at most five boxes;
* metric stacks draw text-free ratio bars (same unit, all positive) or rank
  ticks (otherwise) from ``fact_values`` without printing any extra number.

``profile="classic"`` reproduces the 1.0 markup byte for byte.
"""

from __future__ import annotations

from html import escape
import math
import re
from typing import Any

BLUEPRINT_SCHEMA = "memoppt.blueprint/1"
COMPILER_VERSION = "2.0"
PROFILES = ("editorial", "classic")
ARCHETYPES = (
    "central_hero_infographic", "split_hero_cards", "kpi_dashboard_grid", "process_comparison",
)
_INTENTS = dict(zip(ARCHETYPES, ("evidence_media", "evidence_media", "metrics", "sequence")))
_CANVAS = {"aspect": "16:9", "width_px": 1280, "height_px": 720}
_PROVENANCE = {
    "origin": "image_host_inferred", "geometry_basis": "host_estimated", "source_content": "excluded",
}
_FORBIDDEN = {
    "text", "content", "body", "title", "subtitle", "ocr", "source_image", "base64",
    "html", "css", "script", "url", "href", "src",
}
_UNSAFE = re.compile(r"https?://|data:|<script|<iframe|<div|javascript:", re.I)
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_ROLES = {
    "header", "title", "subtitle", "headline", "hero", "hero_visual", "visual", "image",
    "metrics", "metric", "kpi", "kpi_row", "metric_row", "metrics_row", "metric_strip",
    "cards", "card", "card_row", "cards_row", "card_grid", "card_stack", "callouts", "callout",
    "steps", "step", "process", "process_steps", "comparison", "compare", "columns", "column",
    "explanation", "hero_visual_slot", "evidence", "diagram", "chart", "summary", "takeaway", "banner", "footer", "label",
}
_RELATIONS = ("explains", "evidence", "leads_to", "summarizes", "contrasts")
# Slot name -> (minimum, maximum, default)
_LIMITS = {
    "central_hero_infographic": {"metrics_count": (2, 4, 3), "cards_count": (2, 3, 3), "callout_count": (2, 4, 4)},
    "split_hero_cards": {"cards_count": (2, 4, 3)},
    "kpi_dashboard_grid": {"metrics_count": (2, 4, 3), "cards_count": (2, 3, 2)},
    "process_comparison": {"steps_count": (3, 5, 4), "columns_count": (2, 3, 2)},
}
_COUNTS = {k: k + "_count" for k in ("metrics", "cards", "steps", "columns")}
_COUNTS["callouts"] = "callout_count"


def _check_tree(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or (k.lower() in _FORBIDDEN and path + (k,) != ("style", "text")):
                raise ValueError("forbidden_blueprint_key")
            _check_tree(v, path + (k,))
    elif isinstance(value, list):
        for v in value:
            _check_tree(v, path + ("[]",))
    elif isinstance(value, str) and _UNSAFE.search(value):
        raise ValueError("forbidden_blueprint_value")


def _only(obj, allowed, code):
    if not isinstance(obj, dict) or obj.keys() - allowed:
        raise ValueError(code)


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("invalid_style_color")
    return value.upper()


def _luminance(hex_color):
    channels = (n / 255 for n in bytes.fromhex(hex_color[1:]))
    linear = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722)))


def _contrast(a, b):
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


def _style(raw):
    required = {"background", "surface", "primary", "accent", "text", "muted"}
    _only(raw, required | {"tone", "accent_2", "ladder"}, "invalid_style")
    if raw.get("tone") not in ("light", "dark") or not required.issubset(raw):
        raise ValueError("invalid_style")
    result = {k: _color(v) for k, v in raw.items() if k not in ("tone", "ladder")}
    result["tone"] = raw["tone"]
    if "ladder" in raw:
        ladder = raw["ladder"]
        if not isinstance(ladder, list) or not 2 <= len(ladder) <= 6:
            raise ValueError("invalid_style_ladder")
        result["ladder"] = [_color(v) for v in ladder]
    if (min(_contrast(result["text"], result[k]) for k in ("background", "surface")) < 4.5
            or _contrast("#FFFFFF", result["primary"]) < 4.5):
        raise ValueError("low_contrast_style")
    return result


def _box(value):
    if not isinstance(value, list) or len(value) != 4 or not all(
        type(v) in (int, float) and 0 <= v <= 1.001 for v in value
    ):
        raise ValueError("invalid_blueprint_box")
    x, y, w, h = value
    if w <= 0 or h <= 0 or x+w > 1.001 or y+h > 1.001:
        raise ValueError("invalid_blueprint_box")
    return list(value)


def _slots(kind, raw):
    limits = _LIMITS[kind]
    _only(raw, set(limits) | {"hero_visual_slot"}, "invalid_slots")
    slots = {}
    for key, (lo, hi, default) in limits.items():
        count = raw.get(key, default)
        if type(count) is not int or not lo <= count <= hi:
            raise ValueError("invalid_slot_capacity: " + key)
        slots[key] = count
    required = kind in ARCHETYPES[:2]
    if "hero_visual_slot" not in raw:
        if required:
            raise ValueError("missing_hero_visual_slot")
        return slots
    hero = raw["hero_visual_slot"]
    _only(hero, {"asset_policy", "framing", "box", "callout_count"}, "invalid_hero_visual_slot")
    if hero.get("asset_policy") != "new_text_free_asset":
        raise ValueError("invalid_asset_policy")
    framing = hero.get("framing", None if required else "center")
    allowed = ("left", "right") if kind == "split_hero_cards" else ("left", "right", "center")
    if framing not in allowed:
        raise ValueError("invalid_hero_framing")
    slot = {"asset_policy": "new_text_free_asset", "framing": framing}
    if "callout_count" in hero:
        count = hero["callout_count"]
        if type(count) is not int or count != slots.get("callout_count"):
            raise ValueError("invalid_hero_callout_count")
        slot["callout_count"] = count
    if "box" in hero:
        slot["box"] = _box(hero["box"])
    slots["hero_visual_slot"] = slot
    return slots


def validate_blueprint(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema") != BLUEPRINT_SCHEMA:
        raise ValueError("invalid_blueprint_schema")
    _check_tree(raw)
    _only(raw, {"schema", *_PROVENANCE, "archetype", "canvas", "style", "slots", "regions", "relations"},
          "unknown_blueprint_key")
    kind = raw.get("archetype")
    if kind not in ARCHETYPES:
        raise ValueError("unsupported_archetype")
    if raw.get("canvas", _CANVAS) != _CANVAS:
        raise ValueError("invalid_blueprint_canvas")
    style = _style(raw.get("style"))
    slots = _slots(kind, raw.get("slots", {}))
    if not isinstance(raw.get("regions"), list) or not raw["regions"]:
        raise ValueError("missing_blueprint_regions")
    ids, regions = set(), []
    for r in raw["regions"]:
        _only(r, {"id", "role", "box"}, "invalid_blueprint_region")
        key, role = r.get("id"), r.get("role")
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in ids:
            raise ValueError("invalid_region_id")
        if not isinstance(role, str) or role not in _ROLES:
            raise ValueError("invalid_region_role")
        x, y, w, h = box = _box(r.get("box"))
        for prev in regions:
            a, b, c, d = prev["box"]
            dx = max(0, min(x+w, a+c) - max(x, a))
            dy = max(0, min(y+h, b+d) - max(y, b))
            if dx * dy > (0.02 + 1e-12) * min(w*h, c*d):
                raise ValueError("overlapping_blueprint_regions")
        ids.add(key)
        regions.append({"id": key, "role": role, "box": box})
    relations = raw.get("relations", [])
    if not isinstance(relations, list):
        raise ValueError("invalid_blueprint_relations")
    for rel in relations:
        _only(rel, {"from", "to", "kind"}, "invalid_blueprint_relation")
        a, b = rel.get("from"), rel.get("to")
        if (not isinstance(a, str) or not isinstance(b, str) or a not in ids or b not in ids
                or a == b or rel.get("kind") not in _RELATIONS):
            raise ValueError("invalid_blueprint_relation")
    return {
        "schema": BLUEPRINT_SCHEMA, **_PROVENANCE, "archetype": kind, "canvas": dict(_CANVAS),
        "style": style, "slots": slots, "regions": regions, "relations": [dict(r) for r in relations],
    }


# ---------------------------------------------------------------------------
# Design tokens (reused by design_recipe.py)
# ---------------------------------------------------------------------------

def _rgb(hex_color):
    return tuple(bytes.fromhex(hex_color[1:]))


def _mix(a, b, t):
    return "#" + "".join(f"{max(0, min(255, round(x + (y - x) * t))):02X}" for x, y in zip(_rgb(a), _rgb(b)))


def _ensure_contrast(fg: str, bg: str, ratio: float = 4.5) -> str:
    """Return ``fg`` nudged toward black or white until it reaches ``ratio`` against ``bg``."""
    fg, bg = _color(fg), _color(bg)
    if _contrast(fg, bg) >= ratio:
        return fg
    target = "#000000" if _contrast("#000000", bg) >= _contrast("#FFFFFF", bg) else "#FFFFFF"
    for step in range(1, 21):
        candidate = _mix(fg, target, step / 20)
        if _contrast(candidate, bg) >= ratio:
            return candidate
    return target


def derive_tokens(style: dict[str, Any]) -> dict[str, Any]:
    """Derive the editorial palette from a blueprint style (missing optional keys are tolerated).

    ``ink``/``muted`` reach 4.5:1 on ``canvas`` and ``surface``; ``on_accent`` reaches 4.5:1 on the
    solid T3 fill (``primary``); ``tint_ink``/``tint_muted`` reach 4.5:1 on T2 panels.
    """
    if not isinstance(style, dict):
        raise ValueError("invalid_style")

    def pick(key, default):
        value = style.get(key)
        return default if value is None else _color(value)

    tone = style.get("tone")
    canvas = pick("background", "#0B1220" if tone == "dark" else "#FFFFFF")
    if tone not in ("light", "dark"):
        tone = "dark" if _luminance(canvas) < 0.18 else "light"
    surface = pick("surface", canvas)
    ink = pick("text", "#F3F4F6" if tone == "dark" else "#111827")
    ink = _ensure_contrast(_ensure_contrast(ink, canvas), surface)
    primary = pick("primary", ink)
    accent = pick("accent", primary)
    accent_2 = pick("accent_2", primary)
    muted = pick("muted", _mix(ink, canvas, 0.35))
    muted = _ensure_contrast(_ensure_contrast(muted, canvas), surface)
    on_accent = "#FFFFFF" if _contrast("#FFFFFF", primary) >= _contrast(ink, primary) else ink
    on_accent = _ensure_contrast(on_accent, primary)
    light = tone == "light"
    hairline = _mix(canvas, ink, 0.16 if light else 0.26)
    tint = _mix(canvas, accent, 0.10 if light else 0.18)
    ladder = style.get("ladder")
    series = [_color(c) for c in ladder] if isinstance(ladder, list) and ladder else [accent, accent_2, primary]
    while len(series) < 3:
        series.append(series[len(series) % max(1, len(series))])
    return {
        "tone": tone, "canvas": canvas, "surface": surface, "ink": ink, "muted": muted,
        "primary": primary, "accent": accent, "accent_2": accent_2, "on_accent": on_accent,
        "hairline": hairline, "tint": tint, "series": series,
        "tint_ink": _ensure_contrast(ink, tint), "tint_muted": _ensure_contrast(muted, tint),
        "line": primary if light else accent, "glow": accent,
    }


# ---------------------------------------------------------------------------
# Zone solver (reused by design_recipe.py)
# ---------------------------------------------------------------------------

_W, _H = 1280, 720
_SAFE = (48, 24, 1232, 700)
_GROUP_OF_ROLE = {
    **dict.fromkeys(("header", "title", "subtitle", "headline"), "header"),
    **dict.fromkeys(("hero", "hero_visual", "hero_visual_slot", "visual", "image"), "hero"),
    **dict.fromkeys(("explanation", "callouts", "callout"), "explain"),
    **dict.fromkeys(("metrics", "metric", "kpi", "kpi_row", "metric_row", "metrics_row", "metric_strip"), "metrics"),
    **dict.fromkeys(("cards", "card", "card_row", "cards_row", "card_grid", "card_stack"), "cards"),
    **dict.fromkeys(("steps", "step", "process", "process_steps"), "steps"),
    **dict.fromkeys(("comparison", "compare", "columns", "column"), "compare"),
    **dict.fromkeys(("summary", "takeaway", "banner", "footer"), "takeaway"),
    **dict.fromkeys(("evidence", "diagram", "chart", "label"), "body"),
}
_DEFAULT_ZONES = {
    "central_hero_infographic": {
        "header": (48, 24, 1184, 104), "explain": (48, 138, 252, 356), "hero": (344, 138, 576, 356),
        "metrics": (964, 138, 268, 356), "cards": (48, 516, 1184, 116), "takeaway": (48, 648, 1184, 52),
    },
    "split_hero_cards": {
        "header": (48, 24, 1184, 104), "hero": (48, 138, 540, 496), "cards": (624, 138, 608, 496),
        "takeaway": (48, 648, 1184, 52),
    },
    "kpi_dashboard_grid": {
        "header": (48, 24, 1184, 104), "metrics": (48, 138, 1184, 300), "cards": (48, 470, 1184, 160),
        "hero": (48, 470, 400, 230), "takeaway": (48, 648, 1184, 52),
    },
    "process_comparison": {
        "header": (48, 24, 1184, 104), "steps": (48, 138, 1184, 300), "compare": (48, 470, 1184, 160),
        "hero": (48, 138, 400, 562), "takeaway": (48, 648, 1184, 52),
    },
}


def _to_px(box):
    x, y, w, h = box
    x0, y0 = max(_SAFE[0], round(x * _W)), max(_SAFE[1], round(y * _H))
    x1, y1 = min(_SAFE[2], round((x + w) * _W)), min(_SAFE[3], round((y + h) * _H))
    x1, y1 = max(x1, min(_SAFE[2], x0 + 24)), max(y1, min(_SAFE[3], y0 + 24))
    return [x0, y0, x1 - x0, y1 - y0]


def _union(a, b):
    if a is None:
        return list(b)
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return [x0, y0, x1 - x0, y1 - y0]


def _iou(a, b):
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def _loose_blueprint(raw):
    """Lenient reader for partially specified recipes (no schema key)."""
    if not isinstance(raw, dict) or raw.get("archetype") not in ARCHETYPES:
        raise ValueError("unsupported_archetype")
    _check_tree({k: v for k, v in raw.items() if k != "style"})
    regions = []
    for r in raw.get("regions") or []:
        if not isinstance(r, dict) or r.get("role") not in _ROLES:
            raise ValueError("invalid_blueprint_region")
        regions.append({"id": str(r.get("id") or f"r{len(regions)}"), "role": r["role"], "box": _box(r.get("box"))})
    slots = raw.get("slots") if isinstance(raw.get("slots"), dict) else {}
    hero = slots.get("hero_visual_slot") if isinstance(slots.get("hero_visual_slot"), dict) else None
    clean_slots = {}
    if hero is not None:
        clean_slots["hero_visual_slot"] = {k: v for k, v in hero.items() if k in ("framing", "asset_policy")}
        if "box" in hero:
            clean_slots["hero_visual_slot"]["box"] = _box(hero["box"])
    return {"archetype": raw["archetype"], "regions": regions, "slots": clean_slots,
            "relations": [r for r in raw.get("relations") or [] if isinstance(r, dict)]}


def solve_zones(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Map normalized ``regions`` onto the 1280x720 safe area, grouped by role.

    Groups that the blueprint does not describe fall back to the archetype defaults and are listed
    in ``fallback``. A hero slot ``box`` is authoritative for the ``hero`` group.
    """
    if isinstance(blueprint, dict) and blueprint.get("schema") == BLUEPRINT_SCHEMA:
        bp = validate_blueprint(blueprint)
    else:
        bp = _loose_blueprint(blueprint)
    kind = bp["archetype"]
    regions, groups = [], {}
    for r in bp["regions"]:
        group = _GROUP_OF_ROLE.get(r["role"], "body")
        box = _to_px(r["box"])
        regions.append({"id": r["id"], "role": r["role"], "group": group, "box_px": box})
        if group != "body":
            groups[group] = _union(groups.get(group), box)
    hero = (bp.get("slots") or {}).get("hero_visual_slot") or {}
    if "box" in hero:
        groups["hero"] = _to_px(hero["box"])
    source, ordered, fallback = {}, {}, []
    defaults = _DEFAULT_ZONES[kind]
    for group in list(defaults) + sorted(set(groups) - set(defaults)):
        if group in groups:
            ordered[group], source[group] = groups[group], "blueprint"
        else:
            ordered[group], source[group] = list(defaults[group]), "fallback"
            fallback.append(group)
    return {
        "archetype": kind, "canvas": {"width_px": _W, "height_px": _H},
        "safe_px": [_SAFE[0], _SAFE[1], _SAFE[2] - _SAFE[0], _SAFE[3] - _SAFE[1]],
        "regions": regions, "groups": ordered, "source": source, "fallback": fallback,
    }


# ---------------------------------------------------------------------------
# Text-free SVG motifs (reused by design_recipe.py). All are str.format templates.
# ---------------------------------------------------------------------------

MOTIF_TEMPLATES: dict[str, str] = {
    "halo": (
        '<defs><radialGradient id="{gid}" cx="50%" cy="50%" r="50%">'
        '<stop offset="0" stop-color="{glow}" stop-opacity="{peak}"/>'
        '<stop offset=".6" stop-color="{glow}" stop-opacity="{mid}"/>'
        '<stop offset="1" stop-color="{glow}" stop-opacity="0"/></radialGradient></defs>'
        '<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="url(#{gid})"/>'
        '<ellipse cx="{cx}" cy="{oy}" rx="{orx}" ry="{ory}" fill="none" stroke="{ring}" stroke-width="1.2" '
        'stroke-dasharray="3 6" opacity=".6"/>'
        '<ellipse cx="{cx}" cy="{oy}" rx="{orx2}" ry="{ory2}" fill="none" stroke="{hair}" stroke-width="1"/>'
        '<ellipse cx="{cx}" cy="{py}" rx="{prx}" ry="{pry}" fill="{glow}" opacity=".14"/>'
        '{dots}'
    ),
    "dot": '<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" opacity="{opacity}"/>',
    "anchor": (
        '<circle cx="{x}" cy="{y}" r="9" fill="{color}" opacity=".2"/>'
        '<circle cx="{x}" cy="{y}" r="4" fill="{color}" stroke="{ring}" stroke-width="1.5"/>'
    ),
    "leader": (
        '<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.4" '
        'stroke-linecap="round" stroke-linejoin="round" opacity=".7"/>'
    ),
    "rule": '<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>',
    "ribbon": (
        '<polygon points="0,0 {w},0 {w},{h} 0,{h} {notch},{mid}" fill="{fill}"/>'
        '<polyline points="{c0},{c1} {c2},{mid} {c0},{c3}" fill="none" stroke="{mark}" stroke-width="2.4" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "track": (
        '<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="0">{stops}</linearGradient></defs>'
        '<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="url(#{gid})"/>'
    ),
    "node": (
        '<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{color}" stroke-width="3"/>'
        '<circle cx="{x}" cy="{y}" r="{core}" fill="{color}"/>'
    ),
    "ratio_bar": (
        '<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{track}"/>'
        '<rect x="{x}" y="{y}" width="{fill_w}" height="{h}" rx="{r}" fill="{color}"/>'
    ),
}


def _motif(name, **kw):
    return MOTIF_TEMPLATES[name].format(**kw)


# ---------------------------------------------------------------------------
# Shared markup helpers
# ---------------------------------------------------------------------------

def _plain(value):
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)) or _UNSAFE.search(str(value)):
        raise ValueError("invalid_binding_text")
    return escape(str(value).strip())


def _raw(value):
    return "" if value is None else re.sub(r"\s+", " ", str(value).strip())


def _item(value):
    if isinstance(value, str):
        return {"label": value}
    if not isinstance(value, dict):
        raise ValueError("invalid_binding_item")
    return value


def _position(x, y, w, h):
    return f"position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;"


def _text(role, x, y, w, size, color, markup, weight=400, align="left"):
    if not markup:
        return ""
    return (
        f'<p data-ppt-role="{role}" style="position:absolute;left:{x}px;top:{y}px;width:{w}px;'
        f'font-size:{size}px;line-height:{math.ceil(size*1.35)}px;font-weight:{weight};'
        f'color:{color};text-align:{align}">{markup}</p>'
    )


def _svg(box, drawing, view=None):
    _, _, w, h = box
    view = view or f"0 0 {w} {h}"
    return f'<svg data-ppt="diagram" style="{_position(*box)}" viewBox="{view}">{drawing}</svg>'


def _row(n, x=48, width=1184, gap=20):
    if n:
        w = (width - gap*(n-1)) // n
        for i in range(n):
            yield x + i*(w + gap), w


def _readable(style, surface, key):
    return style[key] if _contrast(style[key], surface) >= 4.5 else style["text"]


def _units(text):
    """Conservative Microsoft YaHei advance width in em units (collapsed whitespace)."""
    total = 0.0
    for c in re.sub(r"\s+", " ", text or ""):
        o = ord(c)
        if o >= 0x2E80:
            total += 1.0
        elif c == " ":
            total += 0.3
        elif c in "il.,:;'|!()[]":
            total += 0.34
        elif c.isupper() or c in "mwMW%@":
            total += 0.68
        else:
            total += 0.57
    return total


def _fit(text, size, width, lh=None):
    """Estimate ``(lines, height_px)`` for ``text`` at ``size`` inside ``width`` (never under-counts)."""
    lh = lh or math.ceil(size * 1.35)
    text = _raw(text)
    if not text:
        return 0, 0
    ascii_share = sum(1 for c in text if ord(c) < 0x2E80) / len(text)
    slack = 1.12 if ascii_share > 0.3 else 1.06
    lines = max(1, math.ceil(_units(text) * size * slack / max(1.0, width)))
    return lines, lines * lh


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        out = float(value)
    elif isinstance(value, str):
        try:
            out = float(value.replace(",", "").replace("−", "-").strip())
        except ValueError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def _fact_values(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("invalid_fact_values")
    out = {}
    for fid, rec in raw.items():
        if not isinstance(fid, str):
            continue
        unit = ""
        if isinstance(rec, dict):
            unit = _raw(rec.get("unit"))
            rec = rec.get("value")
        value = _num(rec)
        if value is not None:
            out[fid] = (value, unit)
    return out


def _fmt_num(value):
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


# ---------------------------------------------------------------------------
# Classic profile (compiler 1.0 markup, unchanged)
# ---------------------------------------------------------------------------

class _Slide:
    def __init__(self, bp, bindings, trial, page_id):
        self.style = bp["style"]
        self.hero = bp["slots"].get("hero_visual_slot")
        self.trial = trial
        self.page_id = page_id
        self.fact_ids = []
        self.parts = []
        self.items = {}
        self.visual_boxes = []
        for group, key in _COUNTS.items():
            items = bindings.get(group, [])
            if not isinstance(items, list):
                raise ValueError("invalid_bindings: " + group)
            if len(items) > bp["slots"].get(key, 0):
                raise ValueError("capacity_exceeded: " + group)
            self.items[group] = [_item(i) for i in items]
        s = self.style
        self.colors = s.get("ladder") or [s["accent"], s.get("accent_2", s["primary"]), s["primary"]]
        self.hero_box = (self.hero or {}).get("box") or next(
            (r["box"] for r in bp["regions"] if r["role"] in ("hero", "hero_visual", "hero_visual_slot", "visual", "image")), None
        )
        self.header(bindings)
        footer = [_plain(bindings[k]) for k in ("summary", "takeaway") if bindings.get(k)]
        for (x, w), line in zip(_row(len(footer)), footer):
            self.parts.append(_text("banner", x, 685, w, 16, s["text"], line, 500))

    def header(self, bindings):
        title = bindings.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("missing_title")
        style = self.style
        size = max(28, min(40, int(1140 / max(1, sum(1 if ord(c) > 255 else .61 for c in title)))))
        self.parts.extend([
            _svg((48, 32, 7, 76), f'<rect width="7" height="76" rx="3" fill="{style["accent"]}"/>'),
            _text("title", 75, 21, 1157, size, style["text"], _plain(title), 700),
            _text("subtitle", 76, 80, 1156, 20, _readable(style, style["background"], "muted"),
                  _plain(bindings.get("subtitle"))),
        ])

    def fact(self, item):
        if "fact" not in item:
            return _plain(item.get("value"))
        fid = item["fact"]
        if not isinstance(fid, str) or not _ID.fullmatch(fid):
            raise ValueError("invalid_fact_id")
        if fid not in self.fact_ids:
            self.fact_ids.append(fid)
        unit = _plain(item.get("unit"))
        if unit:
            return f'<span data-fact="{fid}" data-fact-mode="raw"></span><span style="font-size:18px"> {unit}</span>'
        return f'<span data-fact="{fid}"></span>'

    def visual(self, box):
        self.visual_boxes.append(tuple(box))
        # A tinted mat keeps the silhouette legible on both canvas tones.
        bg, ink = (bytes.fromhex(self.style[k][1:]) for k in ("background", "text"))
        mat = "#" + "".join(f"{round(a*.84+b*.16):02X}" for a, b in zip(bg, ink))
        self.parts.append(f'<div data-ppt="shape" style="{_position(*box)}background:{mat};border-radius:20px"></div>')
        if not self.trial:
            self.parts.append(f'<img data-asset-slot="{self.page_id}" alt="" style="{_position(*box)}object-fit:contain"/>')
            return
        # Exploded axonometric layers and registration marks. No labels baked into the asset.
        ink, accent = self.style["text"], self.style["accent"]
        layers = []
        for i, color in enumerate(reversed(self.colors[:3])):
            y = 154 - 39*i
            layers.append(
                f'<g transform="translate(0 {y})"><path d="M86 0L230 -57 374 0V12L230 69 86 12Z" fill="{color}"/>'
                f'<path d="M86 0L230 57 374 0M230 57V69" stroke="white" stroke-width="2" fill="none"/>'
                f'<path d="M86 0L230 -57 374 0 230 57Z" fill="white" opacity=".16"/></g>'
            )
        drawing = (
            f'<g fill="none" stroke="{ink}" opacity=".23"><ellipse cx="230" cy="120" rx="211" ry="89"/>'
            '<ellipse cx="230" cy="120" rx="185" ry="77" stroke-dasharray="4 5"/>'
            '<path d="M16 120H444M230 4V236M70 32L390 208M70 208L390 32"/></g>'
            + "".join(layers) +
            f'<g fill="{accent}"><circle cx="19" cy="120" r="6"/><circle cx="441" cy="120" r="6"/></g>'
            '<path d="M180 75L230 55 280 75 230 95Z" stroke="white" stroke-width="3" fill="none"/>'
        )
        self.parts.append(_svg(box, drawing, "0 0 460 240"))

    def metrics(self, large=False):
        data = self.items["metrics"]
        for i, (x, w) in enumerate(_row(len(data))):
            item, s = data[i], self.style
            h = 222 if large else 104
            label = _plain(item.get("label") or item.get("title"))
            self.parts.append(
                f'<section data-ppt="card" data-ppt-name="metric-{i}" style="{_position(x,136,w,h)}'
                f'background:{s["primary"]};border-radius:16px">'
                + _text("label", 22, 16, w-44, 18, "#FFFFFF", label, 500)
                + _text("kpi", 20, 50 if large else 44, w-40, 46 if large and w > 300 else 38,
                        "#FFFFFF", self.fact(item), 700)
                + _text("body", 22, 121 if large else 91, w-44, 16, "#FFFFFF", _plain(item.get("note")) if large else "")
            )
            if large:
                # A family of offset contours is decorative, not a quantitative chart.
                lines = "".join(
                    f'<path d="M0 {62+j} C{w//3} {62+j} {w//2} {12+j} {w} {12+j}" '
                    f'fill="none" stroke="white" stroke-opacity=".46" stroke-width="2"/>'
                    for j in range(0, 23, 7)
                )
                self.parts.append(_svg((0, 134, w, 86), lines))
            self.parts.append('</section>')

    def panel(self, group, i, box, *, stacked=False):
        _, _, w, h = box
        item, style = self.items[group][i], self.style
        surface = style["surface"]
        ink = style["text"]
        color = self.colors[i % len(self.colors)]
        heading = _plain(item.get("heading") or item.get("title") or item.get("label") or item.get("name"))
        body = _plain(item.get("body") or item.get("text") or item.get("description") or item.get("note"))
        value = self.fact(item)
        if value:
            heading = "　".join(filter(None, [heading, value]))
        small = h < 145
        inset = 18 if small else 24
        top = 12 if small else 22
        # The card owns the editable heading and paragraph. Diagrams stay independent.
        self.parts.append(
            f'<section data-ppt="card" data-ppt-name="{group}-{i}" style="{_position(*box)}'
            f'background:{surface};border-radius:16px;padding:{inset}px">'
            + _text("body", inset, top, w-2*inset, 20 if small else 23, ink, heading, 700)
            + _text("body", inset, top+(34 if small else 45), w-2*inset, 16 if small or w < 350 else 18,
                    _readable(style, surface, "muted"), body)
        )
        if h >= 215 or stacked:
            # A node-and-link motif marks the comparison panels.
            cy, radius = (12, 6) if small else (16, 11)
            count = max(2, len(self.items[group]))
            line = f'<path d="M24 {cy}H{w-24}" stroke="{color}" stroke-width="2" opacity=".65"/>'
            for j in range(count):
                cx = 40 + (w-80)*j//(count-1)
                fill = color if j == i else surface
                line += f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{fill}" stroke="{color}" stroke-width="3"/>'
            self.parts.append(_svg((0, h-(28 if small else 47), w, 2*cy), line))
        else:
            self.parts.append(_svg((0, top+3, 5, 22), f'<rect width="5" height="22" rx="2" fill="{color}"/>'))
        self.parts.append('</section>')

    def lower_row(self, group, y, with_hero=False):
        n = len(self.items[group])
        pos = {"left": 0, "center": n//2, "right": n}[self.hero["framing"]] if with_hero else None
        i = 0
        for j, (x, w) in enumerate(_row(n + int(with_hero))):
            box = (x, y, w, 680-y)
            if j == pos:
                self.visual(box)
            else:
                self.panel(group, i, box)
                i += 1

    def central(self):
        self.metrics()
        y = 258 if self.items["metrics"] else 136
        end = 492 if self.items["cards"] else 680
        side = self.hero["framing"]
        width = max(404, min(520, round(1280*self.hero_box[2]))) if self.hero_box else 468
        hx = {"left": 48, "center": (1280-width)//2, "right": 1232-width}[side]
        self.visual((hx, y, width, end-y))
        if side == "center":
            columns = [(48, hx-68), (hx+width+20, 1212-hx-width)]
        else:
            columns = list(_row(2, 48 if side == "right" else hx+width+20, 1164-width))
        n = len(self.items["callouts"])
        rows = 2 if n > 2 else 1
        h = (end-y-20*(rows-1))//rows
        for i in range(n):
            x, w = columns[i % 2]
            self.panel("callouts", i, (x, y+(i//2)*(h+20), w, h))
        self.lower_row("cards", 512)

    def split(self):
        left = self.hero["framing"] == "left"
        width = max(445, min(640, round(1280*self.hero_box[2]))) if self.hero_box else 560
        self.visual((48 if left else 1232-width, 136, width, 544))
        n = len(self.items["cards"])
        h = (544-(n-1)*20)//max(1, n)
        for i in range(n):
            self.panel("cards", i, (68+width if left else 48, 136+(h+20)*i, 1164-width, h), stacked=True)

    def process(self):
        steps = self.items["steps"]
        positions = list(_row(len(steps)))
        s = self.style
        if positions:
            drawing = f'<path d="M28 50H1156" stroke="{s["muted"]}" stroke-width="2"/>'
            for i, (x, w) in enumerate(positions):
                cx = x-48+w//2
                color = self.colors[i % len(self.colors)]
                drawing += (
                    f'<circle cx="{cx}" cy="50" r="42" fill="{color}" opacity=".15"/>'
                    f'<circle cx="{cx}" cy="50" r="26" fill="{color}"/>'
                    f'<path d="M{cx-6} 39l12 11 -12 11" stroke="white" stroke-width="4" fill="none"/>'
                )
                item = steps[i]
                heading = _plain(item.get("label") or item.get("title") or item.get("heading"))
                body = _plain(item.get("body") or item.get("text") or item.get("note"))
                detail = "　".join(filter(None, [self.fact(item), body]))
                self.parts.extend([
                    _text("body", x, 246, w, 22, s["text"], heading, 700, "center"),
                    _text("body", x, 291, w, 16, _readable(s, s["background"], "muted"), detail, 400, "center"),
                ])
                if len(steps) == 3:
                    self.parts.append(_svg((x, 372, w, 4), f'<rect width="{w}" height="4" rx="2" fill="{color}"/>'))
            self.parts.append(_svg((48, 132, 1184, 100), drawing))
        self.lower_row("columns", 392, bool(self.hero))


# ---------------------------------------------------------------------------
# Editorial profile
# ---------------------------------------------------------------------------

_HERO_TARGET = 0.205  # hero >= 20% of the canvas with a little rounding headroom
_PAIRS = {
    "central_hero_infographic": {frozenset(("explain", "hero")): "explains", frozenset(("hero", "metrics")): "evidence"},
    "split_hero_cards": {frozenset(("cards", "hero")): "explains"},
    "kpi_dashboard_grid": {frozenset(("metrics", "cards")): "evidence"},
    "process_comparison": {frozenset(("steps", "compare")): "contrasts"},
}


class _Layer:
    """Collect absolute-coordinate SVG primitives and emit one text-free diagram around them."""

    def __init__(self):
        self.parts, self.bounds = [], None

    def add(self, markup, *points, pad=12):
        self.parts.append(markup)
        for x, y in points:
            box = [x - pad, y - pad, 2 * pad, 2 * pad]
            self.bounds = _union(self.bounds, box)

    def render(self):
        if not self.parts:
            return ""
        x0, y0 = max(0, math.floor(self.bounds[0])), max(0, math.floor(self.bounds[1]))
        x1 = min(_W, math.ceil(self.bounds[0] + self.bounds[2]))
        y1 = min(_H, math.ceil(self.bounds[1] + self.bounds[3]))
        box = (x0, y0, x1 - x0, y1 - y0)
        return _svg(box, "".join(self.parts), f"{x0} {y0} {x1 - x0} {y1 - y0}")


class _Editorial:
    def __init__(self, bp, bindings, trial, page_id, fact_values):
        self.bp, self.kind = bp, bp["archetype"]
        self.t = derive_tokens(bp["style"])
        self.hero = bp["slots"].get("hero_visual_slot")
        self.trial, self.page_id = trial, page_id
        self.values = _fact_values(fact_values)
        # Units that can be typeset apart from the number (no ``display`` override in the record).
        self.units = {fid: unit for fid, (_, unit) in self.values.items() if unit and not (
            isinstance(fact_values[fid], dict) and _raw(fact_values[fid].get("display")))}
        self.zones = solve_zones(bp)
        self.fact_ids, self.back, self.boxes, self.texts = [], [], [], []
        self.connectors, self.placed, self.warnings = [], {}, []
        self.boxed = self.t3 = 0
        self.focal = self.focal_kind = self.hero_box = None
        self.bar_mode = "none"
        self.ann = _Layer()
        self.items = {}
        for group, key in _COUNTS.items():
            items = bindings.get(group, [])
            if not isinstance(items, list):
                raise ValueError("invalid_bindings: " + group)
            if len(items) > bp["slots"].get(key, 0):
                raise ValueError("capacity_exceeded: " + group)
            self.items[group] = [_item(i) for i in items]
        self.pairs = self._relation_pairs()
        self.header(bindings)
        self.plan_ribbon(bindings)

    # -- relations ---------------------------------------------------------
    def _relation_pairs(self):
        drawable = _PAIRS[self.kind]
        group_of = {r["id"]: r["group"] for r in self.zones["regions"]}
        found = {}
        for rel in self.bp.get("relations", []):
            pair = frozenset((group_of.get(rel["from"]), group_of.get(rel["to"])))
            if pair in drawable:
                found[pair] = rel["kind"]
        return found or dict(drawable)

    def related(self, a, b):
        return frozenset((a, b)) in self.pairs

    # -- primitives ----------------------------------------------------------
    def text(self, role, x, y, w, size, color, markup, weight=400, align="left", lh=None, sink=None):
        if not markup:
            return ""
        lh = lh or math.ceil(size * 1.35)
        out = (
            f'<p data-ppt-role="{role}" style="position:absolute;left:{round(x)}px;top:{round(y)}px;'
            f'width:{round(w)}px;font-size:{size}px;line-height:{lh}px;font-weight:{weight};'
            f'color:{color};text-align:{align}">{markup}</p>'
        )
        if sink is not None:
            sink.append(out)
        return out

    def fact(self, item, unit_px=18, split=False):
        """Return ``(markup, estimate)`` for the item's fact/value; estimates never print numbers.

        With ``split`` a unit known from ``fact_values`` is set smaller than the number; both are
        injected from facts.json (``data-fact-mode="raw"`` / ``"unit"``), never printed here.
        """
        if "fact" not in item:
            return _plain(item.get("value")), _raw(item.get("value"))
        fid = item["fact"]
        if not isinstance(fid, str) or not _ID.fullmatch(fid):
            raise ValueError("invalid_fact_id")
        if fid not in self.fact_ids:
            self.fact_ids.append(fid)
        unit = _plain(item.get("unit"))
        known = self.values.get(fid)
        digits = _fmt_num(known[0]) if known else "000000"
        estimate = digits + (" " + _raw(item.get("unit")) if unit else (known[1] if known and known[1] else "00"))
        # The small unit carries its own line-height so it never grows the number's line box.
        small = f'<span style="font-size:{unit_px}px;line-height:{unit_px}px">'
        if unit:
            return f'<span data-fact="{fid}" data-fact-mode="raw"></span>{small} {unit}</span>', estimate
        if split and fid in self.units:
            gap = " " if self.units[fid][:1].isalnum() else ""  # 14 GB / 126840 单, but 45% / -12℃
            return (f'<span data-fact="{fid}" data-fact-mode="raw"></span>{small}{gap}'
                    f'<span data-fact="{fid}" data-fact-mode="unit"></span></span>'), estimate
        return f'<span data-fact="{fid}"></span>', estimate

    @staticmethod
    def fields(item):
        heading = item.get("heading") or item.get("title") or item.get("label") or item.get("name")
        body = item.get("body") or item.get("text") or item.get("description") or item.get("note")
        return _plain(heading), _raw(heading), _plain(body), _raw(body)

    def metric_value(self, item):
        if "fact" in item and item.get("fact") in self.values:
            value, unit = self.values[item["fact"]]
            return value, _raw(item.get("unit")) or unit
        value = _num(item.get("value"))
        return None if value is None else (value, _raw(item.get("unit")))

    def bar_plan(self, items):
        vals = [self.metric_value(i) for i in items]
        if not items or any(v is None for v in vals):
            return "none", [None] * len(items)
        nums = [v for v, _ in vals]
        if len({u for _, u in vals}) == 1:
            if all(n > 0 for n in nums):
                top = max(nums)
                return "ratio", [max(0.04, n / top) for n in nums]
            order = sorted(range(len(nums)), key=lambda i: (nums[i], i))
            ranks = {i: r for r, i in enumerate(order)}
            return "rank", [ranks[i] for i in range(len(nums))]
        return "rank", list(range(len(nums)))

    def bar(self, layer, x, y, w, mode, value, color, track=None, h=6):
        if mode == "none" or value is None:
            return
        track = track or self.t["hairline"]
        if mode == "ratio":
            layer.add(_motif("ratio_bar", x=x, y=y, w=w, h=h, r=h / 2, track=track,
                             fill_w=max(h, round(w * value)), color=color), (x, y), (x + w, y + h), pad=2)
            return
        n = max(2, len(self.items["metrics"]))
        tick = min(22, (w - 4 * (n - 1)) / n)
        for k in range(n):
            tx = round(x + k * (tick + 4), 1)
            layer.add(_motif("rule", x=tx, y=y, w=round(tick, 1), h=h, r=h / 2,
                             color=color if k <= value else track), (tx, y), (tx + tick, y + h), pad=2)

    def anchor(self, x, y):
        self.ann.add(_motif("anchor", x=x, y=y, color=self.t["accent"], ring=self.t["surface"]), (x, y))

    def leader(self, points, src, dst, kind, anchor=True):
        pts = [(round(x), round(y)) for x, y in points]
        self.ann.add(_motif("leader", points=" ".join(f"{x},{y}" for x, y in pts), color=self.t["line"]), *pts, pad=4)
        if anchor:
            self.anchor(*pts[-1])
        self.connectors.append({"from": src, "to": dst, "kind": kind, "points_px": [list(p) for p in pts]})

    def place(self, group, box):
        group = {"columns": "compare", "callouts": "explain"}.get(group, group)
        self.placed[group] = _union(self.placed.get(group), [round(v) for v in box])

    # -- header & ribbon -----------------------------------------------------
    def header(self, bindings):
        title = bindings.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("missing_title")
        t = self.t
        size = max(28, min(36, int(1140 / max(1.0, _units(title)))))
        lh = math.ceil(size * 1.3)
        lines, height = _fit(title, size, 1184, lh)
        if lines > 2:
            self.warnings.append("title_exceeds_two_lines")
        self.back.append(_svg((48, 24, 44, 5), _motif("rule", x=0, y=0, w=44, h=5, r=2.5, color=t["accent"])))
        self.text("title", 48, 36, 1184, size, t["ink"], _plain(title), 700, lh=lh, sink=self.texts)
        y = 36 + height + 4
        sub = bindings.get("subtitle")
        if _raw(sub):
            _, sh = _fit(sub, 20, 1184, 27)
            self.text("subtitle", 48, y, 1184, 20, t["muted"], _plain(sub), lh=27, sink=self.texts)
            y += sh
        self.place("header", (48, 24, 1184, y - 24))
        self.top = y + 22

    def plan_ribbon(self, bindings):
        takeaway, summary = _raw(bindings.get("takeaway")), _raw(bindings.get("summary"))
        main_key = "takeaway" if takeaway else ("summary" if summary else None)
        self.ribbon, self.bottom = None, _SAFE[3]
        if not main_key:
            return
        main = bindings[main_key]
        second = bindings.get("summary") if takeaway and summary else None
        tw = 1184 - 44 - 32
        _, h1 = _fit(main, 18, tw, 25)
        _, h2 = _fit(second, 15, tw, 21)
        h = max(52, 14 + h1 + (4 + h2 if h2 else 0) + 14)
        y = _SAFE[3] - h
        self.ribbon = {"box": (48, y, 1184, h), "main": _plain(main), "second": _plain(second), "h1": h1}
        self.bottom = y - 18

    def render_ribbon(self):
        if not self.ribbon:
            return
        t, (x, y, w, h) = self.t, self.ribbon["box"]
        strong = self.t3 == 0  # a single T3 per page; otherwise the ribbon steps down to T2
        fill = t["primary"] if strong else t["tint"]
        ink = t["on_accent"] if strong else t["tint_ink"]
        mark = t["on_accent"] if strong else t["accent"]
        mid = h // 2
        self.back.append(_svg((x, y, w, h), _motif(
            "ribbon", w=w, h=h, notch=16, mid=mid, fill=fill, mark=mark, c0=26, c1=mid - 7, c2=32, c3=mid + 7)))
        self.text("banner", x + 44, y + 14, w - 76, 18, ink, self.ribbon["main"], 700, lh=25, sink=self.texts)
        if self.ribbon["second"]:
            self.text("banner", x + 44, y + 18 + self.ribbon["h1"], w - 76, 15,
                      ink if strong else t["tint_muted"], self.ribbon["second"], lh=21, sink=self.texts)
        self.boxed += 1
        self.t3 += int(strong)
        self.place("takeaway", (x, y, w, h))

    # -- hero ----------------------------------------------------------------
    def hero_visual(self, box, halo=None):
        x, y, w, h = (round(v) for v in box)
        box = (x, y, w, h)
        self.back.append(self.halo(halo or box))
        if not self.trial:
            self.back.append(f'<img data-asset-slot="{self.page_id}" alt="" style="{_position(*box)}object-fit:contain"/>')
        else:
            self.back.append(_svg(box, self.trial_drawing(), "0 0 460 240"))
        self.hero_box = box
        self.place("hero", box)
        self.focal, self.focal_kind = box, "image"

    def halo(self, box):
        t = self.t
        x, y, w, h = (round(v) for v in box)
        cx, cy = w / 2, h * 0.5
        dots = []
        step = 18
        for gy in range(step // 2, h, step):
            for gx in range(step // 2, w, step):
                d = math.hypot((gx - cx) / (w * 0.5), (gy - cy) / (h * 0.5))
                opacity = 0.5 * (1 - d * d) if d < 1 else 0
                if opacity >= 0.05:
                    dots.append(_motif("dot", x=gx, y=gy, r=1.3, color=t["accent"], opacity=f"{opacity:.2f}"))
        light = t["tone"] == "light"
        drawing = _motif(
            "halo", gid=f"halo-{self.page_id}", glow=t["glow"], peak=".24" if light else ".32",
            mid=".09" if light else ".13", cx=f"{cx:.1f}", cy=f"{cy:.1f}", rx=f"{w * .49:.1f}", ry=f"{h * .47:.1f}",
            oy=f"{h * .66:.1f}", orx=f"{w * .40:.1f}", ory=f"{h * .15:.1f}", orx2=f"{w * .46:.1f}",
            ory2=f"{h * .19:.1f}", ring=t["accent"], hair=t["hairline"], py=f"{h * .68:.1f}",
            prx=f"{w * .27:.1f}", pry=f"{h * .055:.1f}", dots="".join(dots),
        )
        return _svg((x, y, w, h), drawing)

    def trial_drawing(self):
        # Exploded axonometric slabs; the halo already provides rings, so no registration marks.
        layers = []
        for i, color in enumerate(reversed(self.t["series"][:3])):
            y = 160 - 40 * i
            layers.append(
                f'<g transform="translate(0 {y})"><path d="M96 0L230 -54 364 0V13L230 67 96 13Z" fill="{color}"/>'
                '<path d="M96 0L230 54 364 0M230 54V67" stroke="white" stroke-width="2" fill="none"/>'
                '<path d="M96 0L230 -54 364 0 230 54Z" fill="white" opacity=".18"/></g>'
            )
        return "".join(layers) + '<path d="M184 74L230 56 276 74 230 92Z" stroke="white" stroke-width="3" fill="none"/>'

    def hero_point(self, y, side, spread=0.8):
        """Point on the presumed subject outline facing ``side`` ("left" or "right")."""
        x, top, w, h = self.hero_box
        cx, cy = x + w / 2, top + h * 0.52
        rx, ry = w * 0.31, h * 0.34
        ty = cy + _clamp(y - cy, -ry * spread, ry * spread)
        dx = rx * math.sqrt(max(0.0, 1 - ((ty - cy) / ry) ** 2))
        return (cx - dx if side == "left" else cx + dx), ty

    # -- tiered surfaces -----------------------------------------------------
    def head_h(self, item, w, tier):
        _, head_raw, _, _ = self.fields(item)
        _, estimate = self.fact(item) if ("fact" in item or "value" in item) else ("", "")
        head = "　".join(filter(None, [head_raw, estimate]))
        return _fit(head, 18, w - 52, 25)[1] if tier == "t1" else _fit(head, 19, w - 44, 26)[1]

    def panel_height(self, item, w, tier):
        body_raw = self.fields(item)[3]
        hh = self.head_h(item, w, tier)
        if tier == "t1":
            _, bh = _fit(body_raw, 15, w - 36, 21)
            return 16 + hh + (6 + bh if bh else 0) + 16
        _, bh = _fit(body_raw, 15, w - 44, 21)
        return 18 + 12 + hh + (8 + bh if bh else 0) + 18

    def panel(self, group, i, box, tier):
        x, y, w, h = (round(v) for v in box)
        t, item = self.t, self.items[group][i]
        heading, _, body, _ = self.fields(item)
        value, _ = self.fact(item)
        if value:
            heading = "　".join(filter(None, [heading, value]))
        color = t["series"][i % len(t["series"])]
        if tier == "t1":
            style = f"background:{t['surface']};border:1px solid {t['hairline']};border-radius:8px"
            ink, mut = t["ink"], t["muted"]
            marker = _svg((18, 24, 8, 8), f'<circle cx="4" cy="4" r="4" fill="{color}"/>')
            inner = (marker + self.text("body", 34, 16, w - 52, 18, ink, heading, 700, lh=25)
                     + self.text("body", 18, 16 + self.head_h(item, w, tier) + 6, w - 36, 15, mut, body, lh=21))
        else:
            style = f"background:{t['tint']};border-radius:8px"
            ink, mut = t["tint_ink"], t["tint_muted"]
            marker = _svg((22, 18, 28, 4), _motif("rule", x=0, y=0, w=28, h=4, r=2, color=color))
            inner = (marker + self.text("body", 22, 30, w - 44, 19, ink, heading, 700, lh=26)
                     + self.text("body", 22, 30 + self.head_h(item, w, tier) + 8, w - 44, 15, mut, body, lh=21))
        self.boxes.append(
            f'<section data-ppt="card" data-ppt-name="{group}-{i}" style="{_position(x, y, w, h)}{style}">'
            + inner + "</section>"
        )
        self.boxed += 1
        self.place(group, (x, y, w, h))

    def panel_row(self, group, x, width, bottom, tier, gap=20, top=None, pos=None):
        items = self.items[group]
        if not items:
            return bottom
        pos = pos or list(_row(len(items), round(x), round(width), gap))
        heights = [self.panel_height(item, w, tier) for item, (_, w) in zip(items, pos)]
        tallest = max(heights)
        uniform = not (tallest >= 150 and any(tallest - hh >= 80 for hh in heights))
        y = bottom - tallest if top is None else top
        for i, ((px, w), hh) in enumerate(zip(pos, heights)):
            self.panel(group, i, (px, y, w, tallest if uniform else hh), tier)
        return y

    # -- central hero infographic ---------------------------------------------
    def central(self):
        t = self.t
        top, bottom = self.top, self.bottom
        band_bottom = bottom
        if self.items["cards"]:
            band_bottom = self.panel_row("cards", 48, 1184, bottom, "t1") - 22
        band_h = band_bottom - top
        callouts, metrics = self.items["callouts"], self.items["metrics"]
        Z, src = self.zones["groups"], self.zones["source"]
        framing = self.hero["framing"]
        sides = [g for g, on in (("explain", callouts), ("metrics", metrics)) if on]
        if framing == "center":
            if len(sides) == 2 and src["explain"] == src["metrics"] == "blueprint" and Z["explain"][0] > Z["metrics"][0]:
                sides.reverse()
            order = sides[:1] + ["hero"] + sides[1:] if len(sides) == 2 else (
                ["hero"] + sides if sides == ["metrics"] else sides + ["hero"])
        elif framing == "left":
            order = ["hero"] + sides
        else:
            order = sides[::-1] + ["hero"]
        width = {"explain": _clamp(Z["explain"][2], 220, 300), "metrics": _clamp(Z["metrics"][2], 210, 290)}

        def gap(a, b):
            pair = {a, b}
            return 44 if pair == {"explain", "hero"} else (36 if "hero" in pair else 32)

        gaps = sum(gap(a, b) for a, b in zip(order, order[1:]))
        widths = {g: width[g] for g in order if g != "hero"}
        widths["hero"] = 1184 - gaps - sum(widths.values())
        if widths["hero"] > 680:
            for g in [g for g in order if g != "hero"]:
                give = min(widths["hero"] - 680, 330 - widths[g])
                widths[g] += give
                widths["hero"] -= give
        need = math.ceil(_HERO_TARGET * _W * _H / max(1, band_h))
        for g, floor in (("explain", 200), ("metrics", 190)):
            if g in widths and widths["hero"] < need:
                take = min(need - widths["hero"], widths[g] - floor)
                widths[g] -= take
                widths["hero"] += take
        if widths["hero"] * band_h < 0.2 * _W * _H:
            self.warnings.append("hero_area_below_target")
        xs, x = {}, 48
        for a, b in zip(order, order[1:] + [None]):
            xs[a] = x
            x += widths[a] + (gap(a, b) if b else 0)
        hero_box = (xs["hero"], top, widths["hero"], band_h)
        halo = (max(48, hero_box[0] - 14), top, min(1232, hero_box[0] + hero_box[2] + 14) - max(48, hero_box[0] - 14), band_h)
        self.hero_visual(hero_box, halo)
        hero_idx = order.index("hero")
        if callouts:
            idx = order.index("explain")
            self.explain_column((xs["explain"], top, widths["explain"], band_h),
                                "right" if idx < hero_idx else "left", abs(idx - hero_idx) == 1)
        if metrics:
            idx = order.index("metrics")
            self.metric_stack((xs["metrics"], top, widths["metrics"], band_h),
                              "right" if idx < hero_idx else "left", abs(idx - hero_idx) == 1)
        self.back.append(self.ann.render())

    def explain_column(self, box, hero_side, adjacent):
        """T0 side notes with a leading colour dot; leaders run from each heading to the hero."""
        t = self.t
        x, y, w, h = box
        tx, tw = x + 18, w - 18
        for head_px, body_px in ((19, 15), (17, 14)):
            hl, bl = math.ceil(head_px * 1.32), math.ceil(body_px * 1.4)
            blocks = []
            for item in self.items["callouts"]:
                heading, head_raw, body, body_raw = self.fields(item)
                value, estimate = self.fact(item)
                if value:
                    heading = "　".join(filter(None, [heading, value]))
                    head_raw = "　".join(filter(None, [head_raw, estimate]))
                _, hh = _fit(head_raw, head_px, tw, hl)
                _, bh = _fit(body_raw, body_px, tw, bl)
                blocks.append((heading, head_raw, body, hh, bh, hh + (4 + bh if bh else 0)))
            total = sum(b[-1] for b in blocks)
            n = len(blocks)
            if total + 14 * (n - 1) <= h:
                break
        spacing = _clamp((h - total) / max(1, n - 1), 12, 44) if n > 1 else 0
        used = total + spacing * (n - 1)
        if used > h:
            self.warnings.append("explain_column_overflow")
        yy = y + max(0, (h - used) / 2)
        draw = adjacent and self.related("explain", "hero")
        for i, (heading, head_raw, body, hh, bh, bk) in enumerate(blocks):
            yy = round(yy)
            color = t["series"][i % len(t["series"])]
            self.text("body", tx, yy, tw, head_px, t["ink"], heading, 700, lh=hl, sink=self.texts)
            if body:
                self.text("body", tx, yy + hh + 4, tw, body_px, t["muted"], body, lh=bl, sink=self.texts)
            cy = yy + hl // 2 + 1
            self.ann.add(_motif("dot", x=x + 5, y=cy, r=4.5, color=color, opacity="1"), (x + 5, cy))
            if draw:
                if hero_side == "right":
                    sx = min(x + w + 8, tx + _units(head_raw) * head_px + 10) if hh <= hl else x + w + 8
                    elbow = self.hero_box[0] - 10
                else:
                    sx, elbow = x - 8, self.hero_box[0] + self.hero_box[2] + 10
                ax, ay = self.hero_point(cy, "left" if hero_side == "right" else "right")
                self.leader([(sx, cy), (elbow, cy), (ax, ay)], "explain", "hero", self.pairs.get(
                    frozenset(("explain", "hero")), "explains"))
            yy += bk + spacing
        self.place("explain", box)

    def metric_stack(self, box, hero_side, adjacent):
        """T0 data stack: big number + small unit, light label and a text-free ratio bar."""
        t = self.t
        x, y, w, h = box
        rule_x = x if hero_side == "left" else x + w
        tx, tw = (x + 20, w - 20) if hero_side == "left" else (x, w - 20)
        items = self.items["metrics"]
        mode, values = self.bar_plan(items)
        self.bar_mode = mode
        blocks = []
        for item in items:
            markup, estimate = self.fact(item, split=True)
            size = 40
            if _units(estimate) * size > tw:
                size = 38
                self.warnings.append("metric_value_tight")
            label = _plain(item.get("label") or item.get("title"))
            _, lh_ = _fit(item.get("label") or item.get("title"), 14, tw, 19)
            blocks.append((markup, size, label, lh_, 50 + (2 + lh_ if lh_ else 0) + (12 + 6 if mode != "none" else 0)))
        total = sum(b[-1] for b in blocks)
        n = len(blocks)
        spacing = _clamp((h - total) / max(1, n - 1), 14, 44) if n > 1 else 0
        used = total + spacing * (n - 1)
        if used > h:
            self.warnings.append("metric_stack_overflow")
        yy = y + max(0, (h - used) / 2)
        first = round(yy)
        for i, (markup, size, label, lh_, bk) in enumerate(blocks):
            yy = round(yy)
            self.text("kpi", tx, yy, tw, size, t["ink"], markup, 700, lh=50, sink=self.texts)
            if label:
                self.text("label", tx, yy + 52, tw, 14, t["muted"], label, lh=19, sink=self.texts)
            self.bar(self.ann, tx, yy + 52 + (lh_ + 12 if lh_ else 10), min(tw, 220), mode, values[i],
                     t["series"][i % len(t["series"])])
            yy += bk + spacing
        last = round(yy - spacing)
        self.ann.add(_motif("rule", x=rule_x - 1, y=first, w=2, h=max(2, last - first), r=1, color=t["hairline"]),
                     (rule_x, first), (rule_x, last), pad=2)
        if adjacent and self.related("hero", "metrics") and self.hero_box:
            cy = self.hero_box[1] + self.hero_box[3] * 0.52
            cy = _clamp(cy, first + 8, last - 8)
            hx, hy = self.hero_point(cy, "right" if hero_side == "left" else "left", 0.2)
            self.leader([(hx, hy), (rule_x, cy)], "hero", "metrics",
                        self.pairs.get(frozenset(("hero", "metrics")), "evidence"))
        self.place("metrics", box)

    # -- split hero + cards ----------------------------------------------------
    def split(self):
        t = self.t
        top, bottom = self.top, self.bottom
        h = bottom - top
        left = self.hero["framing"] == "left"
        items = self.items["cards"]
        n = len(items)
        # The hero widens when the copy is short; the list keeps a readable minimum measure.
        need = 0.0
        for item in items:
            _, head_raw, _, body_raw = self.fields(item)
            _, estimate = self.fact(item, unit_px=20)
            value_w = _units(estimate) * 44 + 16 if ("fact" in item or "value" in item) else 0
            need = max(need, value_w + max(_units(head_raw) * 24, min(_units(body_raw) * 18, 420)))
        tw = _clamp(round(need) + 24, 380, 560)
        hw = _clamp(1184 - 56 - tw, 540, 700)
        hw = _clamp(max(hw, math.ceil(_HERO_TARGET * _W * _H / max(1, h))), 0, 700)
        tw = 1184 - 56 - hw
        hx = 48 if left else 1232 - hw
        self.hero_visual((hx, top, hw, h))
        rail = hx + hw + 30 if left else hx - 30
        tx = rail + 26 if left else 48
        has_value = any("fact" in item or "value" in item for item in items)
        for head_px, body_px, num_px in ((24, 18, 44), (22, 17, 40), (20, 16, 38)):
            hl, bl, nl = math.ceil(head_px * 1.3), math.ceil(body_px * 1.4), math.ceil(num_px * 1.2)
            vw = 0
            if has_value:
                vw = _clamp(max(_units(self.fact(item, unit_px=20)[1]) * num_px * 1.08 for item in items) + 12, 120, 220)
            sx, sw = tx + (vw + 18 if vw else 0), tw - (vw + 18 if vw else 0)
            blocks = []
            for item in items:
                heading, head_raw, body, body_raw = self.fields(item)
                value, _ = self.fact(item, unit_px=20, split=True)
                _, hh = _fit(head_raw, head_px, sw, hl)
                _, bh = _fit(body_raw, body_px, sw, bl)
                blocks.append((value, heading, body, hh, max(nl if value else 0, hh + (6 + bh if bh else 0))))
            total = sum(b[-1] for b in blocks)
            if total + 36 * (n - 1) <= h:
                break
        spacing = _clamp((h - total) / max(1, n - 1), 36, 120) if n > 1 else 0
        used = total + spacing * (n - 1)
        if used > h:
            self.warnings.append("card_column_overflow")
        yy = top + max(0, (h - used) / 2)
        nodes = []
        for i, (value, heading, body, hh, bk) in enumerate(blocks):
            yy = round(yy)
            if value:
                self.text("kpi", tx, yy - 4, vw, num_px, t["ink"], value, 700, lh=nl, sink=self.texts)
            self.text("body", sx, yy, sw, head_px, t["ink"], heading, 700, lh=hl, sink=self.texts)
            if body:
                self.text("body", sx, yy + hh + 6, sw, body_px, t["muted"], body, lh=bl, sink=self.texts)
            nodes.append(yy + hl // 2 + 1)
            if i < n - 1:
                ry = round(yy + bk + spacing / 2)
                self.ann.add(_motif("rule", x=tx, y=ry, w=tw, h=1, r=0.5, color=t["hairline"]),
                             (tx, ry), (tx + tw, ry), pad=1)
            yy += bk + spacing
        if nodes:
            self.ann.add(_motif("rule", x=rail - 1, y=top, w=2, h=h, r=1, color=t["hairline"]),
                         (rail, top), (rail, top + h), pad=2)
        draw = self.related("cards", "hero")
        for i, cy in enumerate(nodes):
            color = t["series"][i % len(t["series"])]
            if draw:
                ax, ay = self.hero_point(cy, "right" if left else "left")
                edge = hx + hw + 8 if left else hx - 8
                self.leader([(rail + (-9 if left else 9), cy), (edge, cy), (ax, ay)], "cards", "hero",
                            self.pairs.get(frozenset(("cards", "hero")), "explains"))
            self.ann.add(_motif("node", x=rail, y=cy, r=7, core=2.5, fill=t["canvas"], color=color), (rail, cy))
        self.place("cards", (rail - 10, top, 1232 - rail + 10, h) if left else (48, top, rail + 10 - 48, h))
        self.back.append(self.ann.render())

    # -- side hero for kpi / process ------------------------------------------
    def side_hero(self):
        if not self.hero:
            return 48, 1184
        top, bottom = self.top, self.bottom
        hw = _clamp(self.zones["groups"]["hero"][2], 340, 420)
        left = self.hero["framing"] == "left"
        hx = 48 if left else 1232 - hw
        self.hero_visual((hx, top, hw, bottom - top))
        return (hx + hw + 32, 1184 - hw - 32) if left else (48, 1184 - hw - 32)

    # -- kpi dashboard ---------------------------------------------------------
    def kpi(self):
        t = self.t
        top, bottom = self.top, self.bottom
        x0, width = 48, 1184
        metrics, cards = self.items["metrics"], self.items["cards"]
        # Lower row geometry first, so both rows can be balanced inside the content band.
        hero_slot, xs = None, list(_row(len(cards), x0, width, 20))
        if self.hero:
            # The numbers stay the protagonist: the fresh asset joins the lower row.
            hw = _clamp(self.zones["groups"]["hero"][2], 340, 420)
            slots = len(cards) + 1
            at = {"left": 0, "center": slots // 2, "right": slots - 1}[self.hero["framing"]]
            cw = (1184 - hw - 20 * (slots - 1)) // max(1, len(cards)) if cards else 0
            xs, x = [], 48
            for k in range(slots):
                xs.append((x, hw if k == at else cw))
                x += (hw if k == at else cw) + 20
            hero_slot = xs.pop(at)
        heights = [self.panel_height(item, w, "t1") for item, (_, w) in zip(cards, xs)]
        hb = max([220 if self.hero else 0] + heights)
        gap_b = 26 if hb else 0
        # Upper row content (T3 + T0 columns) decides its minimum height.
        wt = _clamp(round(width * 0.36), 300, 420) if len(metrics) > 1 else min(width, 520)
        rest = metrics[1:]
        cols = list(_row(len(rest), x0 + wt + 40, width - wt - 40, 36))
        need_a = 0
        if metrics:
            _, lab_h = _fit(metrics[0].get("label") or metrics[0].get("title"), 16, wt - 48, 22)
            _, note_h = _fit(metrics[0].get("note") or metrics[0].get("body"), 15, wt - 48, 21)
            need_a = 22 + lab_h + 6 + 64 + (2 + note_h if note_h else 0)
            for (cx, cw), item in zip(cols, rest):
                _, lab_h2 = _fit(item.get("label") or item.get("title"), 14, cw, 19)
                _, note_h2 = _fit(item.get("note") or item.get("body"), 14, cw, 20)
                need_a = max(need_a, 18 + 58 + lab_h2 + (6 + note_h2 if note_h2 else 0))
            need_a += 56
        avail = bottom - top - hb - gap_b
        ha = max(need_a, min(avail, 320))
        if avail < need_a:
            self.warnings.append("kpi_row_compressed")
        top = top + max(0, (avail - ha) // 2)
        row_b = top + ha + gap_b
        if cards:
            self.panel_row("cards", 0, 0, bottom, "t1", top=row_b, pos=xs)
        if hero_slot:
            self.hero_visual((hero_slot[0], row_b, hero_slot[1], hb))
        row_b -= gap_b
        if not metrics:
            self.back.append(self.ann.render())
            return
        mode, values = self.bar_plan(metrics)
        self.bar_mode = mode
        # T3: the single solid emphasis on the page.
        item = metrics[0]
        _, estimate = self.fact(item)
        label_raw = item.get("label") or item.get("title")
        note_raw = item.get("note") or item.get("body")
        # The hero numeral grows into the free height of the card, never past its measure.
        room = ha - 46 - (22 + lab_h + 6) - (4 + note_h if note_raw else 0)
        size = max(44, min(96, int((wt - 48) / max(1.0, _units(estimate))), int(room / 1.15)))
        if _units(estimate) * size > wt - 48:
            self.warnings.append("metric_value_tight")
        nlh = math.ceil(size * 1.14)
        markup, _ = self.fact(item, unit_px=round(size * 0.4), split=True)
        inner = self.text("label", 24, 22, wt - 48, 16, t["on_accent"], _plain(label_raw), lh=22)
        inner += self.text("kpi", 24, 22 + lab_h + 6, wt - 48, size, t["on_accent"], markup, 700, lh=nlh)
        if note_raw:
            inner += self.text("body", 24, 22 + lab_h + 6 + nlh + 4, wt - 48, 15, t["on_accent"], _plain(note_raw), lh=21)
        bar_y = ha - 34
        layer = _Layer()
        self.bar(layer, 24, bar_y, wt - 48, mode, values[0], t["on_accent"], track=_mix(t["primary"], t["on_accent"], 0.3), h=8)
        if mode == "none":
            # No comparable numbers: the baseline rail starts inside the T3 card instead of a bar.
            layer.add(_motif("rule", x=24, y=bar_y + 3, w=wt - 24, h=2, r=1, color=_mix(t["primary"], t["on_accent"], 0.45)),
                      (24, bar_y + 3), (wt, bar_y + 5), pad=2)
        inner += layer.render()
        self.boxes.append(
            f'<section data-ppt="card" data-ppt-name="metric-0" style="{_position(x0, top, wt, ha)}'
            f'background:{t["primary"]};border-radius:10px">' + inner + "</section>"
        )
        self.boxed += 1
        self.t3 += 1
        # T0 columns joined to the T3 card by a baseline rail.
        cy = top + bar_y + 4
        for j, ((cx, cw), item) in enumerate(zip(cols, rest), 1):
            _, estimate = self.fact(item)
            label_raw = item.get("label") or item.get("title")
            note_raw = item.get("note") or item.get("body")
            _, lab_h = _fit(label_raw, 14, cw, 19)
            _, note_h = _fit(note_raw, 14, cw, 20)
            # T0 numerals follow the hero at about two thirds of its size, within width and height.
            room = ha - 46 - 20 - lab_h - (6 + note_h if note_raw else 0)
            num = max(38, min(_clamp(round(size * 0.64), 44, 60), int(cw / max(1.0, _units(estimate))),
                              int(room / 1.28)))
            if _units(estimate) * num > cw:
                self.warnings.append("metric_value_tight")
            nlh = math.ceil(num * 1.27)
            markup, _ = self.fact(item, unit_px=max(18, round(num * 0.42)), split=True)
            self.text("kpi", cx, top + 18, cw, num, t["ink"], markup, 700, lh=nlh, sink=self.texts)
            self.text("label", cx, top + 18 + nlh + 2, cw, 14, t["muted"], _plain(label_raw), lh=19, sink=self.texts)
            if note_raw:
                self.text("body", cx, top + 18 + nlh + 2 + lab_h + 6, cw, 14, t["muted"], _plain(note_raw), lh=20,
                          sink=self.texts)
            sep = cx - 20
            self.ann.add(_motif("rule", x=sep, y=top + 8, w=1, h=ha - 16, r=0.5, color=t["hairline"]),
                         (sep, top + 8), (sep, top + ha - 8), pad=1)
            self.leader([(x0 + wt, cy), (cx - 10, cy)], "metrics", "metrics", "evidence")
            self.bar(self.ann, cx, cy - 3, min(cw, 240), mode, values[j], t["series"][j % len(t["series"])])
        if self.items["cards"] and self.related("metrics", "cards") and not rest:
            self.leader([(x0 + wt // 2, top + ha), (x0 + wt // 2, row_b + 24)], "metrics", "cards",
                        self.pairs.get(frozenset(("metrics", "cards")), "evidence"))
        self.place("metrics", (x0, top, width, ha))
        self.focal, self.focal_kind = (x0, top, width, ha), "kpi"
        self.back.append(self.ann.render())

    # -- process + comparison ----------------------------------------------------
    def process(self):
        t = self.t
        top, bottom = self.top, self.bottom
        x0, width = self.side_hero()
        x1 = x0 + width
        steps, cols = self.items["steps"], self.items["columns"]
        band_bottom = bottom
        if cols:
            gap = 72 if len(cols) == 2 else 24
            cy0 = self.panel_row("columns", x0, width, bottom, "t2", gap=gap)
            band_bottom = cy0 - 28
            if len(cols) == 2:
                pos = list(_row(2, x0, width, gap))
                mx = pos[0][0] + pos[0][1] + gap // 2
                tall = self.placed["compare"]
                self.ann.add(_motif("rule", x=mx, y=tall[1] + 6, w=1, h=tall[3] - 12, r=0.5, color=t["hairline"]),
                             (mx, tall[1] + 6), (mx, tall[1] + tall[3] - 6), pad=1)
                vy = tall[1] + tall[3] // 2
                self.ann.add(f'<circle cx="{mx}" cy="{vy}" r="20" fill="{t["surface"]}" stroke="{t["hairline"]}" stroke-width="1.5"/>',
                             (mx, vy), pad=22)
                self.text("label", mx - 20, vy - 10, 40, 13, t["ink"], "VS", 700, "center", lh=20, sink=self.texts)
                self.connectors.append({"from": "columns", "to": "columns", "kind": "contrasts",
                                        "points_px": [[mx, tall[1] + 6], [mx, tall[1] + tall[3] - 6]]})
        if not steps:
            self.back.append(self.ann.render())
            return
        n = len(steps)
        colw = width / n
        centers = [x0 + colw * (i + 0.5) for i in range(n)]

        def measure(head_px, body_px):
            out = []
            for i, item in enumerate(steps):
                cx = centers[i]
                tw = min(340, 2 * colw - 32, 2 * (cx - x0), 2 * (x1 - cx)) if n > 1 else min(560, width)
                heading = _plain(item.get("label") or item.get("title") or item.get("heading"))
                head_raw = _raw(item.get("label") or item.get("title") or item.get("heading"))
                body_raw = _raw(item.get("body") or item.get("text") or item.get("note"))
                value, _ = self.fact(item, unit_px=16, split=True)
                body = _plain(item.get("body") or item.get("text") or item.get("note"))
                _, hh = _fit(head_raw, head_px, tw, math.ceil(head_px * 1.35))
                vh = 36 if value else 0
                _, bh = _fit(body_raw, body_px, tw, math.ceil(body_px * 1.4))
                out.append((cx, tw, heading, value, body, hh, vh, hh + vh + (4 + bh if bh else 0)))
            return out

        avail = band_bottom - top
        for head_px, body_px in ((20, 16), (19, 15), (17, 14)):
            blocks = measure(head_px, body_px)
            above = max([b[-1] for i, b in enumerate(blocks) if i % 2 == 0] or [0])
            below = max([b[-1] for i, b in enumerate(blocks) if i % 2 == 1] or [0])
            needed = above + below + 2 * 18 + 12
            if needed <= avail:
                break
        if needed > avail:
            self.warnings.append("process_band_overflow")
        extra = max(0, avail - needed)
        stub = 18 + min(extra / 2, 84)
        y0 = top + max(0, (avail - (needed + 2 * (stub - 18))) / 2)
        track_y = round(y0 + above + stub)
        cy = track_y + 6
        layer = _Layer()
        stops = "".join(
            f'<stop offset="{k / max(1, len(t["series"]) - 1):.2f}" stop-color="{c}"/>' for k, c in enumerate(t["series"]))
        rects = []
        for i, (cx, tw, *_rest, bk) in enumerate(blocks):
            by = track_y - stub - bk if i % 2 == 0 else track_y + 12 + stub
            rects.append((cx - tw / 2 - 8, by - 8, cx + tw / 2 + 8, by + bk + 8))
        # Radially fading dot field behind the track, kept clear of every text block.
        ex, ey, erx, ery = x0 + width / 2, cy, width / 2, max(60, avail / 2)
        for gy in range(round(top) + 9, round(band_bottom), 18):
            for gx in range(round(x0) + 9, round(x1), 18):
                d = math.hypot((gx - ex) / erx, (gy - ey) / ery)
                opacity = 0.34 * (1 - d * d) if d < 1 else 0
                if opacity >= 0.06 and abs(gy - cy) > 16 and not any(
                        a <= gx <= c and b <= gy <= e for a, b, c, e in rects):
                    layer.add(_motif("dot", x=gx, y=gy, r=1.2, color=t["accent"], opacity=f"{opacity:.2f}"),
                              (gx, gy), pad=2)
        layer.add(_motif("track", gid=f"track-{self.page_id}", stops=stops, x=x0, y=track_y, w=width, h=12, r=6),
                  (x0, track_y), (x1, track_y + 12), pad=0)
        for i, (cx, tw, heading, value, body, hh, vh, bk) in enumerate(blocks):
            color = t["series"][i % len(t["series"])]
            cx = round(cx)
            if i % 2 == 0:
                by = track_y - stub - bk
                stub_pts = [(cx, cy - 13), (cx, track_y - stub + 4)]
            else:
                by = track_y + 12 + stub
                stub_pts = [(cx, cy + 13), (cx, by - 4)]
            by = round(by)
            hl = math.ceil(head_px * 1.35)
            self.text("body", cx - tw / 2, by, tw, head_px, t["ink"], heading, 700, "center", lh=hl, sink=self.texts)
            if value:
                self.text("body", cx - tw / 2, by + hh + 2, tw, 26, t["ink"], value, 700, "center", lh=34,
                          sink=self.texts)
            if body:
                self.text("body", cx - tw / 2, by + hh + vh + 4, tw, body_px, t["muted"], body, 400, "center",
                          lh=math.ceil(body_px * 1.4), sink=self.texts)
            pts = [(cx, round(a)) for _, a in stub_pts]
            layer.add(_motif("leader", points=" ".join(f"{a},{b}" for a, b in pts), color=color), *pts, pad=4)
            self.connectors.append({"from": "steps", "to": "steps", "kind": "leads_to", "points_px": [list(p) for p in pts]})
            layer.add(_motif("node", x=cx, y=cy, r=11, core=4, fill=t["surface"], color=color), (cx, cy), pad=12)
        y_top = round(y0)
        y_bot = round(y0 + needed + 2 * (stub - 18))
        layer.add("", (x0, y_top), (x1, y_bot), pad=0)
        self.back.append(layer.render())
        self.place("steps", (x0, top, width, avail))
        if self.focal is None:
            self.focal, self.focal_kind = (x0, top, width, avail), "track"
        self.back.append(self.ann.render())

    # -- assembly --------------------------------------------------------------
    def build(self):
        getattr(self, {"central_hero_infographic": "central", "split_hero_cards": "split",
                       "kpi_dashboard_grid": "kpi", "process_comparison": "process"}[self.kind])()
        self.render_ribbon()
        return [p for p in self.back if p] + self.boxes + self.texts

    def quality(self):
        zones, src = self.zones["groups"], self.zones["source"]
        comparable = [g for g in self.placed if src.get(g) == "blueprint"]
        iou = round(sum(_iou(zones[g], self.placed[g]) for g in comparable) / len(comparable), 3) if comparable else None
        area = self.focal[2] * self.focal[3] if self.focal else 0
        return {
            "boxed_count": self.boxed, "hero_area_pct": round(area / (_W * _H), 4),
            "hero_kind": self.focal_kind, "connector_count": len(self.connectors), "t3_groups": self.t3,
            "layout_iou": iou, "bar_mode": self.bar_mode,
            "placed_px": {g: list(b) for g, b in self.placed.items()},
        }


def _classic_quality(slide, bp, html, zones):
    placed = {}
    for name, x, y, w, h in re.findall(
            r'data-ppt-name="([a-z]+)-\d+" style="position:absolute;left:(-?\d+)px;top:(-?\d+)px;width:(\d+)px;height:(\d+)px;', html):
        group = {"metric": "metrics", "callouts": "explain", "cards": "cards", "columns": "compare"}.get(name)
        if group:
            placed[group] = _union(placed.get(group), [int(x), int(y), int(w), int(h)])
    focal, kind = None, None
    if slide.visual_boxes and bp["archetype"] in ARCHETYPES[:2]:
        focal, kind = list(slide.visual_boxes[0]), "image"
        placed["hero"] = focal
    elif bp["archetype"] == "kpi_dashboard_grid" and "metrics" in placed:
        focal, kind = placed["metrics"], "kpi"
    elif bp["archetype"] == "process_comparison" and slide.items["steps"]:
        focal, kind = [48, 132, 1184, 260], "track"
        placed["steps"] = focal
    src = zones["source"]
    comparable = [g for g in placed if src.get(g) == "blueprint"]
    primary = bp["style"]["primary"]
    return {
        "boxed_count": html.count('<section data-ppt="card"') + html.count('<div data-ppt="shape"'),
        "hero_area_pct": round(focal[2] * focal[3] / (_W * _H), 4) if focal else 0.0,
        "hero_kind": kind, "connector_count": 0,
        "t3_groups": html.count(f"background:{primary};border-radius:16px"),
        "layout_iou": round(sum(_iou(zones["groups"][g], placed[g]) for g in comparable) / len(comparable), 3)
        if comparable else None,
        "bar_mode": "none", "placed_px": placed,
    }


def _image_request(bp, bindings, page_id, archetype_id, box, tokens):
    hero = bp["slots"].get("hero_visual_slot")
    if not hero or not box:
        return None
    _plain(bindings.get("hero_subject"))  # reject unsafe subjects early
    x, y, w, h = (int(v) for v in box)
    subject = _raw(bindings.get("hero_subject") or bindings.get("title"))
    return {
        "page_id": page_id, "slot_id": page_id, "archetype_id": archetype_id, "subject": subject,
        "asset_policy": hero["asset_policy"], "framing": hero["framing"], "slot_box": hero.get("box"),
        "box_px": [x, y, w, h], "aspect_ratio": round(w / h, 4), "background_hex": tokens["canvas"],
        "transparent_preferred": True,
        "composition": {
            "anchor": "center", "subject_fill": 0.72, "margins": "even", "shadow": "soft_contact_only",
            "tone": tokens["tone"], "forbid": ["text", "numbers", "logos", "ui_chrome", "watermark"],
            "summary": (f"One text-free subject centred in a {w}x{h} frame filling about 72% of it with even "
                        f"margins and only a soft contact shadow; transparent PNG preferred, otherwise a flat "
                        f"{tokens['canvas']} background so it blends into the {tokens['tone']} canvas."),
        },
    }


def compile_archetype_html(
    blueprint: dict[str, Any], bindings: dict[str, Any], *, page_id: str = "p01",
    archetype_id: str = "arc_preview", trial_mode: bool = False,
    theme_override: dict[str, Any] | None = None, profile: str = "editorial",
    fact_values: dict[str, Any] | None = None, trial: bool | None = None,
) -> dict[str, Any]:
    """Compile a validated blueprint plus new bindings into one editable 1280x720 slide.

    ``trial`` is an alias of ``trial_mode``. ``fact_values`` maps fact ids to numbers (or
    ``{"value", "unit"}`` records) and only drives text-free bar geometry; numbers are never printed.
    """
    if profile not in PROFILES:
        raise ValueError("invalid_profile")
    if trial is not None:
        trial_mode = bool(trial)
    bp = validate_blueprint(blueprint)
    if not isinstance(bindings, dict):
        raise ValueError("invalid_bindings")
    if not all(isinstance(v, str) and _ID.fullmatch(v) for v in (page_id, archetype_id)):
        raise ValueError("invalid_slide_id")
    if theme_override is not None:
        if not isinstance(theme_override, dict):
            raise ValueError("invalid_theme_override")
        bp["style"] = _style({**bp["style"], **theme_override})
    kind = bp["archetype"]
    zones = solve_zones(bp)
    if profile == "classic":
        slide = _Slide(bp, bindings, trial_mode, page_id)
        if kind == "central_hero_infographic":
            slide.central()
        elif kind == "split_hero_cards":
            slide.split()
        elif kind == "kpi_dashboard_grid":
            slide.metrics(large=True)
            slide.lower_row("cards", 380, bool(slide.hero))
        else:
            slide.process()
        parts, fact_ids, items = slide.parts, slide.fact_ids, slide.items
        hero_box = slide.visual_boxes[0] if slide.visual_boxes else None
        connectors, warnings = [], []
    else:
        slide = _Editorial(bp, bindings, trial_mode, page_id, fact_values)
        parts = slide.build()
        fact_ids, items, hero_box = slide.fact_ids, slide.items, slide.hero_box
        connectors, warnings = slide.connectors, list(dict.fromkeys(slide.warnings))
    intent = _INTENTS[kind]
    html = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        f'<meta name="ppt-page-id" content="{page_id}"/>'
        f'<meta name="ppt-intent" content="{intent}"/>'
        f'<meta name="ppt-archetype-id" content="{archetype_id}"/>'
        '<style>*{margin:0;box-sizing:border-box}body{position:relative;width:1280px;height:720px;'
        f'background:{bp["style"]["background"]};font-family:"Microsoft YaHei",Arial,sans-serif'
        '}p{overflow-wrap:anywhere}</style></head><body data-ppt-slide>'
        + "\n".join(parts) + '</body></html>'
    )
    quality = slide.quality() if profile == "editorial" else _classic_quality(slide, bp, html, zones)
    return {
        "html": html, "intent": intent, "needs_image": bool(bp["slots"].get("hero_visual_slot")),
        "slot_summary": {k: len(v) for k, v in items.items() if _COUNTS[k] in bp["slots"]},
        "fact_ids": fact_ids,
        "archetype": kind, "compiler_version": COMPILER_VERSION, "profile": profile,
        "image_request": _image_request(bp, bindings, page_id, archetype_id, hero_box, derive_tokens(bp["style"])),
        "zones_px": zones, "connectors_px": connectors, "quality_metrics": quality, "fit_warnings": warnings,
    }


# Trial fixtures exercise the full declared capacity, including fact references
# on non-metric archetypes. Each dataset stands on its own.
_TRIALS = (
    (
        "short_cn_en", "边缘推理的响应时间", "Edge inference   /   现场测试",
        ("采样", "排队", "推理", "回传", "确认"),
        ("传感器提交任务", "按到达顺序调度", "本地执行模型", "返回检测结果", "记录完成时间"),
        (12, 28, 46, 18, 15), "ms",
    ),
    (
        "long_stress", "跨地域订单处理链路的峰值负载与异常回退策略",
        "Fulfillment review   /   高峰期按区域拆分积压任务，核对库存、物流与客户通知的处理进度",
        ("接收渠道订单", "校验库存快照", "分配履约仓库", "生成配送任务", "核销签收记录"),
        (
            "按渠道合并重复请求，保留原始订单与 API 回执的对应关系。",
            "对照 ERP 核验库存差异，将待确认的批次移入复核队列。",
            "结合仓库负载和运输半径，重新分配延迟订单的履约路径。",
            "比对承运商 SLA 和发运窗口，标记可能超时的跨区任务。",
            "按地区核对签收回单，追踪缺失记录并通知客户服务团队。",
        ),
        (126840, 114590, 105320, 98245, 93420), "单",
    ),
    (
        "cross_domain_transfer", "新能源汽车电池热管理", "EV Thermal Management   /   冬季快充前的温度调节",
        ("电芯测温", "冷板循环", "热泵预热", "阀组分流", "快充就绪"),
        ("比较模组间温差，定位低温区域。", "启动冷却液循环，均衡电芯温度。", "回收电驱余热，降低加热功耗。",
         "协调电池和座舱的热量分配。", "确认电池达到允许快充的温度。"),
        (-12, 3, 16, 21, 25), "℃",
    ),
)


def synthetic_trial_cases(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    slots = validate_blueprint(blueprint)["slots"]
    cases = []
    for name, title, subtitle, labels, details, values, unit in _TRIALS:
        bindings = {"title": title, "subtitle": subtitle}
        facts = {}
        for group, key in _COUNTS.items():
            if key not in slots:
                continue
            items = []
            for i in range(slots[key]):
                item = {"label": labels[i]}
                if group == "metrics" or (group in ("cards", "steps") and "metrics_count" not in slots):
                    fid = f"F{i+1}"
                    facts[fid] = {"value": values[i], "unit": unit, "source": "synthetic/" + name}
                    item["fact"] = fid
                if group == "callouts":
                    item["body"] = details[i].split("，")[0]
                elif group != "metrics":
                    item["body"] = details[i]
                items.append(item)
            bindings[group] = items
        cases.append({"name": name, "bindings": bindings, "facts": {"facts": facts}})
    return cases
