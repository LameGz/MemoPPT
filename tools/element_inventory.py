"""Read-only PowerPoint object inventory for reference review.

The inventory contains the original copy and must not itself be used as a
template. No rendered positions or inferred semantic relationships are added.
Only package-internal relationships are followed, never URLs or files on disk.
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
from pathlib import Path
import re
from typing import BinaryIO, Iterable
from zipfile import ZipFile

if __package__:
    from ._ooxml import A, C, P, R, iter_effective_children, ordered_slides, rels_path_for, resolve_opc_target, safe_read_xml
else:
    from _ooxml import A, C, P, R, iter_effective_children, ordered_slides, rels_path_for, resolve_opc_target, safe_read_xml

NS = {"a": A, "c": C, "p": P, "r": R, "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main"}
EMBED = f"{{{R}}}embed"
RID = f"{{{R}}}id"
FILL = ("noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill")


def _tag(el):
    return el.tag.rsplit("}", 1)[-1]


def _find(el, path):
    return el.find(path, NS) if el is not None else None


def _attrs(el):
    return dict(el.attrib) if el is not None else {}


def _num(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _angle(raw):
    # ECMA-376 uses 1/60,000 degree units for DrawingML transforms.
    return (_num(raw) or 0) / 60000


def _fraction(raw):
    if raw is None:
        return None
    try:
        v = float(raw[:-1]) / 100 if raw.endswith("%") else int(raw) / 100000
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _bool(raw):
    return {"true": True, "1": True, "on": True, "false": False, "0": False, "off": False}.get(raw)


def _tree(el):
    """DrawingML geometry and effect parameters, in source units."""
    if el is None:
        return None
    return {"kind": _tag(el), "attrs": _attrs(el), "children": [_tree(c) for c in el]}


def _pick(chain, key=None, path=None):
    """Resolve an attribute or child without losing explicit false or zero."""
    for source, node in chain:
        node = _find(node, path) if path else node
        if node is not None and (not key or node.get(key) is not None):
            return (node.get(key) if key else node), source
    return None, None


def _matrix(a, b):
    """Compose two [a,b,c,d,e,f] affine transforms, applying b first."""
    x, y, u, v, p, q = a
    X, Y, U, V, P0, Q = b
    return (x*X + u*Y, y*X + v*Y, x*U + u*V, y*U + v*V, x*P0 + u*Q + p, y*P0 + v*Q + q)


def _point(m, x, y):
    return [m[0]*x + m[2]*y + m[4], m[1]*x + m[3]*y + m[5]]


def _geometry(xf, parent, group):
    """Compute a shape-local EMU -> canvas px matrix and the group's child map."""
    off, ext = _attrs(_find(xf, "a:off")), _attrs(_find(xf, "a:ext"))
    raw = [_num(off.get("x")), _num(off.get("y")), _num(ext.get("cx")), _num(ext.get("cy"))]
    ch, ce = _attrs(_find(xf, "a:chOff")), _attrs(_find(xf, "a:chExt"))
    props = _attrs(xf)
    angle = _angle(props.get("rot"))
    h, v = (_bool(props.get(k)) is True for k in ("flipH", "flipV"))
    result = dict(box=None, raw_emu=raw, matrix=None, rotation=angle, flip_h=h, flip_v=v,
                  xfrm=props, child_origin=ch, child_extent=ce)
    if None in raw or parent is None:
        return result, None
    x, y, w, height = raw
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    a, b = (-co, -si) if h else (co, si)
    c, d = (si, -co) if v else (-si, co)
    m = _matrix(parent, (a, b, c, d, x+(w-a*w-c*height)/2, y+(height-b*w-d*height)/2))
    corners = [_point(m, i, j) for i, j in ((0, 0), (w, 0), (w, height), (0, height))]
    xs, ys = zip(*corners)
    result.update(matrix=list(m), box=[round(n, 5) for n in
                  (min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys))])
    if not group:
        return result, m
    cx, cy = _num(ce.get("cx")), _num(ce.get("cy"))
    if not cx or not cy:
        return result, None
    sx, sy = w/cx, height/cy
    child = _matrix(m, (sx, 0, 0, sy, -sx*int(ch.get("x", 0)), -sy*int(ch.get("y", 0))))
    result["child_matrix"] = list(child)
    return result, child


def _theme(root):
    colors, fonts = {}, {}
    if root is None:
        return {"colors": colors, "fonts": fonts}
    for el in root.findall("a:themeElements/a:clrScheme/*", NS):
        if len(el):
            attrs = el[0].attrib
            raw = attrs.get("lastClr") if _tag(el[0]) == "sysClr" else attrs.get("val", "")
            if raw and re.fullmatch("[0-9a-fA-F]{6}", raw):
                colors[_tag(el)] = "#" + raw.upper()
    for slot, group in [("mj", "majorFont"), ("mn", "minorFont")]:
        for el in root.findall(f"a:themeElements/a:fontScheme/a:{group}/*", NS):
            key = {"latin": "lt", "ea": "ea", "cs": "cs"}.get(_tag(el), el.get("script"))
            if key and el.get("typeface"):
                fonts[f"+{slot}-{key}"] = el.get("typeface")
    return {"colors": colors, "fonts": fonts}


def _color(container, theme):
    if container is None:
        return {}
    for child in container:
        typ = _tag(child)
        if typ not in {"srgbClr", "schemeClr", "sysClr", "prstClr", "scrgbClr", "hslClr"}:
            continue
        token = child.get("val", "")
        base = None
        if typ == "schemeClr":
            base = theme["colors"].get(theme["map"].get(token, token))
        elif typ in ("srgbClr", "sysClr"):
            raw = child.get("lastClr", "") if typ == "sysClr" else token
            if re.fullmatch("[0-9a-fA-F]{6}", raw):
                base = "#" + raw.upper()
        # Complex transformations are kept as raw instructions. Avoid labeling
        # an unresolved theme color as a measured RGB value.
        rgb = [int(base[i:i+2], 16)/255 for i in (1, 3, 5)] if base else None
        opacity = None
        for mod in child:
            key, n = _tag(mod), _fraction(mod.get("val"))
            if n is None:
                rgb = None
            elif key == "alpha":
                opacity = n
            elif rgb and key in ("lumMod", "lumOff"):
                hue, light, sat = colorsys.rgb_to_hls(*rgb)
                light = light*n if key == "lumMod" else light+n
                rgb = colorsys.hls_to_rgb(hue, min(1, max(0, light)), sat)
            else:
                rgb = None
        final = "#" + "".join(f"{round(channel*255):02X}" for channel in rgb) if rgb else None
        return dict(rgb=final, source=typ, token=token or None, opacity=opacity,
                    transforms=[{_tag(mod): _attrs(mod)} for mod in child])
    return {}


def _fill(el, theme):
    if el is None:
        return None
    for child in el:
        if _tag(child) in FILL:
            result = dict(kind=_tag(child), **_color(child, theme))
            if _tag(child) == "gradFill":
                result["stops"] = [dict(pos=_fraction(s.get("pos")), **_color(s, theme))
                                   for s in child.findall("a:gsLst/a:gs", NS)]
                result["linear"] = _attrs(_find(child, "a:lin"))
            return result
    return None


def _run(el, cascade, theme, scale):
    kind = _tag(el)
    text = "\n" if kind == "br" else el.findtext("a:t", "", NS)
    layers = [("run", _find(el, "a:rPr")), *cascade]
    origins = {}

    def attr(key, path=None):
        val, origins[key if not path else path] = _pick(layers, key, path)
        return val

    raw_size = _num(attr("sz"))
    point = raw_size/100 if raw_size is not None else None
    fill, origins["color"] = _pick(layers, path="a:solidFill")
    color = _color(fill, theme)
    refs = {k: attr("typeface", "a:"+k) for k in ("latin", "ea", "cs", "sym")}
    font_map = theme["fonts"]
    fonts = {k: font_map.get(v) if v and v.startswith("+") else v for k, v in refs.items()}
    lang = attr("lang")
    han = re.search(r"[\u2e80-\u9fff\uf900-\ufaff]", text)
    if han and refs["ea"] in ("+mj-ea", "+mn-ea"):
        script = "Hant" if lang in ("zh-TW", "zh-HK") else "Hans"
        fonts["ea"] = font_map.get(refs["ea"][:4]+script, fonts["ea"])
    primary = "ea" if han else "cs" if re.search(r"[\u0590-\u08ff]", text) else "latin"
    declared = _attrs(_find(el, "a:rPr"))
    return dict(kind=kind, text=text, pt=round(point*scale, 6) if point is not None else None,
                declared_pt=point, explicit=declared, color=color.get("rgb"), color_ref=color,
                font=fonts[primary], font_refs=refs, fonts=fonts, lang=lang,
                bold=_bool(attr("b")), italic=_bool(attr("i")), underline=attr("u"),
                strike=attr("strike"), baseline=_fraction(attr("baseline")), spacing=_num(attr("spc")),
                field=dict(el.attrib) if kind == "fld" else None, sources=origins)


def _text(body, inherited, styles, theme):
    # styles are more general than shape, inherited-layout and inherited-master defaults.
    bodies = [("shape", body), *inherited]
    body_props = [(s, _find(n, "a:bodyPr")) for s, n in bodies]
    props = {}
    for _, prop in reversed(body_props):
        props.update(_attrs(prop))
    fit, scale = None, 1
    for source, el in body_props:
        if el is None:
            continue
        method = next((f for f in el if _tag(f) in {"normAutofit", "spAutoFit", "noAutofit"}), None)
        if method is not None:
            fit = dict(kind=_tag(method), source=source, attrs=_attrs(method))
            raw = _fraction(method.get("fontScale"))
            if raw is not None:
                scale = raw
            break
    paragraphs, runs, strings = [], [], []
    for pi, p in enumerate(body.findall("a:p", NS)):
        pp = _find(p, "a:pPr")
        level = (_num(_attrs(pp).get("lvl")) or 0) + 1
        defaults = [(src, _find(n, "a:lstStyle")) for src, n in bodies] + styles
        chain = [("paragraph", pp)]
        for src, layer in defaults:
            chain.extend([(src, _find(layer, f"a:lvl{level}pPr")), (src, _find(layer, "a:defPPr"))])
        cascade = [(k, _find(v, "a:defRPr")) for k, v in chain]
        properties, detail = {}, {}
        for _, node in reversed(chain):
            if node is not None:
                properties.update(node.attrib)
                for child in node:
                    key = _tag(child)
                    if key != "defRPr":
                        detail["bullet" if key in ("buNone", "buChar", "buAutoNum", "buBlip") else key] = _tree(child)
        start = len(runs)
        for child in p:
            if _tag(child) in ("r", "br", "fld"):
                runs.append(dict(paragraph=pi, **_run(child, cascade, theme, scale)))
        strings.append("".join(run["text"] for run in runs[start:]))
        paragraphs.append(dict(start=start, end=len(runs), attributes=properties, formatting=detail,
                               end_style=_attrs(_find(p, "a:endParaRPr"))))
    return dict(text="\n".join(strings), runs=runs, paragraphs=paragraphs,
                body=dict(attributes=props, autofit=fit, scale=scale))


def _table(el, theme):
    rows = []
    for row in el.findall("a:tr", NS):
        cells = []
        for tc in row.findall("a:tc", NS):
            body = _find(tc, "a:txBody")
            style = _find(tc, "a:tcPr")
            cell = dict(merge=dict(tc.attrib), style=_tree(style), fill=_fill(style, theme))
            if body is not None:
                cell.update(_text(body, [], [], theme))
            cells.append(cell)
        rows.append({"height_emu": _num(row.get("h")), "cells": cells})
    return dict(columns_emu=[_num(c.get("w")) for c in el.findall("a:tblGrid/a:gridCol", NS)],
                rows=rows, properties=_attrs(_find(el, "a:tblPr")),
                style_id=el.findtext("a:tblPr/a:tableStyleId", None, NS))


def _chart(root, theme):
    area = _find(root, "c:chart/c:plotArea")
    charts, axes = [], []
    if area is not None:
        for el in area:
            if _tag(el).endswith("Chart"):
                series = []
                for ser in el.findall("c:ser", NS):
                    data = {}
                    for src in ser:
                        if _tag(src) in {"cat", "val", "tx", "xVal", "yVal", "bubbleSize"}:
                            data[_tag(src)] = [value.text for value in src.findall(".//c:v", NS)]
                    series.append(dict(index=_attrs(_find(ser, "c:idx")).get("val"), data=data,
                                       fill=_fill(_find(ser, "c:spPr"), theme)))
                charts.append(dict(kind=_tag(el), series=series, labels=_tree(_find(el, "c:dLbls")),
                                   direction=_attrs(_find(el, "c:barDir")).get("val"),
                                   grouping=_attrs(_find(el, "c:grouping")).get("val"),
                                   axes=[x.get("val") for x in el.findall("c:axId", NS)]))
            if _tag(el) in {"catAx", "valAx", "dateAx", "serAx"}:
                axes.append(dict(kind=_tag(el), fields={_tag(c): _attrs(c) for c in el if c.attrib},
                                 scale=_tree(_find(el, "c:scaling")), units=_tree(_find(el, "c:dispUnits"))))
    return dict(charts=charts, axes=axes, legend=_tree(_find(root, "c:chart/c:legend")))


def _shape_style(props, theme):
    line = _find(props, "a:ln")
    preset, custom = _find(props, "a:prstGeom"), _find(props, "a:custGeom")
    return dict(geometry=_attrs(preset).get("prst"), adjustments=_tree(_find(preset, "a:avLst")),
                path=_tree(custom), fill=_fill(props, theme), line=_tree(line),
                line_fill=_fill(line, theme), effects=_tree(_find(props, "a:effectLst")))


def _placeholder(shape):
    return _attrs(_find(shape, "*/p:nvPr/p:ph"))


def _match(shape, root, master=False):
    ph = _find(shape, "*/p:nvPr/p:ph")
    if ph is None or root is None:
        return None
    kind = ph.get("type", "obj")
    master_type = {"ctrTitle": "title", "subTitle": "body", "obj": "body"}.get(kind, kind)
    for candidate in root.findall("p:cSld/p:spTree/p:sp", NS):
        other = _find(candidate, "p:nvSpPr/p:nvPr/p:ph")
        if other is None:
            continue
        if master and other.get("type") == master_type:
            return candidate
        if not master and other.get("idx", "0") == ph.get("idx", "0"):
            return candidate
    return None


def chrome_candidate(box, style, width, height, factor):
    """Reduce one visible rule or band to normalized, content-free geometry."""
    if not box or style.get("geometry") not in ("rect", "roundRect", "line", "straightConnector1"):
        return None
    fill, line = style.get("fill") or {}, style.get("line_fill") or {}
    if fill.get("kind") not in (None, "noFill", "solidFill"):
        return None
    paint = fill if fill.get("kind") == "solidFill" else line
    if paint.get("kind") != "solidFill" or not paint.get("rgb") or paint.get("opacity") not in (None, 1):
        return None
    x, y, w, h = (v/d for v, d in zip(box, (width, height)*2))
    if x < -.001 or y < -.001 or x+w > 1.001 or y+h > 1.001:
        return None
    if x <= .085 and w <= .045 and h >= .22:
        kind = "left_stripe"
    elif y <= .055 and h <= .14 and w >= .35:
        kind = "top_band"
    elif .055 < y <= .32 and h <= .02 and w >= .045:
        kind = "title_underline"
    elif y >= .82 and h <= .025 and w >= .18:
        kind = "footer_rule"
    else:
        return None
    stroke = _num((style.get("line") or {}).get("attrs", {}).get("w")) or 0
    thickness = (box[2] if kind == "left_stripe" else box[3]) if paint is fill else stroke*factor
    return dict(kind=kind, box=[round(max(0, min(v, 1)), 6) for v in (x, y, w, h)],
                color=paint["rgb"], line_px=round(min(128, max(.5, thickness or 1)), 3))


def _chrome(doc, theme, factor, height):
    """Independent of the slide walker, including its IDs, z-order and warnings."""
    result = []

    def visit(tree, matrix):
        if tree is None or matrix is None:
            return
        for shape in iter_effective_children(tree):
            tag = _tag(shape)
            if tag not in ("sp", "cxnSp", "grpSp") or _bool(_attrs(_find(shape, "*/p:cNvPr")).get("hidden")):
                continue
            group = tag == "grpSp"
            props = _find(shape, "p:grpSpPr" if group else "p:spPr")
            try:
                geo, child = _geometry(_find(props, "a:xfrm"), matrix, group)
                if group:
                    visit(shape, child)
                    continue
                if (_find(shape, "*/p:nvPr/p:ph") is not None or _find(shape, ".//a:blip") is not None
                        or _find(shape, ".//a:fld") is not None or _find(shape, ".//a:t") is not None):
                    continue
                item = chrome_candidate(geo["box"], _shape_style(props, theme), 1280, height, factor)
                if item:
                    result.append(item)
            except (ValueError, ArithmeticError):
                # Malformed optional decoration must not invalidate a slide.
                continue

    visit(_find(doc, "p:cSld/p:spTree"), (factor, 0, 0, factor, 0, 0))
    return result


class _Deck:
    def __init__(self, z):
        self.zip = z
        self.parts = set(z.namelist())
        if len(self.parts) != len(z.infolist()):
            raise ValueError("PPTX contains duplicate package parts")
        self.cache = {}
        self.rel_cache = {}

    def read(self, part):
        if not part:
            return None
        if part not in self.cache:
            root, error = safe_read_xml(self.zip, part)
            if error:
                raise ValueError(error)
            self.cache[part] = root
        return self.cache[part]

    def links(self, part):
        if part not in self.rel_cache:
            result = {}
            if part and rels_path_for(part) in self.parts:
                rels = rels_path_for(part)
                for el in self.read(rels):
                    rid = el.get("Id")
                    if not rid or el.get("TargetMode", "").lower() == "external" or not el.get("Target"):
                        continue
                    target = resolve_opc_target(rels, el.get("Target"))
                    if rid in result:
                        raise ValueError(f"Ambiguous internal relationship {rid} in {rels}")
                    if target in self.parts:
                        result[rid] = (el.get("Type", "").split("/")[-1], target)
            self.rel_cache[part] = result
        return self.rel_cache[part]

    def related(self, part, kind):
        return next((value for key, value in self.links(part).values() if key == kind), None)

    def media(self, part, el):
        rels = self.links(part)
        blip = _find(el, ".//a:blip")
        vector = _find(blip, ".//asvg:svgBlip")
        primary = rels.get(_attrs(blip).get(EMBED), (None, None))[1]
        svg = rels.get(_attrs(vector).get(EMBED), (None, None))[1]
        if not svg and primary and primary.lower().endswith(".svg"):
            svg = primary
        raw_crop = _attrs(_find(el, ".//a:srcRect"))
        return dict(media=primary, svg_part=svg, crop={k: _fraction(v) for k, v in raw_crop.items()},
                    crop_raw=raw_crop, placement=_tree(_find(el, ".//a:stretch")),
                    tile=_attrs(_find(el, ".//a:tile")),
                    media_rid=_attrs(blip).get(EMBED), svg_rid=_attrs(vector).get(EMBED),
                    vector_source="embedded" if svg else None,
                    linked=bool(_attrs(blip).get(f"{{{R}}}link")))

    def page(self, part, number, factor):
        layout_part = self.related(part, "slideLayout")
        master_part = self.related(layout_part, "slideMaster")
        theme_part = self.related(master_part, "theme") or self.related("ppt/presentation.xml", "theme")
        slide, layout, master = self.read(part), self.read(layout_part), self.read(master_part)
        tree = _find(slide, "p:cSld/p:spTree")
        if slide.tag != f"{{{P}}}sld" or tree is None:
            raise ValueError(f"Missing slide object tree for page {number}")
        theme = _theme(self.read(theme_part))
        cmap = _attrs(_find(master, "p:clrMap"))
        mapping = cmap
        for doc in (layout, slide):
            override = _find(doc, "p:clrMapOvr/a:overrideClrMapping")
            if override is not None:
                mapping = dict(override.attrib)
            if _find(doc, "p:clrMapOvr/a:masterClrMapping") is not None:
                mapping = cmap
        theme.update(part=theme_part, map=mapping)
        backgrounds = []
        for source, doc, src_part in [("slide", slide, part), ("layout", layout, layout_part), ("master", master, master_part)]:
            bg = _find(doc, "p:cSld/p:bg")
            if bg is not None:
                ref = _find(bg, "p:bgRef")
                backgrounds.append(dict(source=source, part=src_part, fill=_fill(_find(bg, "p:bgPr"), theme),
                                        ref=_attrs(ref), color=_color(ref, theme), **self.media(src_part, bg)))

        nodes, ids, warnings = [], set(), []
        pres = self.read("ppt/presentation.xml")
        page_key = f"p{number}:"

        def walk(tree, pid, matrix, hidden=False):
            children = []
            if tree is None:
                return children
            for shape in iter_effective_children(tree):
                tag = _tag(shape)
                if tag not in ("sp", "pic", "grpSp", "cxnSp", "graphicFrame", "contentPart"):
                    continue
                meta = _attrs(_find(shape, "*/p:cNvPr"))
                sid = meta.get("id")
                key = page_key + (sid or f"anon-{len(nodes)}")
                if key in ids:
                    warnings.append({"code": "duplicate_id", "id": key})
                    key += f"-{len(nodes)}"
                ids.add(key)
                children.append(key)
                group = tag == "grpSp"
                kind = {"grpSp": "group", "pic": "picture", "cxnSp": "connector", "sp": "shape"}.get(tag, tag)
                props = _find(shape, "p:grpSpPr" if group else "p:spPr")
                shape_layout = _match(shape, layout)
                shape_master = _match(shape_layout if shape_layout is not None else shape, master, True)
                parents = [("layout", shape_layout), ("master", shape_master)]
                g_path = "p:xfrm" if tag == "graphicFrame" else ("p:grpSpPr/a:xfrm" if group else "p:spPr/a:xfrm")
                xf = _find(shape, g_path)
                if xf is not None:
                    src = "slide"
                else:
                    xf, src = _pick(parents, path="p:spPr/a:xfrm")
                geo, m = _geometry(xf, matrix, group)
                if geo["box"] is None or group and m is None:
                    warnings.append(dict(code="incomplete_transform", id=key))
                ph = _placeholder(shape)
                ph_type = ph.get("type") or _placeholder(shape_layout).get("type")
                if ph_type and "type" not in ph:
                    ph = dict(ph, type=ph_type, type_source="layout")
                node = dict(id=key, parent=pid, children=[], z=len(children), source_id=sid, name=meta.get("name", ""),
                            kind=kind, text="", runs=[], placeholder=ph, hidden=hidden or _bool(meta.get("hidden")) is True,
                            geometry_source=src, source=part, style=_shape_style(props, theme),
                            style_ref=_tree(_find(shape, "p:style")), **geo)
                nodes.append(node)
                body = _find(shape, "p:txBody")
                if body is not None:
                    role = "titleStyle" if ph_type in ("title", "ctrTitle") else (
                        "bodyStyle" if ph_type in ("body", "subTitle", "obj") else "otherStyle")
                    styles = [("master_style", _find(master, "p:txStyles/p:"+role)),
                              ("presentation", _find(pres, "p:defaultTextStyle"))]
                    inherited = [(k, _find(s, "p:txBody")) for k, s in parents]
                    node.update(_text(body, inherited, styles, theme))
                    if node["text"] or any(run["field"] is not None for run in node["runs"]):
                        node["kind"] = "text"
                if group:
                    node["children"] = walk(shape, key, m, node["hidden"])
                elif tag == "pic":
                    node.update(self.media(part, shape))
                    if meta.get("descr") or meta.get("title"):
                        node["media_description"] = " ".join((meta.get("title", ""), meta.get("descr", "")))
                    if not node["media"] and not node["svg_part"]:
                        warnings.append(dict(code="no_internal_picture", id=key))
                    if node["svg_rid"] and not node["svg_part"]:
                        warnings.append(dict(code="unavailable_svg", id=key))
                elif tag == "cxnSp":
                    connector = _find(shape, "p:nvCxnSpPr/p:cNvCxnSpPr")
                    for side, xml_name in (("start", "stCxn"), ("end", "endCxn")):
                        conn = _attrs(_find(connector, "a:"+xml_name))
                        node[side] = dict(target=page_key+conn["id"], anchor=conn.get("idx")) if conn.get("id") else None
                elif tag == "graphicFrame":
                    table, chart = _find(shape, ".//a:tbl"), _find(shape, ".//c:chart")
                    if table is not None:
                        node.update(kind="table", table=_table(table, theme))
                    elif chart is not None:
                        chart_part = self.links(part).get(chart.get(RID), (None, None))[1]
                        if chart_part is None:
                            warnings.append(dict(code="no_internal_chart", id=key))
                        node.update(kind="chart", chart_part=chart_part, chart=_chart(self.read(chart_part), theme))
                    else:
                        warnings.append(dict(code="unknown_graphic", id=key))
            return children

        top = walk(tree, None, (factor, 0, 0, factor, 0, 0))
        chrome = []
        if _bool(slide.get("showMasterSp")) is not False:
            height = _num(_attrs(_find(pres, "p:sldSz")).get("cy")) * factor
            if _bool(_attrs(layout).get("showMasterSp")) is not False:
                chrome.extend(_chrome(master, theme, factor, height))
            chrome.extend(_chrome(layout, theme, factor, height))
        return dict(page=number, part=part, layout=layout_part, master=master_part, theme=theme,
                    chrome_candidates=chrome,
                    hidden=_bool(slide.get("show")) is False,
                    header_footer={"master": _attrs(_find(master, "p:hf")), "layout": _attrs(_find(layout, "p:hf"))},
                    background=backgrounds[0] if backgrounds else None, background_chain=backgrounds,
                    roots=top, nodes=nodes, warnings=warnings)


def inventory_pptx(path: str | Path | BinaryIO, pages: Iterable[int] | None = None) -> dict:
    """Inspect selected slides in deck order, using the supplied file or binary stream.

    Pass a BytesIO of already-verified bytes for exact digest binding. Only None
    selects the entire deck. An invalid or empty selection is never widened.
    """
    with ZipFile(path) as z:
        deck = _Deck(z)
        parts, errors = ordered_slides(z)
        if errors:
            raise ValueError("; ".join(errors))
        if len(set(parts)) != len(parts):
            raise ValueError("Duplicate slide reference in presentation")
        size = _attrs(_find(deck.read("ppt/presentation.xml"), "p:sldSz"))
        w, h = _num(size.get("cx")), _num(size.get("cy"))
        if not w or not h or w < 0 or h < 0:
            raise ValueError("PPTX has no usable slide dimensions")
        if pages is None:
            wanted = set(range(1, len(parts)+1))
        else:
            selected = list(pages)
            if not selected or any(type(p) is not int or not 1 <= p <= len(parts) for p in selected):
                raise ValueError("Expected one-based page numbers within deck")
            wanted = set(selected)
        slides = [deck.page(part, i, 1280/w) for i, part in enumerate(parts, 1) if i in wanted]
        for slide in slides:
            for node in slide["nodes"]:
                box = node["box"]
                node["normalized_box"] = ([round(v/d, 8) for v, d in zip(box, (1280, 1280*h/w)*2)]
                                          if box is not None else None)
        return dict(canvas=dict(width=1280, height=round(1280*h/w, 6), width_emu=w, height_emu=h),
                    slides=slides, page_count=len(parts), schema="pptx-inventory/1",
                    limits=["Source text and names are private review data, not reusable template content.",
                            "Font substitutions, automatic wraps and effect bounds require rendering.",
                            "Raster content has no recoverable vector children. SVG parts require a separate reader."])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pptx", type=Path)
    parser.add_argument("--pages", type=int, nargs="+")
    args = parser.parse_args()
    print(json.dumps(inventory_pptx(args.pptx, args.pages), ensure_ascii=False, indent=2))
