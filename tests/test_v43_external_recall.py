"""External recall regressions on synthetic, content-free geometry and in-memory OOXML."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys

import pytest
from pptx import Presentation
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from adaptive_render import derive_theme_and_safe_area
from design_patterns import _column_match, definition, discover
from element_inventory import inventory_pptx
from layout_relations import _VALUE, infer_relations
from pattern_feedback import _edge_gap, _gaps
from pattern_render import assemble
from template_fill import _fit_canvas, compile_layout, fit_contents, measurement_page, render, trial


WIDE = dict(width=1280, height=720, width_emu=12192000)
CLASSIC = dict(width=1280, height=960, width_emu=9144000)
FIGURE = dict(aspect=1.6, caption_pt=13, caption_gap=64, credit_pt=10, credit_gap=5, align="left")


def box(key, bounds, *lines, align="l", kind="text"):
    return dict(id=key, kind=kind, box=list(bounds), parent=None, hidden=False,
                text="\n".join(t for t, _ in lines),
                paragraphs=[dict(attributes=dict(algn=align), formatting={}) for _ in lines],
                runs=[dict(paragraph=i, text=t, pt=pt) for i, (t, pt) in enumerate(lines)],
                style=dict(fill=None, line_fill=None), body=dict(attributes={}))


def slide(nodes, canvas=WIDE):
    return dict(nodes=nodes, relations=infer_relations(dict(nodes=nodes), canvas))


def patterns(nodes):
    original = deepcopy(nodes)
    data = discover(slide(nodes), WIDE)
    assert nodes == original
    assert "PRIVATE" not in json.dumps(data)
    return {p["kind"]: p["rules"] for p in data}


def cards(values, size=30, small=14):
    return [box(str(i), (40 + 300*i, 160, 260, 150), (v, size), ("PRIVATE label", small), align="ctr")
            for i, v in enumerate(values)]


@pytest.mark.parametrize("value", ["£380M", "$2,500", "¥ 1,000.2", "€23", "3.6x", "98%", "1.3倍", "6.2万元"])
def test_currency_and_unit_grammar_shared_by_cards_and_separate_shapes(value):
    assert _VALUE.fullmatch(value)
    node, = cards([value])
    assert patterns([node])["metrics"]["count"] == 1
    separate = [box("v", (40, 180, 220, 60), (value, 30)),
                box("l", (40, 250, 220, 25), ("PRIVATE label", 12))]
    assert patterns(separate)["metrics"]["value_pt"] == 30


@pytest.mark.parametrize("value", ["1,00", "1,000,02", "1234,123", "£10,1", "1.0.0", "3x4", "100++", "42% 18%"])
def test_invalid_amounts(value):
    assert not _VALUE.fullmatch(value)
    assert not patterns(cards([value]))


def test_unitless_repeated_identical_cards_and_trailing_plus():
    assert _VALUE.fullmatch("1,000+")
    assert not patterns(cards(["1,000+"]))
    assert not patterns(cards(["380", "420"]))
    result = patterns(cards(["1,000+", "340", "450"]))["metrics"]
    assert result["count"] == 3 and result["gutter"] == 40 and result["align"] == "center"
    uneven = cards(["380", "420", "660"])
    uneven[-1]["runs"][0]["pt"] = 32
    assert not patterns(uneven)


@pytest.mark.parametrize("values", [
    ["01", "02", "03"], ["1", "2", "3"], ["Step 1", "Step 2", "Step 3"],
    ["2023", "2024", "2025"], ["2021年", "2023年", "2026年"], ["01 / Start", "02 / End"],
])
def test_sequences_are_neither_metrics_nor_comparisons(values):
    assert not patterns(cards(values))


@pytest.mark.parametrize("lines", [
    [("12%", 19), ("Label", 10)], [("12%", 20), ("Label", 15)],
    [("12%", 32), ("13%", 12)], [("Total", 12), ("12%", 32), ("Other 13%", 10)],
    [("12%", 32), ("Label", 13), ("12", 10)],
])
def test_reject_conflicting_values_or_weak_hierarchy(lines):
    assert not patterns([box("k", (60, 140, 250, 180), *lines)])


@pytest.mark.parametrize("reverse", [False, True])
def test_three_paragraph_kpi_and_split_unit(reverse):
    lines = [("PRIVATE label", 14), ("95%", 20)]
    if reverse:
        lines.reverse()
    node = box("k", (60, 140, 250, 180), *lines, ("PRIVATE note", 11))
    idx = 0 if reverse else 1
    node["runs"][idx:idx+1] = [dict(text="95", pt=20, paragraph=idx), dict(text="%", pt=10, paragraph=idx)]
    r = patterns([node])["metrics"]
    assert r["label_position"] == ("below" if reverse else "above")
    assert (r["value_pt"], r["unit_pt"], r["note_pt"]) == (20, 10, 11)


@pytest.mark.parametrize("bullet", ["buChar", "buBlip", "buAutoNum", "buNone"])
def test_inherited_bullet_from_real_inventory_and_override(bullet):
    prs = Presentation()
    page = prs.slides.add_slide(prs.slide_layouts[6])
    frame = page.shapes.add_textbox(952500, 952500, 3000000, 1500000).text_frame
    level = OxmlElement("a:lvl1pPr")
    level.append(OxmlElement("a:buChar" if bullet == "buNone" else "a:" + bullet))
    frame._txBody.find("{http://schemas.openxmlformats.org/drawingml/2006/main}lstStyle").append(level)
    for i, (text, size) in enumerate([("£250", 30), ("PRIVATE label", 13)]):
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        if bullet == "buNone":
            p._p.get_or_add_pPr().append(OxmlElement("a:buNone"))
        run = p.add_run()
        run.text, run.font.size = text, Pt(size)
    stream = BytesIO()
    prs.save(stream)
    nodes = inventory_pptx(stream)["slides"][0]["nodes"]
    assert nodes[0]["paragraphs"][1]["formatting"]["bullet"]["kind"] == bullet
    assert ("metrics" in patterns(nodes)) == (bullet == "buNone")


@pytest.mark.parametrize("count", [2, 3, 4])
def test_single_box_comparison(count):
    columns = cards(["PRIVATE option"]*count, 23, 20)
    columns[-1]["box"][1] += 6
    assert patterns(columns)["comparison"] == dict(count=count, heading_pt=23, body_pt=20,
                                                    align="center", gap=0, gutter=40)


@pytest.mark.parametrize("problem", ["level", "bullet", "top", "width", "align", "size"])
def test_single_box_comparison_rejects_lists_and_unmatched_columns(problem):
    nodes = cards(["North", "South"])
    target = nodes[1]
    para = target["paragraphs"][1]
    if problem == "level":
        para["attributes"]["lvl"] = "1"
    elif problem == "bullet":
        para["formatting"]["bullet"] = dict(kind="buChar")
    elif problem == "top":
        target["box"][1] += 7
    elif problem == "width":
        target["box"][2] += 32
    elif problem == "align":
        para["attributes"]["algn"] = "r"
    else:
        target["runs"][0]["pt"] = 16
    assert not patterns(nodes)


@pytest.mark.parametrize("align,offset", [("l", 0), ("ctr", 15), ("r", 30)])
def test_column_anchor_and_width_limits(align, offset):
    nodes = []
    for i, x in enumerate([60, 310, 560]):
        h = box("h"+str(i), (x, 180, 200, 38), ("PRIVATE heading", 18), align=align)
        b = box("b"+str(i), (x+offset, 224, 170, 70), ("PRIVATE body", 14), align=align)
        nodes.extend([h, b])
        assert _column_match(h, b)
    assert patterns(nodes)["comparison"]["count"] == 3
    b["box"][0] += 6
    assert not _column_match(h, b)
    b["box"][0] -= 6
    b["box"][2] -= 1
    assert not _column_match(h, b)


@pytest.mark.parametrize("heading", ["01", "2024", "Step 1", "1,000+", "£24", "3.6x"])
def test_separate_numeric_heading_and_bullets_rejected(heading):
    h = box("h", (50, 100, 220, 38), (heading, 18))
    b = box("b", (50, 148, 220, 70), ("Body", 13))
    assert not _column_match(h, b)
    h["text"] = "Choice"
    b["paragraphs"][0]["formatting"]["bullet"] = dict(kind="buAutoNum")
    assert not _column_match(h, b)


def title():
    node = box("h", (80, 80, 500, 100), ("PRIVATE title", 24))
    node["body"]["attributes"] = {"lIns": "95250", "tIns": "19050"}
    return node


@pytest.mark.parametrize("canvas,aspect,left,factor", [
    (CLASSIC, "4:3", 160, 1),
    (dict(WIDE, height=800), "16:10", 64, .9),
    (dict(WIDE, height=960), "4:3", 160, .75),
    (dict(WIDE, height=802), "16:10", (1280 - 1280*720/802)/2, 720/802),
])
def test_canvas_physical_pt_insets_and_scaled_relationships(canvas, aspect, left, factor):
    nodes = [title(), box("p", (80, 220, 500, 250), kind="picture"),
             box("c", (80, 490, 500, 36), ("Fig. 1 PRIVATE", 13))]
    original = slide(nodes, canvas)
    before = deepcopy(original)
    layout = compile_layout(original, canvas)
    assert original == before and "PRIVATE" not in json.dumps(layout)
    assert layout["adaptation"] == "contain" and layout["source_aspect"] == aspect
    assert layout["requires_visual_review"] and layout["pt_factor"] == pytest.approx(factor)
    scale = 720 / canvas["height"]
    assert layout["content_box"] == pytest.approx([left, 0, 1280*scale, 720])
    h, pic, _ = layout["nodes"]
    assert h["box"] == pytest.approx([left + 80*scale, 80*scale, 500*scale, 100*scale], abs=.01)
    assert h["runs"][0]["pt"] == pytest.approx(24*factor)
    assert h["insets"] == pytest.approx([10*factor, 0, 2*factor, 0], abs=.01)
    assert pic["box"][2] / pic["box"][3] == pytest.approx(2, abs=.001)
    cap, = [r for r in layout["relations"] if r["kind"] == "caption_of"]
    assert cap["gap_px"] == pytest.approx(20*scale)


def test_wide_unchanged_and_unsupported_canvas_rejected():
    data = slide([title()])
    fitted, meta = _fit_canvas(data, WIDE)
    assert fitted is data and meta == {}
    assert set(compile_layout(data, WIDE)) == {"schema", "nodes", "relations", "intent", "background"}
    for height in (1024, 1280, 1600, 600):
        with pytest.raises(ValueError, match="unsupported_aspect_ratio"):
            compile_layout(data, dict(WIDE, height=height))


@pytest.mark.parametrize("case,reason", [
    ("list", "complex_text"), ("paragraphs", "complex_text"), ("rotation", "complex_geometry"),
    ("pictures", "complex_media"), ("outside", "outside_slide"),
])
def test_contain_preserves_guards(case, reason):
    n = title()
    nodes = [n]
    if case == "list":
        n["paragraphs"][0]["formatting"]["bullet"] = dict(kind="buChar")
    elif case == "paragraphs":
        nodes = cards(["PRIVATE"])
    elif case == "rotation":
        n["rotation"] = 10
    elif case == "pictures":
        nodes.extend(box(i, (x, 300, 300, 180), kind="picture") for i, x in [("a", 60), ("b", 440)])
    else:
        n["box"][0] = -20
    with pytest.raises(ValueError, match=reason):
        compile_layout(slide(nodes, CLASSIC), CLASSIC)


def test_contain_does_not_allow_literal_metric():
    nodes = [title(), box("v", (80, 290, 300, 100), ("£380M", 28))]
    layout = compile_layout(slide(nodes, CLASSIC), CLASSIC)
    with pytest.raises(ValueError, match="metric_requires_fact"):
        render(layout, "test", "p", {"title": "Title", "value_01": "£100"}, {})


def figure_nodes(position, gap, label="Fig. 2 PRIVATE"):
    pic = box("image", (150, 200, 420, 240), kind="picture")
    x, y = {"below": (150, 440 + gap), "above": (150, 176 - gap), "right": (570 + gap, 200)}[position]
    return [pic, box("caption", (x, y, 300 if position == "right" else 420, 24), (label, 13))]


@pytest.mark.parametrize("position", ["below", "above", "right"])
@pytest.mark.parametrize("label", ["Fig. 1 PRIVATE", "FIG. 01 PRIVATE", "Figure 2 PRIVATE", "图 3 PRIVATE"])
def test_caption_at_limit_and_beyond(position, label):
    r = patterns(figure_nodes(position, 64, label))["figure"]
    assert r.get("caption_position", "below") == position and r["caption_gap"] == 64
    assert "figure" not in patterns(figure_nodes(position, 65, label))


@pytest.mark.parametrize("position", ["below", "above", "right"])
def test_no_binding_across_obstacles_or_ordinary_side_paragraphs(position):
    ordinary = figure_nodes(position, 37, "Ordinary text")
    assert not any(e["kind"] == "caption_of" for e in slide(ordinary)["relations"])
    barrier = {"below": (150, 460, 420, 3), "above": (150, 165, 420, 3), "right": (600, 200, 3, 240)}
    assert "figure" not in patterns(figure_nodes(position, 54) + [box("line", barrier[position], kind="shape")])


def test_plain_caption_36_and_nonexclusive_explicit_caption():
    plain = figure_nodes("below", 36, "Ordinary text")
    assert any(e["kind"] == "caption_of" for e in slide(plain)["relations"])
    nodes = figure_nodes("right", 28) + [box("second", (598, 246, 300, 200), kind="picture")]
    cap, = [e for e in slide(nodes)["relations"] if e["kind"] == "caption_of"]
    assert cap["ambiguous"] and cap["follow"] is None
    assert "figure" not in patterns(nodes)


def test_below_is_canonical_and_direction_whitelist():
    assert definition("figure", FIGURE) == definition("figure", dict(FIGURE, caption_position="below"))
    assert "caption_position" not in definition("figure", FIGURE)["rules"]
    with pytest.raises(ValueError, match="invalid_pattern_enum"):
        definition("figure", dict(FIGURE, caption_position="left"))
    with pytest.raises(ValueError, match="invalid_pattern_measurement"):
        definition("figure", dict(FIGURE, caption_gap=69))


def assemble_figure(position, aside=False):
    theme, safe = derive_theme_and_safe_area("executive_light")
    pat = definition("figure", dict(FIGURE, caption_position=position))
    module = dict(kind="figure", caption="Caption\nSecond line", credit="Source")
    if aside:
        module["aside"] = dict(heading="Notes", body="Explanation")
    req = dict(title="Title", modules=[module], intent="summary", page_id="trial")
    layout, fields, _ = assemble(theme, safe, req, [pat], {}, "trial")
    return layout, fields


@pytest.mark.parametrize("position", ["below", "above", "right"])
@pytest.mark.parametrize("aside", [False, True])
def test_directional_render_and_feedback(position, aside):
    layout, _ = assemble_figure(position, aside)
    objects = {n["role"]: n for n in layout["nodes"]}
    img, cap, credit = (objects[k] for k in ("image", "caption", "footer"))
    assert img["fit"] == "contain"
    assert _edge_gap(img, cap, position) == pytest.approx(64, abs=.02)
    assert _edge_gap(cap, credit, "above" if position == "above" else "below") == pytest.approx(5, abs=.02)
    if aside:
        assert objects["subtitle"]["box"][0] > cap["box"][0] + cap["box"][2]
    new_img, new_cap, new_credit = deepcopy([img, cap, credit])
    axis = 0 if position == "right" else 1
    new_img["box"][axis+2] += 20
    delta = -20 if position == "above" else 20
    if position == "above":
        new_img["box"][1] -= 20
    new_cap["box"][axis] += delta
    new_credit["box"][axis] += delta
    pairs = dict(image=(img, new_img), caption_pt=(cap, new_cap), credit_pt=(credit, new_credit))
    rules = dict(FIGURE, caption_position=position)
    assert list(_gaps(rules, pairs)) == []
    for node in (new_cap, new_credit):
        node["box"][axis] += -3 if position == "above" else 3
    assert list(_gaps(rules, pairs)) == [dict(field="caption_gap", before=64, after=67)]


def test_chromium_wrapping_and_adaptation_guards():
    pytest.importorskip("playwright.sync_api")
    with measurement_page() as page:
        for pos in ("above", "right", "below"):
            layout, fields = assemble_figure(pos, True)
            fit_contents(page, layout, "test", "trial", fields, {}, (0, 0))
        for case in ("overlapping_slots", "overflow_title"):
            nodes = [title()]
            if case == "overlapping_slots":
                nodes.append(box("n", (80, 125, 400, 120), ("Detail", 14)))
            else:
                nodes[0]["box"][3] = 10
            with pytest.raises(ValueError, match=case):
                trial(compile_layout(slide(nodes, CLASSIC), CLASSIC), page)


def test_vertical_identical_cards_without_units():
    nodes = cards(["450", "380", "620"])
    for i, n in enumerate(nodes):
        n["box"][:2] = [60, 100 + 175*i]
    r = patterns(nodes)["metrics"]
    assert (r["axis"], r["count"], r["gutter"]) == ("column", 3, 25)


def test_one_image_cannot_own_two_explicit_captions():
    nodes = figure_nodes("above", 12)
    other = figure_nodes("below", 12)[1]
    other["id"] = "other"
    nodes.append(other)
    caps = [r for r in slide(nodes)["relations"] if r["kind"] == "caption_of"]
    assert len(caps) == 2 and all(r["ambiguous"] and not r["follow"] for r in caps)
    assert not patterns(nodes)


@pytest.mark.parametrize("position", ["above", "right", "below"])
def test_credit_discovery_keeps_caption_gap(position):
    nodes = figure_nodes(position, 54)
    x, y, w, h = nodes[1]["box"]
    source_y = y - 25 if position == "above" else y + h + 5
    nodes.append(box("src", (x, source_y, w, 20), ("Source: PRIVATE", 10)))
    r = patterns(nodes)["figure"]
    assert r["caption_gap"] == 54 and r["credit_gap"] == 5 and r["credit_pt"] == 10


@pytest.mark.parametrize("label", ["Table 1", "Caption", "Figure out what is next"])
def test_nonfigure_text_never_expands_the_corridor(label):
    assert not patterns(figure_nodes("right", 45, label))
    assert not patterns(figure_nodes("below", 45, label))
