"""Learn and maintain evidence-backed MemoPPT style profiles."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from statistics import median
from uuid import uuid4

from _ooxml import make_report, write_json
from _taxonomy import normalize_genre
from library_db import _append_event, _open_db
from ref_ingest import dissect_pdf, dissect_pptx


def observation(value=None, source=None, pages=()):
    return {"value": value, "source": source, "pages": sorted(set(pages))}


def learn_fields(profile):
    slides = profile["slides"]
    pages = [s["page"] for s in slides]
    theme = profile.get("declared_identity", {}).get("theme", {})
    colors = theme.get("color_scheme", {})
    mapping = theme.get("clr_map", {})
    palette = {k: observation() for k in ("light_bg", "dark_bg", "surface", "accent", "accent_2", "text", "muted")}
    for key, slot, default in (("surface", "bg2", "lt2"), ("accent", "accent1", "accent1"),
                               ("accent_2", "accent2", "accent2"), ("text", "tx1", "dk1"), ("muted", "tx2", "dk2")):
        color = colors.get(mapping.get(slot, default))
        if color:
            palette[key] = observation(color, "declared theme", pages)
    tones = defaultdict(list)
    backgrounds = defaultdict(list)
    sizes = defaultdict(list)
    faces = defaultdict(list)
    char_counts = []
    for slide in slides:
        page = slide["page"]
        bg = slide.get("bg_hex")
        background = next(iter(slide.get("background_chain", [])), {})
        if not bg and background.get("color"):
            token = background["color"]
            bg = colors.get(mapping.get(token, token), token)
        if bg and re.fullmatch(r"#[0-9A-Fa-f]{6}", bg):
            rgb = [int(bg[i:i+2], 16) for i in (1, 3, 5)]
            tone = slide.get("tone") or ("dark" if sum(v*w for v,w in zip(rgb, (.2126,.7152,.0722))) < 128 else "light")
            tones[tone].append(page)
            backgrounds[tone].append(bg)
        if slide.get("raster_slide_only"):
            continue
        if slide.get("native_chars") is not None:
            char_counts.append((page, slide["native_chars"]))
        for layer in slide.get("visual_layers", []):
            for item in [layer, *layer.get("child_text_slots", [])]:
                for face in item.get("fonts", []):
                    if "glyphless" not in face.lower():
                        faces[face].append(page)
                role = item.get("placeholder") or ""
                token = (item.get("name") or "").lower().split("/")[-1]
                if role in {"ctrTitle", "title"}: role = "title"
                elif role == "subTitle": role = "subtitle"
                elif role != "body": role = re.split(r"[-_0-9]", token)[0]
                if role in {"title", "subtitle", "body", "label", "kpi"}:
                    sizes[role].extend((page, pt) for pt in item.get("font_sizes_pt", []))
    for tone, values in backgrounds.items():
        if tone in {"dark", "light"}:
            palette[tone+"_bg"] = observation(Counter(values).most_common(1)[0][0], "slide background", tones[tone])
    pdf = profile.get("pdf_rhythm", {})
    for idx, color in enumerate(pdf.get("top_accent_colors", [])[:2]):
        key = "accent" if idx == 0 else "accent_2"
        observed = [s["page"] for s in slides if color["hex"] in s.get("accent_colors", [])]
        if observed:
            palette[key] = observation(color["hex"], "PDF page palette", observed)
    fonts = {}
    for role in ("major", "minor"):
        declared = theme.get("font_scheme", {}).get(role, {})
        face = declared.get("Hans") or declared.get("ea") or declared.get("latin")
        fonts[role] = observation(face, "declared theme", pages) if face else observation()
    if faces and not fonts["minor"]["value"]:
        face = max(faces, key=lambda k: len(faces[k]))
        fonts["minor"] = observation(face, "most frequent vector text face", faces[face])
    scale = {}
    for role in ("title", "subtitle", "body", "label", "kpi"):
        entries = sizes[role]
        scale[role] = observation(round(median(pt for _, pt in entries)/.75, 2), "native text runs",
                                  (page for page, _ in entries)) if entries else observation()
    measured = sorted(tones["light"] + tones["dark"])
    rhythm = observation({"dark_share": len(tones["dark"])/len(measured), "dark_pages": tones["dark"]},
                         "page backgrounds", measured) if measured else observation()
    zones = [z for z in pdf.get("recurring_chrome_zones", []) if "logo" in z.get("zone", "")]
    chrome = profile.get("declared_identity", {}).get("master_chrome_shapes", [])
    zones.extend(z for z in chrome if "logo" in str(z.get("name","")).lower() and z.get("bbox"))
    margins = {}
    for shape in chrome:
        if not shape.get("bbox"):
            continue
        x, y, w, h = shape["bbox"]
        if w >= 0.8 and 0 < h <= 0.25:
            if y <= 0.01:
                margins["top"] = max(margins.get("top", 0), round((y+h)*720))
            elif y+h >= 0.99:
                margins["bottom"] = max(margins.get("bottom", 0), round((1-y)*720))
        elif h >= 0.8 and 0 < w <= 0.25:
            if x <= 0.01:
                margins["left"] = max(margins.get("left", 0), round((x+w)*1280))
            elif x+w >= 0.99:
                margins["right"] = max(margins.get("right", 0), round((1-x)*1280))
    return {"palette": palette, "fonts": fonts, "type_scale_px": scale, "rhythm": rhythm,
            "logo_zones": observation(zones, "recurring chrome", pages) if zones else observation(),
            "safe_area_px": observation(margins, "master edge bands", pages) if margins else observation(),
            "density": observation(median(v for _,v in char_counts), "native characters per page",
                                   (p for p,_ in char_counts)) if char_counts else observation()}


def index_profile(conn, profile):
    conn.execute("CREATE TABLE IF NOT EXISTS style_profiles (id TEXT PRIMARY KEY, name TEXT, genre TEXT, status TEXT, version INTEGER)")
    conn.execute("INSERT OR REPLACE INTO style_profiles VALUES (?,?,?,?,?)",
                 tuple(profile[k] for k in ("id", "name", "genre", "status", "version")))


def profile_path(lib, style_id):
    if not re.fullmatch(r"style_[0-9a-f]{12}", style_id):
        raise ValueError("invalid style ID")
    return Path(lib) / "styles" / (style_id + ".json")


def save_profile(lib, profile):
    path = profile_path(lib, profile["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, profile)
    conn = _open_db(Path(lib) / "library.sqlite")
    try:
        index_profile(conn, profile)
        conn.commit()
    finally:
        conn.close()
    _append_event(Path(lib) / "events.jsonl", "style_profile_saved", {"profile": profile})
    return make_report("style_profile", "passed", profile=profile, metrics={"path": str(path)})


def learn(ref, name, lib, genre=None):
    src = Path(ref)
    if src.suffix.lower() == ".json":
        doc = json.loads(src.read_text(encoding="utf-8"))
        profile = doc.get("profile", doc)
    else:
        readers = {".pdf": dissect_pdf, ".pptx": dissect_pptx}
        if src.suffix.lower() not in readers:
            raise ValueError("expected PPTX, PDF or reference profile JSON")
        report = readers[src.suffix.lower()](src)
        if report["status"] != "passed":
            return make_report("style_profile", "failed", problems=report["problems"])
        profile = report["profile"]
    return save_profile(lib, {"id": "style_" + uuid4().hex[:12], "name": name, "version": 1,
                              "genre": normalize_genre(genre, strict=True) if genre else None, "status": "active",
                              "reference": profile.get("source_file", src.name), **learn_fields(profile)})

def read_profile(lib, selector):
    path = Path(selector)
    if not path.is_file():
        path = profile_path(lib, str(selector))
    return json.loads(path.read_text(encoding="utf-8"))


def apply_updates(profile, updates):
    for field, value in updates.items():
        parts = field.split(".")
        target = profile
        for part in parts:
            if not isinstance(target, dict) or part not in target:
                raise ValueError(f"unknown style field: {field}")
            target = target[part]
        if not isinstance(target, dict) or "value" not in target:
            raise ValueError(f"update a measured field: {field}")
        if parts[0] == "palette" and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
            raise ValueError(f"expected a hex color: {field}")
        if parts[0] == "type_scale_px" and not (isinstance(value, (int, float)) and 0 < value <= 720):
            raise ValueError(f"expected a positive font size: {field}")
        target.update(observation(value, "confirmed update"))
    profile["version"] += 1


def prepare_style(profile, theme, safe, has_base):
    from adaptive_render import _blend_hex, _safe_css_color, _safe_css_font
    if profile.get("status") != "active":
        raise ValueError("style profile retired")
    overrides = []
    palette_changed = False
    for section, keys in (("palette", {"light_bg": "bg", "surface": "surface", "accent": "accent", "text": "text", "muted": "muted"}),
                          ("fonts", {"major": "font_major", "minor": "font_minor"})):
        for field, key in keys.items():
            value = profile[section][field]["value"]
            if value is None:
                continue
            if has_base:
                if value != theme[key]:
                    overrides.append(f"{section}.{field}")
            else:
                theme[key] = _safe_css_color(value, theme[key]) if section == "palette" else _safe_css_font(value)
                if section == "palette":
                    palette_changed = True
    second = profile["palette"]["accent_2"]["value"]
    if second:
        if has_base:
            if second != theme.get("accent_2"):
                overrides.append("palette.accent_2")
        else:
            theme["accent_2"] = _safe_css_color(second, theme["accent"])
    if palette_changed and not has_base:
        theme["border"] = _blend_hex(theme["text"], theme["bg"], 0.16)
        theme["surface_alt"] = _blend_hex(theme["accent"], theme["surface"], 0.08)
        theme["accent_soft"] = _blend_hex(theme["accent"], theme["bg"], 0.12)
    margins = profile["safe_area_px"]["value"]
    if margins:
        if has_base:
            if margins != safe:
                overrides.append("safe_area_px")
        else:
            safe.update({k: int(margins[k]) for k in safe if k in margins})
    css = []
    for role, obs in profile["type_scale_px"].items():
        if obs["value"] is not None:
            css.append(f"  --ppt-fs-{role}: {float(obs['value']):g}px;")
    result = (":root {\n" + "\n".join(css) + "\n}\n") if css else ""
    dark = profile["palette"]["dark_bg"]["value"]
    if dark and not has_base:
        result += f'[data-slide-tone="dark"] {{ --ppt-bg: {_safe_css_color(dark, theme["bg"])}; }}\n'
    elif dark and has_base:
        overrides.append("palette.dark_bg")
    return result, overrides


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for action in ("learn", "list", "show", "retire", "apply-update"):
        cmd = subs.add_parser(action)
        cmd.add_argument("--lib", required=True)
        if action == "learn":
            cmd.add_argument("reference")
            cmd.add_argument("--name", required=True)
            cmd.add_argument("--genre")
        elif action != "list":
            cmd.add_argument("--id", required=True)
        if action == "apply-update":
            cmd.add_argument("--updates", required=True, help="JSON file mapping field paths to confirmed values")
    args = parser.parse_args()
    lib = Path(args.lib)
    try:
        if args.action == "learn":
            report = learn(args.reference, args.name, lib, args.genre)
        elif args.action == "list":
            items = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((lib/"styles").glob("style_*.json"))]
            report = make_report("style_profile", "passed", styles=[{k: item[k] for k in ("id","name","version","status","genre")} for item in items])
        else:
            profile = read_profile(lib, args.id)
            if args.action == "show":
                report = make_report("style_profile", "passed", profile=profile)
            else:
                if args.action == "retire":
                    profile["status"] = "retired"
                    profile["version"] += 1
                else:
                    apply_updates(profile, json.loads(Path(args.updates).read_text(encoding="utf-8")))
                report = save_profile(lib, profile)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        report = make_report("style_profile", "failed", problems=[str(exc)])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
