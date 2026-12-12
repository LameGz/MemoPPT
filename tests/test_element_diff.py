from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from element_diff import compare_slides
from element_inventory import inventory_pptx


def test_demo_edits_only_unit_font_size():
    deck = inventory_pptx(ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx", [2])
    old = deck["slides"][0]
    new = deepcopy(old)
    target = next(n for n in new["nodes"] if n["name"] == "s02/spec-strip/kpi-8")
    assert target["runs"][1]["text"] == "ms" and target["runs"][1]["pt"] == 9.75
    target["runs"][1]["pt"] = 11
    result = compare_slides(old, new)
    assert not result["layout_changed"]
    change, = result["changes"]
    assert change["id"] == target["id"]
    assert (change["kind"], change["run_index"], change["from_pt"], change["to_pt"]) == (
        "run_font_size_changed", 1, 9.75, 11)


def test_nested_move_collapses_but_independent_edit_survives():
    old = {"nodes": [
        dict(kind="text", id="a", parent="b", box=[4, 5, 20, 20]),
        dict(kind="group", id="b", parent="c", box=[3, 4, 40, 40]),
        dict(kind="group", id="c", parent=None, box=[1, 1, 60, 60]),
        dict(kind="shape", id="d", parent=None, box=[1, 80, 60, 40]),
    ]}
    new = deepcopy(old)
    for node in new["nodes"][:3]:
        node["box"][1] += 16
    change, = compare_slides(old, new)["changes"]
    assert (change["id"], change["kind"], change["dy"]) == ("c", "group_moved", 16)
    new["nodes"][0]["box"][1] -= 2
    result = compare_slides(old, new)
    assert result["layout_changed"]
    assert {c["id"]: c["dy"] for c in result["changes"]} == {"c": 16, "a": -2}


def test_page_reorder_content_only_diff_does_not_copy_prior_text():
    def slide(page, word):
        return dict(page=page, nodes=[dict(id=f"p{page}:7", source_id="7", name="private-key", kind="text",
                                          box=[1, 2, 3, 4], text=word, runs=[dict(text=word, pt=9)])])
    old = slide(1, "secret-1")
    new = slide(4, "secret-2")
    result = compare_slides(old, new)
    assert not result["layout_changed"]
    change, = result["changes"]
    assert change["run_index"] == 0 and change["category"] == "content"
    assert not any(token in json.dumps(result) for token in ["private-key", "secret"])
    assert compare_slides(old, old)["changes"] == []
    assert compare_slides(old, {"nodes": []})["layout_changed"]
