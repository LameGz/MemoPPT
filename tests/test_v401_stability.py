"""Delivery invariants shared by the Hermes HTML and adaptive workflows."""
import hashlib
import json
import sqlite3
from pathlib import Path
import sys

import pytest
from lxml import html
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "v40_plan_demo"
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(SAMPLE))

import hermes_ppt as kit
import outline_plan as plan
import plan_lock
from _ooxml import write_json
from asset_find import verify_assets_manifest
from html_fact_inject import inject_html_dir
from html_to_scene import discover_html_slides
from run_v40_plan_demo import authored_html

FACTS = SAMPLE / "facts.json"
OUTLINE = SAMPLE / "outline.json"
OK = {"passed", "passed_smoke", "passed_unverified"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_id_must_match_original_image_even_when_both_are_registered(tmp_path):
    entries = [dict(id=p.stem, kind="supplied", path=str(p), sha256=digest(p))
               for p in [SAMPLE / "draft.png", SAMPLE / "final.png"]]
    manifest = write_json(tmp_path / "assets.json", {"assets": entries})
    image = dict(kind="image", asset_id="draft", sha256=entries[1]["sha256"])

    def verify():
        scene = write_json(tmp_path / "scene.json", {"slides": [{"elements": [image]}]})
        return verify_assets_manifest(manifest, scene)["status"]

    assert verify() == "failed"
    image["original_sha256"] = entries[0]["sha256"]  # legitimate transcoding
    assert verify() == "passed"
    image["asset_id"] = "unknown"
    assert verify() == "failed"
    image.pop("asset_id")
    assert verify() == "passed"


def test_fact_injection_understands_real_html_attributes(tmp_path):
    src = tmp_path / "page.html"
    src.write_text("""<h1>Results</h1><b data-fact="F1"></b>
        <span data-fact = "F3"><span>86%</span></span>
        <div DATA-FACT=F3 title="a > b">86%</div>
        <svg viewBox="0 0 400 100"></svg>""", encoding="utf-8")
    result = inject_html_dir(src, tmp_path / "work", facts_path=FACTS)
    assert result["status"] == "passed", result
    raw = (tmp_path / "work/html/page.html").read_text(encoding="utf-8")
    values = [e.text_content() for e in html.fromstring(raw).xpath("//*[@data-fact]")]
    assert values == ["86%", "-34%", "-34%"]
    assert 'viewBox="0 0 400 100"' in raw


def test_explicit_missing_facts_cannot_disable_lock(tmp_path):
    src = tmp_path / "page.html"
    src.write_text("<h1>999%</h1>")
    missing = tmp_path / "missing.json"
    assert inject_html_dir(src, tmp_path / "work", facts_path=missing)["status"] in {"failed", "error"}
    assert kit.cmd_prepare(tmp_path, "executive_report", facts_path=missing)["status"] in {"failed", "error"}


def test_order_uses_filename_even_with_numbers_in_page_id(tmp_path):
    names = ["01_topic9.html", "02_topic1.html", "03_summary.html"]
    for name in reversed(names):
        (tmp_path / name).touch()
    assert [f.name for f in discover_html_slides(tmp_path)] == names
    assert [f.name for f in discover_html_slides(tmp_path, r"topic(\d+)")] == [names[1], names[0]]


def test_only_planned_projects_require_approval(tmp_path):
    assert not plan_lock.check(tmp_path, {"slides": []})[0]
    assert plan.run(tmp_path, OUTLINE, FACTS)["status"] == "passed"
    payload = plan.read(tmp_path / "payload.json")
    assert plan_lock.check(tmp_path, payload)[0] == ["plan_approval_required"]
    assert kit.cmd_approve(tmp_path, OUTLINE, FACTS, "waived")["status"] == "passed"
    assert not plan_lock.check(tmp_path, payload)[0]
    assert plan.run(tmp_path, OUTLINE, FACTS)["status"] == "passed"
    assert plan_lock.check(tmp_path, payload)[0]


def test_adaptive_lock_checks_displayed_facts_not_notes_or_supports(tmp_path):
    assert kit.cmd_approve(tmp_path, OUTLINE, FACTS, "user")["status"] == "passed"
    payload = plan.artifacts(plan.read(OUTLINE))[2]
    assert not plan_lock.check(tmp_path, payload)[0]
    slide = payload["slides"][5]
    slide["items"][0]["metric"]["fact"] = "F1"
    slide["notes"] = '{"fact":"F2"}'
    slide["items"][0]["unused"] = {"fact": "F2"}
    assert any("plan_fact_missing" in e and "F2" in e for e in plan_lock.check(tmp_path, payload)[0])


def test_approved_metric_is_visible_on_summary_slide():
    from adaptive_render import BUILTIN_THEMES, _render_slide_html
    slide = plan.artifacts(plan.read(OUTLINE))[2]["slides"][-1]
    markup = _render_slide_html(slide, 7, 7, BUILTIN_THEMES["executive_light"],
                                dict(top=32, bottom=32, left=60, right=60), "normal", "summary",
                                plan.read(FACTS)["facts"], set(), [])
    assert "12天" in html.fromstring(markup).xpath("//body")[0].text_content()


def test_fact_lock_rejects_numbers_borrowed_from_other_pages(tmp_path):
    from deck_lint import lint_scene
    src = tmp_path / "src"
    src.mkdir()
    (src / "01.html").write_text('<span data-fact="F1"></span>')
    (src / "02.html").write_text('<span data-fact="F3"></span>')
    rep = inject_html_dir(src, tmp_path / "work", facts_path=FACTS)
    lock = plan.read(rep["metrics"]["fact_lock"])
    scene = write_json(tmp_path / "scene.json", {"slides": [
        {"page": 1, "source_html": "01.html", "speaker_notes": "86%"},
        {"page": 2, "source_html": "02.html", "speaker_notes": "86%"},
    ]})
    problems = lint_scene(scene, fact_lock=lock)["problems"]
    assert [e["page"] for e in problems if e["code"] == "ungrounded_notes_number"] == [2]


def test_rebuild_uses_current_pages_and_keeps_last_success_on_late_failure(tmp_path, monkeypatch):
    import ppt_gate
    pages = plan.artifacts(plan.read(OUTLINE))[2]["slides"]
    src = tmp_path / "src"
    src.mkdir()
    first, second = src / "01_topic9.html", src / "02_topic1.html"
    first.write_text(authored_html(pages[0]), encoding="utf-8")
    second.write_text(authored_html(pages[1]), encoding="utf-8")
    out = tmp_path / "out.pptx"

    def build():
        return kit.cmd_build(tmp_path, None, out, html_dir=src, facts_path=FACTS, allow_render_skip=True)

    assert build()["status"] in OK
    assert len(Presentation(out).slides) == 2
    second.unlink()
    assert build()["status"] in OK
    assert len(Presentation(out).slides) == 1
    slots = tmp_path / "slot_map.json"
    assert Path(plan.read(slots)["slides"][0]["ref_png"]).is_file()
    saved = [out, slots, tmp_path / "gate_work/audit/manifest.json"]
    before = list(map(digest, saved))
    first.write_text(authored_html(pages[1]), encoding="utf-8")
    monkeypatch.setattr(ppt_gate, "render_pptx", lambda *a, **kw: {"status": "failed", "metrics": {}})
    assert build()["status"] == "failed"
    assert list(map(digest, saved)) == before
    source = Path(plan.read(slots)["slides"][0]["source_html"])
    assert pages[0]["claim"] in source.read_text(encoding="utf-8")
    from export_manifest import verify_manifest
    assert verify_manifest(saved[-1])["status"] == "passed"


def test_draft_respects_manual_changes_across_work_directories(tmp_path):
    payload = write_json(tmp_path / "slides.json", plan.artifacts(plan.read(OUTLINE))[2])
    out = tmp_path / "draft.pptx"
    assert kit.cmd_draft(tmp_path, payload, out, FACTS, True)["status"] == "draft"
    deck = Presentation(out)
    deck.core_properties.title = "Edited by user"
    deck.save(out)
    edited = digest(out)
    result = kit.cmd_draft(tmp_path, payload, out, FACTS, True)
    assert result["status"] == "failed"
    assert digest(out) == edited


def test_template_slots_survive_noncanonical_html(tmp_path):
    from template_store import _extract_slots
    src = tmp_path / "page.html"
    raw = '<span data-fact = "F3"></span><img src = "stale.png" data-asset-slot = p1 alt="a > b">'
    src.write_text(raw, encoding="utf-8")
    assert _extract_slots(raw) == (["F3"], ["p1"])
    image = SAMPLE / "final.png"
    rep = inject_html_dir(src, tmp_path / "work", facts_path=FACTS,
                          resolved_assets={"p1": {"id": "line", "path": str(image)}})
    assert rep["metrics"]["assets_bound"] == 1
    img = html.parse(str(tmp_path / "work/html/page.html")).xpath("//img")[0]
    assert img.get("src") == image.as_uri() and img.get("data-asset-id") == "line"


def test_failed_build_does_not_train_image_ranking(tmp_path):
    from library_db import _open_db
    db = tmp_path / "lib.sqlite"
    _open_db(db).close()
    image = SAMPLE / "final.png"
    choice = {"pick": 1, "sha256": digest(image), "abs_path": str(image)}
    payload = write_json(tmp_path / "payload.json", {"slides": [
        {"page_id": "a", "media": {"candidates": [choice]}},
        {"page_id": "b", "media": {"required": True}},
    ]})
    selections = write_json(tmp_path / "picks.json", {"a": 1})
    for _ in range(2):
        result = kit.cmd_build(tmp_path, payload, tmp_path / "out.pptx",
                               db_path=db, selections_path=selections)
        assert result["status"] == "failed"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM asset_feedback").fetchone()[0] == 0


def test_selection_retries_and_replay_count_one_decision(tmp_path):
    from library_db import record_asset_feedback, rebuild_from_events
    db, events = tmp_path / "lib.sqlite", tmp_path / "events.jsonl"
    for _ in range(2):
        record_asset_feedback(db, events, "a" * 64, "line", decision_id="same")
    row = events.read_text(encoding="utf-8")
    assert len(row.splitlines()) == 1
    events.write_text(row * 2, encoding="utf-8")
    assert rebuild_from_events(db, events)["status"] == "passed"
    record_asset_feedback(db, events, "a" * 64, "line", decision_id="same")
    record_asset_feedback(db, events, "a" * 64, "line", decision_id="different")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT picked_count FROM asset_feedback").fetchone()[0] == 2


def test_mark_final_cli_includes_reviewable_suggestions(monkeypatch, capsys):
    suggestions = dict(proposed_rulings=["one"], proposed_style_updates=["two"],
                       proposed_outline_rulings=["three"], next_actions=["review"],
                       memory_entry_suggestion={"memory_entry": "four"})
    monkeypatch.setattr(kit, "cmd_mark_final", lambda *a, **kw: {"status": "passed", **suggestions})
    monkeypatch.setattr(sys, "argv", ["hermes_ppt", "mark-final", "--generated", "old", "--final",
                                     "new", "--genre", "bp", "--db", "db", "--events", "events"])
    with pytest.raises(SystemExit) as exc:
        kit.main()
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out) == {"status": "passed", **suggestions}
