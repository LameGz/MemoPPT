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
    assert "比例 4:3" in html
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
    title = tmp_path/"0.html"
    title.write_text(title.read_text(encoding="utf-8").replace("Capacity outlook","Capacity， outlook！"),encoding="utf-8")
    assert check(tmp_path,payload,tmp_path,True)[0] == []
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


def test_bundled_demo_contract_and_com_receipt():
    import importlib.util
    folder = Path(__file__).resolve().parents[1]/"samples"/"v40_plan_demo"
    spec = importlib.util.spec_from_file_location("v40_demo",folder/"run_v40_plan_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    doc = plan.read(folder/"outline.json")
    assert plan.lint(doc,plan.read(folder/"facts.json")["facts"])["status"] == "passed"
    slides = plan.artifacts(doc)[2]["slides"]
    for page in slides:
        assert f'content="{page["page_id"]}"' in demo.authored_html(page)
    for kind,receipt in plan.read(folder/"metrics.json").items():
        assert receipt["slides"] == len(slides)
        assert receipt["renderer"] == "powerpoint_com" and receipt["visual_verified"]
        assert receipt["avg_global_ssim"] >= .88
        assert (folder/f"{kind}.png").read_bytes().startswith(b"\x89PNG")


def test_chart_fact_and_nested_title(tmp_path):
    from plan_lock import html_page
    source = tmp_path/"page.html"
    source.write_text('<meta content="p" name="ppt-page-id"><h1>Volume <em>grew</em></h1>'
                      '<div data-ppt="chart"><script type="application/json">'
                      '{"series":[{"values":[{"fact":"orders"}]}]}</script></div>')
    assert html_page(source) == {"page_id":"p","claim":"Volume grew","supports":{"orders"}}


def test_cli_project_facts_and_gap_exit(tmp_path):
    import subprocess
    doc = outline()
    doc["closing"]["evidence_gap"] = ["verify renewal"]
    path = tmp_path/"outline.json"
    path.write_text(json.dumps(doc))
    (tmp_path/"facts.json").write_text('{"F1":10}')
    result = subprocess.run([sys.executable, str(Path(plan.__file__).with_name("hermes_ppt.py")), "plan",
                             "--project", str(tmp_path), "--outline", str(path)],capture_output=True)
    assert result.returncode == 6
    assert json.loads(result.stdout)["metrics"]["retrieval_queries"] == 1
    assert not (tmp_path/"plan_lock.json").exists()


def test_sync_reorders_survivors_and_deletes_only_removed_page(tmp_path):
    from plan_sync import update
    from pptx import Presentation
    from pptx.util import Inches
    doc = outline()
    pages = doc["parts"][0]["pages"]
    pages.extend([dict(pages[0],page_id="e",claim="Review delivery"),
                  dict(pages[0],page_id="f",claim="Review hiring")])
    doc["page_budget"] = dict(min=5,max=8)
    outline_file = tmp_path/"outline.json"
    outline_file.write_text(json.dumps(doc))
    deck = Presentation()
    for item in plan.expand(doc):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0,0,Inches(6),Inches(1)).text = item["claim"]
        slide.notes_slide.notes_text_frame.text = json.dumps({"page_id":item["page_id"]})
    draft, edited = tmp_path/"draft.pptx",tmp_path/"edited.pptx"
    deck.save(draft)
    order = deck.slides._sldIdLst
    order.remove(order[4])
    order.insert(3,order[4])
    deck.save(edited)
    result = update(tmp_path,draft,edited,outline_file,True)
    assert result["status"] == "passed" and result["metrics"]["applied"]
    assert [p["page_id"] for p in plan.read(outline_file)["parts"][0]["pages"]] == ["f","d"]
    changes = plan.read(tmp_path/"outline.patch.json")["changes"]
    assert [c["page_id"] for c in changes if c["kind"] == "slide_deleted"] == ["e"]


def test_outline_move_records_destination_chapter():
    from deck_diff import outline_signals
    slides = [{"page_id":"sa","intent":"section","part_id":"A"},
              {"page_id":"p","intent":"metrics","part_id":"A"},
              {"page_id":"sb","intent":"section","part_id":"B"}]
    diff = {"alignment":{1:1,2:3,3:2},"changes":[dict(kind="slide_moved",from_page=2,to_page=3)]}
    signal = outline_signals(diff,slides)[0]
    assert (signal["part_id"],signal["to_part_id"],signal["move_scope"]) == ("A","B","跨章")


def test_plan_lock_ignores_non_dict_json_scripts(tmp_path):
    from plan_lock import html_page
    source = tmp_path / "page.html"
    source.write_text(
        '<meta name="ppt-page-id" content="p1"><h1>Valid claim</h1>'
        '<script type="application/json">[1, 2, 3]</script>'
        '<span data-fact="F1"></span>',
        encoding="utf-8",
    )
    assert html_page(source) == {"page_id": "p1", "claim": "Valid claim", "supports": {"F1"}}


def test_plan_sync_writes_lf_only_outline(tmp_path):
    from plan_sync import update
    from pptx import Presentation
    from pptx.util import Inches
    doc = outline()
    path = tmp_path / "outline.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    deck = Presentation()
    for item in plan.expand(doc):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = item["claim"]
        slide.notes_slide.notes_text_frame.text = json.dumps({"page_id": item["page_id"]})
    draft, edited = tmp_path / "draft.pptx", tmp_path / "edited.pptx"
    deck.save(draft)
    deck.slides[3].shapes[0].text = "Orders outpace factory capacity"
    deck.save(edited)
    res = update(tmp_path, draft, edited, path, apply=True)
    assert res["status"] == "passed" and res["metrics"]["applied"]
    raw = path.read_bytes()
    assert b"\r\n" not in raw and raw.endswith(b"\n")


def test_bare_topic_titles_warn_topic_title_not_claim():
    doc = outline()
    doc["parts"][0]["pages"][0]["claim"] = "背景"
    rep = plan.lint(doc, {"F1": 1})
    assert rep["status"] == "passed"
    assert any("topic_title_not_claim" in w for w in rep["warnings"])


def test_draft_with_media_aspect_and_numbered_source_passes_gate(tmp_path):
    from hermes_ppt import cmd_draft
    doc = outline()
    doc["parts"][0]["pages"][0]["media"] = {"subject": "试点流程看板", "aspect": "4:3", "required": False}
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"facts": {"F1": {"value": 86, "unit": "%", "source": "运营台账 第14页"}}}, ensure_ascii=False), encoding="utf-8")
    out_file = tmp_path / "outline.json"
    out_file.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert plan.run(tmp_path, out_file, facts)["status"] == "passed"
    rep = cmd_draft(tmp_path, tmp_path / "payload.json", tmp_path / "draft.pptx", facts, allow_render_skip=True)
    assert rep["status"] == "draft"
    assert rep["gate"]["stages"]["deck_lint"]["status"] == "passed"
