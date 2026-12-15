from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest
from playwright.sync_api import sync_playwright
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_graph
import design_recipe
import element_inventory
import html_to_scene
import pptx_to_block_graph as pptx_graph
import style_dna
from topology_lint import lint_topology


KV = ROOT / "samples/v43_transfer_demo/kv_cache_transfer_native.pptx"
PRIMARY = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
EDITORIAL = ROOT.parent / "blog_series/_v45_real_demo/proj_kv/kv_v45_editorial_native.pptx"


def _graph():
    return block_graph.validate_block_graph({
        "schema": block_graph.SCHEMA_V2, "source_content": "excluded",
        "style": {"tone": "light", "background": "#FFFFFF", "surface": "#F0F0F0",
                  "text": "#101010", "primary": "#003377", "accent": "#B00066", "muted": "#444444",
                  "density": "dense", "boxed_target": 10, "pill_headers": 3, "dark_fill_ratio": .21},
        "blocks": [{"id": f"b{i}", "kind": "stat" if i % 2 else "text",
                    "box": [.02 + .2*(i % 5), .05 + .45*(i // 5), .16, .34],
                    "frame": "hairline", "header": "pill" if i < 3 else "none"} for i in range(10)],
        "relations": [{"from": "b0", "to": "b1", "kind": "leads_to", "route": "straight"}],
    })


def _scene(graph):
    elements = []
    for b in graph["blocks"]:
        x, y, w, h = b["box"]
        elements.append(dict(kind="card", block_id=b["id"], block_kind=b["kind"],
                             bbox=dict(x=x*960, y=y*720, w=w*960, h=h*720)))
    elements.append({"kind": "diagram", "relation": "b0->b1"})
    return {"viewport": {"width": 960, "height": 720}, "slides": [{"elements": elements}]}


def test_extract_dom_metadata_and_legacy_identity():
    markup = """<main data-ppt-slide><section data-ppt="card" style="background:white" {outer}>
        <p>First</p><p {inner}>Second</p></section>
        <div {edge}><svg data-ppt="diagram" width="40" height="20"></svg></div></main>"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(markup.format(outer="", inner="", edge=""))
        legacy = page.evaluate(html_to_scene._EXTRACT_JS)
        page.set_content(markup.format(outer='data-ppt-block-id="b0" data-ppt-block-kind="text"',
                                       inner='data-ppt-block-id="b1" data-ppt-block-kind="stat"',
                                       edge='data-ppt-relation="b0->b1"'))
        tagged = page.evaluate(html_to_scene._EXTRACT_JS)
        browser.close()
    card, diagram = tagged["elements"]
    assert diagram.pop("relation") == "b0->b1"
    for item, bid, kind in [(card, "b0", "text"), (card["children"][0], "b0", "text"),
                            (card["children"][1], "b1", "stat")]:
        assert item.pop("block_id") == bid
        assert item.pop("block_kind") == kind
    assert tagged == legacy
    for key in ("block_id", "block_kind", "relation"):
        assert f'"{key}"' not in json.dumps(legacy)


def test_topology_complete_union_and_exact_missing_ids(tmp_path):
    graph = _graph()
    scene = _scene(graph)
    elements = scene["slides"][0]["elements"]
    elements[0]["bbox"]["w"] = 50
    elements[0]["children"] = [dict(block_id="b0", block_kind="text", bbox=dict(x=70, y=36, w=100, h=30))]
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf-8")
    report = lint_topology(path, graph)
    assert report["status"] == "passed"
    assert report["rendered_blocks"]["b0"]["bbox"]["w"] == pytest.approx(150.8)
    assert all(report[k] == 1 for k in ("block_recall", "kind_recall", "relation_recall", "structural_score"))
    deleted = elements.pop(6)
    report = lint_topology(scene, graph)
    assert report["missing_blocks"] == ["b6"]
    assert report["block_recall"] == .9
    assert report["problems"] == [{"code": "missing_required_block", "block_id": "b6"}]
    elements.append(deleted)
    elements.pop(-2)
    report = lint_topology(scene, graph)
    assert report["status"] == "failed" and report["relation_recall"] == 0
    assert report["missing_relations"] == ["b0->b1"]
    assert report["problems"][0]["code"] == "missing_required_relation"
    assert lint_topology(scene, graph, strict=False)["relation_recall"] == 1
    elements.append({"relation": "b1->b0"})
    assert lint_topology(scene, graph, strict=False)["relation_recall"] == 0


def test_topology_geometry_kinds_and_group_content():
    graph = _graph()
    scene = _scene(graph)
    els = scene["slides"][0]["elements"]
    els[0]["bbox"], els[4]["bbox"] = els[4]["bbox"], els[0]["bbox"]
    els[3]["bbox"]["w"] = 0
    els[2]["block_kind"] = "chart"
    graph["blocks"].append(dict(id="container", kind="group", box=[0, 0, 1, 1]))
    graph["blocks"].append(dict(id="labelled", kind="group", box=[0, 0, 1, 1], header="pill"))
    report = lint_topology(scene, graph)
    assert report["missing_blocks"] == ["b3", "labelled"]
    assert {"zero_block_area", "block_order_reversed", "block_kind_mismatch"} <= {
        p["code"] for p in report["problems"]}
    assert report["kind_recall"] < report["block_recall"]
    assert any(w["code"] == "style_deviation" for w in report["warnings"])


def test_dense_recipe_budget_and_bbox_lint(tmp_path):
    graph = _graph()
    graph["blocks"][2].update(overlay_of="b1", straddle="top", props={"variant": "note"})
    result = design_recipe.build_recipe_from_block_graph(graph, project=tmp_path)
    recipe = result["recipe"]
    assert json.loads(Path(result["recipe_file"]).read_text(encoding="utf-8")) == recipe
    with pytest.raises(ValueError, match="target_recipe_exists"):
        design_recipe.build_recipe_from_block_graph(graph, project=tmp_path)
    assert design_recipe.validate_recipe(recipe)
    assert recipe["connectors"] == graph["relations"]
    assert len(recipe["space_budget"]) == 10
    for entry, b in zip(recipe["space_budget"], graph["blocks"]):
        for key in ("id", "kind", "frame", "header", "overlay_of", "straddle", "props"):
            assert entry[key] == b.get(key)
    assert recipe["space_budget"][0]["box_px"] == [26, 36, 205, 245]
    assert recipe["panel_grammar"]["boxed_max"] == recipe["self_check"]["thresholds"]["boxed_max"] == 14
    assert recipe["panel_grammar"]["t3_max"] >= 3
    assert not {"uniform_rounded_cards", "boxed_every_bullet"}.intersection(recipe["anti_patterns"])
    recipe["self_check"]["thresholds"]["hero_area_min"] = .2
    scene = {"slides": [{"elements": [
        {"kind": "image", "bbox": {"w": 640, "h": 360}}, {"kind": "image", "w": 100, "h": 100},
        {"kind": "shape", "id": "s01/dna_edge", "bbox": {"w": 500, "h": 10}},
        {"kind": "card", "bbox": {"w": 100, "h": 60}}, {"kind": "shape", "w": 20, "h": 20},
    ]}]}
    report = design_recipe.recipe_lint(scene, recipe)
    assert report["warnings"] == []
    assert report["metrics"]["slides"][0] == {"slide": 1, "boxed_count": 2, "max_image_area_pct": .25}
    graph["style"]["density"] = "sparse"
    graph["style"]["boxed_target"] = 1
    dna = {"dna": style_dna.extract_deck_style_dna(PRIMARY), "style_id": "sty_demo"}
    sparse = design_recipe.build_recipe_from_block_graph(graph, style_dna_rec=dna)["recipe"]
    assert "boxed_every_bullet" in sparse["anti_patterns"] and sparse["panel_grammar"]["boxed_max"] < 5
    graph["blocks"][0]["props"]["title"] = "PRIVATE"
    with pytest.raises(ValueError, match="forbidden_block_graph_key"):
        design_recipe.build_recipe_from_block_graph(graph)


@pytest.mark.parametrize("path", [KV, PRIMARY] + ([EDITORIAL] if EDITORIAL.exists() else []))
def test_complex_real_decks(path):
    graphs = pptx_graph.extract_deck_block_graphs(path)
    deck = element_inventory.inventory_pptx(path)
    assert len(graphs) == deck["page_count"]
    for g, slide in zip(graphs, deck["slides"]):
        assert block_graph.validate_block_graph(g) == g
        assert g["origin"] == g["geometry_basis"] == "ooxml_measured"
        assert g["source_content"] == "excluded"
        assert 5 <= len(g["blocks"]) <= 24
        payload = json.dumps(g, ensure_ascii=False)
        assert path.stem not in payload and "ppt/media/" not in payload
        for n in slide["nodes"]:
            if len(n["text"].strip()) >= 6:
                assert n["text"].strip() not in payload
    kinds = [{b["kind"] for b in g["blocks"]} for g in graphs]
    if path == PRIMARY:
        assert {"table", "stat"} <= kinds[0] and "media" in kinds[1] and "chart" in kinds[2]
        assert len(pptx_graph.extract_deck_block_graphs(path, pages=iter([1, 3]))) == 2
    else:
        assert {"media", "stat"} <= kinds[0]
        assert any(b.get("overlay_of") for b in graphs[0]["blocks"])
        assert any(b["frame"] in ("chevron", "hairline", "solid") and b["props"].get("variant") == "note"
                   for b in graphs[0]["blocks"])


def test_native_data_card_connector_and_leak_guard(tmp_path):
    secret = "敏感信息_Secret2579"
    path = tmp_path / f"{secret}.pptx"
    deck = Presentation()
    shapes = deck.slides.add_slide(deck.slide_layouts[6]).shapes
    def rect(kind, x, y, w, h):
        return shapes.add_shape(kind, *map(Inches, [x, y, w, h]))
    pill = rect(MSO_SHAPE.ROUNDED_RECTANGLE, .4, .2, 3, .45)
    pill.text = pill.name = secret
    left = rect(MSO_SHAPE.RECTANGLE, .4, 1.1, 3, 1.4)
    for y in (1.2, 1.8):
        shapes.add_textbox(*map(Inches, [.6, y, 2.4, .4])).text = secret
    right = rect(MSO_SHAPE.RECTANGLE, 6, 1.1, 3, 1.4)
    right.text = secret
    conn = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *map(Inches, [3.4, 1.8, 6, 1.8]))
    conn.begin_connect(left, 3)
    conn.end_connect(right, 1)
    data = ChartData()
    data.categories = [secret, "PRIVATE_CATEGORY"]
    data.add_series(secret, (17, 21))
    shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *map(Inches, [.4, 3, 4, 2.6]), data)
    table = shapes.add_table(2, 3, *map(Inches, [5, 3, 4, 2.6])).table
    table.cell(0, 0).text = secret
    rect(MSO_SHAPE.CHEVRON, .4, 6.4, 9, .6).text = secret
    deck.save(path)
    graph = pptx_graph.extract_slide_block_graph(path)
    assert block_graph.validate_block_graph(graph) == graph
    blocks = graph["blocks"]
    assert len(blocks) == 6 and {"table", "chart"} <= {b["kind"] for b in blocks}
    assert blocks[0]["header"] == "pill" and blocks[-1]["frame"] == "chevron"
    assert [(r["from"], r["to"]) for r in graph["relations"]] == [(blocks[1]["id"], blocks[2]["id"])]
    payload = json.dumps(graph, ensure_ascii=False)
    for token in (secret, "Secret2579", "PRIVATE_CATEGORY", ".pptx", "ppt/charts/", "ppt/media/"):
        assert token not in payload


def test_unattached_arrow_and_bottom_media(tmp_path):
    path = tmp_path / "arrow.pptx"
    deck = Presentation()
    shapes = deck.slides.add_slide(deck.slide_layouts[6]).shapes
    for x in (.5, 6.5):
        shapes.add_textbox(*map(Inches, [x, 2, 3, 1])).text = "PRIVATE_LABEL"
    shapes.add_shape(MSO_SHAPE.LEFT_ARROW, *map(Inches, [3.6, 2.2, 2.8, .6]))
    shapes.add_picture(str(ROOT / "docs/assets/transfer_01_source.png"), *map(Inches, [.5, 6.2, 9, .8]))
    deck.save(path)
    graph = pptx_graph.extract_slide_block_graph(path)
    assert [b["kind"] for b in graph["blocks"]] == ["text", "text", "media"]
    assert graph["relations"] == [{"from": "b02", "to": "b01", "kind": "leads_to",
                                   "route": "straight", "head": "arrow", "required": True}]
    assert "PRIVATE_LABEL" not in json.dumps(graph)
