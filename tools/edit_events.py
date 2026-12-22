"""Stateless slide/shape anchors and numeric edit evidence."""
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from uuid import uuid4

from lxml import etree
from pptx import Presentation
from pptx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn

ANCHOR_EXT_URI = "http://memoppt.local/ns/anchor/1"
EDIT_MAP_SCHEMA = "memoppt.edit-map/1"
EDIT_EVENTS_SCHEMA = "memoppt.edit-events/1"
MP = "{" + ANCHOR_EXT_URI + "}"


def token(value):
    """Only machine identifiers cross the event boundary."""
    if not value:
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_:-]{1,64}", value):
        raise ValueError("invalid event identifier")
    return value


def _anchor(node, prefix, tag, **attrs):
    extensions = node.find(qn(prefix + ":extLst"))
    if extensions is None:
        extensions = etree.SubElement(node, qn(prefix + ":extLst"))
    ext = etree.SubElement(extensions, qn(prefix + ":ext"), uri=ANCHOR_EXT_URI)
    etree.SubElement(ext, MP + tag, nsmap={"mp": ANCHOR_EXT_URI}, **attrs)


def _attrs(node, prefix, tag):
    path = f"{qn(prefix + ':extLst')}/{qn(prefix + ':ext')}[@uri='{ANCHOR_EXT_URI}']/{MP}{tag}"
    item = node.find(path)
    return dict(item.attrib) if item is not None else {}


def _leaves(shapes):
    for shape in shapes:
        if hasattr(shape, "shapes"):
            yield from _leaves(shape.shapes)
        else:
            yield shape


def _metrics(shape, prs):
    node = shape._element
    kind = ("table" if shape.has_table else "chart" if shape.has_chart else
            "image" if node.tag == qn("p:pic") else "shape")
    chars = 0
    sizes = Counter()
    for para in node.iter(qn("a:p")):
        default = para.find(qn("a:pPr") + "/" + qn("a:defRPr"))
        for text in para.iter(qn("a:t")):
            count = len("".join((text.text or "").split()))
            chars += count
            run = text.getparent().find(qn("a:rPr"))
            size = run.get("sz") if run is not None else None
            if not size and default is not None:
                size = default.get("sz")
            if size:
                sizes[int(size)] += count
    if kind == "shape" and chars:
        kind = "text"
    box = [(v or 0) / dim for v, dim in zip(
        (shape.left, shape.top, shape.width, shape.height),
        (prs.slide_width, prs.slide_height) * 2)]
    return dict(kind=kind, box=box, visible_chars=chars,
                font_px=round(sizes.most_common(1)[0][0] / 75, 4) if sizes else None)


def _elements(spec):
    for el in spec.get("elements", []):
        children = el.get("children") or []
        yield el | children[0] | {"id": el["id"]} if len(children) == 1 else el
        for key in ("children", "child_shapes", "accent_shapes"):
            for child in el.get(key) or []:
                yield el | child


def _delivery_property(prs, delivery=None):
    """PowerPoint keeps custom document properties even when it strips private extLst."""
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
    vt = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
    package = prs.part.package
    try:
        part = package.part_related_by(RT.CUSTOM_PROPERTIES)
    except KeyError:
        if delivery is None:
            return None
        part = Part(PackURI("/docProps/custom.xml"), CT.OFC_CUSTOM_PROPERTIES, package)
        package.relate_to(part, RT.CUSTOM_PROPERTIES)
        root = etree.Element(f"{{{ns}}}Properties", nsmap={None: ns, "vt": vt})
    else:
        root = etree.fromstring(part.blob, parser=etree.XMLParser(resolve_entities=False))
    prop = root.find(f"{{{ns}}}property[@name='MemoPPTDeliveryId']")
    if delivery is None:
        value = prop.findtext(f"{{{vt}}}lpwstr") if prop is not None else None
        return value if re.fullmatch("d_[0-9a-f]{32}", value or "") else None
    if prop is not None:
        root.remove(prop)
    pid = max((int(p.get("pid", "1")) for p in root), default=1) + 1
    prop = etree.SubElement(root, f"{{{ns}}}property", name="MemoPPTDeliveryId",
                            pid=str(pid), fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}")
    etree.SubElement(prop, f"{{{vt}}}lpwstr").text = delivery
    part.blob = etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def attach_edit_map(prs, scene, *, requested):
    slides = scene["slides"]
    if not requested and not any(s.get("archetype_id") or any(
            e.get("block_id") or e.get("archetype_id") for e in _elements(s)) for s in slides):
        return None
    delivery = "d_" + uuid4().hex
    _delivery_property(prs, delivery)
    pages = []
    for i, (slide, spec) in enumerate(zip(prs.slides, slides)):
        uid = "p_" + uuid4().hex
        _anchor(slide._element, "p", "slideAnchor", deliveryId=delivery, pageUid=uid)
        elements = {e["id"]: e for e in _elements(spec)}
        parts = []
        for shape in _leaves(slide.shapes):
            sid = "s_" + uuid4().hex
            _anchor(shape._element.find("*/" + qn("p:cNvPr")), "a", "shapeAnchor",
                    shapeUid=sid, pageUid=uid)
            name = shape.name
            while name and name not in elements:
                name = name.rpartition("/")[0]
            el = elements.get(name, {})
            metrics = _metrics(shape, prs)
            parts.append(dict(shape_uid=sid, shape_name=shape.name, block_id=el.get("block_id"),
                              block_kind=el.get("block_kind") or metrics["kind"],
                              role=el.get("role", ""), part=el.get("block_part", ""),
                              slot_id=el.get("slot_id"), has_fit_warning=bool(el.get("has_fit_warning")),
                              **{k: v for k, v in metrics.items() if k != "kind"}))
        arc = spec.get("archetype_id") or next((e["archetype_id"] for e in elements.values()
                                                if e.get("archetype_id")), "")
        pages.append(dict(page_uid=uid, slide_index=i, sld_id=slide.slide_id,
                          page_id=spec.get("page_id") or f"p{i+1:02d}", archetype_id=arc,
                          genre=spec.get("genre", scene.get("genre", "")), parts=parts))
    return dict(schema=EDIT_MAP_SCHEMA, delivery_id=delivery, delivery_sha=None, pages=pages)


def read_pptx_anchors(pptx_path):
    prs = Presentation(BytesIO(pptx_path) if isinstance(pptx_path, bytes) else str(pptx_path))
    pages = []
    fallback = _delivery_property(prs)
    for slide in prs.slides:
        attrs = _attrs(slide._element, "p", "slideAnchor")
        shapes = []
        for shape in _leaves(slide.shapes):
            nv = shape._element.find("*/" + qn("p:cNvPr"))
            anchor = _attrs(nv, "a", "shapeAnchor")
            shapes.append(dict(shape_uid=anchor.get("shapeUid"), page_uid=anchor.get("pageUid"),
                               shape_id=shape.shape_id, name=shape.name, sha256=None,
                               **_metrics(shape, prs)))
        pages.append(dict(sld_id=slide.slide_id, page_uid=attrs.get("pageUid"),
                          delivery_id=attrs.get("deliveryId", fallback), shapes=shapes))
    return pages


def _near(a, b):
    return all(abs(x-y) <= .01 for x, y in zip(a["box"], b["box"]))


def _match(old, candidates, uid, structural, heuristic):
    exact = [x for x in candidates if old[uid] and x[uid] == old[uid]]
    if exact:
        return (exact[0], "A") if len(exact) == 1 else (None, "D")
    available = [x for x in candidates if not (old[uid] and x[uid])]
    for grade, predicate in (("B", structural), ("C", heuristic)):
        matches = [x for x in available if predicate(x)]
        if matches:
            return (matches[0], grade) if len(matches) == 1 else (None, "D")
    return None, ""


def _changes(a, b, meta):
    n, m = a["visible_chars"], b["visible_chars"]
    if n-m >= 4 and m <= .8*n:
        title = "title" in (meta.get("role"), meta.get("part"))
        yield "text_shortened", "title_chars" if title else "body_chars", n, m
    x, y = a["font_px"], b["font_px"]
    if x and y and abs(x-y) >= max(2, .08*x) - .0001:
        yield "font_shift", "font_px", x, y
    if a["kind"] in ("table", "image", "chart") and not _near(a, b):
        w, h = a["box"][2:]
        u, v = b["box"][2:]
        if w*h and u*v >= 1.2*w*h - 1e-10 and max(u/w, v/h) >= 1.08:
            signal = "table_enlarged" if a["kind"] == "table" else "media_enlarged"
            yield signal, "area_ratio", w*h, u*v


def _signature(page):
    return sorted((s["shape_id"], s["kind"]) for s in page["shapes"])


def diff_pptx_edits(generated_pptx, finalized_pptx, *, edit_map=None,
                    delivery_group_id=None, scope_id="global", track_native=False):
    original, final = map(read_pptx_anchors, (generated_pptx, finalized_pptx))
    if edit_map is None and isinstance(generated_pptx, (str, Path)):
        sidecar = Path(generated_pptx).with_suffix(".edit_map.json")
        if sidecar.is_file():
            edit_map = sidecar
    if edit_map is not None and not isinstance(edit_map, dict):
        edit_map = json.loads(Path(edit_map).read_text(encoding="utf-8"))
    deliveries = {p["delivery_id"] for p in original if p["delivery_id"]}
    delivery = next(iter(deliveries), "")
    if len(deliveries) > 1 or (edit_map is not None and (
            edit_map.get("schema") != EDIT_MAP_SCHEMA or edit_map.get("delivery_id") != delivery)):
        raise ValueError("edit map or delivery mismatch")
    metadata = {}
    delivery_pages = {}
    for p in (edit_map or {}).get("pages", []):
        index, uid = p["slide_index"], p["page_uid"]
        if (type(index) is not int or not 0 <= index < len(original) or not uid or uid in metadata
                or original[index]["page_uid"] != uid or original[index]["sld_id"] != p["sld_id"]):
            raise ValueError("edit map page mismatch")
        metadata[uid] = p
        delivery_pages[uid] = index + 1
    matches = []
    original_ids = {p["sld_id"] for p in original}
    for page in original:
        # Never let a weaker structural match claim a surviving sibling's native ID.
        candidates = [p for p in final if p["page_uid"] or p["sld_id"] == page["sld_id"]
                      or p["sld_id"] not in original_ids]
        other, grade = _match(page, candidates, "page_uid",
            lambda p: p["sld_id"] == page["sld_id"] or (
                bool(page["shapes"]) and _signature(p) == _signature(page)
                and not any(q["sld_id"] == page["sld_id"] for q in final)),
            lambda p: any(_near(a, b) and a["name"] == b["name"]
                          for a in page["shapes"] for b in p["shapes"]))
        if other and other["delivery_id"] != delivery:
            grade = "D" if other["delivery_id"] else "B" if grade == "A" else grade
        matches.append((other, grade))
    used = Counter(id(p) for p, g in matches if p)
    deletion_ok = bool(delivery and len(used) == len(final) and all(
        g in ("A", "B", "") for _, g in matches) and any(
        p and p["delivery_id"] == delivery and g in ("A", "B") and used[id(p)] == 1
        for p, g in matches))
    summary = dict(total_pages=len(original), trusted_pages=0, A=0, B=0, C=0, D=0, repairs=0)
    events = {}
    page_counts = Counter(p["page_uid"] for p in original if p["page_uid"])
    for page, (other, grade) in zip(original, matches):
        uid = token(page["page_uid"] or f'p_{page["sld_id"]}')
        info = metadata.get(uid, {})
        parts = {s["shape_uid"]: s for s in info.get("parts", [])}
        repairs = {s["block_id"] for s in parts.values() if s.get("has_fit_warning") and s.get("block_id")}
        if not grade:
            grade = "B" if deletion_ok else "D"
        if page_counts[uid] > 1 or (other and used[id(other)] > 1):
            grade = "D"
        pairs = []
        if other and grade != "D":
            shape_counts = Counter(s["shape_uid"] for s in other["shapes"] if s["shape_uid"])
            if any(count > 1 for count in shape_counts.values()):
                grade = "D"
            native_ids = {s["shape_id"] for s in page["shapes"]}
            for a in page["shapes"]:
                candidates = [s for s in other["shapes"] if s["shape_uid"]
                              or s["shape_id"] == a["shape_id"] or s["shape_id"] not in native_ids]
                b, level = _match(a, candidates, "shape_uid",
                    lambda s: s["shape_id"] == a["shape_id"] and s["kind"] == a["kind"],
                    lambda s: s["kind"] == a["kind"] and (s["name"] == a["name"] or _near(a, s)))
                if b and b["page_uid"] and b["page_uid"] != uid:
                    level = "D"
                grade = max(grade, level)
                pairs.append((a, b, parts.get(a["shape_uid"], {})))
            ids = [id(b) for _, b, _ in pairs if b]
            if len(set(ids)) != len(ids):
                grade = "D"
        summary[grade] += 1
        if grade == "D":
            continue
        summary["trusted_pages"] += int(grade in ("A", "B"))

        def emit(signal, field, before, after, meta=None):
            meta = meta or {}
            block = token(meta.get("block_id") or meta.get("shape_uid"))
            eid = sha256(f"{delivery}|{uid}|{block}|{signal}|{field}".encode()).hexdigest()[:32]
            repair = bool((block in repairs or meta.get("has_fit_warning")) and
                          (signal in ("text_shortened", "media_enlarged", "table_enlarged")
                           or signal == "font_shift" and after < before))
            ratio = round(after / before, 4) if before else None
            reason = {"A": "anchor_exact", "B": "sldid_fallback", "C": "heuristic"}[grade]
            bucket = f"{int(ratio*5)/5:.1f}-{(int(ratio*5)+1)/5:.1f}" if ratio is not None else ""
            events.setdefault(eid, dict(event_id=eid, page_uid=uid, archetype_id=token(info.get("archetype_id")),
                genre=token(info.get("genre")), block_id=block, block_kind=token(meta.get("block_kind")),
                role=token(meta.get("role")), signal=signal, field=field, before=before, after=after,
                delta_ratio=ratio, bucket=bucket, confidence=grade, is_repair=repair,
                reason="fit_warning_repair" if repair else "no_change" if signal == "adopted" else reason))

        if not other:
            emit("slide_deleted", "page_outcome", 1, 0)
            continue
        extra = len(other["shapes"]) > len(ids)
        changed = extra
        blocks = defaultdict(list)
        for a, b, meta in pairs:
            if meta.get("block_id") and meta.get("part") not in ("bg", "background", "decoration", "accent"):
                blocks[meta["block_id"]].append((meta, b))
            if not b:
                changed = True
                continue
            changes = list(_changes(a, b, meta))
            changed |= bool(changes or not _near(a, b) or a["visible_chars"] != b["visible_chars"]
                            or a["kind"] != b["kind"])
            for change in changes:
                emit(*change, meta or {"shape_uid": a["shape_uid"] or f's_{a["shape_id"]}'})
        if not extra:
            for members in blocks.values():
                if not any(b for _, b in members):
                    emit("block_deleted", "block_presence", 1, 0, members[0][0])
        outcome = "replaced" if extra and pairs and not ids else "adjusted" if changed else "adopted"
        if track_native:
            # A surviving page title alone does not preserve the composition.
            before = {s["kind"] for s in page["shapes"]}
            after = {s["kind"] for s in other["shapes"]}
            if (before - after) & {"chart", "table", "image"}:
                outcome = "replaced"
        emit(outcome, "page_outcome", 1, int(outcome != "replaced"))
    summary["repairs"] = sum(e["is_repair"] for e in events.values())
    return dict(schema=EDIT_EVENTS_SCHEMA, delivery_sha=None, final_sha=None,
                delivery_group_id=token(delivery_group_id or delivery or "unanchored"),
                scope_id=token(scope_id), edit_map_present=edit_map is not None,
                delivery_id=token(delivery), delivery_pages=delivery_pages,
                events=list(events.values()), summary=summary)
