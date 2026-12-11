import json
import sys
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from deck_diff import diff_decks
from hermes_ppt import cmd_mark_final, cmd_prepare
from library_db import rebuild_from_events
from template_store import recall_templates, save_template


@pytest.fixture
def deck(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for index, text in enumerate(["Audit findings", "First observation", "Second observation"]):
        shape = slide.shapes.add_textbox(Inches(1), Inches(index + 1), Inches(6), Inches(1))
        shape.text = text
    path = tmp_path / "original.pptx"
    prs.save(path)
    return path


@pytest.mark.parametrize("edit", ["identical", "one typo", "two typos", "style", "delete"])
def test_layout_verdict(deck, edit):
    final = deck
    if edit != "identical":
        prs = Presentation(str(deck))
        shapes = prs.slides[0].shapes
        if "typo" in edit:
            for i in range(1, 3 if edit == "two typos" else 2):
                shapes[i].text += "x"
        elif edit == "delete":
            element = shapes[1]._element
            element.getparent().remove(element)
        else:
            for shape in shapes:
                run = shape.text_frame.paragraphs[0].runs[0]
                run.font.name = "Arial"
                run.font.color.rgb = RGBColor(12, 34, 56)
                shape.fill.solid()
                shape.fill.fore_color.rgb = RGBColor(65, 43, 21)
        final = deck.with_name("final.pptx")
        prs.save(final)
    report = diff_decks(deck, final)
    assert report["page_verdicts"][0]["verdict"] == ("edited" if edit == "delete" else "kept")
    if edit == "style":
        assert {c["kind"] for c in report["changes"] if c["category"] == "style"} >= {"font_family_changed", "fill_changed", "text_color_changed"}


def test_identical_decision_and_single_credit(deck, tmp_path):
    db, events = tmp_path / "library.sqlite", tmp_path / "events.jsonl"
    html = tmp_path / "source.html"
    html.write_text("<body><article><p>First</p></article></body>", encoding="utf-8")
    tid = save_template(db, events, html, "bp", "metrics", skip_critic=True)["metrics"]["tpl_id"]
    slot_map = tmp_path / "slot_map.json"
    slot_map.write_text(json.dumps({"slides": [{"page_num": 1, "template_id": tid}]}), encoding="utf-8")
    for accepted, expected in [(False, 1), (True, 2)]:
        result = cmd_mark_final(deck, deck, "bp", db, events, slot_map_path=slot_map, accepted_as_is=accepted)
        assert result["status"] == "passed"
        assert recall_templates(db, "bp")["templates"][0]["kept_count"] == expected
    html.write_text("<body><article><p>Changed</p></article></body>", encoding="utf-8")
    saved = save_template(db, events, html, "bp", "metrics", skip_critic=True, credited_template_id=tid)
    assert saved["metrics"]["merged_into"] == tid
    assert rebuild_from_events(db, events)["status"] == "passed"
    records = recall_templates(db, "bp")["templates"]
    assert len(records) == 1 and records[0]["kept_count"] == 2


def test_prepare_balances_template_intents(tmp_path):
    db = tmp_path / "library.sqlite"
    html = tmp_path / "slide.html"
    for intent in ["metrics", "evidence_media"]:
        for i in range(3):
            html.write_text(f'<body><div class="layout{i}"><p>copy</p></div></body>', encoding="utf-8")
            save_template(db, None, html, "bp", intent, skip_critic=True)
    records = cmd_prepare(tmp_path / "project", "bp", db)["context"]["self_built_templates"]
    assert sorted(t["intent"] for t in records) == ["evidence_media"] * 2 + ["metrics"] * 2


def test_delete_grouped_child_marks_layout_edited(tmp_path):
    """Deleting a child textbox inside a Track B2 PowerPoint group (p:grpSp) must classify as layout/edited."""
    prs = Presentation()
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    grp = sl.shapes.add_group_shape()
    grp.name = "s01/kpi-card"
    for idx, txt in enumerate(["Revenue", "14.8B", "+26%"]):
        tb = grp.shapes.add_textbox(Inches(1), Inches(1 + idx * 0.6), Inches(3), Inches(0.5))
        tb.text = txt
    src = tmp_path / "grp_orig.pptx"
    prs.save(src)

    prs2 = Presentation(str(src))
    g2 = prs2.slides[0].shapes[0]
    child_el = g2.shapes[2]._element
    child_el.getparent().remove(child_el)
    fin = tmp_path / "grp_del.pptx"
    prs2.save(fin)

    rep = diff_decks(src, fin)
    assert rep["page_verdicts"][0]["verdict"] == "edited"
    assert "shape_deleted" in rep["page_verdicts"][0]["reasons"]
