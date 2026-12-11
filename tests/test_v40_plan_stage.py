import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import outline_plan as plan


def outline():
    return dict(genre="bp", governing_thought="Expand capacity", page_budget=dict(min=5,max=5),
                cover=dict(page_id="intro",claim="Capacity outlook"),
                parts=[dict(part_id="a",part_title="Demand",part_claim="Demand is rising",
                            pages=[dict(page_id="d",intent="metrics",claim="Orders exceed supply",
                                        supports=["F1"],points=[dict(text="Orders",fact="F1")])])],
                closing=dict(page_id="end",intent="summary",claim="Approve expansion",supports=["F1"]))


def test_contract_and_generated_pages():
    doc = outline()
    assert plan.lint(doc, {"F1":1})["status"] == "passed"
    story, queries, payload = plan.artifacts(doc)
    assert [p["page_id"] for p in payload["slides"]] == ["intro","agenda","section-a","d","end"]
    assert "[F1]" in story and queries == []
    assert payload["slides"][1]["items"][0]["tag"] == "3–4"


@pytest.mark.parametrize("field,value", [("page_id","agenda"), ("supports",["bad"]), ("intent","unknown"),
                                         ("claim","a"*32), ("supports",[])])
def test_invalid_page(field,value):
    doc = outline()
    doc["parts"][0]["pages"][0][field] = value
    assert plan.lint(doc, {"F1":1})["status"] == "failed"


def test_gaps_write_search_queries(tmp_path):
    doc = outline()
    doc["closing"]["evidence_gap"] = ["客户签单情况"]
    path = tmp_path/"outline.json"
    path.write_text(json.dumps(doc))
    facts = tmp_path/"facts.json"
    facts.write_text('{"F1":10}')
    assert plan.run(tmp_path,path,facts)["status"] == "needs_evidence"
    assert plan.read(tmp_path/"retrieval_queries.json")[0]["need"] == "客户签单情况"
    assert plan.run(tmp_path,path,facts,allow_gaps=True)["status"] == "passed"


def test_explicit_approval(tmp_path):
    from hermes_ppt import cmd_approve
    path = tmp_path/"outline.json"
    facts = tmp_path/"facts.json"
    facts.write_text('{"F1":10}')
    doc = outline()
    doc["closing"]["evidence_gap"] = ["recheck"]
    path.write_text(json.dumps(doc))
    assert cmd_approve(tmp_path,path,facts,"waived")["status"] == "needs_evidence"
    assert not (tmp_path/"plan_lock.json").exists()
    assert cmd_approve(tmp_path,path,facts,"user",True)["status"] == "passed"
    assert plan.read(tmp_path/"plan_lock.json")["approved_by"] == "user"
    assert plan.read(tmp_path/"events.jsonl")["type"] == "plan_approved"
    doc["closing"]["claim"] = ""
    path.write_text(json.dumps(doc))
    assert cmd_approve(tmp_path,path,facts,"waived",True)["status"] == "failed"


def test_wireframe_source():
    from adaptive_render import BUILTIN_THEMES, _render_slide_html
    html = _render_slide_html(dict(page_id="p",intent="cover",claim="Claim",notes="F1",
                                  media={"subject":"Factory"}),1,1,BUILTIN_THEMES["wireframe"],
                              dict(top=32,bottom=32,left=60,right=60),"normal","cover",{},set(),[])
    assert "策划稿 · 未设计" in html and "配图占位 · Factory" in html
    assert "<svg" not in html and 'data-ppt="notes"' in html


def test_locked_html_and_adaptive(tmp_path):
    from hermes_ppt import cmd_approve
    from plan_lock import check
    doc = outline()
    src, facts = tmp_path/"outline.json", tmp_path/"facts.json"
    src.write_text(json.dumps(doc))
    facts.write_text('{"F1":10}')
    payload = plan.artifacts(doc)[2]
    assert check(tmp_path,payload)[1][0]["code"] == "no_plan_lock"
    cmd_approve(tmp_path,src,facts,"user")
    for i,s in enumerate(payload["slides"]):
        (tmp_path/f"{i}.html").write_text(f'<meta name="ppt-page-id" content="{s["page_id"]}"><h1>{s["claim"]}</h1><span data-fact="F1"></span>',encoding="utf-8")
    assert check(tmp_path,payload,tmp_path)[0] == []
    assert check(tmp_path,payload,tmp_path)[1][0]["code"] == "plan_fact_unplanned"
    last = tmp_path/"4.html"
    last.write_text('<meta name="ppt-page-id" content="end"><h1>Approve expansions</h1>')
    assert check(tmp_path,payload,tmp_path)[0] == ["plan_fact_missing: end F1"]
    assert "plan_claim_drift: end" in check(tmp_path,payload,tmp_path,True)[0]
    payload["slides"].reverse()
    assert "plan_page_order" in check(tmp_path,payload)[0]
    src.write_text(json.dumps(doc, indent=2))
    assert check(tmp_path,payload)[0] == ["plan_lock_stale"]


def test_outline_learning_is_separate_and_replayable(tmp_path):
    from judgment_store import record_judgment, recall_judgments
    from library_db import record_outline_outcome,rebuild_from_events
    from deck_diff import outline_signals
    import sqlite3
    ledger = tmp_path/"records"
    record_judgment(ledger,"bp","deck_outline","Lead with the capacity decision")
    assert not recall_judgments(ledger,"bp")["approved_rules"]
    assert recall_judgments(ledger,"bp","deck_outline")["approved_rules"]
    signals = outline_signals({"changes":[{"kind":"slide_deleted","page":1}]},
                              [{"page_id":"d","intent":"metrics","part_id":"A"}])
    assert signals[0]["part_id"] == "A"
    db,events = tmp_path/"db",tmp_path/"events"
    record_outline_outcome(db,events,dict(generated_sha256="g",finalized_sha256="f",signals=signals))
    rebuilt = tmp_path/"rebuilt"
    assert rebuild_from_events(rebuilt,events)["status"] == "passed"
    with sqlite3.connect(rebuilt) as conn:
        assert json.loads(conn.execute("SELECT signals FROM outline_outcomes").fetchone()[0]) == signals


def test_roundtrip_draft_edits(tmp_path):
    from plan_sync import update
    from pptx import Presentation
    from pptx.util import Inches
    doc = outline()
    path = tmp_path/"outline.json"
    path.write_text(json.dumps(doc))
    lock = tmp_path/"plan_lock.json"
    lock.write_text("{}")
    prs = Presentation()
    for s in plan.expand(doc):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(0,0, Inches(8), Inches(1)).text = s["claim"]
        slide.shapes.add_textbox(0, Inches(1), Inches(8), Inches(1)).text = "Revenue 23"
        slide.notes_slide.notes_text_frame.text = json.dumps({"page_id":s["page_id"]})
    a,b = tmp_path/"draft.pptx",tmp_path/"edited.pptx"
    prs.save(a)
    prs.slides[3].shapes[0].text = "Capacity must expand"
    prs.slides[3].shapes[1].text = "Revenue 30"
    prs.save(b)
    assert not update(tmp_path,a,b,path)["metrics"]["applied"]
    result = update(tmp_path,a,b,path,True)
    assert result["warnings"][0]["kind"] == "fact_conflict"
    assert plan.read(path)["parts"][0]["pages"][0]["claim"] == "Capacity must expand"
    assert plan.read(lock)["invalidated"]
