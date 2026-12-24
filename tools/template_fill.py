"""Compile selected simple slides to content-free layouts and bind new material.

Never serialize the source inventory. Only computed dimensions, style primitives,
enumerated roles and remapped relationships cross the library boundary.
"""
from __future__ import annotations

import html
import re
import warnings
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy

from browser_policy import install_offline_policy
from html_fact_inject import _format_fact
from layout_relations import _VALUE, _is_list

_FONTS = {"Arial", "Calibri", "Aptos", "Aptos Display", "Cambria", "Georgia", "Verdana",
          "Times New Roman", "Microsoft YaHei", "Microsoft YaHei UI", "微软雅黑", "黑体",
          "宋体", "SimSun", "SimHei", "DengXian", "等线", "PingFang SC", "Noto Sans CJK SC",
          "Source Han Sans SC", "思源黑体", "Segoe UI", "Helvetica", "Consolas"}
_METRIC = re.compile(r"^[+−\-约<>≤≥~]?\s*\d[\d,.]*(?:\s*[%‰a-zA-Z\u4e00-\u9fff/°]{0,6})?$")
_ROLES = {"caption_of": "caption", "source_of": "source", "metric_note": "label",
          "unit_of": "unit", "page_number": "page_number", "footer": "footer"}


def _color(value):
    return value.upper() if value and re.fullmatch("#[a-fA-F0-9]{6}", value) else None


def _style(run):
    font = run.get("font")
    return {"pt": run.get("pt") or 16, "bold": bool(run.get("bold")),
            "italic": bool(run.get("italic")), "color": _color(run.get("color")),
            "font": font if font in _FONTS else "Microsoft YaHei"}


def _relations(slide, keys):
    edges = []
    keys = {**keys, "page": "page"}
    for r in slide["relations"]:
        if r.get("ambiguous") or r["from"] not in keys or r["to"] not in keys:
            continue
        edge = {k: r[k] for k in ("kind", "gap_px", "caption_position", "confidence", "from_run", "to_run", "align", "on_replace") if k in r}
        edge.update({k: keys.get(r.get(k)) for k in ("from", "to", "follow")})
        edges.append(edge)
    return edges


def _insets(item, px_per_emu):
    attrs = item["body"]["attributes"]
    return [round(int(attrs.get(a, 0)) * px_per_emu, 2) for a in ("lIns", "rIns", "tIns", "bIns")]


def _fit_canvas(slide, canvas, target=(1280, 720)):
    """Return a read-only view or a fitted inventory copy, plus content-free diagnostics."""
    sw, sh = canvas["width"], canvas["height"]
    tw, th = target
    if sw == tw and abs(sh - th) <= 1:
        return slide, {}
    aspect = next((name for name, ratio in (("4:3", 4/3), ("16:10", 1.6))
                   if sh > 0 and abs(sw / sh - ratio) <= .01 * ratio), None)
    if not aspect or canvas["width_emu"] <= 0:
        raise ValueError("unsupported_aspect_ratio")
    scale = min(tw / sw, th / sh)
    dx, dy = (tw - scale * sw) / 2, (th - scale * sh) / 2
    px_per_emu = scale * sw / canvas["width_emu"]
    pt_factor = scale * sw * 9525 / canvas["width_emu"]
    nodes = []
    for item in slide["nodes"]:
        node = item.copy()
        nodes.append(node)
        if item.get("box"):
            x, y, w, h = item["box"]
            if not item["hidden"] and (min(x, y) < -1 or x+w > sw+1 or y+h > sh+1):
                raise ValueError("outside_slide")
            node["box"] = [x * scale + dx, y * scale + dy, w * scale, h * scale]
        if item["kind"] != "text" or item["hidden"]:
            continue
        if len(item["paragraphs"]) != 1 or _is_list(item["paragraphs"][0]):
            raise ValueError("complex_text")
        node["insets_px"] = _insets(item, px_per_emu)
        node["runs"] = [dict(r, pt=(r.get("pt") or 16) * pt_factor) for r in item["runs"]]
    edges = [dict(e, gap_px=e["gap_px"] * scale) if "gap_px" in e else e.copy()
             for e in slide["relations"]]
    metadata = dict(adaptation="contain", source_aspect=aspect, scale=scale, pt_factor=pt_factor,
                    content_box=[dx, dy, sw * scale, sh * scale], requires_visual_review=True)
    return dict(slide, nodes=nodes, relations=edges), metadata


def compile_layout(slide, canvas):
    """Return a new allowlisted representation, or reject unsupported structure."""
    slide, adaptation = _fit_canvas(slide, canvas)
    raw = [n for n in slide["nodes"] if not n["hidden"]]
    texts = [n for n in raw if n["kind"] == "text" and n["text"].strip()]
    pictures = [n for n in raw if n["kind"] == "picture"]
    if not texts:
        raise ValueError("no_editable_text")
    if len(pictures) > 1 or any(p.get("svg_part") for p in pictures):
        raise ValueError("complex_media")
    if any(n["kind"] not in {"shape", "text", "group", "picture"} or n.get("rotation")
           or n.get("flip_h") or n.get("flip_v") or not n["box"] for n in raw):
        raise ValueError("complex_geometry")
    if any((n["style"].get("geometry") not in (None, "rect", "roundRect", "ellipse")
            or n["style"].get("path")) for n in raw):
        raise ValueError("unsupported_shape")
    if len(texts) > 36 or any(len(t["runs"]) > 12 for t in texts):
        raise ValueError("complex_text")
    keys = {n["id"]: f"n{i}" for i, n in enumerate(raw, 1)}
    edges = _relations(slide, keys)
    review = {keys[r["from"]] for r in slide["relations"] if r.get("ambiguous") and r["from"] in keys}
    separate_units = {e["to"]:e["from"] for e in edges if e["kind"] == "unit_of" and e["to"] != e["from"]}
    roles = {r["from"]: _ROLES[r["kind"]] for r in edges
             if r["kind"] in _ROLES and r["from"] != r["to"]}
    metrics = {keys[n["id"]] for n in texts if (_METRIC.fullmatch(n["text"].strip()) or _VALUE.fullmatch(n["text"].strip()))
               and roles.get(keys[n["id"]]) != "page_number"}
    metrics.update(r["to"] for r in edges if r["kind"] in ("unit_of", "metric_note"))
    title_pool = [n for n in texts if keys[n["id"]] not in metrics | set(roles)]
    if not title_pool:
        raise ValueError("missing_title")
    top = [t for t in title_pool if t["box"][1] < 180] or title_pool
    title = max(top, key=lambda n: max((r.get("pt") or 0 for r in n["runs"]), default=0))
    intent = "evidence_media" if pictures else "metrics" if metrics else "cover"
    if intent == "cover" and len(texts) > 6:
        raise ValueError("unsupported_text_layout")
    nodes = []
    counts = Counter()
    for item in raw:
        key, kind = keys[item["id"]], item["kind"]
        box = [round(x, 2) for x in item["box"]]
        x, y, w, h = box
        if min(x, y) < -1 or w <= 0 or h <= 0 or x+w > 1281 or y+h > 721:
            raise ValueError("outside_slide")
        node = {"id": key, "kind": kind, "parent": keys.get(item["parent"]), "box": box}
        nodes.append(node)
        if kind == "group":
            continue
        style = item["style"]
        node["geometry"] = style.get("geometry") or "rect"
        node["fill"] = _color((style["fill"] or {}).get("rgb"))
        node["line"] = _color((style["line_fill"] or {}).get("rgb"))
        if kind == "picture":
            node.update(slot="image", role="image",
                        crop={k: v for k, v in item.get("crop", {}).items()
                              if k in ("l", "t", "r", "b") and isinstance(v, (int, float))})
        elif kind == "text":
            if item is title:
                role = "title"
            elif key in metrics:
                role = "value"
            else:
                role = roles.get(key, "text")
            counts[role] += 1
            slot = role if role == "title" else f"{role}_{counts[role]:02d}"
            paras = item["paragraphs"]
            align = (paras[0]["attributes"].get("algn") if paras else None)
            runs = [_style(r) for r in item["runs"] if r["text"].strip()]
            for rel in edges:
                if rel["kind"] == "unit_of" and rel["from"] == rel["to"] == key:
                    rel.update(from_run=1, to_run=0)
            if not runs or any(not 1 <= r["pt"] <= 300 for r in runs):
                raise ValueError("invalid_text_style")
            if role == "value" and len(runs) > 2:
                raise ValueError("complex_value")
            node.update(slot=slot, role=role, runs=runs, align={"ctr":"center","r":"right"}.get(align,"left"))
            if key in review or role == "source":
                node["review_required"] = True
            if key in separate_units:
                node["fact_mode"] = "raw"
            if key in separate_units.values():
                node["fact_mode"] = "unit"
            if role == "value" and len(runs) > 1 and key in separate_units:
                raise ValueError("complex_value")
            node["insets"] = item.get("insets_px") if adaptation else _insets(item, 1280 / canvas["width_emu"])
            left, right, top_pad, bottom_pad = node["insets"]
            if min(node["insets"]) < 0 or left+right >= w or top_pad+bottom_pad >= h:
                raise ValueError("invalid_text_insets")
            size = max(r["pt"] for r in runs) * 4/3
            node["capacity"] = max(1, int((w-left-right) / size) * max(1, int((h-top_pad-bottom_pad) / (size*1.15))))
    bg = _color(((slide.get("background") or {}).get("fill") or {}).get("rgb"))
    return {"schema": 1, "intent": intent, "nodes": nodes, "relations": edges,
            "background": bg or "#FFFFFF", **adaptation}


def slots(layout):
    return [{"slot": n["slot"], "role": n["role"], "box": n["box"],
             "review_required": n.get("review_required", False), "fact_mode": n.get("fact_mode"),
             "capacity": n.get("capacity"), "points": [r["pt"] for r in n.get("runs", [])]}
            for n in layout["nodes"] if "slot" in n]


def _css(run):
    weight = 700 if run["bold"] else 400
    return (f"font-family:'{run['font']}',sans-serif;font-size:{run['pt']}pt;"
            f"font-weight:{weight};font-style:{'italic' if run['italic'] else 'normal'};"
            f"color:{run['color'] or '#172033'};")


def _content(node, value, facts, preview):
    runs = node["runs"]
    if isinstance(value, dict) and "fact" in value:
        fid = value["fact"]
        if not isinstance(fid, str) or fid not in facts:
            raise ValueError("unknown_fact")
        mode = node.get("fact_mode", "split" if len(runs) == 2 else "display")
        rec = facts[fid]
        if mode in {"split","raw","unit"} and (not isinstance(rec, dict) or not rec.get("unit") or rec.get("value") is None):
            raise ValueError("fact_unit_required")
        if mode in {"split","raw","unit"} and str(rec["value"]).strip().endswith(str(rec["unit"])):
            raise ValueError("value_already_contains_unit")
        text = _format_fact(fid, rec, mode, set())
        if not text:
            raise ValueError("empty_fact")
        if preview:
            return text
        return f'<span data-fact="{html.escape(fid, quote=True)}" data-fact-mode="{mode}"></span>'
    if node["role"] in {"unit", "value"} and not preview:
        raise ValueError("metric_requires_fact")
    parts = value if isinstance(value, list) else [value]
    if len(parts) != len(runs) or not all(isinstance(t, str) and t.strip() for t in parts):
        raise ValueError(f"{node['slot']} requires {len(runs)} text segment(s)")
    return "".join(f'<span style="{_css(r)}">{html.escape(t)}</span>' for r, t in zip(runs, parts))


def render(layout, layout_id, page_id, fields, facts, *, preview=False, image_shift=(0, 0)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", page_id):
        raise ValueError("invalid_page_id")
    if set(fields) != {s["slot"] for s in slots(layout)}:
        raise ValueError("slot_mismatch")
    shifted = {n["id"] for n in layout["nodes"] if n["kind"] == "picture"}
    names = {n["id"]:n["slot"] for n in layout["nodes"] if "slot" in n}
    for r in layout["relations"]:
        if not preview and r["kind"] == "unit_of" and r["from"] != r["to"]:
            if fields[names[r["from"]]] != fields[names[r["to"]]]:
                raise ValueError("unit_fact_mismatch")
        if r["kind"] in ("caption_of", "source_of") and r["to"] in shifted and r["follow"]:
            shifted.add(r["from"])
    styles = ["body{width:1280px;height:720px;margin:0;position:relative;background:"
              + layout["background"] + "}body>*{position:absolute;box-sizing:border-box}"]
    body = []
    for n in layout["nodes"]:
        if n["kind"] == "group":
            continue
        x,y,w,h = n["box"]
        if n["id"] in shifted:
            x += image_shift[0]
            y += image_shift[1]
        css = f"left:{x}px;top:{y}px;width:{w}px;height:{h}px;"
        # Object names link a compiled module to its editable native shapes.
        native_name = f' data-ppt-name="{html.escape(n["name"], quote=True)}"' if n.get("name") else ""
        if n["fill"]:
            css += f"background:{n['fill']};"
        if n["line"]:
            css += f"border:1px solid {n['line']};"
        if n["geometry"] != "rect":
            css += "border-radius:50%;" if n["geometry"] == "ellipse" else "border-radius:10px;"
        if n["kind"] == "shape":
            body.append(f'<div data-ppt="shape"{native_name} style="{css}"></div>')
        elif n["kind"] == "picture":
            if fields["image"] != page_id:
                raise ValueError("image_requires_current_page_asset")
            fit = "contain" if n.get("fit") == "contain" else "cover"
            if fit == "contain":
                x_percent = {"left":0, "center":50, "right":100}[n["align"]]
                css += f"object-position:{x_percent}% 100%;"
            body.append(f'<img data-asset-slot="{page_id}"{native_name} style="{css}object-fit:{fit}">')
        else:
            name = n["slot"]
            runs = n["runs"]
            left, right, top, bottom = n["insets"]
            css += f"padding:{top}px {right}px {bottom}px {left}px;"
            if len(runs) == 2:
                styles.append(f"#{name} .fact-unit" + "{" + _css(runs[1]) + "}")
            css += _css(runs[0]) + f"text-align:{n['align']};line-height:{n.get('line_height',1.06)};white-space:pre-wrap;"
            content = _content(n, fields[name], facts, preview)
            role = {"value":"kpi", "title":"title"}.get(n["role"], n["role"])
            body.append(f'<div id="{name}" data-ppt-role="{role}"{native_name} style="{css}">{content}</div>')
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta name="ppt-page-id" content="{page_id}">'
            f'<meta name="ppt-intent" content="{layout["intent"]}"><meta name="ppt-template-id" content="{layout_id}">'
            f'<style>{"".join(styles)}</style></head><body data-ppt-slide data-slide-kind="{layout["intent"]}">'
            f'{"".join(body)}</body></html>')


@contextmanager
def measurement_page(*, resource_warnings=None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 720},
                                    offline=True, service_workers="block")
            offline = install_offline_policy(page.context)
            try:
                yield page
            finally:
                if resource_warnings is not None:
                    resource_warnings.extend(offline.warnings())
                else:
                    for item in offline.blocked_urls:
                        warnings.warn(f"Offline rendering blocked {item['resource_type']}: {item['url']}",
                                      RuntimeWarning, stacklevel=2)
        finally:
            browser.close()


def fit_contents(page, layout, key, pid, fields, facts, shift, *, measurements=None):
    """Let a verified one-line caption wrap once, preserving the credit gap."""
    preview = render(layout, key, pid, fields, facts, preview=True, image_shift=shift)
    if any(n.get("role") == "caption" for n in layout["nodes"]):
        page.set_content(preview)
        growth = page.evaluate("""async () => {
          await document.fonts.ready;
          const diff = {};
          for (const el of document.querySelectorAll('[data-ppt-role="caption"]')) {
            const height = el.getBoundingClientRect().height;
            el.style.height = 'auto';
            const delta = el.getBoundingClientRect().height - height;
            if (delta > 2 && delta <= parseFloat(getComputedStyle(el).lineHeight) + 2)
              diff[el.id] = Math.ceil(delta);
          }
          return diff;
        }""")
        if growth:
            layout = deepcopy(layout)
            nodes = {n["id"]: n for n in layout["nodes"]}
            for n in nodes.values():
                delta = growth.get(n.get("slot"))
                if delta:
                    n["box"][3] += delta
                    above = any(e.get("caption_position") == "above" and e["from"] == n["id"]
                                for e in layout["relations"])
                    if above:
                        n["box"][1] -= delta
                    for edge in layout["relations"]:
                        if edge["kind"] == "source_of" and edge["follow"] == n["id"]:
                            nodes[edge["from"]]["box"][1] += -delta if above else delta
            preview = render(layout, key, pid, fields, facts, preview=True, image_shift=shift)
    validate(page, preview)
    # Native export centers one-line boxes. Measure short paragraphs after
    # validation so they stay below the heading without consuming all spare space.
    if any(n.get("role") == "body" and n.get("name") for n in layout["nodes"]):
        heights = page.evaluate("""() => {
          const result = {};
          for (const el of document.querySelectorAll('[data-ppt-role="body"][data-ppt-name]')) {
            el.style.height = 'auto';
            result[el.id] = Math.ceil(el.getBoundingClientRect().height);
          }
          return result;
        }""")
        layout = deepcopy(layout)
        for n in layout["nodes"]:
            if n.get("slot") in heights:
                n["box"][3] = min(n["box"][3], heights[n["slot"]])
    if measurements is not None:
        for n in layout["nodes"]:
            if n.get("name"):
                measurements[n["name"]] = dict(
                    kind=n["kind"], box_px=n["box"], align=n.get("align"),
                    points=[r["pt"] for r in n.get("runs", [])],
                    styles=n.get("runs", []), line_height=n.get("line_height"), fill=n.get("fill"))
    return render(layout, key, pid, fields, facts, image_shift=shift)


def validate(page, doc):
    """Measure the escaped synthetic or newly bound text, never the source markup."""
    page.set_content(doc)
    problems = page.evaluate("""async () => {
      await document.fonts.ready;
      const boxes = [], problems = [];
      for (const el of document.querySelectorAll('body>[id],body>img')) {
        const b = el.getBoundingClientRect();
        if (b.left < -1 || b.top < -1 || b.right > 1281 || b.bottom > 721)
          problems.push('outside_slide');
        if (el.id) {
          // A font's descender may extend past its CSS line box. Measure
          // natural line height separately from the ink overflow rectangle.
          const fixed = el.style.height;
          el.style.height = 'auto';
          const natural = el.getBoundingClientRect().height;
          el.style.height = fixed;
          if (el.scrollWidth > el.clientWidth+1 || natural > b.height+2)
            problems.push('overflow_' + el.id);
        }
        for (const other of boxes)
          if (Math.min(other.right,b.right)-Math.max(other.left,b.left)>2 &&
              Math.min(other.bottom,b.bottom)-Math.max(other.top,b.top)>2)
            problems.push('overlapping_slots');
        boxes.push(b);
      }
      return problems;
    }""")
    if problems:
        raise ValueError(problems[0])


def trial(layout, page):
    for long in (False, True):
        fields = {}
        for spec in slots(layout):
            key = spec["slot"]
            if spec["role"] == "image":
                fields[key] = "trial"
                continue
            count = len(spec["points"])
            length = min(160, max(1, int(spec["capacity"] * .85))) if long else 1
            fields[key] = ["文" * max(1, length // count)] * count
        validate(page, render(layout, "trial", "trial", fields, {}, preview=True))
