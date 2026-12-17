"""Category and row checks for native horizontal bars with independent delta text."""
from __future__ import annotations

from _ooxml import A, C, P, R, normalize_text, rels_path_for, resolve_opc_target, safe_read_xml

_NS = {"a": A, "c": C, "p": P}


def _groups(slide):
    elements = slide.get("elements", [])
    for bar in elements:
        if bar.get("kind") != "chart" or bar.get("chart_type") not in ("bar", "bar_stacked"):
            continue
        cells = [e for e in elements if e.get("kind") == "text" and e.get("block_part") == "delta"
                 and e.get("block_id") == bar.get("block_id")]
        if cells or (bar.get("bar_plot") or {}).get("delta_cols"):
            yield bar, cells


def check_rows(slide):
    """Check even when no numeric fact lock was supplied. Old untagged strips need recompilation."""
    problems, checked = [], 0
    for bar, cells in _groups(slide):
        context = dict(page=slide.get("page"), element=bar["id"])
        plot = bar.get("bar_plot") or {}
        cats = bar.get("categories") or []
        columns = plot.get("delta_cols", 0)
        if (not columns or not cats or len(cells) != columns * len(cats)
                or not {"top", "bottom", "width", "height"} <= plot.keys()
                or not 0 <= plot["top"] < plot["bottom"] <= plot["height"]):
            problems.append(dict(code="delta_row_count_or_layout", **context))
            continue
        box = bar["bbox"]
        if abs(box["h"] - plot["height"]) > 1 or abs(box["w"] - plot["width"]) > 1:
            problems.append(dict(code="delta_plot_resized", **context))
        step = (plot["bottom"] - plot["top"]) / len(cats)
        for j in range(columns):
            col = sorted((c for c in cells if c.get("delta_column") == str(j)), key=lambda c: c["bbox"]["y"])
            if [c.get("delta_category") for c in col] != cats:
                problems.append(dict(code="delta_category_mismatch", column=j, **context))
                continue
            for i, cell in enumerate(col):
                checked += 1
                expected = box["y"] + plot["top"] + (i + .5) * step
                actual = cell["bbox"]["y"] + cell["bbox"]["h"] / 2
                if abs(expected - actual) > 2:
                    problems.append(dict(code="delta_row_misaligned", row=i, column=j, **context))
    return checked, problems


def _xml(archive, part):
    root, error = safe_read_xml(archive, part)
    if error or root is None:
        raise ValueError(error or f"missing XML: {part}")
    return root


def check_native_rows(archive, part, slide):
    """Read back the actual axis, series caches, plot, and named text boxes from the saved package."""
    groups = list(_groups(slide))
    if not groups:
        return 0, []
    checked, problems = check_rows(slide)
    if problems:
        return checked, problems
    root = _xml(archive, part)
    rels = rels_path_for(part)
    targets = {r.get("Id"): resolve_opc_target(rels, r.get("Target"))
               for r in _xml(archive, rels) if r.get("Type", "").endswith("/chart")}
    shapes = {name.get("name"): e for tag in ("p:graphicFrame", "p:sp")
              for e in root.findall(".//" + tag, _NS)
              if (name := e.find(".//p:cNvPr", _NS)) is not None}
    for bar, cells in groups:
        context = dict(page=slide.get("page"), element=bar["id"])
        frame = shapes.get(bar["id"])
        chart = frame.find(".//c:chart", _NS) if frame is not None else None
        rid = chart.get(f"{{{R}}}id") if chart is not None else None
        if rid not in targets:
            problems.append(dict(code="delta_native_chart_missing", **context))
            continue
        area = _xml(archive, targets[rid]).find(".//c:plotArea", _NS)
        if area is None or area.find("c:barChart/c:barDir[@val='bar']", _NS) is None:
            problems.append(dict(code="delta_native_chart_direction", **context))
            continue
        axis = area.find("c:catAx/c:scaling/c:orientation", _NS)
        if axis is None or axis.get("val") != "maxMin":
            problems.append(dict(code="delta_native_axis_reversed", **context))
        cats = bar["categories"]
        series = area.findall("c:barChart/c:ser", _NS)
        for ser in series:
            pairs = sorted((int(pt.get("idx")), pt.findtext("c:v", namespaces=_NS))
                           for pt in ser.findall("c:cat//c:pt", _NS))
            if pairs != list(enumerate(cats)):
                problems.append(dict(code="delta_native_categories", **context))
                break
        manual = area.find("c:layout/c:manualLayout", _NS)
        if (not series or manual is None or manual.find("c:layoutTarget[@val='inner']", _NS) is None
                or manual.find("c:yMode[@val='edge']", _NS) is None
                or manual.find("c:y", _NS) is None or manual.find("c:h", _NS) is None):
            problems.append(dict(code="delta_native_layout_missing", **context))
            continue
        y = float(manual.find("c:y", _NS).get("val"))
        h = float(manual.find("c:h", _NS).get("val"))
        # Convert both objects to fractions of the chart frame, independent of slide size.
        origin = int(frame.find("p:xfrm/a:off", _NS).get("y"))
        height = int(frame.find("p:xfrm/a:ext", _NS).get("cy"))
        for j in range(bar["bar_plot"]["delta_cols"]):
            col = sorted((c for c in cells if c["delta_column"] == str(j)), key=lambda c: c["bbox"]["y"])
            for i, cell in enumerate(col):
                shape = shapes.get(cell["id"])
                if shape is None:
                    problems.append(dict(code="delta_native_cell_missing", column=j, row=i, **context))
                    continue
                value = "".join(t.text or "" for t in shape.findall(".//a:t", _NS))
                if normalize_text(value) != normalize_text(cell["text"]):
                    problems.append(dict(code="delta_native_value", column=j, row=i, **context))
                pos = shape.find("p:spPr/a:xfrm", _NS)
                mid = int(pos.find("a:off", _NS).get("y")) + int(pos.find("a:ext", _NS).get("cy")) / 2
                expected = y + (i + .5) * h / len(cats)
                if abs((mid - origin) / height - expected) * bar["bbox"]["h"] > 2:
                    problems.append(dict(code="delta_native_row_misaligned", column=j, row=i, **context))
    return checked, problems
