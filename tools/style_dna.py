"""Content-free, bounded visual observations. No layout admission or media decoding."""
from __future__ import annotations

from collections import Counter, defaultdict
from io import BytesIO
import re
from statistics import median
from zipfile import ZipFile

if __package__:
    from . import element_inventory as inv
else:
    import element_inventory as inv

SCHEMA = "memoppt.style-dna/1"
MOTIFS = ("top_band", "title_underline", "left_stripe", "footer_rule")
MODES = ("flat", "divider", "outlined", "filled", "elevated")
SCALE = {"title": (26, 700), "subtitle": (20, 700), "body": (15, 400),
         "caption": (11, 400), "kpi": (32, 700)}
PALETTE = dict(canvas="#FFFFFF", surface="#F1F5F9", primary="#1E3A8A", accent="#2563EB",
               text="#172033", muted="#475569", border="#CBD5E1")
PANEL = dict(mode="flat", radius_px=0, border_px=0, shadow="none", padding_px=16)
SPACE = dict(safe_ratio=.04, header_ratio=.17, footer_ratio=.06, gutter_px=32, whitespace_ratio=.5)
FIELDS = ["tone", "chrome", *("palette."+k for k in PALETTE), *("panel."+k for k in PANEL),
          *("space."+k for k in SPACE), *(f"type_scale.{k}.{v}" for k in SCALE for v in ("pt", "weight")),
          *("chrome."+k for k in MOTIFS)]


def _require(ok):
    if not ok:
        raise ValueError("invalid_style_dna")


def _keys(obj, keys):
    _require(type(obj) is dict and obj.keys() == set(keys))
    return obj


def _number(x, low, high):
    _require(type(x) in (int, float) and low <= x <= high)
    return round(x, 6)


def _enum(x, choices):
    _require(type(x) is str and x in choices)
    return x


def _color(x):
    _require(type(x) is str and re.fullmatch(r"#[0-9a-fA-F]{6}", x))
    return x.upper()


def _chrome(item):
    _keys(item, ("kind", "box", "color", "line_px"))
    box = item["box"]
    _require(type(box) is list and len(box) == 4)
    x, y, w, h = [_number(v, 0, 1) for v in box]
    _require(x+w <= 1.002 and y+h <= 1.002 and (h if item["kind"] == "left_stripe" else w) > 0)
    return dict(kind=_enum(item["kind"], MOTIFS), box=[x, y, w, h],
                color=_color(item["color"]), line_px=_number(item["line_px"], 0, 128))


def validate_style_dna(dna):
    """Reconstruct all leaves, including evidence keys. Never echo rejected input."""
    _keys(dna, ("schema", "origin", "status", "tone", "palette", "type_scale", "panel",
                "chrome", "space", "evidence", "support_pages"))
    _require(dna["schema"] == SCHEMA and dna["origin"] == "ooxml_measured")
    pages = dna["support_pages"]
    _require(type(pages) is int and 0 <= pages <= 1000000)
    palette = {k: _color(v) for k, v in _keys(dna["palette"], PALETTE).items()}
    scale = {}
    for role, spec in _keys(dna["type_scale"], SCALE).items():
        _keys(spec, ("pt", "weight"))
        _require(type(spec["weight"]) is int and spec["weight"] in (400, 700))
        scale[role] = dict(pt=_number(spec["pt"], 1, 400), weight=spec["weight"])
    p = _keys(dna["panel"], PANEL)
    panel = dict(mode=_enum(p["mode"], MODES), radius_px=_number(p["radius_px"], 0, 200),
                 border_px=_number(p["border_px"], 0, 32), shadow=_enum(p["shadow"], ("none", "soft")),
                 padding_px=_number(p["padding_px"], 0, 128))
    space = {k: _number(v, 0, 256 if k == "gutter_px" else 1)
             for k, v in _keys(dna["space"], SPACE).items()}
    _require(type(dna["chrome"]) is list and len(dna["chrome"]) <= len(MOTIFS))
    chrome = [_chrome(item) for item in dna["chrome"]]
    _require(len({c["kind"] for c in chrome}) == len(chrome))
    evidence = {}
    for k, v in _keys(dna["evidence"], FIELDS).items():
        _keys(v, ("source", "support_pages", "confidence"))
        count = v["support_pages"]
        _require(type(count) is int and 0 <= count <= pages)
        source = _enum(v["source"], ("measured", "inferred", "unknown"))
        confidence = _number(v["confidence"], 0, 1)
        _require(source != "unknown" or (not count and not confidence))
        evidence[k] = dict(source=source, support_pages=count, confidence=confidence)
    return dict(schema=SCHEMA, origin="ooxml_measured",
                status=_enum(dna["status"], ("ok", "partial", "insufficient_evidence")),
                tone=_enum(dna["tone"], ("light", "dark")), palette=palette, type_scale=scale,
                chrome=chrome, panel=panel, space=space, evidence=evidence, support_pages=pages)


def _lum(color):
    rgb = [int(color[i:i+2], 16)/255 for i in (1, 3, 5)]
    return sum(k*(c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4)
               for k, c in zip((.2126, .7152, .0722), rgb))


def contrast(a, b):
    lo, hi = sorted((_lum(a), _lum(b)))
    return (hi+.05)/(lo+.05)


def _ink(color, bg):
    if contrast(color, bg) >= 4.5:
        return color
    target = max(("#FFFFFF", "#000000"), key=lambda c: contrast(c, bg))
    for step in range(1, 101):
        blend = "#" + "".join(f"{round((int(color[i:i+2],16)*(100-step)+int(target[i:i+2],16)*step)/100):02X}"
                              for i in (1, 3, 5))
        if contrast(blend, bg) >= 4.5:
            return blend
    return target


def resolve_style_dna(dna, project_theme=None):
    """Title ink lives on the canvas. Module ink lives on the actual panel paint."""
    d = validate_style_dna(dna)
    p, panel, space = d["palette"], d["panel"], d["space"]
    theme = project_theme or {}
    fonts = ("Microsoft YaHei", "微软雅黑", "Arial", "Aptos", "Calibri", "Noto Sans CJK SC", "SimHei")
    for key in ("font_major", "font_minor"):
        d[key] = theme.get(key) if theme.get(key) in fonts else "Microsoft YaHei"
    if d["evidence"]["tone"]["source"] == "unknown" and re.fullmatch(
            r"#[0-9A-Fa-f]{6}", str(theme.get("bg", ""))):
        p["canvas"] = theme["bg"].upper()
        d["tone"] = "dark" if _lum(p["canvas"]) < .3 else "light"
    surface = panel["mode"] in ("filled", "elevated")
    if surface and p["surface"] == p["canvas"]:
        p["surface"] = "#1E293B" if _lum(p["canvas"]) < .3 else "#F1F5F9"
    bg = p["surface"] if surface else p["canvas"]
    d["title_color"] = _ink(p["primary"], p["canvas"])
    for key in ("primary", "accent", "text", "muted"):
        p[key] = _ink(p[key], bg)
    if contrast(p["border"], p["canvas"]) < 1.15:
        p["border"] = "#64748B" if _lum(p["canvas"]) < .3 else "#94A3B8"
    for role, (lo, hi) in dict(title=(20, 44), subtitle=(16, 28), body=(11, 20),
                               caption=(10.5, 18), kpi=(28, 40)).items():
        t = d["type_scale"][role]
        t["pt"] = max(lo, min(hi, t["pt"]))
    scale = d["type_scale"]
    scale["subtitle"]["pt"] = min(scale["title"]["pt"]-1,
                                  max(scale["body"]["pt"]+1, scale["subtitle"]["pt"]))
    scale["body"]["pt"] = min(scale["body"]["pt"], scale["subtitle"]["pt"]-1)
    scale["caption"]["pt"] = min(scale["caption"]["pt"], scale["body"]["pt"])
    for k, (lo, hi) in dict(safe_ratio=(.015, .12), header_ratio=(.1, .32),
                            footer_ratio=(.025, .18), gutter_px=(16, 72)).items():
        space[k] = max(lo, min(hi, space[k]))
    panel["radius_px"] = min(48, panel["radius_px"])
    panel["border_px"] = min(6, panel["border_px"])
    if panel["mode"] == "outlined":
        panel["border_px"] = panel["border_px"] or 1
    if panel["mode"] == "elevated":
        panel["radius_px"] = panel["radius_px"] or 12
        panel["shadow"] = "soft"
    panel["padding_px"] = max(8, panel["radius_px"]*.32 + panel["border_px"],
                              min(36, panel["padding_px"]))
    return d


def _blank():
    return dict(schema=SCHEMA, origin="ooxml_measured", status="insufficient_evidence",
                tone="light", palette=PALETTE.copy(), panel=PANEL.copy(), space=SPACE.copy(),
                type_scale={k: dict(pt=v[0], weight=v[1]) for k, v in SCALE.items()}, chrome=[],
                support_pages=0, evidence={k: dict(source="unknown", support_pages=0, confidence=0)
                                           for k in FIELDS})


def _leaf(d, key):
    *path, last = key.split(".")
    for part in path:
        d = d[part]
    return d, last


def _mode(values):
    return Counter(values).most_common(1)[0][0] if values else None


def _rgb(fill):
    return fill.get("rgb") if fill and fill.get("kind") == "solidFill" and fill.get("opacity") in (None, 1) else None


def _radius(style, box):
    if style.get("geometry") != "roundRect":
        return 0
    for adj in (style.get("adjustments") or {}).get("children", []):
        match = re.fullmatch(r"val (\d+)", adj["attrs"].get("fmla", ""))
        if match:
            return min(200, min(box[2:])*min(.5, int(match[1])/100000))
    return None


def _space(boxes, width, height):
    """Union of visible content rectangles, excluding backgrounds and groups."""
    edges, active = [], set()
    for i, (x, y, w, h) in enumerate(boxes):
        if x+w > 0 and y+h > 0 and x < width and y < height and min(w, h) > 0:
            span = max(0, y), min(height, y+h), i
            edges.extend(((max(0, x), 1, span), (min(width, x+w), -1, span)))
    area = prev = 0
    for x, sign, span in sorted(edges):
        end = 0
        for lo, hi, _ in sorted(active):
            area += (x-prev)*max(0, hi-max(lo, end))
            end = max(end, hi)
        prev = x
        if sign == 1:
            active.add(span)
        else:
            active.discard(span)
    return max(0, min(1, 1-area/(width*height)))


def extract_slide_dna(slide, canvas, chrome_candidates=None):
    d = _blank()
    w, h = canvas["width"], canvas["height"]
    factor = w / canvas.get("width_emu", w*9525)
    master = slide.get("master_only", False)
    nodes = [n for n in slide["nodes"] if not n.get("hidden")]
    chrome = {c["kind"]: _chrome(c) for c in (
        slide.get("chrome_candidates", []) if chrome_candidates is None else chrome_candidates)}
    bg = slide.get("background") or {}
    canvas_color = _rgb(bg.get("fill"))
    canvas_source = "measured"
    if not canvas_color and not bg.get("fill"):
        canvas_color = (bg.get("color") or {}).get("rgb")
        canvas_source = "inferred"
    theme = slide.get("theme", {}).get("colors", {})
    roles, panels, dividers, boxes, padding = defaultdict(list), [], [], [], []
    content = []
    for n in nodes:
        box = n.get("box")
        if not box or n["kind"] == "group":
            continue
        x, y, width, height = box
        style = n.get("style") or {}
        fill, line = _rgb(style.get("fill")), _rgb(style.get("line_fill"))
        if n["kind"] in ("shape", "connector") and not n.get("rotation"):
            if fill and x <= 1 and y <= 1 and width >= .99*w and height >= .99*h:
                canvas_color, canvas_source = fill, "measured"
                continue
            motif = inv.chrome_candidate(box, style, w, h, factor)
            if motif:
                chrome[motif["kind"]] = motif
                continue
            if (fill or line) and ((width <= 5 and height >= .12*h) or (height <= 5 and width >= .15*w)):
                dividers.append(fill or line)
                continue
        if (style.get("geometry") in ("rect", "roundRect") and (line or fill and fill != canvas_color)
                and width >= .09*w and height >= .07*h and width*height < .8*w*h):
            panels.append((box, style, fill, line))
        if n["kind"] in ("text", "picture", "chart", "table"):
            boxes.append(box)
        if n["kind"] == "text":
            content.append(n)
    for n in content:
        y = n["box"][1]
        ph = (n.get("placeholder") or {}).get("type")
        for run in n.get("runs", []):
            pt = run.get("pt")
            if not (run.get("text") or "").strip():
                continue
            if ph in ("title", "ctrTitle") or y < .16*h and (pt or 0) >= 19:
                role = "title"
            elif (pt or 0) >= 20 and re.search(r"\d", run["text"]) and len(run["text"]) <= 24:
                role = "kpi"
            elif ph == "subTitle" or (pt or 0) >= 18 and run.get("bold"):
                role = "subtitle"
            elif y >= .88*h or pt and pt < 11:
                role = "caption"
            else:
                role = "body"
            roles[role].append(run)
    for role, pt in slide.get("master_sizes", {}).items():
        roles[role].append(dict(pt=pt))
    usable = bool(content or panels or dividers or chrome or canvas_color and (master or boxes))
    if not usable:
        return d
    d["support_pages"] = 0 if master else 1
    d["status"] = "partial"

    def put(key, value, source="measured"):
        if value is None:
            return
        if not key.startswith("chrome."):
            target, name = _leaf(d, key)
            target[name] = value
        d["evidence"][key] = dict(source=source, support_pages=d["support_pages"],
                                  confidence=.95 if source == "measured" else .65)

    for role, runs in roles.items():
        pts = [r["pt"] for r in runs if 1 <= (r.get("pt") or 0) <= 400]
        put(f"type_scale.{role}.pt", _mode(pts))
        put(f"type_scale.{role}.weight", _mode([700 if r["bold"] else 400 for r in runs
                                                if r.get("bold") is not None]))
    colors = {k: _mode([r["color"] for r in v if r.get("color") and
                        (r.get("color_ref") or {}).get("opacity") in (None, 1)]) for k, v in roles.items()}
    if not canvas_color and not bg.get("fill"):
        canvas_color, canvas_source = theme.get("lt1"), "inferred"
    put("palette.canvas", canvas_color, canvas_source)
    if canvas_color:
        put("tone", "dark" if _lum(canvas_color) < .3 else "light", "inferred")
    elif colors.get("body") or colors.get("title"):
        dark = _lum(colors.get("body") or colors["title"]) > .5
        put("tone", "dark" if dark else "light", "inferred")
        d["palette"]["canvas"] = "#0F172A" if dark else "#FFFFFF"
    dark = d["tone"] == "dark"
    accent = next((chrome[k]["color"] for k in MOTIFS[:3] if k in chrome), colors.get("kpi"))
    for key, observed, slot in (
            ("text", colors.get("body"), "lt1" if dark else "dk1"),
            ("muted", colors.get("caption"), "lt2" if dark else "dk2"),
            ("primary", colors.get("title"), "lt1" if dark else "dk1"),
            ("accent", accent, "accent1"),
            ("surface", _mode([p[2] for p in panels if p[2]]), "dk2" if dark else "lt2"),
            ("border", _mode(dividers or [p[3] for p in panels if p[3]]) or
             chrome.get("footer_rule", {}).get("color"), "accent6")):
        put("palette."+key, observed or theme.get(slot), "measured" if observed else "inferred")
    if chrome:
        put("chrome", list(chrome.values()))
    for key in chrome:
        put("chrome."+key, True)

    if panels:
        modes, radii, strokes = [], [], []
        for box, style, fill, line in panels:
            shadow = any(e["kind"] == "outerShdw" for e in (style.get("effects") or {}).get("children", []))
            modes.append("elevated" if shadow else "outlined" if line else "filled")
            radius = _radius(style, box)
            if radius is not None:
                radii.append(radius)
            stroke = inv._num((style.get("line") or {}).get("attrs", {}).get("w"))
            if stroke and line:
                strokes.append(min(32, max(0, stroke*factor)))
            x, y, width, height = box
            inside = [a-x for a, b, c, e in boxes if x < a and a+c <= x+width+1 and
                      y <= b and b+e <= y+height+1 and a-x <= 128]
            if inside:
                padding.append(min(inside))
        mode = _mode(modes)
        put("panel.shadow", "soft" if mode == "elevated" else "none", "inferred")
        put("panel.radius_px", median(radii) if radii else 12, "measured" if radii else "inferred")
        if strokes:
            put("panel.border_px", median(strokes))
        if padding:
            put("panel.padding_px", median(padding), "inferred")
    else:
        mode = "divider" if dividers else "flat"
    if panels or dividers or content:
        put("panel.mode", mode, "inferred")
    if boxes:
        put("space.whitespace_ratio", _space(boxes, w, h))
        left = min((x for x, _, _, _ in boxes if 0 <= x <= .2*w), default=None)
        if left is not None:
            put("space.safe_ratio", left/w, "inferred")
        tops = [y/h for _, y, _, _ in boxes if .12*h <= y <= .32*h]
        if tops:
            put("space.header_ratio", min(tops), "inferred")
        rows = sorted([p[0] for p in panels] or boxes, key=lambda b: (round(b[1]/10), b[0]))
        gaps = [b[0]-a[0]-a[2] for a, b in zip(rows, rows[1:]) if abs(a[1]-b[1]) <= 10
                and 4 <= b[0]-a[0]-a[2] <= 128]
        if gaps:
            put("space.gutter_px", median(gaps), "inferred")
    if "footer_rule" in chrome:
        put("space.footer_ratio", 1-chrome["footer_rule"]["box"][1], "inferred")
    elif boxes:
        bottom = max(y+height for _, y, _, height in boxes)
        if .8*h <= bottom <= h:
            put("space.footer_ratio", 1-bottom/h, "inferred")
    if "title_underline" in chrome:
        put("space.header_ratio", chrome["title_underline"]["box"][1], "inferred")
    if not master and canvas_color and all(d["evidence"][k]["source"] == "measured"
                                          for k in ("type_scale.title.pt", "type_scale.body.pt")):
        d["status"] = "ok"
    return validate_style_dna(d)


def aggregate_style_dna(observations):
    """Give each page one vote. Missing fields never cast fallback votes."""
    rows = [o for o in map(validate_style_dna, observations) if o["status"] != "insufficient_evidence"]
    if not rows:
        return _blank()
    d = _blank()
    d["support_pages"] = sum(o["support_pages"] for o in rows)
    d["status"] = "ok" if all(o["status"] == "ok" for o in rows) else "partial"
    for k in FIELDS:
        contributing = [o for o in rows if o["evidence"][k]["source"] != "unknown"]
        if not contributing:
            continue
        if k.startswith("chrome."):
            items = [item for o in contributing for item in o["chrome"] if "chrome."+item["kind"] == k]
            if not items or len(items)*2 < len(rows):
                continue
            color = _mode([item["color"] for item in items])
            d["chrome"].append(next(item for item in items if item["color"] == color))
        elif k != "chrome":
            target, name = _leaf(d, k)
            values = [_leaf(o, k)[0][name] for o in contributing]
            if type(values[0]) is str or k.endswith(".weight"):
                target[name] = _mode(values)
                contributing = [o for o, v in zip(contributing, values) if v == target[name]]
            else:
                target[name] = median(values)
        entries = [o["evidence"][k] for o in contributing]
        d["evidence"][k] = dict(source="measured" if all(v["source"] == "measured" for v in entries)
                                else "inferred", support_pages=sum(v["support_pages"] for v in entries),
                                confidence=sum(v["confidence"] for v in entries)/len(rows))
    if d["tone"] == "dark" and d["evidence"]["palette.canvas"]["source"] == "unknown":
        d["palette"]["canvas"] = "#0F172A"
    return validate_style_dna(d)


def _masters(path, canvas):
    """Zero-slide template decks have master evidence but zero supporting pages."""
    with ZipFile(path) as archive:
        deck = inv._Deck(archive)
        for kind, part in deck.links("ppt/presentation.xml").values():
            if kind != "slideMaster":
                continue
            doc = deck.read(part)
            theme = inv._theme(deck.read(deck.related(part, "theme")))
            theme["map"] = inv._attrs(inv._find(doc, "p:clrMap"))
            bg = inv._find(doc, "p:cSld/p:bg")
            sizes = {}
            for role in ("title", "body"):
                props = inv._find(doc, f"p:txStyles/p:{role}Style/a:lvl1pPr/a:defRPr")
                size = inv._num(inv._attrs(props).get("sz"))
                if size:
                    sizes[role] = size/100
            yield dict(master_only=True, nodes=[], theme=theme, master_sizes=sizes,
                       background=dict(fill=inv._fill(inv._find(bg, "p:bgPr"), theme),
                                       color=inv._color(inv._find(bg, "p:bgRef"), theme)),
                       chrome_candidates=inv._chrome(doc, theme, 1280/canvas["width_emu"], canvas["height"]))


def extract_deck_style_dna(pptx_path, pages=None):
    path = BytesIO(pptx_path) if isinstance(pptx_path, bytes) else pptx_path
    deck = inv.inventory_pptx(path, pages)
    canvas = deck["canvas"]
    slides = deck["slides"] if deck["page_count"] else _masters(path, canvas)
    return aggregate_style_dna(extract_slide_dna(s, canvas) for s in slides if not s.get("hidden"))
