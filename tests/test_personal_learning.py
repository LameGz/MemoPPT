"""End-to-end checks for the portable Skill. Never use the user's real library."""
import hashlib
import json
import sys
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Pt, Inches

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import hermes_ppt
import personal_library as library


def cli(monkeypatch, capsys, *args, code=0):
    monkeypatch.setattr(sys, "argv", ["hermes_ppt.py", *map(str, args)])
    with pytest.raises(SystemExit) as result:
        hermes_ppt.main()
    capture = capsys.readouterr()
    assert result.value.code == code, capture.out + capture.err
    return json.loads(capture.out)


@pytest.fixture
def deck(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOME", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "profile"))
    prs = Presentation()
    prs.slide_width = Inches(13 + 1/3)
    prs.slide_height = Inches(7.5)
    for number in [1, 2]:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        for top, parts in [(0.8, [("PRIVATE " + str(number), 32)]),
                           (2.2, [("782.94", 42), ("ms", 18)]),
                           (3.5, [("内部客户", 16)])]:
            box = slide.shapes.add_textbox(Inches(1), Inches(top), Inches(9), Inches(1))
            box.name = "PRIVATE-SHAPE"
            para = box.text_frame.paragraphs[0]
            for text, size in parts:
                run = para.add_run()
                run.text = text
                run.font.name = "Arial"
                run.font.size = Pt(size)
                run.font.bold = True
    path = tmp_path / "PRIVATE-FILE.pptx"
    prs.save(path)
    return path


def test_consent_and_inspection(deck, tmp_path, monkeypatch, capsys):
    run = lambda *args, **kw: cli(monkeypatch, capsys, *args, **kw)
    assert run("status")["metrics"]["layouts"] == 0
    review = tmp_path / "review.json"
    info = run("inspect", deck, "--pages", "2", "-o", review)["metrics"]
    assert info["sha256"] == hashlib.sha256(deck.read_bytes()).hexdigest()
    assert "PRIVATE 2" in review.read_text(encoding="utf8")
    assert "PRIVATE 1" not in review.read_text(encoding="utf8")
    args = ["learn", deck, "--genre", "bp", "--pages", "2", "--sha256", info["sha256"]]
    run(*args, code=2)
    run(*args, "--confirmed", "--pages", "3", code=2)
    run(*args, "--confirmed", "--sha256", "0"*64, code=2)
    assert not (tmp_path / "profile").exists()


def test_existing_sample(tmp_path, monkeypatch, capsys):
    ppt = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
    summary = cli(monkeypatch, capsys, "inspect", ppt, "--pages", "2")["metrics"]
    page = summary["slides"][0]
    assert (page["objects"], page["runs"], page["vectors"]) == (38, 33, 0)


def test_recall_and_bind(deck, tmp_path, monkeypatch, capsys):
    pytest.importorskip("playwright.sync_api")
    if not library.browser_ready():
        pytest.skip("Chromium missing")
    run = lambda *args, **kw: cli(monkeypatch, capsys, *args, **kw)["metrics"]
    digest = run("inspect", deck)["sha256"]
    args = ["learn", deck, "--genre", "bp", "--pages", "2", "--sha256", digest, "--confirmed"]
    assert run(*args)["added"] == 1
    assert run(*args)["duplicates"] == 1
    assert run(*args, "--pages", "1")["duplicates"] == 1
    assert run("status")["layouts"] == 1
    raw = library.library_path().read_bytes()
    for term in ["PRIVATE", "782.94", "内部客户", '"ms"', "ppt/media", str(tmp_path)]:
        assert term.encode() not in raw
    project = tmp_path / "fresh"
    run("prepare", "--project", project, "--genre", "bp")
    layout, = json.loads((project/"prepare.json").read_text(encoding="utf8"))["personal_layouts"]
    assert layout["intent"] == "metrics"
    assert layout["slots"][1]["points"] == [42, 18]
    fields = {slot["slot"]: v for slot, v in zip(layout["slots"], ["Response <B>", {"fact":"F1"}, "Latency"])}
    bindings = tmp_path/"bindings.json"
    facts = tmp_path/"facts.json"
    facts.write_text(json.dumps({"F1": {"value":8.5, "unit":"s"}}))
    def bind(code=0):
        bindings.write_text(json.dumps({"page_id":"p02","intent":"metrics","slots":fields}))
        return run("fill", "--project",project, "--bindings",bindings, "--facts",facts, code=code)
    fields["title"] = "X" * 1000
    bind(code=2)
    assert not (project/"html/p02.html").exists()
    fields["title"] = "Response <B>"
    assert bind()["layout_id"] == layout["layout_id"]
    html = (project/"html/p02.html").read_text(encoding="utf8")
    assert "PRIVATE" not in html and "Response &lt;B&gt;" in html
    assert 'data-fact="F1"' in html
    assert library.check_fills(project, project/"html", {}, facts)["p02.html"]["page_id"] == "p02"
    facts.write_text("{}")
    with pytest.raises(ValueError, match="facts_changed"):
        library.check_fills(project, project/"html", {}, facts)
    (project/"html/p02.html").write_text(html + "<!-- changed -->", encoding="utf8")
    assert library.check_fills(project, project/"html", {}, facts) == {}
    info = ["layout","--id",layout["layout_id"]]
    assert [s["page"] for s in run(*info)["sources"]] == [1,2]
    run(*info, "--retire", code=2)
    assert run(*info)["active"]
    assert not run(*info, "--retire", "--confirmed")["active"]
    assert not library.recall("bp")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path/"other"))
    assert run("status")["layouts"] == 0
    run("prepare", "--project", tmp_path/"other-task", "--genre", "bp")
    assert json.loads((tmp_path/"other-task"/"prepare.json").read_text(encoding="utf-8"))["personal_layouts"] == []
    assert not (tmp_path/"other").exists()


def test_separate_unit_uses_same_fact(deck):
    from inspect_source import inspect_deck
    from template_fill import compile_layout, render
    from html_fact_inject import _SlotParser
    doc = inspect_deck(deck.read_bytes(), [1])
    page = doc["slides"][0]
    value, unit = page["nodes"][1:3]
    value.update(text="102", box=[100, 200, 180, 80], runs=value["runs"][:1])
    value["runs"][0]["text"] = value["text"]
    unit.update(text="ms", box=[284, 240, 70, 40])
    unit["runs"][0]["text"] = "ms"
    from layout_relations import infer_relations
    page["relations"] = infer_relations(page, doc["canvas"])
    layout = compile_layout(page, doc["canvas"])
    fields = {"title": "New", "value_01":{"fact":"F3"}, "unit_01":{"fact":"F3"}}
    facts = {"F3":{"value": 15, "unit":"kg"}}
    source = render(layout, "layout", "p02", fields, facts)
    filled = _SlotParser(source, "test", facts, {}, set(), []).inject(source)
    assert ">15<" in filled and ">kg<" in filled and "15kg" not in filled
    with pytest.raises(ValueError, match="unit_fact_mismatch"):
        render(layout, "layout", "p02", {**fields,"unit_01":{"fact":"F4"}}, facts)


def test_disabled_or_unavailable_profile(deck, monkeypatch, capsys):
    monkeypatch.delenv("HERMES_HOME")
    assert library.library_path() is None
    digest = hashlib.sha256(deck.read_bytes()).hexdigest()
    error = cli(monkeypatch, capsys, "learn", deck, "--pages","all","--genre","bp",
                "--confirmed","--sha256",digest,code=2)
    assert "profile_required" in error["problems"]
