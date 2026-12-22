"""Real Chromium -> native OOXML -> confirmed page evidence, without COM."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import sys

from pptx import Presentation
from pptx.util import Inches
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import agent_harness
import design_plan_lint as lint
import edit_events
import hermes_ppt
import image_store
import render_pptx
import template_catalog

SECRET = "PRIVATE_SENTINEL"
ARC = "arc_12345678"


def invoke(action, **parameters):
    _, report, code = agent_harness._execute(json.dumps(dict(
        schema="memoppt.agent/1", action=action, parameters=parameters), default=str))
    assert code == 0, report
    return report["metrics"]


def write(path, content):
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_lint_native_and_safe_area(tmp_path):
    plan = dict(deck_style=dict(safe_area_px=dict(top=50, right=60, bottom=30, left=60)), pages=[
        dict(page_id="data", components=["chart", "media", "table", "text"]),
        dict(page_id="flow", components=["flow", "stat", "text", "diagram"])])
    scene = dict(slides=[
        dict(source_html="001__flow.html", elements=[
            dict(kind="diagram", block_kind="flow"),
            dict(kind="card", children=[dict(kind="text", role="kpi", text=SECRET,
                                             bbox=dict(x=70, y=70, w=1170, h=60))])]),
        dict(page_id="data", elements=[dict(kind="text", role="chart", text=SECRET),
                                       dict(kind="shape", role="table"), dict(kind="diagram")])])
    first, second = lint.lint_design_plan(plan, scene)["pages"]
    assert first["verified"] and first["status"] == "adapted" and first["findings"] == ["outside_safe_area"]
    assert second["status"] == "deviated" and not second["verified"]
    assert set(second["findings"]) == {"missing_chart", "missing_table", "missing_media"}
    scene["slides"][1]["elements"].extend([dict(kind="chart"), dict(kind="table"),
                                           dict(kind="picture", src="data:image/png;base64," + SECRET)])
    caps = invoke("capabilities")
    assert lint.SCHEMA in caps["formats"] and "design-plan-lint" in caps["actions"]
    params = dict(plan=write(tmp_path/"plan.json", plan), scene=write(tmp_path/"scene.json", scene))
    result = invoke("design-plan-lint", **params)
    assert result["pages"][1]["status"] == "matched" and result["metrics"]["verified"] == 2
    assert SECRET not in json.dumps(result) and tmp_path.name not in json.dumps(result)
    plan["pages"][0]["allow_ai_generation"] = False
    scene["slides"][1]["elements"][-1]["generated"] = True
    assert not lint.lint_design_plan(plan, scene)["pages"][1]["verified"]


def test_duplicate_and_unknown_selection():
    page = dict(page_id="one", components=["text"], entry_id="builtin:title_only")
    slide = dict(page_id="one", elements=[dict(kind="text")])
    for slides in ([slide, slide], [dict(slide, catalog_entry="file:///" + SECRET)], []):
        result = lint.lint_design_plan(dict(pages=[page]), dict(slides=slides))
        assert not any(r["verified"] for r in result["pages"])
        assert SECRET not in json.dumps(result)


@pytest.fixture
def approval(monkeypatch):
    """Compare exact bytes in memory. No file digests are needed in this test."""
    registry = []

    class ByteIdentity:
        def __init__(self, data=b""):
            self.data = bytes(data)

        def update(self, data):
            self.data += data

        def hexdigest(self):
            for content, token in registry:
                if content == self.data:
                    return token
            token = secrets.token_hex(32)
            registry.append((self.data, token))
            return token

    monkeypatch.setattr(hashlib, "sha256", ByteIdentity)
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)

    def unavailable(*args, **kwargs):
        raise RuntimeError("renderer disabled for test")

    monkeypatch.setattr(render_pptx, "_render_via_powerpoint_com", unavailable)
    monkeypatch.setattr(render_pptx, "_render_via_libreoffice", unavailable)
    return lambda path: ByteIdentity(path.read_bytes()).hexdigest()


def library(db):
    graph = dict(schema="memoppt.blueprint/2", blocks=[
        dict(id="b1", kind="chart", box=[.1,.2,.8,.6], props=dict(count=2, series_count=1)),
        dict(id="b2", kind="text", box=[.1,.05,.8,.1], props=dict(variant="title"))])
    with closing(sqlite3.connect(db)) as con, con:
        image_store.initialize(con)
        con.execute("""INSERT INTO image_archetypes(archetype_id,genre,archetype,origin,geometry_basis,
            spec_json,verification_json,source_digest,compiler_version,active)
            VALUES(?,'executive_report','block_graph','x','x',?,?,'x','v5',1)""",
                    (ARC, json.dumps(graph), json.dumps({"visual_verified": True})))
    return db


def document(slide, chart=None, override=None, revision=""):
    content = ""
    if slide.get("intent") == "summary":
        content = """<p style="top:360px;font-size:34px" data-ppt-role="flow">
        Observe → Compare → Decide</p>"""
    if chart:
        content = f"""<div data-ppt="chart" style="position:absolute;left:140px;top:230px;width:940px;height:340px">
        <script type="application/json">{json.dumps(chart)}</script></div>"""
    meta = f'<meta content="{override}" name="ppt-catalog-entry">' if override else ""
    return f"""<!doctype html><html><head><meta charset="utf-8">
    <meta name="ppt-page-id" content="{slide['page_id']}">{meta}
    <style>body {{margin:0;width:1280px;height:720px;background:linear-gradient(white 30%,#c6e9e6 30% 90%,white 90%);color:#14283c}}
    h1,p {{position:absolute;left:140px;top:95px;font:36px Arial;margin:0}}
    p {{top:160px;font-size:22px}}</style></head><body>
    <h1>{slide['claim']}</h1><p>{SECRET} {revision}</p>{content}
    <svg style="position:absolute;top:595px;left:160px" width="880" height="24" viewBox="0 0 880 24">
    <path stroke="#01776c" stroke-width="5" d="M 0 12 L 880 12"/></svg></body></html>"""


def build(project, html, output, payload=None):
    result = hermes_ppt.cmd_build(project, payload, output, html_dir=html, engine="html",
                                  allow_render_skip=True, no_local_store=True)
    assert result["status"] == "passed_unverified", (result["problems"], result.get("visual_critic", {}).get(
        "problems"), [(k, v["problems"]) for k, v in result.get("gate", {}).get("stages", {}).items()
                       if v["problems"]])
    return result


def feedback(project, db, generated, final, approval):
    return invoke("feedback", library=db, generated=generated, final=final, confirmed=True,
                  accepted_as_is=generated == final, slot_map=project/"slot_map.json", sha256=approval(final))


def test_confirmed_loop(tmp_path, approval):
    pytest.importorskip("playwright.sync_api")
    db = library(tmp_path/"local.sqlite")
    chart = dict(type="column", categories=["North", "South"], series=[dict(name="Output", values=[4, 8])])
    source = [dict(text="Only simulated observations", source="simulation")]
    doc = dict(genre="executive_report", page_budget="5-5", governing_thought="Synthetic data",
               cover=dict(page_id="intro", claim="Production review"),
               parts=[dict(part_id="body", part_title="Measurements", part_claim="Output by region",
                           pages=[dict(page_id="result", intent="chart", claim="South leads the output",
                                       points=source, chart=chart)])],
               closing=dict(page_id="end", intent="summary", claim="Review the process", points=source))
    project = tmp_path/"project"
    html = tmp_path/"html"
    html.mkdir()
    outline = write(tmp_path/"outline.json", doc)
    invoke("prepare", project=project, genre=doc["genre"], pages="5-5", no_local_store=True)
    invoke("plan", project=project, outline=outline)
    payload = project/"payload.json"
    args = dict(project=project, payload=payload, library=db)
    invoke("recommend", **args)
    invoke("approve-plan", project=project, outline=outline, by="user")
    plan = read(project/"design_plan.json")
    planned = plan["pages"][3]
    assert planned["entry_id"] == "archetype:" + ARC
    key = planned["pairing_key"]
    slides = read(payload)["slides"]
    for slide in slides:
        (html/(slide["page_id"]+".html")).write_text(document(slide, slide.get("chart")), encoding="utf-8")
    first = tmp_path/"first.pptx"
    result = build(project, html, first, payload)
    audit = result["design_plan_lint"]
    assert audit["metrics"]["verified"] == 5, audit
    assert "free_svg" in audit["pages"][3]["realized_components"]
    assert any(s.has_chart for s in Presentation(first).slides[3].shapes)
    assert all(p["page_uid"] for p in edit_events.read_pptx_anchors(first))
    removed = Presentation(first)
    chart_node = next(s for s in removed.slides[3].shapes if s.has_chart)._element
    chart_node.getparent().remove(chart_node)
    removed.save(tmp_path/"removed.pptx")
    changed = edit_events.diff_pptx_edits(first, tmp_path/"removed.pptx", track_native=True)
    assert sum(ev["signal"] == "replaced" for ev in changed["events"]) == 1
    slots = read(project/"slot_map.json")
    assert all({"suggested", "selected", "realized"} <= row.keys() and "accepted" not in row
               for row in slots["slides"])
    assert slots["slides"][3]["archetype_id"] == ARC
    assert not image_store.read_pairing_stats(db)
    with closing(sqlite3.connect(db)) as con:
        assert not con.execute("SELECT * FROM image_outcomes").fetchall()
        assert not image_store._has_table(con, "pairing_outcomes")
    parser, _ = hermes_ppt.create_parser()
    unconfirmed = parser.parse_args(["feedback", "--library", str(db), "--slot-map", str(project/"slot_map.json"),
                                     "--generated", str(first), "--final", str(first), "--accepted-as-is",
                                     "--sha256", approval(first)])
    report, code = hermes_ppt.execute(unconfirmed)
    assert code and report["metrics"]["pairing_feedback"]["count"] == 0
    assert not image_store.read_pairing_stats(db)
    metrics = feedback(project, db, first, first, approval)
    assert metrics["pairing_feedback"]["status"] == metrics["archetype_feedback"]["status"] == "recorded"
    assert metrics["pairing_feedback"]["count"] == 5
    assert image_store.read_pairing_stats(db)["summary:flow+text"]["votes"] == 1
    assert all({"status", "count", "reason"} <= metrics[name+"_feedback"].keys()
               for name in ("layout", "module", "archetype", "pairing"))
    assert feedback(project, db, first, first, approval)["pairing_feedback"]["count"] == 0
    invoke("recommend", **args)
    updated = read(project/"design_plan.json")["pages"][3]
    assert updated["pairing_stats"]["adopted"] == 1
    assert updated["score_breakdown"]["pairing"] > planned["score_breakdown"]["pairing"]
    assert not template_catalog.build_catalog(db, no_local_store=True)["pairing_stats"]
    alternative = next(x for x in updated["alternatives"] if x["origin"] == "builtin")
    # Rebuild the same group, then change the actual chart position in the final.
    (html/"result.html").write_text(document(slides[3], chart, alternative["entry_id"], "revised"), encoding="utf-8")
    second = tmp_path/"second.pptx"
    build(project, html, second, payload)
    metadata = read(project/"slot_map.json")["slides"][3]
    assert metadata["selected"]["entry_id"] == alternative["entry_id"] and "archetype_id" not in metadata
    revised = Presentation(second)
    next(s for s in revised.slides[3].shapes if s.has_chart).left += Inches(.4)
    final = tmp_path/"revised.pptx"
    revised.save(final)
    metrics = feedback(project, db, second, final, approval)
    assert metrics["pairing_feedback"]["status"] == "recorded"
    assert any(a["page"] == 4 and a["outcome"] == "adjusted" for a in metrics["accepted"])
    stats = image_store.read_pairing_stats(db, genre=doc["genre"])
    assert stats[key]["votes"] == 1 and stats[key]["adjusted"] == 1
    assert not image_store.read_pairing_stats(db, genre="technical")
    assert template_catalog.build_catalog(db, genre=doc["genre"])["pairing_stats"] == stats
    # An extracted diagram and a heading cannot satisfy a native chart contract.
    (html/"result.html").write_text(document(slides[3]), encoding="utf-8")
    third = tmp_path/"third.pptx"
    degraded = build(project, html, third, payload)
    assert any(w.get("code") == "design_plan_missing_chart" for w in degraded["warnings"] if isinstance(w, dict))
    row = read(project/"slot_map.json")["slides"][3]
    assert not row["realized"]["verified"] and "archetype_id" not in row
    metrics = feedback(project, db, third, third, approval)
    assert not any(a["page"] == 4 for a in metrics["accepted"])
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT COUNT(*) FROM pairing_outcomes WHERE page=4").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM image_outcomes").fetchone()[0] == 1
        raw = con.execute("SELECT * FROM pairing_outcomes").fetchall()
    encoded = json.dumps([raw, audit, stats, updated, metrics, row["realized"]])
    for private in (SECRET, "base64", tmp_path.name, "South leads", "file://"):
        assert private not in encoded
    isolated = invoke("feedback", generated=first, final=first, no_local_store=True)
    assert isolated["pairing_feedback"]["status"] == "skipped"


def test_independent_groups_and_privacy(tmp_path):
    db = tmp_path/"groups.sqlite"
    assert not image_store.read_pairing_stats(db) and not db.exists()
    key = "chart:chart+text"
    slots = dict(genre="technical", slides=[dict(
        page_num=1, selected=dict(entry_id="builtin:chart_readout", selection="reuse", template_category="chart"),
        realized=dict(verified=True, pairing_key=key, status="matched", components=["chart", "text"]))])
    events = dict(delivery_pages={"p": 1}, events=[dict(page_uid="p", signal="adopted", confidence="A")])
    with pytest.raises(ValueError):
        image_store.record_pairing_outcomes(db, slots, events, confirmed=False)
    for i, group in enumerate(("group1", "group1", "group2")):
        slots["delivery_group_id"] = group
        events["delivery_sha"] = f"d{i}"
        image_store.record_pairing_outcomes(db, slots, events, confirmed=True)
    assert image_store.read_pairing_stats(db)[key]["adopted"] == 2
    slots["slides"][0]["realized"]["pairing_key"] = "file:///" + SECRET
    events["delivery_sha"] = "d4"
    assert not image_store.record_pairing_outcomes(db, slots, events, confirmed=True)
    assert SECRET.encode() not in db.read_bytes()


def test_legacy_html(tmp_path, approval):
    pytest.importorskip("playwright.sync_api")
    html = tmp_path/"html"
    html.mkdir()
    (html/"old.html").write_text(document(dict(page_id="old", claim="Legacy example")), encoding="utf-8")
    generated = tmp_path/"old.pptx"
    assert "design_plan_lint" not in build(tmp_path, html, generated)
    assert "realized" not in read(tmp_path/"slot_map.json")["slides"][0]
    db = library(tmp_path/"db.sqlite")
    assert feedback(tmp_path, db, generated, generated, approval)["pairing_feedback"]["status"] == "skipped"
    assert not image_store.read_pairing_stats(db)
