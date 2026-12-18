"""Transfer visual technique without copying source content or manufacturing evidence."""

from __future__ import annotations

import re
from io import BytesIO
from zipfile import ZipFile

# Source-free attributes that can be learned. The subject, facts and prompts belong to the new draft only.
EVIDENCE = frozenset(("photo", "micrograph", "screenshot", "source_figure", "logo"))
ILLUSTRATIONS = frozenset(("technical_illustration", "illustration", "decoration"))
CHOICES = {
    "role": EVIDENCE | ILLUSTRATIONS | {"unclassified"},
    "view": {"front", "top", "side", "isometric", "cross_section", "macro", "perspective"},
    "composition": {"single", "exploded", "cutaway", "sequence", "comparison", "detail", "inset"},
    "finish": {"studio_3d", "engineering", "matte", "metallic", "photographic", "flat", "line_art"},
    "clear_space": {"left", "right", "top", "bottom", "even"},
    "backdrop": {"transparent", "light", "dark", "varied"},
    "texture": {"continuous", "flat", "mixed"},
    "colour": {"monochrome", "muted", "colourful"},
}
# Only explicit cues, not guesses based on file extension, aspect ratio or page topic.
_CUES = (
    ("micrograph", r"(?<![a-z])(?:x[- ]?)?(?:sem|tem|stem)(?![a-z])|显微(?:镜|图|照片|影像)|电镜|micrograph|microscopy"),
    ("screenshot", r"截[图屏]|屏幕快照|screenshot|screen capture"),
    ("logo", r"(?<![a-z])logo(?![a-z])|商标|品牌标志"),
    ("photo", r"实拍|实物照|现场照|照片|photograph|\bphoto\b"),
    ("source_figure", r"实测|证据图|原始图|原图|原文图|论文图|真实剖面|source figure|measured data"),
    ("technical_illustration", r"工艺示意|结构示意|剖面示意|技术插图|爆炸图|exploded view|technical illustration"),
    ("illustration", r"概念插画|概念图|场景插画|concept art"),
)


def classify(text):
    return next((role for role, rx in _CUES if re.search(rx, text, re.I)), "unclassified")


def validate(spec):
    if not isinstance(spec, dict) or set(spec) - CHOICES.keys():
        bad = sorted(set(spec) - CHOICES.keys()) if isinstance(spec, dict) else type(spec).__name__
        raise ValueError(f"invalid_media_visual_fields (got={bad}; allowed_keys={sorted(CHOICES)})")
    for key, val in spec.items():
        if not isinstance(val, str) or val not in CHOICES[key]:
            raise ValueError(f"invalid_media_visual_{key} (got={val!r}; allowed={sorted(CHOICES[key])})")
    return dict(spec)


_VISUAL_ROLE_ALIASES = {
    "diagram": "technical_illustration",
    "schematic": "technical_illustration",
    "architecture": "technical_illustration",
    "map": "technical_illustration",
    "chart": "technical_illustration",
    "infographic": "technical_illustration",
    "wireframe": "technical_illustration",
    "artwork": "illustration",
    "hero": "illustration",
    "graphic": "illustration",
    "decorative": "decoration",
    "background": "decoration",
    "photograph": "photo",
    "image": "unclassified",
    "picture": "unclassified",
}


def normalize_visual_spec(raw):
    """Best-effort normalization of host-inferred media.props.visual into a valid CHOICES dict."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        tok = raw.strip().lower().replace("-", "_").replace(" ", "_")
        if tok in CHOICES["role"]:
            return {"role": tok}
        if tok in _VISUAL_ROLE_ALIASES:
            return {"role": _VISUAL_ROLE_ALIASES[tok]}
        cue = classify(raw)
        if cue != "unclassified":
            return {"role": cue}
        if any(w in tok for w in ("wireframe", "line", "chip", "circuit", "stack", "tech", "map", "flow", "cross")):
            return {"role": "technical_illustration"}
        return {"role": "illustration"}
    if not isinstance(raw, dict):
        return {"role": "unclassified"}
    out = {}
    for k, v in raw.items():
        lk = str(k).strip().lower()
        if lk == "color":
            lk = "colour"
        if lk not in CHOICES or not isinstance(v, str):
            continue
        lv = v.strip().lower().replace("-", "_").replace(" ", "_")
        if lk == "colour" and lv == "colorful":
            lv = "colourful"
        if lk == "role" and lv not in CHOICES["role"]:
            lv = _VISUAL_ROLE_ALIASES.get(lv, classify(v))
        if lv in CHOICES[lk]:
            out[lk] = lv
    return out


def _appearance(raw, crop):
    """Measure what is visible in the slide. No pixels, source words or paths are retained."""
    import numpy as np
    from PIL import Image

    with Image.open(BytesIO(raw)) as image:
        if image.format not in ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "WMF"):
            return {}
        image.draft("RGB", (320, 320))
        w, h = image.size
        left, top, right, bottom = (max(0, min(1, v)) for v in crop)
        if left + right >= 1 or top + bottom >= 1 or min(w, h) < 8:
            return {}
        region = image.crop((round(w * left), round(h * top), round(w * (1-right)), round(h * (1-bottom))))
        region.thumbnail((160, 160))
        if min(region.size) < 4:
            return {}
        px = np.asarray(region.convert("RGBA"), dtype=np.int16)
    rgb, mask = px[:, :, :3], px[:, :, 3] > 64
    if mask.sum() < 16:
        return {}
    border = np.concatenate([px[0], px[-1], px[:, 0], px[:, -1]])
    if np.mean(border[:, 3] < 64) > .55:
        background = "transparent"
        blank = ~mask
    else:
        light = rgb.min(axis=2) > 230
        dark = rgb.max(axis=2) < 60
        if np.mean(border[:, :3].min(axis=1) > 230) > .76:
            background, blank = "light", light
        elif np.mean(border[:, :3].max(axis=1) < 60) > .76:
            background, blank = "dark", dark
        else:
            background, blank = "varied", None
    # Local variation is a rendering cue only. A grayscale photograph may also be a micrograph.
    diff = np.concatenate([np.abs(np.diff(rgb, axis=axis)).max(axis=2).ravel() for axis in (0, 1)])
    flat = float(np.mean(diff < 4))
    texture = "flat" if flat > .78 else "continuous" if flat < .32 else "mixed"
    chroma = np.percentile((rgb.max(axis=2) - rgb.min(axis=2))[mask], 90)
    colour = "monochrome" if chroma < 10 else "muted" if chroma < 85 else "colourful"
    result = {"backdrop": background, "texture": texture, "colour": colour}
    if blank is not None:
        h, w = blank.shape
        strips = {"left": blank[:, :w//3], "right": blank[:, -(w//3):],
                  "top": blank[:h//3], "bottom": blank[-(h//3):]}
        spaces = sorted((float(np.mean(band)), name) for name, band in strips.items())
        if spaces[-1][0] >= .93 and spaces[-1][0] - spaces[-2][0] >= .20:
            result["clear_space"] = spaces[-1][1]
    return result


def measure_pictures(deck, path):
    """Read the selected slides' embedded rasters once per part/crop, never follow external links."""
    from PIL import Image

    cache = {}
    indices = {}
    with ZipFile(path) as archive:
        for slide in deck["slides"]:
            if slide.get("hidden"):
                continue
            for node in slide["nodes"]:
                if node["kind"] != "picture" or node.get("hidden") or not (node.get("media") or node.get("svg_part")):
                    continue
                part = node.get("media")
                crop = tuple((node.get("crop") or {}).get(key, 0) for key in "ltrb")
                # Different original Office SVGs can share a one-pixel PNG compatibility image.
                node["picture_index"] = indices.setdefault((node.get("svg_part") or part, crop), len(indices) + 1)
                if not part:
                    continue
                if (part, crop) not in cache:
                    try:
                        cache[part, crop] = _appearance(archive.read(part), crop)
                    except (KeyError, OSError, ValueError, NotImplementedError, Image.DecompressionBombError):
                        cache[part, crop] = {}
                node["appearance"] = cache[part, crop]


def from_picture(node, nodes):
    """Infer only design attributes. A caption must be immediately adjacent and horizontally aligned."""
    x, y, w, h = node["normalized_box"]
    nearby = []
    for other in nodes:
        if other["kind"] != "text" or other.get("hidden"):
            continue
        a, b, c, d = other["normalized_box"]
        gap = b - (y + h)
        if -.01 <= gap <= .035 and abs(x + w / 2 - a - c / 2) < .20 * w and c <= w * 1.25 and d <= .09:
            nearby.append((abs(gap), other.get("text", "")))
    label = " ".join([node.get("name", ""), node.get("media_description", ""), min(nearby)[1] if nearby else ""])
    visual = {"role": classify(label), **node.get("appearance", {})}
    if re.search(r"剖面|截面|cross[- ]section|x[- ]sem", label, re.I):
        visual["view"] = "cross_section"
    if re.search(r"爆炸图|exploded view", label, re.I):
        visual["composition"] = "exploded"
    elif re.search(r"局部放大|细节图|close[- ]up", label, re.I):
        visual["composition"] = "detail"
    return visual


def bind(props, data):
    """A new subject can specialize a generic slot, but cannot downgrade a measured source to art."""
    original = validate(props.get("visual", {}))
    current = validate(data.get("visual", {}))
    visual = {**original, **current}
    role = visual.get("role", "unclassified")
    cue = classify(str(data.get("subject") or ""))
    if cue in EVIDENCE and role not in EVIDENCE:
        role = cue
    elif role == "unclassified":
        role = cue
    if original.get("role") in EVIDENCE and role != original["role"]:
        raise ValueError("evidence_role_change_requires_new_layout")
    visual["role"] = role
    return visual


def guidance(role):
    if role in EVIDENCE:
        return "仅使用获准的真实素材，保留出处和完整画面，缺失时报告缺图"
    if role in ILLUSTRATIONS:
        return "先找可复用素材，再按新主题调用出图接口，保留独立图注"
    return "请确认图片用途，未确认前仅查找已有素材，禁止手绘替代"


def _phrases(data, key):
    val = data.get(key, [])
    if not isinstance(val, list) or len(val) > 16 or not all(
            isinstance(v, str) and v.strip() and len(v) <= 300 for v in val):
        raise ValueError("invalid_media_" + key)
    return [v.strip() for v in val]


def binding_fields(visual, data):
    fields = {"visual": visual}
    for key in ("entity_id", "asset_id"):
        if key in data:
            if not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > 256:
                raise ValueError("invalid_media_" + key)
            fields[key] = data[key]
    for key in ("must_show", "avoid"):
        if key in data:
            fields[key] = _phrases(data, key)
    return fields


def route(raw, policy, aspect):
    """Produce a host job from a compiled receipt or a payload slot. Never import a learned prompt."""
    subject = raw.get("subject") or raw.get("query") or ""
    if not isinstance(subject, str):
        raise ValueError("invalid_media_subject")
    subject = subject.strip()
    visual = bind({}, {**raw, "subject": subject})
    role = visual["role"]
    typed_evidence = role in EVIDENCE
    # The v4 "photo" display policy also described cropping of generic assets.
    # It cannot grant permission to synthesize an image or override a typed slot.
    if policy in (EVIDENCE - {"photo"}) or policy in ("chart", "pdf_crop"):
        role = visual["role"] = policy if policy in EVIDENCE else "source_figure"
    elif policy == "photo" and role in ILLUSTRATIONS:
        role = visual["role"] = "photo"
    reason = ("source_required" if role in EVIDENCE else
              "classify_visual" if role == "unclassified" else
              "specified_asset" if raw.get("asset_id") or raw.get("entity_id") else
              "subject_required" if not subject else
              "generation_disabled" if raw.get("allow_ai_generation") is False else "illustration")
    eligible = reason == "illustration"
    out = {"visual": visual, "allow_ai_generation": eligible, "decision": reason,
           "source_order": ["supplied", "library"] + (["generate"] if eligible else []),
           "allow_svg_redraw": False}
    if role in EVIDENCE:
        # An old layout may only carry a fitting policy (chart, logo, pdf_crop).
        # Preserve its manifest contract. New source-bearing roles require a reference.
        out["requires_reference"] = typed_evidence or policy in ("micrograph", "source_figure", "screenshot")
    if not eligible:
        return out
    width, height = ((1536, 1024) if aspect >= 1.21 else (1024, 1536) if aspect <= .83 else (1024, 1024))
    render = ", ".join(f"{k.replace('_', ' ')}: {v.replace('_', ' ')}" for k, v in visual.items())
    prompt = [f"Create one wordless illustration of {subject}.", render + ".",
              f"Compose for a {aspect:.3f}:1 frame. Keep the entire subject and important details visible."]
    if raw.get("background_hex"):
        prompt.append(f"Background colour: {raw['background_hex']}.")
    if raw.get("overlay_tags"):
        prompt.append("Leave clear space for the presentation's editable annotations.")
    if raw.get("must_show"):
        prompt.append("Include: " + "; ".join(_phrases(raw, "must_show")) + ".")
    if raw.get("avoid"):
        prompt.append("Avoid: " + "; ".join(_phrases(raw, "avoid")) + ".")
    prompt.append("No text, labels, logos, numbers, watermarks, measurement scales, SEM imagery or simulated evidence.")
    out["generation"] = {"prompt": " ".join(prompt), "width": width, "height": height,
                         "size": f"{width}x{height}", "disclosure": "AI 生成示意图"}
    return out


def check_source(req, source, provenance, fit_mode):
    role = (req.get("visual") or {}).get("role")
    sid = req.get("slot_id")
    if source == "generated" and (req.get("allow_ai_generation") is not True or role not in ILLUSTRATIONS
                                  or req.get("entity_id") or req.get("asset_id")):
        raise ValueError(f"generated_asset_not_allowed:{sid}")
    if role in EVIDENCE:
        if fit_mode == "cover":
            raise ValueError(f"evidence_requires_contain:{sid}")
        if req.get("requires_reference", True) and (
                not isinstance(provenance, dict) or not isinstance(provenance.get("reference"), str)
                or not provenance["reference"].strip()):
            raise ValueError(f"evidence_source_reference_required:{sid}")
