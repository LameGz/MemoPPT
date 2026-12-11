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
