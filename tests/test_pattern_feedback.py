"""Attribution must survive page reordering and remain local to an edited module."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

import pytest
from pptx import Presentation
from pptx.util import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from adaptive_render import derive_theme_and_safe_area
from design_patterns import definition
from element_inventory import inventory_pptx
from inspect_source import inspect_deck
from layout_feedback import record_feedback
from pattern_render import assemble
import pattern_store

ROOT = Path(__file__).resolve().parents[1]

SOURCE = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
PICTURE = ROOT / "samples/showcase_svg/renders/soc_floorplan.png"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def delivery(tmp_path):
    db = tmp_path / "layouts.sqlite"
    approved = inspect_deck(SOURCE.read_bytes(), [2])["slides"][0]["designs"]
    figure = definition(
        "figure", dict(caption_pt=13, caption_gap=12, credit_pt=10, credit_gap=6, aspect=1.6, align="left")
    )
    patterns = [definition(d["kind"], d["rules"]) for d in approved]
    patterns.insert(1, figure)
    with sqlite3.connect(db) as conn:
        pattern_store.initialize(conn)
        for design in patterns:
            pattern_store.put(conn, design, "a" * 64, 2, "bp", "pptx")
    # A definition-only library may have no legacy tables.
    request = {
        "page_id": "p01",
        "title": "Secret headline",
        "intent": "metrics",
        "modules": [
            {"kind": "metrics", "items": [{"fact": "F1", "label": "private", "note": "old"}] * 3},
            {"kind": "figure", "caption": "Hidden name", "credit": "Old company"},
            {"kind": "takeaway", "text": "Private conclusion"},
        ],
    }
    token = "a2" * 12
    layout, fields, parts = assemble(
        *derive_theme_and_safe_area("executive_dark"),
        request,
        patterns,
        {"F1": {"value": 71, "unit": "%"}},
        token,
    )
    deck = Presentation()
    deck.slide_width, deck.slide_height = 1280 * 9525, 720 * 9525
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    for n in layout["nodes"]:
        box = [round(x * 9525) for x in n["box"]]
        if n["kind"] == "shape":
            obj = slide.shapes.add_shape(1, *box)
        elif n["kind"] == "picture":
            obj = slide.shapes.add_picture(str(PICTURE), *box)
        else:
            obj = slide.shapes.add_textbox(*box)
            for index, style in enumerate(n["runs"]):
                run = obj.text_frame.paragraphs[0].add_run()
                run.text = ["71", "%"][index] if n["role"] == "value" else fields[n["slot"]]
                run.font.size = Pt(style["pt"])
        obj.name = "s01/" + n["name"]
    deck.slides.add_slide(deck.slide_layouts[6])
    generated = tmp_path / "generated.pptx"
    deck.save(generated)
    row = dict(page_id="p01", page_num=1, template_id="mix_" + token, lineage="composed", modules=parts)
    return db, generated, tmp_path / "edited.pptx", dict(output_sha256=digest(generated), slides=[row])


def object_of(deck, suffix):
    return next(o for o in deck.slides[0].shapes if o.name.endswith("_" + suffix))


def kinds(result):
    return {x["kind"]: x["outcome"] for x in result["modules"]}


def test_caption_only_after_page_reorder_and_replay(delivery, commands, tmp_path):
    db, gen, final, slots = delivery
    deck = Presentation(gen)
    object_of(deck, "caption").text_frame.paragraphs[0].runs[0].font.size = Pt(15)
    order = deck.slides._sldIdLst
    order.insert(0, order[-1])
    deck.save(final)
    result = record_feedback(*delivery, digest(final), True)
    assert kinds(result) == {"metrics": "adopted", "figure": "adjusted", "takeaway": "adopted"}
    assert result["recorded"] == 3 and result["adjusted"] == 1 and result["adopted"] == 2
    changes = [c for r in result["modules"] for c in r["changes"]]
    assert changes == [dict(field="caption_pt", before=13, after=15)]
    repeated = record_feedback(*delivery, digest(final), True)
    assert repeated["duplicates"] == 3 and not repeated["recorded"]
    other = tmp_path / "other"
    commands("prepare", "--project", other, "--genre", "bp", "--library", db)
    prepared = json.loads((other / "prepare.json").read_bytes())
    cards = {c["kind"]: c for c in prepared["personal_patterns"]}
    assert cards["figure"]["adjusted"] == 1 and cards["metrics"]["adopted"] == 1
    assert cards["figure"]["rules"]["caption_pt"] == 13
    for token in (b"Secret", b"Hidden name", b"Old company", b"generated.pptx", b"s01/mp_"):
        assert token not in db.read_bytes()


@pytest.mark.parametrize("mode", ["fact", "unit", "remove", "move", "credit", "aside"])
def test_modifications_have_local_effects(delivery, mode):
    db, gen, final, slots = delivery
    deck = Presentation(gen)
    if mode == "fact":
        object_of(deck, "value0").text_frame.paragraphs[0].runs[0].text = "90"
    elif mode == "unit":
        object_of(deck, "value0").text_frame.paragraphs[0].runs[1].font.size = Pt(11)
    elif mode == "remove":
        objects = slots["slides"][0]["modules"][0]["objects"]
        for obj in list(deck.slides[0].shapes):
            if obj.name.split("/")[1] in objects:
                obj._element.getparent().remove(obj._element)
    elif mode == "move":
        object_of(deck, "caption").top += 4 * 9525
        object_of(deck, "credit").top += 4 * 9525
    elif mode == "credit":
        object_of(deck, "credit").text_frame.paragraphs[0].runs[0].font.size = Pt(9)
    else:
        object_of(deck, "title").left += 9525 * 12
    deck.save(final)
    result = record_feedback(*delivery, digest(final), True)
    expected = {"metrics": "adopted", "figure": "adopted", "takeaway": "adopted"}
    if mode == "remove":
        expected["metrics"] = "replaced"
    elif mode in ("move", "credit"):
        expected["figure"] = "adjusted"
    elif mode == "unit":
        expected["metrics"] = "adjusted"
    assert kinds(result) == expected
    changes = [c for r in result["modules"] for c in r["changes"]]
    if mode in ("fact", "aside"):
        assert not changes
    if mode == "unit":
        assert changes == [dict(field="unit_pt", before=13, after=11)]
    if mode == "move":
        assert changes == [dict(field="caption_gap", before=12, after=16)]


def test_verify_exported_names_before_attribution(delivery):
    from pattern_feedback import verified_parts

    db, gen, _, slots = delivery
    row = slots["slides"][0]
    slide = inventory_pptx(gen)["slides"][0]
    assert verified_parts(row, slide) == row["modules"]
    broken = deepcopy(slide)
    broken["nodes"][2]["name"] = "other"
    assert not verified_parts(row, broken)
    for key in ("template_id", "modules"):
        bad = deepcopy(row)
        if key == "template_id":
            bad[key] = "mix_" + "b" * 24
        else:
            bad[key][0]["pattern_id"] = "pat_" + "f" * 64
        assert not verified_parts(bad, slide)


@pytest.mark.parametrize("mode", ["marker", "unrelated", "tamper", "duplicate", "retired", "unchanged"])
def test_no_guessed_feedback(delivery, mode):
    db, gen, final, slots = delivery
    deck = Presentation(gen)
    row = slots["slides"][0]
    if mode == "marker":
        row["lineage"] = "declared"
    elif mode == "unrelated":
        for obj in deck.slides[0].shapes:
            obj.name = "Other"
    elif mode == "tamper":
        objects = row["modules"][1]["objects"]
        objects[next(k for k in objects if k.endswith("_caption"))] = "value_pt"
    elif mode == "duplicate":
        slots["slides"].append(deepcopy(row))
    elif mode == "retired":
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE design_patterns SET active=0")
    elif mode == "unchanged":
        with pytest.raises(ValueError, match="acceptance"):
            record_feedback(db, gen, gen, slots, digest(gen), True)
        assert record_feedback(db, gen, gen, slots, digest(gen), True, True)["adopted"] == 3
        return
    deck.save(final)
    result = record_feedback(*delivery, digest(final), True, True)
    assert result["recorded"] == 0


def test_refinement_is_explicit_idempotent_and_reversible(delivery, commands, tmp_path):
    db, gen, final, slots = delivery
    deck = Presentation(gen)
    object_of(deck, "caption").text_frame.paragraphs[0].runs[0].font.size = Pt(15)
    deck.save(final)
    feedback = record_feedback(*delivery, digest(final), True)
    assert feedback["delivery"] == digest(gen)
    args = ["refine", "--library", db, "--delivery", digest(gen), "--page", 1, "--module", 1]
    before = digest(db)
    preview = commands(*args)
    assert digest(db) == before and preview["status"] == "preview"
    assert preview["changes"] == [dict(field="caption_pt", before=13, after=15)]
    assert preview["pattern_id"] != preview["parent_id"]
    commands(*args, "--confirmed", code=2)
    commands(*args, "--confirmed", "--sha256", "0" * 64, code=2)
    commands(*args, "--module", 0, code=2)
    assert digest(db) == before
    save = [*args, "--confirmed", "--sha256", preview["proposal_sha256"]]
    assert commands(*save)["status"] == "added"
    assert commands(*save)["status"] == "duplicate"

    def figures():
        return commands("patterns", "--kind", "figure", "--library", db)["patterns"]

    new, old = figures()
    assert old["pattern_id"] == preview["parent_id"] and old["rules"]["caption_pt"] == 13
    assert new["pattern_id"] == preview["pattern_id"] and new["rules"]["caption_pt"] == 15
    assert new["derived_from"] == [old["pattern_id"]] and not new["adopted"]
    project = tmp_path / "new-project"
    commands("prepare", "--project", project, "--genre", "bp", "--library", db)
    binding = project / "bindings.json"
    binding.write_text(
        json.dumps(
            dict(
                page_id="next",
                title="Another chart",
                intent="evidence_media",
                modules=[dict(kind="figure", asset_id="a2", caption="Caption", credit="Provider")],
            )
        ),
        encoding="utf8",
    )
    composed = commands("compose", "--library", db, "--project", project, "--bindings", binding)
    assert composed["modules"][0]["pattern_id"] == new["pattern_id"]
    assert "font-size:15.0pt" in Path(composed["html"]).read_text(encoding="utf8")
    commands("patterns", "--retire", new["pattern_id"], "--confirmed", "--library", db)
    assert [c["pattern_id"] for c in figures()] == [old["pattern_id"]]
    commands(*save, code=2)
