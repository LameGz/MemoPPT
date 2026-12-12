"""The public architecture page is too complex as a whole, but has a useful KPI band."""
import io
import json
from pathlib import Path
import sys

import pytest
from PIL import Image
from pptx import Presentation
from pptx.util import Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from inspect_source import inspect_deck
from template_fill import compile_layout


ARCH = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
TABLE = ROOT / "samples/v35_showcase/deck_executive_q3.pptx"


def parts(slide):
    assert "designs" in slide, "inspection should identify composable design evidence"
    return {part["kind"]: part for part in slide["designs"]}


def test_recover_independent_band_on_rejected_page():
    deck = inspect_deck(ARCH.read_bytes(), [2])
    slide, = deck["slides"]
    with pytest.raises(ValueError, match="complex_media"):
        compile_layout(slide, deck["canvas"])
    designs = parts(slide)
    metrics = designs["metrics"]
    assert metrics["rules"]["count"] == 3
    assert metrics["rules"]["axis"] == "row"
    assert metrics["rules"]["value_pt"] == 21
    assert metrics["rules"]["unit_pt"] == 9.75
    assert metrics["rules"]["label_pt"] == 9 and metrics["rules"]["note_pt"] == 8.25
    assert metrics["rules"]["label_position"] == "above"
    assert metrics["evidence"]["columns"] == 3
    assert metrics["evidence"]["baseline_spread_px"] < 1
    assert designs["takeaway"]["rules"]["accent"] == "left"
    assert "figure" not in designs
    for design in designs.values():
        assert design["why"] and design["use_when"] and design["avoid_when"]
        assert design["pattern_id"].startswith("pat_")
    saved = json.dumps(slide["designs"], ensure_ascii=False)
    for token in ("NEBULA", "6.4", "机柜集群实测", "384", "ppt/media", "spec-strip", "image3.png"):
        assert token not in saved


def test_table_is_not_a_reason_to_drop_a_good_number_row():
    slide = inspect_deck(TABLE.read_bytes(), [2])["slides"][0]
    metrics = parts(slide)["metrics"]
    assert metrics["rules"]["count"] == 4
    assert metrics["rules"]["axis"] == "row"
    assert metrics["rules"]["value_pt"] == 28.5
    assert metrics["pattern_id"] != parts(inspect_deck(ARCH.read_bytes(),[2])["slides"][0])["metrics"]["pattern_id"]


def test_never_promote_screenshots_or_an_isolated_bare_number():
    for s in inspect_deck((ROOT/"samples/sample_track_a.pptx").read_bytes())["slides"]:
        assert parts(s) == {}
    deck, page = blank()
    text(page, 50, 120, 180, 70, "2025", 40)
    assert not parts(review(deck))


def blank():
    deck = Presentation()
    deck.slide_width, deck.slide_height = 1280 * 9525, 720 * 9525
    page = deck.slides.add_slide(deck.slide_layouts[6])
    return deck, page


def text(page, x, y, w, h, value, size):
    tb = page.shapes.add_textbox(x*9525, y*9525, w*9525, h*9525)
    tb.name = "PRIVATE-BOX"
    p = tb.text_frame.paragraphs[0]
    r = p.add_run()
    r.text = value
    r.font.size = Pt(size)
    return tb


def review(deck):
    b = io.BytesIO()
    deck.save(b)
    return inspect_deck(b.getvalue())["slides"][0]


def test_captions_are_explicit_and_content_independent():
    deck, page = blank()
    src = io.BytesIO()
    Image.new("RGB", (160, 90), "red").save(src,"PNG")
    page.shapes.add_picture(src, 60*9525, 150*9525, 640*9525, 360*9525)
    label = text(page, 60, 522, 640, 24, "图 1 这张具体的照片", 13)
    credit = text(page, 60, 552, 640, 20, "来源：客户 A", 10)
    figure = parts(review(deck))["figure"]
    rule = figure["rules"]
    assert rule["caption_gap"] == 12 and rule["credit_gap"] == 6
    assert rule["caption_pt"] == 13 and rule["credit_pt"] == 10
    assert rule["aspect"] == pytest.approx(16/9, abs=.002)
    assert "客户" not in json.dumps(figure, ensure_ascii=False)
    credit.text_frame.paragraphs[0].runs[0].text = "来源：其余渠道"
    assert parts(review(deck))["figure"]["pattern_id"] == figure["pattern_id"]
    label.text_frame.paragraphs[0].runs[0].text = "无法可靠归属的小字"
    assert "figure" not in parts(review(deck))


def test_equal_width_short_comparison_columns_have_measured_hierarchy():
    deck, page = blank()
    for left in (80, 680):
        group = page.shapes.add_group_shape()
        text(group, left, 160, 510, 35, "一项选择", 21)
        text(group, left, 208, 510, 110, "选择说明与取舍", 13)
    comparison = parts(review(deck))["comparison"]
    assert comparison["rules"]["count"] == 2
    assert comparison["rules"]["heading_pt"] == 21
    assert comparison["rules"]["body_pt"] == 13
    assert comparison["rules"]["gap"] == 13
    assert comparison["rules"]["gutter"] == 90
