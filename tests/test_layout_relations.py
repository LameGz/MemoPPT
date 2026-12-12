"""Only geometry and public demonstration data are used as fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from element_inventory import inventory_pptx
from layout_relations import infer_relations


def node(key, box, text="", kind="text", parent=None):
    return dict(id=key, parent=parent, kind=kind, box=box, text=text, name="private-name")


def edges(nodes):
    return infer_relations(dict(page=1, nodes=nodes), dict(width=1280, height=720))


def one(links, relation, source):
    edge, = [e for e in links if e["kind"] == relation and e["from"] == source]
    return edge


def test_grouped_figure_independent_of_order_and_translation():
    nodes = [
        node("a", [540, 330, 680, 240], kind="group"),
        node("b", [540, 543, 680, 22], "资料来源：机密报告", parent="a"),
        node("c", [540, 514, 680, 25], "图 1 私密客户", parent="a"),
        node("d", [540, 330, 680, 172], kind="svg", parent="a"),
        node("e", [60, 477, 454, 34], "独立说明"),
        node("f", [60, 598, 1160, 80], kind="group"),
    ]
    translated = deepcopy(nodes)
    for n in translated[:4]:
        n["box"][1] += 16
    for slide in [nodes, translated]:
        relations = edges(slide)
        cap = one(relations, "caption_of", "c")
        src = one(relations, "source_of", "b")
        assert (cap["to"], cap["follow"], cap["align"], cap["gap_px"]) == ("d", "d", "center", 12)
        assert (src["to"], src["follow"], src["gap_px"], src["on_replace"]) == ("d", "c", 4, "reverify")
        assert not any(e["from"] in {"e", "f"} and e.get("follow") for e in relations)
        serialized = json.dumps(relations, ensure_ascii=False)
        assert not any(s in serialized for s in ("private-name", "机密报告", "私密客户"))


def test_caption_competition_and_lower_page_footer_are_not_bound():
    nodes = [
        node("i", [30, 400, 600, 230], kind="picture"),
        node("j", [650, 400, 600, 230], kind="picture"),
        node("k", [30, 636, 1220, 21], "图1 全宽图注"),
        node("l", [30, 660, 600, 18], "来源：内部记录"),
    ]
    links = edges(nodes)
    cap = one(links, "caption_of", "k")
    assert cap["ambiguous"] and cap["follow"] is None
    assert {c["id"] for c in cap["candidates"]} == {"i", "j"}
    assert one(links, "footer", "l")["to"] == "page"
    assert not any(e["from"] == "l" and e.get("follow") for e in links)


def test_standalone_caption_cannot_jump_across_separator():
    fig = node("fig", [120, 30, 500, 300], kind="picture")
    cap = node("cap", [120, 355, 500, 20], "Fig. 1 Example")
    assert one(edges([fig, cap]), "caption_of", "cap")["follow"] == "fig"
    line = node("line", [120, 337, 500, 3], kind="shape")
    assert not any(e["kind"] == "caption_of" for e in edges([fig, cap, line]))


def test_peer_spacing_and_separate_unit():
    cards = [node(str(i), [60 + 393*i, 134, 374, 156], kind="group") for i in range(3)]
    links = edges(cards + [node("n", [84, 180, 212, 63], "123", parent="0"),
                           node("u", [305, 206, 79, 30], "万元", parent="0")])
    for i in (1, 2):
        edge = one(links, "row_peer", str(i))
        assert edge["to"] == str(i - 1) and edge["gap_px"] == 19 and edge["equal_width"]
    unit = one(links, "unit_of", "u")
    assert (unit["to"], unit["gap_px"], unit["align"]) == ("n", 9, "baseline")


def test_real_inventory_preserves_metric_unit_and_does_not_merge_equal_values():
    report = inventory_pptx(ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx", [2])
    slide, = report["slides"]
    links = infer_relations(slide, report["canvas"])
    ids = {n["name"]: n["id"] for n in slide["nodes"]}
    metric = ids["s02/spec-strip/kpi-8"]
    note = ids["s02/spec-strip/label-9"]
    assert one(links, "metric_note", note)["to"] == metric
    assert one(links, "member_of", note)["to"] == ids["s02/spec-strip"]
    unit = one(links, "unit_of", metric)
    assert (unit["to"], unit["from_run"], unit["to_run"]) == (metric, 1, 0)
    assert one(links, "page_number", ids["s02/footer-24"])["on_replace"] == "regenerate"
    assert one(links, "footer", ids["s02/footer-23"])["to"] == "page"
    assert not any(e["kind"] in {"caption_of", "source_of"} for e in links)
    assert "机柜集群" not in json.dumps(links, ensure_ascii=False)
