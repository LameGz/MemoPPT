"""Unified source-free multi-panel Block-Graph IR (``memoppt.blueprint/2``).

Shared contract across:
- Image-to-layout learning (host vision -> ``blueprint/2`` -> ``block_compiler``),
- Complex PPTX structural learning (``pptx_to_block_graph`` -> ``blueprint/2``),
- Structural fidelity verification (``topology_lint`` + ``structural_similarity``),
- Style-parameterized Design Recipes (``design_recipe``).

Zero source text, zero OCR, zero source images, zero URLs/HTML/scripts are allowed.
"""

from __future__ import annotations

from collections import Counter
import math
import re
from typing import Any

SCHEMA_V2 = "memoppt.blueprint/2"
BLOCK_KINDS = (
    "text",
    "stat",
    "chart",
    "flow",
    "table",
    "media",
    "icon",
    "group",
    "free_svg",
)
COMBINATORS = ("stack", "grid", "split", "overlay")
FRAMES = ("none", "hairline", "tint", "solid", "bubble", "chevron", "elevated", "ruled", "accent_left", "dashed",
          "bracket")
# Consulting typography scale: optional per-style pixel overrides (inclusive bounds).
TYPE_SCALE_BOUNDS = {"title_px": (24, 56), "subtitle_px": (13, 30), "heading_px": (14, 32), "body_px": (12, 24),
                     "label_px": (10, 18), "footer_px": (10, 16)}
HEADERS = ("none", "text", "pill", "tab", "rule")
TEXTURES = ("none", "dot", "grid", "circuit")
DENSITIES = ("sparse", "balanced", "dense")
REL_KINDS = ("explains", "evidence", "leads_to", "summarizes", "contrasts", "annotates")
REL_ROUTES = ("straight", "elbow", "curve")
REL_HEADS = ("arrow", "dot", "none")
ACCENT_ROLES = (
    "primary",
    "accent",
    "accent_2",
    "muted",
    "series_0",
    "series_1",
    "series_2",
    "series_3",
)
ICON_KINDS = ("balance", "shield", "bolt", "chip", "layers", "target", "arrow", "clock",
              "people", "globe", "chart", "check", "spark", "briefcase", "heart", "compass")
CHART_KINDS = ("hbar_compare", "vbar_trend", "progress", "column_grouped", "bar_grouped", "line_series",
               "bar_stacked", "column_stacked", "combo_column_line")
TEXT_VARIANTS = ("title", "prose", "bullets", "formula", "note", "kicker", "footer", "nav_strip", "nav_rail")
TEXT_COLOR_PROPS = ("title_color_role", "subtitle_color_role", "heading_color_role", "icon_color_role", "border_role")
STRADDLES = ("top", "bottom", "left", "right", "inside")
TAILS = ("none", "bottom_left", "bottom_right", "left", "right")
ORIGINS = ("image_host_inferred", "ooxml_measured", "hybrid_measured")
GEOM_BASES = ("host_estimated", "ooxml_measured", "hybrid")
MEDIA_FITS = ("auto", "contain", "cover")

# Strict per-kind ``props`` whitelist: only keys that ``block_compiler`` / ``slot_solver`` /
# ``topology_lint`` actually consume (plus ``pptx_to_block_graph`` output). Anything else would be
# silently ignored by the compiler, so a Host could wrongly believe it "learned" the element.
ALLOWED_PROPS_COMMON = frozenset({
    # Frame / surface rendering shared by every framed block.
    "shape", "native_frame", "borderless", "radius_px", "rule_top", "rule_bottom", "border_role",
    "header_straddle", "relative", "fill", "compact_frame", "min_height_px", "body_fill",
    "header_above_rule", "heading_color_role", "align", "valign", "has_content",
})
ALLOWED_PROPS_BY_KIND = {
    "text": frozenset({
        "variant", "size", "title_weight", "subtitle_compact", "uppercase", "active_index", "count",
        "bullet_style", "inline_lead", "icon_kind", "icon_color_role", "title_color_role", "subtitle_color_role",
        "bottom_strip", "bottom_strip_role",
    }),
    "stat": frozenset({"count", "direction", "bars", "emphasis_index", "cell_frame", "sparkline"}),
    "chart": frozenset({
        "chart_kind", "chart_style", "count", "series_count", "data_labels", "data_label_bold",
        "data_label_size_pt", "gap_width", "overlap", "gridlines", "value_axis", "legend", "number_format",
        "target_line", "delta_cols", "line_series_count", "end_labels", "shared_legend",
    }),
    "flow": frozenset({"steps", "count", "lanes", "direction", "divider", "icons", "node", "alert_markers",
                       "alert_role", "alert_color", "phase_labels"}),
    "table": frozenset({"rows", "cols", "col_ratios", "col_weights"}),
    "media": frozenset({"asset_policy", "pedestal", "slot_id", "tag_positions", "overlay_tags", "tags",
                        "overlay_tag_count", "fit", "focal"}),
    "icon": frozenset({"icon_kind", "icon_color_role", "layout"}),
    "group": frozenset({"combinator", "cols", "count", "divider", "translucent"}),
    "free_svg": frozenset({"svg", "motif", "viewbox"}),
}
# Wave 2 compound visual primitives: boolean switches per kind.
_WAVE2_BOOL_PROPS = {"text": ("bottom_strip",), "flow": ("alert_markers", "phase_labels"),
                     "stat": ("sparkline",), "group": ("translucent",),
                     "chart": ("target_line", "end_labels", "shared_legend")}

# Explicit accounting for reference elements the graph does not (or cannot yet) express.
OMISSION_IMPORTANCES = ("critical", "minor", "decorative")
OMISSION_REASONS = ("unsupported_primitive", "unsupported_chart", "watermark", "logo", "decorative",
                    "intentionally_simplified", "missing_target_data")
OMISSION_STATUSES = ("omitted", "approximated", "ignored")
_OMISSION_KEYS = {"id", "kind", "box", "parent", "importance", "reason", "status"}
_OMISSION_KIND_RE = re.compile(r"^[A-Za-z0-9_.-]{1,48}$")
MAX_OMITTED_ELEMENTS = 32

_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_FORBIDDEN_KEYS = {
    "text", "content", "body", "title", "subtitle", "ocr", "source_image",
    "base64", "html", "css", "script", "url", "href", "src", "source_path",
    "filename", "notes", "speaker_notes", "raw_xml",
}
_UNSAFE_VAL = re.compile(r"https?://|data:|<script|<iframe|<div|<text|javascript:", re.I)
_FONT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-]{0,63}$")
_TAG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SOURCE_REF_KEYS = {"doc_tag", "page_num", "purpose"}


def _validate_source_ref(raw: Any) -> dict[str, Any]:
    """Source-free provenance: a short document tag + page number (never a path, URL or text)."""
    if not isinstance(raw, dict) or not raw or set(raw) - _SOURCE_REF_KEYS:
        raise ValueError("invalid_source_ref")
    tag, page = raw.get("doc_tag"), raw.get("page_num")
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag) or ".." in tag:
        raise ValueError("invalid_source_ref_doc_tag")
    if type(page) is not int or not 1 <= page <= 2000:
        raise ValueError("invalid_source_ref_page_num")
    out: dict[str, Any] = {"doc_tag": tag, "page_num": page}
    if "purpose" in raw:
        purpose = raw["purpose"]
        if not isinstance(purpose, str) or not _TAG_RE.fullmatch(purpose) or ".." in purpose:
            raise ValueError("invalid_source_ref_purpose")
        out["purpose"] = purpose
    return out


SLOT_KEYS = ("solver", "align_group", "sparse_ok", "type", "grid", "budget", "source", "override")
_SOLVER_RE = re.compile(r"^[a-z_]{1,32}/\d{1,3}$")


def _check_slot_value(val: Any, depth: int = 0) -> Any:
    """Typed slot payloads: numbers, booleans, short tags and nested lists/dicts of them (never prose)."""
    if depth > 5:
        raise ValueError("invalid_block_slots")
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if not math.isfinite(val) or abs(val) > 100000:
            raise ValueError("invalid_block_slots")
        return val
    if isinstance(val, str):
        if not _TAG_RE.fullmatch(val) or ".." in val:
            raise ValueError("invalid_block_slots")
        return val
    if isinstance(val, list):
        if len(val) > 64:
            raise ValueError("invalid_block_slots")
        return [_check_slot_value(v, depth + 1) for v in val]
    if isinstance(val, dict):
        if len(val) > 64 or any(not isinstance(k, str) or not _TAG_RE.fullmatch(k) for k in val):
            raise ValueError("invalid_block_slots")
        return {k: _check_slot_value(v, depth + 1) for k, v in val.items()}
    raise ValueError("invalid_block_slots")


def _validate_slots(raw: Any) -> dict[str, Any]:
    """``{}`` (legacy) or a structured ``slot_solver`` contract; unknown legacy keys pass through unchanged."""
    if not isinstance(raw, dict):
        raise ValueError("invalid_block_slots")
    out = dict(raw)
    if "solver" in raw and (not isinstance(raw["solver"], str) or not _SOLVER_RE.fullmatch(raw["solver"])):
        raise ValueError("invalid_block_slots")
    if raw.get("align_group") is not None and (
            not isinstance(raw["align_group"], str) or not _ID_RE.fullmatch(raw["align_group"])):
        raise ValueError("invalid_block_slots")
    if "sparse_ok" in raw and type(raw["sparse_ok"]) is not bool:
        raise ValueError("invalid_block_slots")
    if "source" in raw and (not isinstance(raw["source"], str) or not _TAG_RE.fullmatch(raw["source"])):
        raise ValueError("invalid_block_slots")
    for key in ("type", "grid", "budget", "override"):
        if key in raw:
            if not isinstance(raw[key], dict):
                raise ValueError("invalid_block_slots")
            out[key] = _check_slot_value(raw[key])
    return out


def _check_color(val: Any) -> str:
    if not isinstance(val, str) or not _HEX_RE.fullmatch(val):
        raise ValueError("invalid_block_graph_color")
    return val.upper()


def _luminance(hex_color: str) -> float:
    ch = [n / 255.0 for n in bytes.fromhex(hex_color[1:])]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast_ratio(a: str, b: str) -> float:
    lo, hi = sorted((_luminance(a), _luminance(b)))
    return (hi + 0.05) / (lo + 0.05)


def _check_box(val: Any) -> list[float]:
    if not isinstance(val, list) or len(val) != 4:
        raise ValueError("invalid_block_box")
    if not all(type(v) in (int, float) and math.isfinite(v) for v in val):
        raise ValueError("invalid_block_box")
    x, y, w, h = [round(float(v), 4) for v in val]
    if x < -0.001 or y < -0.001 or w <= 0.005 or h <= 0.005 or x + w > 1.02 or y + h > 1.02:
        raise ValueError("invalid_block_box")
    return [max(0.0, x), max(0.0, y), min(1.0 - max(0.0, x), w), min(1.0 - max(0.0, y), h)]


def _scan_leaks(obj: Any, path: tuple[str, ...] = ()) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError("invalid_block_graph_key")
            kl = k.lower()
            if kl in _FORBIDDEN_KEYS and path + (kl,) != ("style", "text"):
                raise ValueError(f"forbidden_block_graph_key: {k}")
            _scan_leaks(v, path + (kl,))
    elif isinstance(obj, list):
        for item in obj:
            _scan_leaks(item, path + ("[]",))
    elif isinstance(obj, str):
        if _UNSAFE_VAL.search(obj):
            raise ValueError("forbidden_block_graph_value")


def _validate_style(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("invalid_style")
    req = {"tone", "background", "surface", "primary", "accent", "text", "muted"}
    allowed = req | {"accent_2", "ladder", "texture", "density", "pill_headers", "boxed_target", "dark_fill_ratio",
                     "font_family", "type_scale"}
    if not req.issubset(raw) or set(raw) - allowed:
        raise ValueError("invalid_style")
    if raw["tone"] not in ("light", "dark"):
        raise ValueError("invalid_style_tone")
    out: dict[str, Any] = {
        "tone": raw["tone"],
        "background": _check_color(raw["background"]),
        "surface": _check_color(raw["surface"]),
        "primary": _check_color(raw["primary"]),
        "accent": _check_color(raw["accent"]),
        "text": _check_color(raw["text"]),
        "muted": _check_color(raw["muted"]),
    }
    if "accent_2" in raw:
        out["accent_2"] = _check_color(raw["accent_2"])
    if "ladder" in raw:
        lad = raw["ladder"]
        if not isinstance(lad, list) or not 2 <= len(lad) <= 6:
            raise ValueError("invalid_style_ladder")
        out["ladder"] = [_check_color(c) for c in lad]
    out["texture"] = raw.get("texture", "none")
    if out["texture"] not in TEXTURES:
        raise ValueError("invalid_style_texture")
    out["density"] = raw.get("density", "balanced")
    if out["density"] not in DENSITIES:
        raise ValueError("invalid_style_density")
    pill_h = raw.get("pill_headers", 0)
    if type(pill_h) is not int or not 0 <= pill_h <= 24:
        raise ValueError("invalid_pill_headers")
    out["pill_headers"] = pill_h
    boxed_t = raw.get("boxed_target", 5)
    if type(boxed_t) is not int or not 0 <= boxed_t <= 32:
        raise ValueError("invalid_boxed_target")
    out["boxed_target"] = boxed_t
    dfr = raw.get("dark_fill_ratio", 0.08)
    if type(dfr) not in (int, float) or not 0.0 <= float(dfr) <= 0.8:
        raise ValueError("invalid_dark_fill_ratio")
    out["dark_fill_ratio"] = round(float(dfr), 3)
    if "font_family" in raw:
        ff = raw["font_family"]
        if not isinstance(ff, str) or not _FONT_RE.fullmatch(ff.strip()) or ff != ff.strip():
            raise ValueError("invalid_style_font_family")
        out["font_family"] = ff
    if "type_scale" in raw:
        ts = raw["type_scale"]
        if not isinstance(ts, dict) or set(ts) - set(TYPE_SCALE_BOUNDS):
            raise ValueError("invalid_type_scale")
        for key, val in ts.items():
            lo, hi = TYPE_SCALE_BOUNDS[key]
            if type(val) not in (int, float) or not math.isfinite(val) or not lo <= val <= hi:
                raise ValueError("invalid_type_scale_value")
        out["type_scale"] = {k: (int(v) if float(v).is_integer() else round(float(v), 1)) for k, v in ts.items()}
    if (
        contrast_ratio(out["text"], out["background"]) < 4.5
        or contrast_ratio(out["text"], out["surface"]) < 4.5
    ):
        raise ValueError("low_contrast_style")
    return out


def _validate_block(raw: Any, *, strict_props: bool = True) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("invalid_block")
    bid = raw.get("id")
    if not isinstance(bid, str) or not _ID_RE.fullmatch(bid):
        raise ValueError("invalid_block_id")
    kind = raw.get("kind")
    if kind not in BLOCK_KINDS:
        raise ValueError(f"invalid_block_kind: {kind}")
    allowed = {
        "id", "kind", "box", "parent", "overlay_of", "straddle", "required",
        "frame", "tail", "header", "accent_role", "editable", "z",
        "props", "slots", "evidence",
    }
    if set(raw) - allowed:
        raise ValueError("unknown_block_field: " + ",".join(sorted(set(raw) - allowed)))
    box = _check_box(raw.get("box"))
    frame = raw.get("frame", "none")
    if frame not in FRAMES:
        raise ValueError("invalid_block_frame")
    tail = raw.get("tail", "none")
    if tail not in TAILS:
        raise ValueError("invalid_block_tail")
    header = raw.get("header", "none")
    if header not in HEADERS:
        raise ValueError("invalid_block_header")
    accent_role = raw.get("accent_role", "primary")
    if accent_role not in ACCENT_ROLES:
        raise ValueError("invalid_block_accent_role")
    parent = raw.get("parent")
    if parent is not None and (not isinstance(parent, str) or not _ID_RE.fullmatch(parent)):
        raise ValueError("invalid_block_parent")
    overlay_of = raw.get("overlay_of")
    if overlay_of is not None and (not isinstance(overlay_of, str) or not _ID_RE.fullmatch(overlay_of)):
        raise ValueError("invalid_block_overlay_of")
    straddle = raw.get("straddle")
    if straddle is not None and straddle not in STRADDLES:
        raise ValueError("invalid_block_straddle")
    z = raw.get("z", 1)
    if type(z) is not int or not 0 <= z <= 10:
        raise ValueError("invalid_block_z")
    required = raw.get("required", True)
    if type(required) is not bool:
        raise ValueError("invalid_block_required")
    editable = raw.get("editable", "native_text" if kind not in ("media", "free_svg") else "replaceable_media")
    if editable not in ("native_text", "native_shape", "native_chart", "replaceable_media", "raster_svg"):
        raise ValueError("invalid_block_editable")
    props = raw.get("props") or {}
    if not isinstance(props, dict):
        raise ValueError("invalid_block_props")
    if strict_props:
        bad = set(props) - (ALLOWED_PROPS_COMMON | ALLOWED_PROPS_BY_KIND[kind])
        if bad:
            raise ValueError(f"unsupported_block_prop: {kind}.{','.join(sorted(bad))}")
    # Kind-specific light validation
    if kind == "text" and "variant" in props and props["variant"] not in TEXT_VARIANTS:
        raise ValueError("invalid_text_variant")
    if kind == "chart" and "chart_kind" in props and props["chart_kind"] not in CHART_KINDS:
        raise ValueError("invalid_chart_kind")
    if kind in ("icon", "text") and "icon_kind" in props and props["icon_kind"] not in ICON_KINDS:
        raise ValueError("invalid_icon_kind")
    for key in TEXT_COLOR_PROPS:
        if key in props and props[key] not in ACCENT_ROLES:
            raise ValueError("invalid_block_color_role")
    for key in _WAVE2_BOOL_PROPS.get(kind, ()):
        if key in props and type(props[key]) is not bool:
            raise ValueError(f"invalid_{key}")
    for key in ("bottom_strip_role", "alert_role"):
        if key in props and props[key] not in ACCENT_ROLES:
            raise ValueError(f"invalid_{key}")
    if kind == "flow" and "alert_color" in props:
        _check_color(props["alert_color"])
    if kind == "chart":
        for key in ("delta_cols", "line_series_count"):
            if key in props and (type(props[key]) is not int or not 1 <= props[key] <= 2):
                raise ValueError(f"invalid_{key}")
    if kind == "group" and "combinator" in props and props["combinator"] not in COMBINATORS:
        raise ValueError("invalid_group_combinator")
    if kind == "media":
        policy = props.get("asset_policy", "new_text_free_asset")
        if policy != "new_text_free_asset":
            raise ValueError("media_requires_new_text_free_asset")
        props = {**props, "asset_policy": "new_text_free_asset"}
        if "fit" in props and props["fit"] not in MEDIA_FITS:
            raise ValueError("invalid_media_fit")
        if "focal" in props:
            focal = props["focal"]
            if (not isinstance(focal, (list, tuple)) or len(focal) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0
                           for v in focal)):
                raise ValueError("invalid_media_focal")
            props["focal"] = [round(float(v), 4) for v in focal]

    slots = _validate_slots(raw.get("slots") or {})
    evidence = raw.get("evidence") or {"basis": "host_inferred", "confidence": 0.8}
    if not isinstance(evidence, dict):
        raise ValueError("invalid_block_evidence")

    out: dict[str, Any] = {
        "id": bid,
        "kind": kind,
        "box": box,
        "required": required,
        "frame": frame,
        "tail": tail,
        "header": header,
        "accent_role": accent_role,
        "editable": editable,
        "z": z,
        "props": dict(props),
        "slots": dict(slots),
        "evidence": dict(evidence),
    }
    if parent is not None:
        out["parent"] = parent
    if overlay_of is not None:
        out["overlay_of"] = overlay_of
    if straddle is not None:
        out["straddle"] = straddle
    return out


def _box_overlap_ratio(a: list[float], b: list[float]) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[0] + a[2], b[0] + b[2])
    y2 = min(a[1] + a[3], b[1] + b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    small = min(a[2] * a[3], b[2] * b[3])
    return inter / small if small > 0 else 0.0


def _validate_omitted(raw: Any, by_id: dict[str, Any]) -> list[dict[str, Any]]:
    """Source-free accounting of reference elements the graph deliberately does not render."""
    if not isinstance(raw, list) or len(raw) > MAX_OMITTED_ELEMENTS:
        raise ValueError("invalid_omitted_elements")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("invalid_omitted_element")
        if set(item) - _OMISSION_KEYS:
            raise ValueError("unknown_omitted_field: " + ",".join(sorted(set(item) - _OMISSION_KEYS)))
        oid = item.get("id")
        if not isinstance(oid, str) or not _ID_RE.fullmatch(oid):
            raise ValueError("invalid_omitted_id")
        if oid in seen:
            raise ValueError(f"duplicate_omitted_id: {oid}")
        seen.add(oid)
        okind = item.get("kind")
        if not isinstance(okind, str) or not _OMISSION_KIND_RE.fullmatch(okind) or ".." in okind:
            raise ValueError("invalid_omitted_kind")
        parent = item.get("parent")
        if parent is not None and (not isinstance(parent, str) or parent not in by_id):
            raise ValueError(f"invalid_omitted_parent: {oid}")
        importance = item.get("importance", "minor")
        if importance not in OMISSION_IMPORTANCES:
            raise ValueError("invalid_omitted_importance")
        reason = item.get("reason")
        if reason not in OMISSION_REASONS:
            raise ValueError("invalid_omitted_reason")
        status = item.get("status", "omitted")
        if status not in OMISSION_STATUSES:
            raise ValueError("invalid_omitted_status")
        entry: dict[str, Any] = {"id": oid, "kind": okind, "box": _check_box(item.get("box")),
                                 "importance": importance, "reason": reason, "status": status}
        if parent is not None:
            entry["parent"] = parent
        out.append(entry)
    return out


def validate_block_graph(raw: dict[str, Any], *, strict_props: bool = True) -> dict[str, Any]:
    """Validate and canonicalize a ``memoppt.blueprint/2`` Block-Graph.

    ``strict_props`` rejects any ``props`` key the compiler would silently ignore.
    """
    if not isinstance(raw, dict):
        raise ValueError("invalid_block_graph")
    if raw.get("schema") != SCHEMA_V2:
        raise ValueError("invalid_block_graph_schema")
    _scan_leaks(raw)

    allowed_top = {
        "schema", "origin", "geometry_basis", "source_content", "source_aspect",
        "canvas", "style", "blocks", "relations", "reading_order", "archetype_hint", "source_ref",
        "omitted_elements",
    }
    if set(raw) - allowed_top:
        raise ValueError("unknown_block_graph_field: " + ",".join(sorted(set(raw) - allowed_top)))

    origin = raw.get("origin", "image_host_inferred")
    if origin not in ORIGINS:
        raise ValueError("invalid_origin")
    geom = raw.get("geometry_basis", "host_estimated")
    if geom not in GEOM_BASES:
        raise ValueError("invalid_geometry_basis")
    if raw.get("source_content") != "excluded":
        raise ValueError("source_content_must_be_excluded")

    canvas = raw.get("canvas") or {"aspect": "16:9", "width_px": 1280, "height_px": 720}
    if not isinstance(canvas, dict) or canvas.get("width_px", 1280) != 1280 or canvas.get("height_px", 720) != 720:
        raise ValueError("invalid_canvas")

    style = _validate_style(raw.get("style"))
    raw_blocks = raw.get("blocks")
    if not isinstance(raw_blocks, list) or not 2 <= len(raw_blocks) <= 24:
        raise ValueError("invalid_blocks_count")

    blocks = [_validate_block(b, strict_props=strict_props) for b in raw_blocks]
    by_id: dict[str, dict[str, Any]] = {}
    for b in blocks:
        if b["id"] in by_id:
            raise ValueError(f"duplicate_block_id: {b['id']}")
        by_id[b["id"]] = b

    # Validate parent / overlay references (must exist & no self-loop)
    for b in blocks:
        for ref_key in ("parent", "overlay_of"):
            ref = b.get(ref_key)
            if ref is not None:
                if ref == b["id"] or ref not in by_id:
                    raise ValueError(f"invalid_block_ref: {b['id']}->{ref}")

    # Overlap guard: allow intentional parent/child or overlay_of or group containment;
    # reject severe unintentional overlap (> 0.25 of smaller leaf block) between unrelated siblings.
    for i in range(len(blocks)):
        a = blocks[i]
        for j in range(i + 1, len(blocks)):
            b = blocks[j]
            if a["kind"] == "group" or b["kind"] == "group":
                continue
            related = (
                a.get("parent") == b["id"]
                or b.get("parent") == a["id"]
                or a.get("overlay_of") == b["id"]
                or b.get("overlay_of") == a["id"]
                or (a.get("overlay_of") and a.get("overlay_of") == b.get("overlay_of"))
            )
            if related:
                continue
            if _box_overlap_ratio(a["box"], b["box"]) > 0.25:
                raise ValueError(f"undeclared_block_overlap: {a['id']},{b['id']}")

    raw_rels = raw.get("relations") or []
    if not isinstance(raw_rels, list) or len(raw_rels) > 32:
        raise ValueError("invalid_relations")
    relations = []
    for rel in raw_rels:
        if not isinstance(rel, dict):
            raise ValueError("invalid_relation")
        src, dst, rkind = rel.get("from"), rel.get("to"), rel.get("kind")
        if src not in by_id or dst not in by_id or src == dst:
            raise ValueError("invalid_relation_endpoint")
        if rkind not in REL_KINDS:
            raise ValueError("invalid_relation_kind")
        route = rel.get("route", "elbow")
        head = rel.get("head", "arrow")
        if route not in REL_ROUTES or head not in REL_HEADS:
            raise ValueError("invalid_relation_style")
        relations.append({
            "from": src,
            "to": dst,
            "kind": rkind,
            "route": route,
            "head": head,
            "required": bool(rel.get("required", True)),
        })

    reading_order = raw.get("reading_order") or [b["id"] for b in blocks if b["kind"] != "group"]
    if not isinstance(reading_order, list) or any(bid not in by_id for bid in reading_order):
        raise ValueError("invalid_reading_order")

    out: dict[str, Any] = {
        "schema": SCHEMA_V2,
        "origin": origin,
        "geometry_basis": geom,
        "source_content": "excluded",
        "source_aspect": str(raw.get("source_aspect") or "16:9"),
        "canvas": {"aspect": "16:9", "width_px": 1280, "height_px": 720},
        "style": style,
        "blocks": blocks,
        "relations": relations,
        "reading_order": reading_order,
    }
    if raw.get("archetype_hint"):
        out["archetype_hint"] = str(raw["archetype_hint"])
    if "source_ref" in raw:
        out["source_ref"] = _validate_source_ref(raw["source_ref"])
    if raw.get("omitted_elements") is not None:
        omitted = _validate_omitted(raw["omitted_elements"], by_id)
        if omitted:
            out["omitted_elements"] = omitted
    return out


def upgrade_v1_to_v2(bp_v1: dict[str, Any]) -> dict[str, Any]:
    """Expand a legacy ``memoppt.blueprint/1`` archetype into a ``memoppt.blueprint/2`` block graph."""
    style_in = bp_v1["style"]
    style = {
        "tone": style_in["tone"],
        "background": style_in["background"],
        "surface": style_in["surface"],
        "primary": style_in["primary"],
        "accent": style_in["accent"],
        "text": style_in["text"],
        "muted": style_in["muted"],
        "density": "balanced",
        "texture": "dot",
        "pill_headers": 0,
        "boxed_target": 5,
        "dark_fill_ratio": 0.1,
    }
    if "accent_2" in style_in:
        style["accent_2"] = style_in["accent_2"]
    if "ladder" in style_in:
        style["ladder"] = list(style_in["ladder"])

    role_to_kind = {
        "header": ("text", {"variant": "title"}, "none", "none"),
        "title": ("text", {"variant": "title"}, "none", "none"),
        "explanation": ("text", {"variant": "bullets"}, "none", "none"),
        "callouts": ("text", {"variant": "bullets"}, "none", "none"),
        "hero": ("media", {"asset_policy": "new_text_free_asset", "pedestal": "orbit"}, "none", "none"),
        "hero_visual": ("media", {"asset_policy": "new_text_free_asset", "pedestal": "orbit"}, "none", "none"),
        "hero_visual_slot": ("media", {"asset_policy": "new_text_free_asset", "pedestal": "orbit"}, "none", "none"),
        "metrics": ("stat", {"direction": "column", "count": bp_v1.get("slots", {}).get("metrics_count", 3), "bars": "ratio"}, "none", "none"),
        "cards": ("group", {"combinator": "grid", "cols": bp_v1.get("slots", {}).get("cards_count", 3)}, "hairline", "none"),
        "takeaway": ("text", {"variant": "note"}, "chevron", "none"),
    }
    blocks = []
    for r in bp_v1.get("regions", []):
        kind, props, frame, header = role_to_kind.get(r["role"], ("text", {"variant": "prose"}, "hairline", "none"))
        blocks.append({
            "id": r["id"],
            "kind": kind,
            "box": list(r["box"]),
            "frame": frame,
            "header": header,
            "props": props,
            "required": True,
        })
    relations = [
        {"from": rel["from"], "to": rel["to"], "kind": rel["kind"], "route": "elbow", "head": "dot"}
        for rel in bp_v1.get("relations", [])
        if any(b["id"] == rel["from"] for b in blocks) and any(b["id"] == rel["to"] for b in blocks)
    ]
    return validate_block_graph({
        "schema": SCHEMA_V2,
        "origin": bp_v1.get("origin", "image_host_inferred"),
        "geometry_basis": bp_v1.get("geometry_basis", "host_estimated"),
        "source_content": "excluded",
        "archetype_hint": bp_v1.get("archetype"),
        "style": style,
        "blocks": blocks,
        "relations": relations,
    })


def structural_similarity(ref_graph: dict[str, Any], actual_block_ids: set[str], actual_kinds: Counter[str] | None = None, actual_relations: int | None = None) -> dict[str, Any]:
    """Compute a measurable structural-fidelity breakdown between a reference Block-Graph and rendered output."""
    g = validate_block_graph(ref_graph)
    req_blocks = [b for b in g["blocks"] if b.get("required", True) and b["kind"] != "group"]
    req_ids = {b["id"] for b in req_blocks}
    matched_ids = req_ids & set(actual_block_ids)
    block_recall = round(len(matched_ids) / max(1, len(req_ids)), 4)

    ref_kinds = Counter(b["kind"] for b in req_blocks)
    if actual_kinds is None:
        actual_kinds = Counter(b["kind"] for b in req_blocks if b["id"] in matched_ids)
    inter = sum(min(ref_kinds[k], actual_kinds.get(k, 0)) for k in ref_kinds)
    kind_recall = round(inter / max(1, sum(ref_kinds.values())), 4)

    req_rels = [r for r in g["relations"] if r.get("required", True)]
    if not req_rels:
        rel_recall = 1.0
    elif actual_relations is not None:
        rel_recall = round(min(len(req_rels), max(0, actual_relations)) / len(req_rels), 4)
    else:
        rel_recall = round(
            sum(1 for r in req_rels if r["from"] in matched_ids and r["to"] in matched_ids) / len(req_rels), 4
        )

    score = round(0.50 * block_recall + 0.30 * kind_recall + 0.20 * rel_recall, 4)
    return {
        "required_blocks": len(req_ids),
        "matched_blocks": len(matched_ids),
        "missing_blocks": sorted(req_ids - matched_ids),
        "block_recall": block_recall,
        "kind_recall": kind_recall,
        "relation_recall": rel_recall,
        "structural_score": score,
        "has_relations": bool(req_rels),
    }
