"""Real OOXML edits and independent-delivery votes."""
from copy import deepcopy
import json
from pathlib import Path
import sys

from PIL import Image
from pptx import Presentation
from pptx.util import Pt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import edit_events as ee
import layout_feedback
from preference_insights import analyze_edit_events
from scene_to_pptx import build_pptx

SECRET = "SECRET_PRIVATE_73498"


@pytest.fixture
def deck(tmp_path):
    Image.new("RGB", (50, 50), "red").save(tmp_path / "img.png")
    title = dict(id="s01/" + SECRET, kind="text", role="title", text=SECRET + "A"*30,
                 bbox=dict(x=10, y=20, w=900, h=80), text_style=dict(font_size_px=28),
                 block_id="b1", block_kind="text", block_part="title")
    pic = dict(id="photo", kind="image", image_path="img.png", slot_id="slot1",
               block_id="b2", block_kind="image", bbox=dict(x=100, y=120, w=220, h=220))
    scene = dict(slides=[dict(page=i, archetype_id="arc_a", elements=[title, pic],
                              background={"path": "img.png"}) for i in (1, 2)])
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf-8")
    original = tmp_path / "generated.pptx"
    build_pptx(path, original)
    return original, tmp_path / "final.pptx", Presentation(original)


def test_roundtrip(deck, monkeypatch):
    original, final, prs = deck
    mapping = json.loads(original.with_suffix(".edit_map.json").read_text(encoding="utf-8"))
    assert mapping["schema"] == ee.EDIT_MAP_SCHEMA
    assert mapping["pages"][0]["parts"][1]["slot_id"] == "slot1"
    first = ee.read_pptx_anchors(original)[0]
    assert first["page_uid"] == mapping["pages"][0]["page_uid"]
    assert first["shapes"][0]["shape_uid"] == mapping["pages"][0]["parts"][0]["shape_uid"]
    assert first["shapes"][0]["font_px"] == 28
    prs.save(final)
    monkeypatch.setattr(layout_feedback.sqlite3, "connect", lambda *a: pytest.fail("SQLite"))
    result = layout_feedback.record_feedback(None, original, final, emit_only=True)
    assert [e["signal"] for e in result["events"]] == ["adopted"] * 2
    assert result["summary"]["A"] == 2
    assert SECRET not in json.dumps(result)


def test_edits_and_repair(deck):
    original, final, prs = deck
    title, pic = prs.slides[0].shapes
    run = title.text_frame.paragraphs[0].runs[0]
    run.text = SECRET
    run.font.size = Pt(16)
    pic.width = int(pic.width * 1.3)
    prs.save(final)
    result = ee.diff_pptx_edits(original, final)
    assert {e["signal"] for e in result["events"]} == {
        "adopted", "adjusted", "text_shortened", "font_shift", "media_enlarged"}
    assert SECRET not in json.dumps([result, analyze_edit_events(result)])
    mapping = json.loads(original.with_suffix(".edit_map.json").read_text(encoding="utf-8"))
    for part in mapping["pages"][0]["parts"]:
        part["has_fit_warning"] = True
    repaired = ee.diff_pptx_edits(original, final, edit_map=mapping)
    assert repaired["summary"]["repairs"] == 3
    assert not analyze_edit_events(repaired)["rules"]


def test_deletions(deck):
    original, final, prs = deck
    element = prs.slides[0].shapes[1]._element
    element.getparent().remove(element)
    slides = prs.slides._sldIdLst
    prs.part.drop_rel(slides[1].rId)
    slides.remove(slides[1])
    prs.save(final)
    events = ee.diff_pptx_edits(original, final)["events"]
    assert {e["signal"] for e in events} == {"adjusted", "block_deleted", "slide_deleted"}


def test_duplicate_slide(deck):
    original, final, prs = deck
    copy = prs.slides.add_slide(prs.slide_layouts[6])
    copy._element.append(deepcopy(prs.slides[0]._element[-1]))
    prs.save(final)
    result = ee.diff_pptx_edits(original, final)
    assert result["summary"]["D"] == 1
    assert len(result["events"]) == 1


def test_fallback(deck):
    original, final, prs = deck
    slide = prs.slides[0]._element
    slide.remove(slide[-1])
    prs.save(final)
    assert ee.diff_pptx_edits(original, final)["summary"]["B"] == 1


def test_votes():
    rows = [dict(delivery_group_id=str(i), signal="text_shortened", role="title",
                 after=16+i, confidence="A") for i in range(3)]
    single = analyze_edit_events([rows[0]]*3)["rules"][0]
    assert (single["support"], single["status"]) == (1, "hint")
    active = analyze_edit_events(rows)
    assert active["rules"][0]["status"] == "active"
    assert active["proposal_sha256"] == analyze_edit_events(reversed(rows), source="local")["proposal_sha256"]
    for grade in "BCD":
        assert not analyze_edit_events([rows[0] | dict(confidence=grade)])["rules"]
    outcomes = [r | dict(signal="replaced", archetype_id="arc_a", delivery_group_id=str(i))
                for i, r in enumerate(rows * 2)]
    assert analyze_edit_events(outcomes)["rules"][0]["status"] == "banned"
    outcomes[-1]["signal"] = "adopted"
    assert analyze_edit_events(outcomes)["rules"][0]["status"] == "hint"


def test_sqlite_parity(tmp_path):
    import image_store
    rows = [dict(delivery_group_id=str(i), signal="text_shortened", role="title",
                 field="title_chars", before=30, after=16+i, confidence="A") for i in range(3)]
    local = image_store.ingest_edit_events(tmp_path / "votes.db", rows)
    assert local["proposal_sha256"] == analyze_edit_events(rows)["proposal_sha256"]


def test_com_roundtrip_if_available(deck):
    """Exercise the registered COM server, which may be WPS or Microsoft PowerPoint."""
    winreg = pytest.importorskip("winreg")
    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "PowerPoint.Application").Close()
    except FileNotFoundError:
        pytest.skip("PowerPoint.Application COM registration unavailable")
    import subprocess
    original, final, _ = deck
    script = """[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;
    $ErrorActionPreference = 'Stop'
    $app = New-Object -ComObject PowerPoint.Application
    $deck = $app.Presentations.Open((Join-Path $pwd 'generated.pptx'), -1, 0, 0)
    try {
        if ($deck.Slides.Count -ne 2) { throw 'Changed slide count' }
        $deck.SaveCopyAs((Join-Path $pwd 'final.pptx'), 24)
        $deck.Slides.Item(2).Delete()
        $deck.SaveCopyAs((Join-Path $pwd 'deleted.pptx'), 24)
        $deck.Saved = -1
    } finally { $deck.Close() }
    """
    subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                   cwd=original.parent, check=True, timeout=60)
    result = ee.diff_pptx_edits(original, final)
    assert [e["signal"] for e in result["events"]] == ["adopted"] * 2
    assert result["summary"]["trusted_pages"] == 2
    assert ee.read_pptx_anchors(final)[0]["delivery_id"] == ee.read_pptx_anchors(original)[0]["delivery_id"]
    deleted = ee.diff_pptx_edits(original, original.parent / "deleted.pptx")
    assert [e["signal"] for e in deleted["events"]] == ["adopted", "slide_deleted"]
