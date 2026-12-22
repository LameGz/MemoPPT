"""Focused tests for the optional lesson path, using fictional line yields."""
import json
import sys
from pathlib import Path

from lxml import html
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import agent_harness
import outline_plan as plan
from html_fact_inject import inject_html_dir
from plan_sync import _training_order
import training_plan
import visual_media

SAMPLE = ROOT / "samples" / "training"


@pytest.fixture
def lesson():
    return plan.read(SAMPLE / "outline.json"), plan.read(SAMPLE / "facts.json")


def test_training_harness(tmp_path):
    def run(action, **params):
        _, report, code = agent_harness._execute(json.dumps(
            {"schema": "memoppt.agent/1", "action": action, "parameters": params}))
        assert code == 0, report
        return report

    args = run("capabilities")["metrics"]["actions"]["prepare"]["properties"]
    assert args["training"]["type"] == "boolean"
    prep = run("prepare", genre="technical", project=str(tmp_path), pages="8-8", training=True,
               no_local_store=True, facts=str(SAMPLE/"facts.json"))["metrics"]
    ctx = plan.read(prep["prepare_file"])
    assert prep["training_method"] == ctx["training_method"]
    assert ctx["outline_schema"]["training"]["audience"]
    assert "contrast" in ctx["training_method"]["roles"]
    metrics = run("plan", project=str(tmp_path), outline=str(SAMPLE/"outline.json"))["metrics"]
    assert metrics["slides"] == 8
    assert (tmp_path / "plan_pending.json").is_file()
    dom = html.fromstring(Path(metrics["rehearsal"]).read_text(encoding="utf-8"))
    assert len(dom.xpath("//section")) == 8
    assert "87% → 73%" in dom.xpath("//section[2]/table")[0].text_content()
    assert "85%" in dom.xpath("//section[last()]/details")[0].text_content()
    assert "85%" not in " ".join(dom.xpath("//section[last()]//text()[not(ancestor::details)]"))


def test_method_applies_across_genres_and_does_not_mutate(lesson):
    doc, facts = lesson
    doc["genre"] = "commercial"
    original = json.dumps(doc)
    assert plan.lint(doc, facts)["status"] == "passed"
    story, _, pack = plan.artifacts(doc)
    assert len(pack["slides"]) == 8
    assert "教学目标" in story and "回到开场" in story
    assert "agenda" not in {s["page_id"] for s in pack["slides"]}
    for i, sl in enumerate(pack["slides"][:-1]):
        next_sl = pack["slides"][i+1]
        assert next_sl.get("teach", {}).get("ask", next_sl["claim"]) in sl["notes"]
    end = pack["slides"][-1]
    assert "参考答案" in end.pop("notes")
    assert "85%" not in json.dumps(end, ensure_ascii=False)
    assert json.dumps(doc) == original


@pytest.mark.parametrize("where,key", [
    ("training", "audience"), ("training", "objective"), ("training", "misconception"),
    ("training", "debrief"), ("closing", "answer"), ("contrast", "fixed"),
    ("contrast", "change"), ("mechanism", "limit"), ("observe", "focus"),
    ("observe", "ask"), ("action", "explain"),
])
def test_missing_step(lesson, where, key):
    doc, facts = lesson
    if where in doc:
        del doc[where][key]
    else:
        cue = next(s["teach"] for s in plan.expand(doc) if s.get("teach", {}).get("role") == where)
        del cue[key]
    rep = plan.lint(doc, facts)
    assert rep["status"] == "failed" and key in str(rep["problems"])


def test_prepared_mode_cannot_be_silently_lost(lesson):
    doc, facts = lesson
    del doc["training"]
    assert "training outline required" in str(plan.lint(doc, facts, require_training=True)["problems"])


def test_bad_evidence_and_visible_answer(lesson):
    doc, facts = lesson
    page = doc["parts"][0]["pages"][1]
    page["media"] = {"subject": "示意图", "visual": {"role": "technical_illustration"}}
    assert "original media" in str(plan.lint(doc, facts)["problems"])
    page["media"] = {"subject": "原始显微图", "source": "generated"}
    assert "cannot generate" in str(plan.lint(doc, facts)["problems"])
    del page["media"]
    doc["closing"]["subtitle"] = doc["closing"]["answer"]
    assert "answer visible" in str(plan.lint(doc, facts)["problems"])


def test_reference_inference_and_gaps(lesson, tmp_path):
    doc, facts = lesson
    p = doc["parts"][0]["pages"][1]
    p["media"] = {"subject": "原始显微图", "required": False, "fit": "cover"}
    assert plan.lint(doc, facts)["status"] == "passed"
    guarded = plan.artifacts(doc)[2]["slides"][2]["media"]
    assert guarded["required"] and guarded["fit"] == "contain"
    route = visual_media.route(guarded, "any", 1.3)
    assert route["requires_reference"]
    assert route["source_order"] == ["supplied", "library"]
    assert not route["allow_svg_redraw"] and not route["allow_ai_generation"]
    for f in facts.values():
        del f["source"]
    assert "evidence requires" in str(plan.lint(doc, facts)["problems"])
    p["evidence_gap"] = ["待核对原始记录"]
    path = tmp_path/"outline.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    f = tmp_path/"facts.json"
    f.write_text(json.dumps(facts), encoding="utf-8")
    assert plan.run(tmp_path, path, f)["status"] == "needs_evidence"
    assert not (tmp_path/"payload.json").exists()
    assert plan.read(tmp_path/"retrieval_queries.json")[0]["need"] == "待核对原始记录"


def test_rehearsal_escapes_input(lesson):
    doc, facts = lesson
    doc["training"]["audience"] = "<script>alert(1)</script>"
    pack = plan.artifacts(doc)[2]
    assert "&lt;script&gt;alert(1)" in training_plan.rehearsal(pack, facts)


def test_hidden_teaching_notes_match_page_not_filename(tmp_path):
    folder = tmp_path/"in"
    folder.mkdir()
    original = ('<meta name="ppt-page-id" content="exercise"/><body>'
                '<main data-ppt-slide="1"><h1>试一试</h1>'
                '<aside data-ppt="notes">手写备注</aside></main></body>')
    (folder/"b.html").write_text(original, encoding="utf-8")
    result = inject_html_dir(folder, tmp_path/"out", instructor_notes={"exercise":"老师 <check> & 复核"})
    assert result["status"] == "passed"
    dom = html.fromstring((Path(result["metrics"]["html_dir"])/"b.html").read_text(encoding="utf-8"))
    assert dom.xpath("//main/aside[@hidden]")[0].text_content() == "老师 <check> & 复核"
    assert dom.xpath("//main/aside[last()]")[0].text_content() == "手写备注"
    assert inject_html_dir(folder, tmp_path/"bad", instructor_notes={"wrong":"oo"})["status"] == "failed"


def test_order_after_edits_preserves_implicit_chapters(lesson):
    doc, _ = lesson
    pages = {p["page_id"]: p for part in doc["parts"] for p in part["pages"]}
    parts, problems = _training_order(doc, ["case","counts","report","check","transfer"], pages)
    assert not problems
    assert [s["page_id"] for s in parts[0]["pages"]] == ["counts", "report"]
    assert _training_order(doc, ["case","counts","check","report","transfer"], pages)[1]
    assert _training_order(doc, ["case", "counts"], pages)[1]


def test_training_layout_and_chart_do_not_publish_key(lesson):
    from adaptive_render import BUILTIN_THEMES, _render_slide_html
    doc, facts = lesson
    slides = plan.artifacts(doc)[2]["slides"]
    for n, slide in enumerate(slides, 1):
        errors = []
        markup = _render_slide_html(slide, n, len(slides), BUILTIN_THEMES["executive_light"],
                                    dict(top=44, bottom=44, left=52, right=52), "normal",
                                    slide["intent"], facts, set(), errors, facts_supplied=True)
        assert not errors
        dom = html.fromstring(markup)
        assert dom.xpath('//*[@data-ppt-role="title"]')[0].text_content() == slide["claim"]
        assert "参考答案" not in dom.xpath("//main")[0].text_content()
        if slide["training_stage"] == "contrast":
            chart = json.loads(dom.xpath('//script[@type="application/json"]')[0].text)
            assert chart["series"][0]["values"] == [87, 97, 73]
        if slide["training_stage"] == "transfer":
            assert "85%" not in dom.xpath("//main")[0].text_content()
            assert "85%" in dom.xpath('//aside[@data-ppt="notes"]')[0].text_content()


def test_training_example_uses_consistent_denominators(lesson):
    _, facts = lesson
    counts = [(81, 90, 6, 10), (10, 10, 63, 90)]
    totals = [(good_a+good_b)*100/(all_a+all_b) for good_a,all_a,good_b,all_b in counts]
    assert totals == [facts["original"]["value"], facts["actual"]["value"]]
    assert 90*(10/10) + 10*(63/90) == facts["fixed"]["value"]
    assert 50*(10/10) + 50*(63/90) == 85
