"""Content isolation and geometry at the PPTX -> reusable layout -> HTML boundary."""
from io import BytesIO
import json
from pathlib import Path
import re
import sys

from lxml import html
from PIL import Image
from pptx import Presentation
from pptx.util import Pt
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from element_inventory import inventory_pptx
from layout_relations import infer_relations
from template_fill import compile_layout, measurement_page, render, slots, validate


@pytest.mark.parametrize("intent", ["cover","section","metrics"])
def test_layout_intent_reaches_visual_critic(intent):
    layout={"background":"#FFFFFF","intent":intent,"nodes":[],"relations":[]}
    doc=html.fromstring(render(layout,"a","page",{},{}))
    assert doc.xpath("//body/@data-slide-kind")==[intent]
    assert doc.xpath("//meta[@name='ppt-intent']/@content")==[intent]


def figure_layout(image_x=540, ambiguous=False):
    deck = Presentation()
    deck.slide_width, deck.slide_height = 1280 * 9525, 720 * 9525
    page = deck.slides.add_slide(deck.slide_layouts[6])

    def text(x, y, w, h, copy, pt):
        shape = page.shapes.add_textbox(x * 9525, y * 9525, w * 9525, h * 9525)
        shape.name = "PRIVATE-SHAPE"
        para = shape.text_frame.paragraphs[0]
        r = para.add_run()
        r.text = copy
        r.font.name = "Arial"
        r.font.size = Pt(pt)

    text(60, 45, 1160, 60, "PRIVATE-TITLE", 32)
    text(60 if image_x > 100 else 800, 350, 420, 105, "PRIVATE-NOTES", 16)
    stream = BytesIO()
    Image.new("RGB", (340, 86), "blue").save(stream, "PNG")
    pic = page.shapes.add_picture(stream, image_x * 9525, 330 * 9525, 680 * 9525, 172 * 9525)
    pic.name = "PRIVATE-PIC"
    text(image_x, 514, 680, 25, "PRIVATE-NOTE" if ambiguous else "图 1 PRIVATE-CAPTION", 12.75)
    if not ambiguous:
        text(image_x, 543, 680, 22, "资料来源：PRIVATE-CREDIT", 10.5)
    buf = BytesIO()
    deck.save(buf)
    inventory = inventory_pptx(buf)
    slide = inventory["slides"][0]
    slide["relations"] = infer_relations(slide, inventory["canvas"])
    if ambiguous:
        assert any(r["kind"] == "caption_of" and r["ambiguous"] and r["follow"] is None
                   for r in slide["relations"])
    return compile_layout(slide, inventory["canvas"])


def replacements(layout):
    data = {"title": "New <subject>", "source": "Source B", "caption": "Fig 2", "image": "p02"}
    return {s["slot"]: data.get(s["role"], "New copy") for s in slots(layout)}


def box(node):
    style = node.attrib["style"]
    return [float(re.search(rf"{key}:(-?[\d.]+)px", style).group(1))
            for key in ("left", "top", "width", "height")]


@pytest.mark.parametrize("image_x", [60, 540])
def test_only_labeled_figure_and_credit_follow_the_new_image(image_x):
    layout = figure_layout(image_x)
    assert layout["intent"] == "evidence_media"
    fields = replacements(layout)
    saved = json.dumps(layout, ensure_ascii=False, sort_keys=True)
    before = render(layout, "test", "p02", fields, {})
    shifted = render(layout, "test", "p02", fields, {}, image_shift=(0, 16))
    assert saved == json.dumps(layout, ensure_ascii=False, sort_keys=True)
    assert "New &lt;subject&gt;" in shifted
    for token in ("PRIVATE", "ppt/media/", "base64", "image1.png"):
        assert token not in saved + before + shifted
    for doc, dy in [(before, 0), (shifted, 16)]:
        root = html.fromstring(doc)
        img, = root.xpath("//img")
        caption, = root.xpath("//*[@data-ppt-role='caption']")
        credit, = root.xpath("//*[@data-ppt-role='source']")
        assert img.get("data-asset-slot") == "p02" and img.get("src") is None
        assert box(img) == [image_x, 330 + dy, 680, 172]
        assert box(caption) == [image_x, 514 + dy, 680, 25]
        assert box(credit) == [image_x, 543 + dy, 680, 22]
        assert caption.text_content() == "Fig 2" and credit.text_content() == "Source B"
        assert box(root.xpath("//*[@data-ppt-role='title']")[0])[1] == 45
        assert box(root.xpath("//*[@data-ppt-role='text']")[0])[1] == 350


def test_image_token_must_reference_current_page():
    layout = figure_layout()
    fields = replacements(layout)
    for stale in ("p01", "old.png", "", None):
        with pytest.raises(ValueError, match="image_requires_current_page_asset"):
            render(layout, "test", "p02", {**fields, "image": stale}, {})


def test_unconfirmed_small_type_does_not_follow_a_figure():
    layout = figure_layout(ambiguous=True)
    shifted = render(layout, "test", "p02", replacements(layout), {}, image_shift=(0, -16))
    root = html.fromstring(shifted)
    assert box(root.xpath("//img")[0])[1] == 314
    assert any(box(element)[1] == 514 for element in root.xpath("//*[@data-ppt-role]"))


def test_browser_checks_figure_stack_at_slide_edge():
    pytest.importorskip("playwright.sync_api")
    layout = figure_layout()
    fields = replacements(layout)

    def preview(dy):
        return render(layout, "test", "p02", fields, {}, image_shift=(0, dy), preview=True)

    with measurement_page() as page:
        validate(page, preview(16))
        from template_fill import fit_contents
        updated = {**fields, "caption_01": "First line\nSecond line"}
        result = html.fromstring(fit_contents(page, layout, "test", "p02", updated, {}, (0,16)))
        caption = box(result.xpath("//*[@data-ppt-role='caption']")[0])
        credit = box(result.xpath("//*[@data-ppt-role='source']")[0])
        assert caption[3] > 25 and credit[1] == caption[1] + caption[3] + 4
        assert box(result.xpath("//*[@data-ppt-role='title']")[0])[1] == 45
        assert layout == figure_layout()
        with pytest.raises(ValueError, match="outside_slide"):
            fit_contents(page, layout, "test", "p02", updated, {}, (0,155))
        # The image still fits, but the last line under it no longer does.
        with pytest.raises(ValueError, match="outside_slide"):
            validate(page, preview(165))
