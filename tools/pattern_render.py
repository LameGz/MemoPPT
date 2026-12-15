"""Place measured patterns in the target project's typography and safe area.

Generate the same constrained layout used by template_fill. Business content
only lives in the local field bindings and never becomes part of a pattern.
"""

from __future__ import annotations

from hashlib import sha256

from adaptive_render import derive_theme_and_safe_area, _safe_css_font
from style_dna import resolve_style_dna
from template_fill import fit_contents


def _clamp(v, lo, hi):
    return max(lo, min(v, hi))


def _line(pt):
    return round(pt * 1.55, 2)


def _plain(value, reason="missing_text"):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(reason)
    return value


def prefix(token, index, pattern_id):
    marker = sha256(f"{token}/{index}/{pattern_id}".encode()).hexdigest()[:18]
    return f"mp_{marker}_"


class _Page:
    def __init__(self, theme, request, token, dna=None):
        self.theme, self.request, self.token = theme, request, token
        self.dna = dna
        self.nodes, self.relations, self.parts, self.fields = [], [], [], {}
        self.current = None

    def start(self, pattern, idx):
        self.current = {
            "pattern_id": pattern["pattern_id"],
            "kind": pattern["kind"],
            "index": idx,
            "objects": {},
        }
        self.parts.append(self.current)

    def node(self, kind, box, key, field=None, *, decoration=False, **attrs):
        if min(box[2:]) <= 0:
            raise ValueError("insufficient_space")
        root = (
            prefix(self.token, self.current["index"], self.current["pattern_id"])
            if self.current
            else "page_"
        )
        name = ("dna_" if decoration else root) + key
        if self.current and not decoration:
            self.current["objects"][name] = field or key
        obj = dict(
            id=name,
            kind=kind,
            name=name,
            parent=None,
            geometry="rect",
            fill=None,
            line=None,
            box=[round(z, 2) for z in box],
        )
        obj.update(attrs)
        self.nodes.append(obj)
        return name

    def shape(self, slot, box, color):
        return self.node("shape", box, slot, "decoration", fill=self.theme[color])

    def divider(self, key, box):
        if self.dna["panel"]["mode"] == "divider":
            self.node("shape", box, key, decoration=True, fill=self.theme["border"])

    def panel(self, key, box):
        panel = self.dna["panel"]
        mode = panel["mode"]
        if mode in ("flat", "divider"):
            return box
        border = panel["border_px"] if mode == "outlined" else 0
        self.node("shape", box, "panel_"+key, decoration=True,
                  fill=self.theme["surface"] if mode != "outlined" else None,
                  radius_px=panel["radius_px"], border_px=border, border_color=self.theme["border"],
                  shadow=panel["shadow"] if mode == "elevated" else "none")
        x, y, w, h = box
        pad = panel["padding_px"]
        return x+pad, y+pad, w-2*pad, h-2*pad

    def text(
        self,
        slot,
        box,
        value,
        pt,
        role="body",
        color="text",
        *,
        bold=False,
        align="left",
        field=None,
        unit_pt=None,
        line_height=1.15,
    ):
        if not isinstance(value, dict):
            _plain(value)
        elif role != "value":
            raise ValueError("invalid_text_binding")
        if self.dna:
            level = {"heading_pt": "subtitle", "label_pt": "body", "value_pt": "kpi",
                     "note_pt": "caption", "credit_pt": "caption", "text_pt": "subtitle"}.get(field, role)
            bold = self.dna["type_scale"][level]["weight"] == 700
            if role == "title":
                color = "title_color"
        runs = [
            {
                "pt": round(pt, 2),
                "color": self.theme[color],
                "bold": bold,
                "italic": False,
                "font": _safe_css_font(
                    self.theme["font_major" if bold else "font_minor"], "Microsoft YaHei"
                ).replace("'", ""),
            }
        ]
        if unit_pt:
            runs.append({**runs[0], "pt": round(unit_pt, 2), "bold": False, "color": self.theme["text"]})
        name = self.node(
            "text",
            box,
            slot,
            field,
            role=role,
            runs=runs,
            align=align,
            line_height=line_height,
            insets=[0] * 4,
        )
        self.nodes[-1]["slot"] = name
        self.fields[name] = value
        return name


def rendered_sizes(kind, r):
    """Resolve type sizes once for both the compiler and a proposed revision."""
    if "_sizes" in r:
        return r["_sizes"]
    if kind == "comparison":
        heading = _clamp(r["heading_pt"], 19, 28)
        return dict(heading_pt=heading, body_pt=_clamp(r["body_pt"], 14, min(20, heading - 1)))
    if kind == "takeaway":
        return dict(text_pt=_clamp(r["text_pt"], 12, 23))
    if kind == "figure":
        cap = _clamp(r["caption_pt"], 10.5, 20)
        return dict(caption_pt=cap, credit_pt=_clamp(r["credit_pt"], 9, cap) if r["credit_pt"] else 0)
    # Scale the value and unit together. Floor sizes match the existing native
    # lint rules. Record both the extracted and the actually rendered sizes.
    value = _clamp(r["value_pt"], 28, 40)
    unit = _clamp(r["unit_pt"] * value / r["value_pt"], 10, value * 0.85) if r["unit_pt"] else None
    label = _clamp(r["label_pt"], 11, 19)
    note = _clamp(r["note_pt"], 9.5, 15) if r["note_pt"] else 0
    return dict(value_pt=value, unit_pt=unit, label_pt=label, note_pt=note)


def _metric_dimensions(r):
    sizes = rendered_sizes("metrics", r)
    value, unit, label, note = (sizes[f + "_pt"] for f in ("value", "unit", "label", "note"))
    gap = _clamp(r["gap"], 4, 15)
    height = _line(value) + _line(label) + gap + (_line(note) + gap if note else 0)
    return value, unit, label, note, gap, height


def _metrics(p, r, data, box, facts):
    x, y, w, h = box
    items = data.get("items")
    if not isinstance(items, list) or len(items) != r["count"]:
        raise ValueError("metric_count_mismatch")
    vpt, upt, lpt, npt, gap, inner = _metric_dimensions(r)
    row = r["axis"] == "row"
    gutter = r["gutter"] if p.dna else _clamp(r["gutter"], 16, 56)
    cw = (w - gutter * (len(items) - 1)) / len(items) if row else w
    ch = h if row else (h - gutter * (len(items) - 1)) / len(items)
    if ch + 1 < inner or cw < 100:
        raise ValueError("metric_region_too_small")
    if not p.dna:
        p.shape("band", box, "surface")
        p.shape("rule", (x, y, w, 3), "accent")
    elif len(items) == 1:
        p.divider("metric_rule", (x, y, w, 1))
    for i, item in enumerate(items):
        if not isinstance(item, dict) or set(item) - {"fact", "label", "note"}:
            raise ValueError("invalid_metric_item")
        fid = item.get("fact")
        if not isinstance(fid, str) or fid not in facts:
            raise ValueError("unknown_fact")
        if bool(item.get("note")) != bool(npt):
            raise ValueError("metric_note_mismatch")
        xx = x + (cw + gutter) * i if row else x
        yy = y if row else y + (ch + gutter) * i
        if i:
            rule = (xx - gutter / 2, yy + 10, 1, ch - 20) if row else (xx + 16, yy - gutter / 2, cw - 32, 1)
            if p.dna:
                p.divider(f"metric_sep{i}", rule)
            else:
                p.shape(f"sep{i}", rule, "border")
        if p.dna:
            xx, yy, tw, th = p.panel(f"metric{i}", (xx, yy, cw, ch))
            if th + 1 < inner:
                raise ValueError("metric_region_too_small")
        else:
            xx, tw, th = xx+16, cw-32, ch
        pos = yy + (th - inner) / 2
        order = ["label", "value"] if r["label_position"] == "above" else ["value", "label"]
        if npt:
            order.append("note")
        for field in order:
            pt = {"value": vpt, "label": lpt, "note": npt}[field]
            content = {"fact": fid} if field == "value" else item.get(field)
            p.text(
                f"{field}{i}",
                (xx, pos, tw, _line(pt)),
                content,
                pt,
                "value" if field == "value" else ("body" if field == "note" else "label"),
                {"label": "text", "value": "accent", "note": "muted"}[field],
                bold=field != "note",
                align=r["align"],
                field=field + "_pt",
                unit_pt=upt if field == "value" else None,
            )
            pos += _line(pt) + gap


def _comparison(p, r, data, box):
    x, y, w, h = box
    items = data.get("items")
    if not isinstance(items, list) or len(items) != r["count"]:
        raise ValueError("comparison_count_mismatch")
    gutter = r["gutter"] if p.dna else _clamp(r["gutter"], 20, 96)
    cw = (w - gutter * (len(items) - 1)) / len(items)
    # When the comparison stands alone, leave some of the available space
    # above its headings instead of forcing all columns against the title.
    offset = _clamp((h - 205) * 0.42, 0, 110)
    y += offset
    h -= offset
    sizes = rendered_sizes("comparison", r)
    hp, bp = sizes["heading_pt"], sizes["body_pt"]
    for i, item in enumerate(items):
        if not isinstance(item, dict) or set(item) != {"heading", "body"}:
            raise ValueError("invalid_comparison_item")
        left = x + i * (cw + gutter)
        if p.dna:
            if i:
                p.divider(f"comparison_sep{i}", (left-gutter/2, y, 1, h))
            left, yy, tw, th = p.panel(f"comparison{i}", (left, y, cw, h))
        else:
            p.shape(f"rule{i}", (left, y, cw, 3), "accent")
            yy, tw, th = y+18, cw, h-18
        p.text(
            f"heading{i}",
            (left, yy, tw, _line(hp)),
            item["heading"],
            hp,
            bold=True,
            align=r["align"],
            field="heading_pt",
        )
        top = _line(hp) + _clamp(r["gap"], 6, 36)
        p.text(
            f"body{i}",
            (left, yy + top, tw, th - top),
            item["body"],
            bp,
            color="muted",
            align=r["align"],
            field="body_pt",
            line_height=1.36,
        )


def _figure(p, r, data, box):
    x, y, w, h = p.panel("figure", box) if p.dna else box
    aside = data.get("aside")
    if aside and (not isinstance(aside, dict) or set(aside) != {"heading", "body"}):
        raise ValueError("invalid_figure_aside")
    if bool(data.get("credit")) != bool(r["credit_pt"]):
        raise ValueError("figure_credit_mismatch")
    sizes = rendered_sizes("figure", r)
    cap, credit = sizes["caption_pt"], sizes["credit_pt"]
    # Reserve space for one extra caption line and keep credit attached.
    position = r.get("caption_position", "below")
    gap = max(8, r["caption_gap"]) if p.dna else r["caption_gap"]
    text_h = 2 * _line(cap) + (r["credit_gap"] + _line(credit) if credit else 0)
    if position == "right":
        # The caption belongs to the image. A requested aside gets a third region.
        region = w * (.68 if aside else 1)
        cap_w = min(420, max(220, region * .36))
        width = min(region - cap_w - gap, h * r["aspect"])
        height = width / r["aspect"]
        if text_h > h:
            raise ValueError("insufficient_space")
        if not aside:
            x += (w - width - gap - cap_w) / 2
        top = y + (h - height) / 2
        cap_x, cap_top = x + width + gap, y + (h - text_h) / 2
        used = width + gap + cap_w
    else:
        stack = gap + text_h
        width = min(w * (0.57 if aside else 1), (h - stack) * r["aspect"])
        height = width / r["aspect"]
        if not aside:
            x += (w - width) / 2
        top = y + max(0, (h - stack - height) / 2)
        if position == "above":
            top += stack
            cap_top = top - gap - _line(cap)
        else:
            cap_top = top + height + gap
        cap_x, cap_w, used = x, width, width
    if width < 165 or height < 85:
        raise ValueError("image_region_too_small")
    img = p.node(
        "picture",
        (x, top, width, height),
        "image",
        role="image",
        slot="image",
        fit="contain",
        align=r["align"],
    )
    p.fields["image"] = p.request["page_id"]
    caption = p.text(
        "caption",
        (cap_x, cap_top, cap_w, _line(cap)),
        data.get("caption"),
        cap,
        "caption",
        align=r["align"],
        field="caption_pt",
    )
    p.relations.append({"kind": "caption_of", "from": caption, "to": img, "follow": img,
                        "caption_position": position})
    if credit:
        credit_top = (cap_top - _line(credit) - r["credit_gap"] if position == "above"
                      else cap_top + _line(cap) + r["credit_gap"])
        line = p.text(
            "credit",
            (cap_x, credit_top, cap_w, _line(credit)),
            data["credit"],
            credit,
            "footer",
            "muted",
            align=r["align"],
            field="credit_pt",
        )
        p.relations.append({"kind": "source_of", "from": line, "to": img, "follow": caption})
    if aside:
        inset = p.dna["space"]["gutter_px"] if p.dna else 44
        if p.dna:
            p.divider("figure_sep", (x+used+inset/2, y, 1, h))
        ax, aw = x + used + inset, w - used - inset
        aside_top = top if (y + h) - (top + 64) >= 60 else y
        body_h = (y + h) - (aside_top + 64) - 4
        if body_h < 36:
            raise ValueError("aside_region_too_small")
        hp, bp = (sizes["heading_pt"], sizes["body_pt"]) if p.dna else (20, 14)
        p.text("aside_heading", (ax, aside_top + 10, aw, _line(hp) if p.dna else 42),
               aside["heading"], hp, "subtitle", bold=True)
        p.text("aside_body", (ax, aside_top + 64, aw, body_h), aside["body"], bp, line_height=1.45)
    elif p.dna:
        if position == "right":
            p.divider("figure_rule", (cap_x-gap/2, y, 1, h))
        else:
            p.divider("figure_rule", (x, top-gap/2 if position == "above" else cap_top-gap/2, width, 1))


def _takeaway(p, r, data, box):
    x, y, w, h = box
    if p.dna:
        p.divider("takeaway_rule", (x, y, w, 1))
        x, y, w, h = p.panel("takeaway", box)
        inset = 0
    else:
        p.shape("surface", box, "accent_soft")
        if r["accent"] == "left":
            p.shape("mark", (x, y, 5, h), "accent")
        elif r["accent"] == "top":
            p.shape("mark", (x, y, w, 4), "accent")
        inset = _clamp(r["inset"], 16, 72)
    pt = rendered_sizes("takeaway", r)["text_pt"]
    p.text(
        "text",
        (x + inset, y + (h - _line(pt)) / 2, w - 2 * inset, _line(pt)),
        data.get("text"),
        pt,
        "banner",
        bold=True,
        field="text_pt",
    )


def _regions(safe, designs, dna=None):
    x, y = safe["left"], safe["top"]
    w = 1280 - x - safe["right"]
    bottom = 720 - safe["bottom"]
    title_h = _line(dna["type_scale"]["title"]["pt"]) if dna else 54
    boxes = {"title": (x, y, w, title_h)}
    y = max(y+title_h+24, 720*dna["space"]["header_ratio"]) if dna else y+78
    gap = dna["space"]["gutter_px"] if dna else 32
    pad = dna["panel"]["padding_px"] if dna and dna["panel"]["mode"] not in ("divider", "flat") else 0
    if "takeaway" in designs:
        h = _clamp(designs["takeaway"]["height"], 50, 92)
        if dna:
            h = max(h, 2*pad + _line(designs["takeaway"]["_sizes"]["text_pt"]))
        boxes["takeaway"] = (x, bottom - h, w, h)
        bottom -= h + 22
    if "metrics" in designs:
        r = designs["metrics"]
        h = _metric_dimensions(r)[-1] + max(36, 2*pad)
        side = "figure" in designs and r["axis"] == "column"
        if side:
            boxes["metrics"] = (x, y, w * 0.42, bottom - y)
            x += w * 0.42 + gap
            w = w * 0.58 - gap
        elif r["axis"] == "row":
            if "figure" not in designs and "comparison" not in designs:
                h = min(bottom - y, h + 110)
                y += max(0, (bottom - y - h) / 2)
            boxes["metrics"] = (x, y, w, h)
            y += h + 22
        else:
            if "comparison" in designs:
                raise ValueError("incompatible_module_regions")
            boxes["metrics"] = (x, y, w, bottom - y)
    if "comparison" in designs and "figure" in designs:
        raise ValueError("incompatible_module_regions")
    for kind in ("comparison", "figure"):
        if kind in designs:
            boxes[kind] = (x, y, w, bottom - y)
    return boxes


def _styled_rules(kind, rules, dna):
    pt = {key: t["pt"] for key, t in dna["type_scale"].items()}
    sizes = dict(heading_pt=pt["subtitle"], body_pt=pt["body"])
    if kind == "metrics":
        sizes = dict(label_pt=pt["body"], value_pt=pt["kpi"],
                     note_pt=pt["caption"] if rules["note_pt"] else 0,
                     unit_pt=pt["body"] if rules["unit_pt"] else None)
    elif kind == "takeaway":
        sizes = dict(text_pt=pt["subtitle"])
    elif kind == "figure":
        sizes.update(caption_pt=pt["caption"], credit_pt=pt["caption"] if rules["credit_pt"] else 0)
    return dict(rules, gutter=dna["space"]["gutter_px"], _sizes=sizes)


def _chrome_budget(safe, dna):
    """Reserve space for chrome before allocating any content slots."""
    s = dna["space"]
    margin = s["safe_ratio"]*1280
    safe = dict(safe, left=max(margin, safe["left"]), right=max(margin, safe["right"]),
                bottom=max(safe["bottom"], s["footer_ratio"]*720))
    marks = []
    for c in dna["chrome"]:
        kind = c["kind"]
        x, y, w, h = [v*limit for v, limit in zip(c["box"], (1280, 720)*2)]
        if kind == "left_stripe":
            w = min(64, w or c["line_px"] or 1)
            x = min(x, 96)
            safe["left"] = max(safe["left"], x+w+12)
        else:
            h = min(100 if kind == "top_band" else 12, h or c["line_px"] or 1)
            if kind == "top_band":
                y = min(y, 40)
                safe["top"] = max(safe["top"], y+h+10)
            elif kind == "footer_rule":
                y = _clamp(y, 590, 720-h)
                safe["bottom"] = max(safe["bottom"], 720-y+10)
        marks.append((kind, [x, y, min(w, 1280-x), min(h, 720-y)], c["color"]))
    for kind, box, _ in marks:
        if kind == "title_underline":
            box[1] = max(min(box[1], 224), safe["top"]+_line(dna["type_scale"]["title"]["pt"])+6)
            s["header_ratio"] = max(s["header_ratio"], (box[1]+box[3]+12)/720)
    return safe, marks


def assemble(theme, safe, request, patterns, facts, token, style_dna: dict | None = None):
    modules = request.get("modules")
    if not isinstance(modules, list) or not modules or len(modules) != len(patterns):
        raise ValueError("missing_modules")
    designs = {p["kind"]: p["rules"] for p in patterns}
    if len(designs) != len(patterns):
        raise ValueError("repeated_module_kind")
    dna, marks, title_pt = None, [], 26
    if style_dna is not None:
        dna = resolve_style_dna(style_dna, theme)
        theme = dict(dna["palette"], bg=dna["palette"]["canvas"], title_color=dna["title_color"],
                     font_major=dna["font_major"], font_minor=dna["font_minor"])
        safe, marks = _chrome_budget(safe, dna)
        designs = {k: _styled_rules(k, r, dna) for k, r in designs.items()}
        title_pt = dna["type_scale"]["title"]["pt"]
    boxes = _regions(safe, designs, dna)
    page = _Page(theme, request, token, dna)
    for kind, box, color in marks:
        page.node("shape", box, kind, decoration=True, fill=color)
    page.text("title", boxes["title"], request["title"], title_pt, "title", bold=True)
    for i, (pattern, data) in enumerate(zip(patterns, modules)):
        kind = pattern["kind"]
        if data.get("kind") != kind:
            raise ValueError("module_kind_mismatch")
        page.start(pattern, i)
        r = designs[kind]
        if kind == "metrics":
            _metrics(page, r, data, boxes[kind], facts)
        elif kind == "figure":
            _figure(page, r, data, boxes[kind])
        elif kind == "comparison":
            _comparison(page, r, data, boxes[kind])
        else:
            _takeaway(page, r, data, boxes[kind])
    # Only the leading master decorations may occupy the reserved margins.
    for node in page.nodes[len(marks):]:
        x, y, w, h = node["box"]
        if (
            x < safe["left"] - 0.05
            or y < safe["top"] - 0.05
            or x + w > 1280 - safe["right"] + 0.05
            or y + h > 720 - safe["bottom"] + 0.05
        ):
            raise ValueError("outside_project_safe_area")
    return (
        dict(
            schema=1,
            background=theme["bg"],
            intent=request["intent"],
            nodes=page.nodes,
            relations=page.relations,
        ),
        page.fields,
        page.parts,
    )


def trial(pattern, browser):
    """Two fictitious fills through the same layout and measurement path as new material."""
    theme, safe = derive_theme_and_safe_area("executive_light")
    kind, r = pattern["kind"], pattern["rules"]
    for long in (False, True):
        label = "区域运营表现" if long else "进展"
        desc = "根据当前材料重新评估下一阶段的工作安排" if long else "核对进展"
        sample = {"kind": kind}
        facts = {"F": {"value": 98.6 if long else 7, "unit": "%"}}
        if kind == "metrics":
            item = dict(label=label, fact="F")
            if r["note_pt"]:
                item["note"] = "同一周期抽样" if long else "抽样"
            sample["items"] = [item] * r["count"]
        elif kind == "figure":
            sample["caption"] = desc
            if r["credit_pt"]:
                sample["credit"] = "来源 · 示意材料"
        elif kind == "comparison":
            sample["items"] = [dict(heading=label, body=desc)] * r["count"]
        else:
            sample["text"] = desc
        spec = {"modules": [sample], "title": label, "intent": "summary", "page_id": "trial"}
        layout, fields, _ = assemble(theme, safe, spec, [pattern], facts, "trial")
        fit_contents(browser, layout, "trial", "trial", fields, facts, (0, 0))
