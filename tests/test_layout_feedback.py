"""A temporary personal library gets outcome counts only, never source content."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from layout_feedback import record_feedback


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def delivery(tmp_path):
    db = tmp_path / "test.sqlite"
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript("""
        CREATE TABLE personal_layouts(layout_id TEXT PRIMARY KEY, genre TEXT, intent TEXT, layout TEXT, active INTEGER);
        CREATE TABLE personal_outcomes(delivery TEXT, page INTEGER, layout_id TEXT, outcome TEXT,
                                       PRIMARY KEY(delivery, page));
        INSERT INTO personal_layouts(layout_id,active) VALUES('L1',1), ('L2',1), ('retired',0);
        """)
    generated = tmp_path / "private-source.pptx"
    final = tmp_path / "private-revision.pptx"
    slots = tmp_path / "slot_map.json"
    deck = Presentation()
    for i in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        for j in range(3):
            box = slide.shapes.add_textbox(Inches(1), Inches(1 + j), Inches(4), Inches(1))
            box.name = f"private-name-{i}-{j}"
            box.text = f"private-content-{i}-{j}"
    deck.save(generated)
    slots.write_text(json.dumps(dict(output_sha256=digest(generated), slides=[
        dict(page_num=i, template_id=f"L{i}", lineage="filled") for i in [1, 2]
    ])), encoding="utf8")
    deck.slides[0].shapes[0].text = "private-changed"
    deck.slides[1].shapes[0].left += Inches(.25)
    deck.save(final)
    return db, generated, final, slots


def test_private_idempotent_outcomes_with_page_reordering(delivery):
    db, generated, final, _ = delivery
    deck = Presentation(final)
    order = deck.slides._sldIdLst
    order.insert(0, order[-1])
    deck.save(final)
    first = record_feedback(*delivery, digest(final), confirmed=True)
    assert first["recorded"] == 2 and first["adopted"] == first["replaced"] == 1
    second = record_feedback(*delivery, digest(final), confirmed=True)
    assert second["duplicates"] == 2 and not second["recorded"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT * FROM personal_outcomes ORDER BY page").fetchall() == [
            (digest(generated), 1, "L1", "adopted"), (digest(generated), 2, "L2", "replaced")]
    assert b"private-" not in db.read_bytes()
    assert str(db.parent).encode() not in db.read_bytes()


def test_requires_confirmation_and_matching_digests(delivery):
    db, generated, final, slot_map = delivery
    with pytest.raises(ValueError):
        record_feedback(*delivery, digest(final), confirmed=False)
    with pytest.raises(ValueError):
        record_feedback(*delivery, digest(generated), confirmed=True)
    with pytest.raises(ValueError):
        record_feedback(db, final, generated, slot_map, digest(generated), confirmed=True)
    with pytest.raises(ValueError):
        record_feedback(db, generated, generated, slot_map, digest(generated), confirmed=True)
    assert record_feedback(db, generated, generated, slot_map, digest(generated),
                           confirmed=True, accepted_as_is=True)["adopted"] == 2


def test_missing_input_does_not_disclose_paths(delivery):
    db, generated, final, slot_map = delivery
    with pytest.raises(ValueError, match="^feedback input unavailable$"):
        record_feedback(db, generated, final.with_name("private-missing.pptx"), slot_map,
                        digest(final), confirmed=True)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM personal_outcomes").fetchone() == (0,)


def test_duplicate_source_page_is_not_inferred_from_order(delivery):
    db, generated, final, slot_map = delivery
    slots = json.loads(slot_map.read_text(encoding="utf8"))
    slots["slides"][1]["page_num"] = 1
    outcome = record_feedback(db, generated, final, slots, digest(final), confirmed=True)
    assert outcome["skipped"] == 2 and not outcome["recorded"]


@pytest.mark.parametrize("lineage,layout_id", [("inferred", "L1"), ("declared", "L1"),
                                             ("filled", "unknown"), ("filled", "retired")])
def test_only_known_active_fills_and_confident_matches(delivery, lineage, layout_id):
    db, generated, final, slot_map = delivery
    slots = json.loads(slot_map.read_text(encoding="utf8"))
    slots["slides"][0].update(lineage=lineage, template_id=layout_id)
    deck = Presentation(final)
    for shape in deck.slides[1].shapes:
        shape.name = "unrelated shape"
    deck.save(final)
    outcome = record_feedback(db, generated, final, slots, digest(final), confirmed=True)
    assert not outcome["recorded"] and outcome["skipped"] == 2
