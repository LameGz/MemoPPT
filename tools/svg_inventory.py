"""Read-only SVG structure inventory. No rendering, file resolution or network I/O.

Order 0 is the root. All other elements appear in source order, including
resources, whose descendants are excluded from the drawing counts. Matrices
use SVG's [a,b,c,d,e,f] convention and compose explicit SVG transforms only.
"""
from __future__ import annotations

from collections import Counter
from html.parser import HTMLParser
import math
import re

from lxml import etree

_SVG = "http://www.w3.org/2000/svg"
_XLINK = "http://www.w3.org/1999/xlink"
_MAX_BYTES = 8 * 1024 * 1024
_MAX_NODES = 30000
_IDENTITY = (1., 0., 0., 1., 0., 0.)
_RESOURCES = {
    "defs", "marker", "linearGradient", "radialGradient", "pattern", "symbol",
    "clipPath", "mask", "filter",
}
_PRIMITIVES = {
    "path", "line", "rect", "circle", "ellipse", "polyline", "polygon",
    "text", "image", "use",
}
_GEOMETRY = set("""
    x y x1 x2 y1 y2 dx dy cx cy r rx ry d points width height pathLength
    viewBox preserveAspectRatio refX refY markerWidth markerHeight markerUnits
    orient fx fy fr gradientUnits gradientTransform spreadMethod offset
    clipPathUnits maskUnits maskContentUnits patternUnits patternContentUnits
    patternTransform textLength lengthAdjust rotate startOffset
""".split())
_INHERITED = set("""
    fill fill-opacity fill-rule stroke stroke-width stroke-linecap stroke-linejoin
    stroke-miterlimit stroke-dasharray stroke-dashoffset stroke-opacity color
    font-family font-size font-style font-weight font-variant font-stretch
    letter-spacing word-spacing text-anchor dominant-baseline writing-mode
    direction visibility marker-start marker-mid marker-end
""".split())
_STYLE = _INHERITED | {
    "opacity", "stop-color", "stop-opacity", "clip-path", "clip-rule", "filter",
    "mask", "display", "alignment-baseline", "baseline-shift", "text-decoration",
}
_URL = re.compile(r"""url\(\s*['"]?([^'")\s]+)['"]?\s*\)""", re.I)
_FUNCTION = re.compile(r"([a-zA-Z]+)\s*\(([^()]*)\)")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _mul(left, right):
    a, b, c, d, e, f = left
    u, v, w, x, y, z = right
    result = (a*u+c*v, b*u+d*v, a*w+c*x, b*w+d*x, a*y+c*z+e, b*y+d*z+f)
    if not all(math.isfinite(v) for v in result):
        raise ValueError("transform overflow")
    return result


def _transform(name, args):
    parts = re.split(r"[\s,]+", args.strip())
    if not all(_NUMBER.fullmatch(x) for x in parts):
        raise ValueError("unsupported transform argument")
    v = [float(x) for x in parts]
    if name == "matrix" and len(v) == 6:
        return v
    if name == "translate" and len(v) in (1, 2):
        return 1, 0, 0, 1, v[0], v[1] if len(v) == 2 else 0
    if name == "scale" and len(v) in (1, 2):
        return v[0], 0, 0, v[-1], 0, 0
    if name == "rotate" and len(v) in (1, 3):
        x, y = v[1:] if len(v) == 3 else (0, 0)
        c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
        return c, s, -s, c, x-c*x+s*y, y-s*x-c*y
    if name in ("skewX", "skewY") and len(v) == 1:
        t = math.tan(math.radians(v[0]))
        return (1, 0, t, 1, 0, 0) if name == "skewX" else (1, t, 0, 1, 0, 0)
    raise ValueError("unsupported transform")


def _matrix(parent, transform, risks):
    if parent is None:
        return None
    try:
        end = 0
        for match in _FUNCTION.finditer(transform):
            if transform[end:match.start()].strip(" ,\t\r\n"):
                raise ValueError("unparsed transform")
            parent = _mul(parent, _transform(*match.groups()))
            end = match.end()
        if transform[end:].strip(" ,\t\r\n"):
            raise ValueError("unparsed transform")
        return list(parent)
    except (ValueError, OverflowError):
        risks.add("unsupported_transform")
        return None


def _style(attrs, parent, risks):
    style = {k: v for k, v in parent.items() if k in _INHERITED}

    def assign(key, value):
        keys = ("marker-start", "marker-mid", "marker-end") if key == "marker" else (key,)
        for name in keys:
            if value == "inherit":
                if name in parent:
                    style[name] = parent[name]
                else:
                    style.pop(name, None)
            else:
                style[name] = value

    if "marker" in attrs:
        assign("marker", attrs["marker"])
    for key, value in attrs.items():
        if key in _STYLE:
            assign(key, value)
    for decl in attrs.get("style", "").split(";"):
        key, sep, value = decl.partition(":")
        key = key.strip().lower()
        if sep and (key in _STYLE or key == "marker"):
            assign(key, value.strip())
        elif key in {"transform", "transform-origin", "font"}:
            risks.add("unresolved_css")
    return style


def _references(node, risks):
    for key, value in node["attrs"].items():
        if key.lower().startswith("on"):
            risks.add("event_handler")
        direct = key in {"href", "xlink:href", "src", "xml:base"}
        targets = [value.strip()] if direct else (m[1] for m in _URL.finditer(value))
        for value in targets:
            if not value:
                continue
            local = value.startswith("#")
            if not local:
                risks.add("embedded_data" if value.lower().startswith("data:") else "external_reference")
            yield {"order": node["order"], "attr": key, "target": value[1:] if local else value,
                   "external": not local}


def _attributes(elem):
    attrs = {}
    for key, value in elem.attrib.items():
        name = etree.QName(key)
        if name.namespace == _XLINK:
            key = "xlink:" + name.localname
        elif name.namespace == "http://www.w3.org/XML/1998/namespace":
            key = "xml:" + name.localname
        attrs[key] = value
    return attrs


class _DenyExternalResources(etree.Resolver):
    def resolve(self, url, public_id, context):
        # no_network alone does not cover file: URLs.
        raise ValueError("External SVG resources are disabled")


def inspect_svg(source: str | bytes) -> dict:
    """Inventory one standalone SVG. Invalid XML and DTDs raise ValueError.

    The returned metadata is untrusted input, not sanitized HTML. External
    references are recorded only. No resources or <use> instances are expanded.
    """
    data = source.encode("utf-8") if isinstance(source, str) else source
    if len(data) > _MAX_BYTES:
        raise ValueError("SVG exceeds input size limit")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                             recover=False, huge_tree=False, collect_ids=False)
    parser.resolvers.add(_DenyExternalResources())
    try:
        svg = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError("Invalid SVG XML") from exc
    if svg.getroottree().docinfo.doctype:
        raise ValueError("SVG DOCTYPE is not allowed")
    if svg.tag not in {"svg", f"{{{_SVG}}}svg"}:
        raise ValueError("Expected an SVG root")

    nodes, references, definitions = [], [], {}
    counts, defs_counts = Counter(), Counter()
    risks, ids = set(), set()
    connectors = 0
    if svg.getroottree().xpath("//processing-instruction()"):
        risks.add("processing_instruction")

    def visit(elem, parent):
        nonlocal connectors
        if len(nodes) >= _MAX_NODES:
            raise ValueError("SVG exceeds node limit")
        tag = etree.QName(elem)
        kind = tag.localname
        attrs = _attributes(elem)
        in_defs = kind in _RESOURCES or bool(parent and parent["in_defs"])
        if tag.namespace not in (None, _SVG):
            risks.add("foreign_namespace")
            kind = elem.tag
        if kind in {"script", "foreignObject", "animate", "animateTransform", "set"}:
            risks.add(kind)
        if kind == "style":
            risks.add("unresolved_css")
            if re.search(r"@import|url\(", elem.text or "", re.I):
                risks.add("stylesheet_reference")
        style = _style(attrs, parent["style"] if parent else {}, risks)
        markers = {}
        for key in ("marker-start", "marker-mid", "marker-end"):
            match = _URL.search(style.get(key, ""))
            if match:
                markers[key] = match[1].removeprefix("#")
        node = {
            "kind": kind, "id": attrs.get("id"), "order": len(nodes),
            "parent": parent["order"] if parent else None,
            "depth": parent["depth"] + 1 if parent else 0,
            "in_defs": in_defs, "attrs": attrs, "style": style, "markers": markers,
            "geometry": {k: v for k, v in attrs.items() if k in _GEOMETRY},
            "matrix": _matrix(parent["matrix"] if parent else _IDENTITY,
                              attrs.get("transform", ""), risks),
        }
        if kind in {"title", "desc", "text", "tspan", "textPath"}:
            node["text"] = "".join(elem.itertext())
        if node["id"]:
            if node["id"] in ids:
                risks.add("duplicate_id")
            ids.add(node["id"])
            if in_defs:
                definitions[node["id"]] = {"kind": kind, "order": node["order"]}
        if parent:
            (defs_counts if in_defs else counts)[kind] += 1
            if not in_defs and (kind == "line" or (kind in {"path", "polyline"} and markers)):
                connectors += 1
        references.extend(_references(node, risks))
        nodes.append(node)
        for child in elem:
            if isinstance(child.tag, str):
                item = visit(child, node)
                if item["kind"] in {"title", "desc"}:
                    node.setdefault(item["kind"], item["text"])
        return node

    root = visit(svg, None)
    for key in ("viewBox", "width", "height", "preserveAspectRatio"):
        root[key] = root["attrs"].get(key)
    for ref in references:
        ref["resolved"] = not ref["external"] and ref["target"] in ids
        if not ref["external"] and not ref["resolved"]:
            risks.add("unresolved_reference")
    return {
        "root": root, "title": root.get("title", root["attrs"].get("aria-label", "")),
        "nodes": nodes[1:], "counts": dict(counts), "defs_counts": dict(defs_counts),
        "primitive_count": sum(counts[k] for k in _PRIMITIVES),
        "marker_count": defs_counts["marker"], "connector_count": connectors,
        "definitions": definitions, "references": references, "risks": sorted(risks),
        "limitations": [
            "Source inventory only. No rendering, CSS cascade, resource loading or use expansion.",
            "Matrices compose explicit SVG transforms only, without viewport or CSS transforms.",
            "Connector count includes lines and marker-bearing paths or polylines outside definitions.",
        ],
    }


class _SvgFragments(HTMLParser):
    """Locate outer inline SVGs in original HTML, avoiding HTML tag/attribute case folding."""
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title")

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0] + [m.end() for m in re.finditer("\n", text)]
        self.depth = 0
        self.results = []

    def _source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag == "svg":
            if not self.depth:
                self.start = self._source_offset()
            self.depth += 1

    def handle_startendtag(self, tag, attrs):
        if tag == "svg" and not self.depth:
            self.results.append(inspect_svg(self.get_starttag_text()))

    def handle_endtag(self, tag):
        if tag == "svg" and self.depth:
            self.depth -= 1
            if not self.depth:
                end = self.text.index(">", self._source_offset()) + 1
                self.results.append(inspect_svg(self.text[self.start:end]))


def inspect_html_svgs(source: str | bytes) -> list[dict]:
    """Inventory top-level inline SVGs, in order. Each fragment must be valid XML."""
    if len(source) > _MAX_BYTES:
        raise ValueError("HTML exceeds input size limit")
    text = source.decode("utf-8-sig") if isinstance(source, bytes) else source
    parser = _SvgFragments(text)
    parser.feed(text)
    parser.close()
    if parser.depth:
        raise ValueError("Unclosed inline SVG")
    return parser.results
