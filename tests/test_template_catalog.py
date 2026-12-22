"""Phase 1, no real user library or remote services required."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from pptx import Presentation
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import agent_harness
import edit_events
import hermes_ppt
import image_store
import layout_feedback
from layout_signature import layout_signature, LEGACY
import personal_library
import template_catalog as catalog

PRIVATE = "SENTINEL_private"
BAD = "data:image/png;base64,PRIVATE"


def block(kind, box, frame="none", **props):
    if kind in ("title", "prose", "kicker", "note"):
        props["variant"], kind = kind, "text"
    return dict(kind=kind, box=box, frame=frame, props=props, slots={})


def graph(*blocks):
    return dict(schema="memoppt.blueprint/2", blocks=[dict(b, id=f"b{i}") for i, b in enumerate(blocks)])


TITLE = block("title", [.05, .05, .6, .08])


def chart_graph():
    return graph(TITLE, block("chart", [.03, .2, .44, .6], chart_kind="column_grouped", count=5, series_count=2),
                 *(block("prose", [.50, .22+i*.155, .47, .13], "hairline") for i in range(4)))


def test_chart_and_sequence():
    asset = chart_graph()
    asset["relations"] = [dict(kind="explains", **{"from": "b2", "to": "b1"})]
    s = layout_signature(asset)
    assert s["template_category"] == "chart" and s["skeleton"]["ratio"] == [48, 52]
    assert s["skeleton"]["children"][1]["children"][0]["repeat"] == 4
    assert s["relations_explicit"] == [{"kind": "explains", "from": 2, "to": 1}]
    assert {r["kind"] for r in s["relations_inferred"]} == {"left_of", "above"}
    cap = s["capacity"]
    assert cap["slot_count"] == 6 and cap["slots"][2]["chars"] == [11, 19, 26]
    assert cap["charts"][0]["series_count"] == 2 and cap["charts"][0]["categories_range"][0] == 2
    assert all(b["slots"] == {} for b in asset["blocks"])
    seq = layout_signature(graph(TITLE, block("stat", [.07,.195,.4,.135], count=3),
                                 block("prose", [.07,.345,.34,.165], "accent_left"),
                                 block("flow", [.04,.5,.92,.38], count=5),
                                 block("note", [.64,.22,.32,.27], "elevated")))
    assert seq["template_category"] == "sequence" and "metrics" in seq["compatible_categories"]
    assert seq["skeleton"]["children"][0]["type"] == "split"
    assert "指标×3" in seq["skeleton_summary"] and "流程×5" in seq["pairing_summary"]


def test_unannotated_paired_matrix():
    asset = graph(block("kicker", [.05,.03,.2,.02]), TITLE,
                  *(block("kicker", [x,.185,.2,.035]) for x in (.05,.51)),
                  *(block("prose", [x,y,w,.335], frame) for y in (.23,.58)
                    for x,w,frame in ((.05,.19,"solid"),(.24,.255,"elevated"))),
                  *(block("prose", [.51,.23+i*.175,.44,.16], "elevated") for i in range(4)))
    s = layout_signature(asset)
    assert s["capacity"]["slot_count"] == 12
    left, right = s["skeleton"]["children"]
    assert left["type"] == "grid" and left["rows"] == left["cols"] == 2
    assert right["children"][0]["repeat"] == 4
    assert s["capacity"]["slots"][-1]["chars"] == [10,17,24]
    assert not s["relations_explicit"] and "配对矩阵" in s["label"]


def test_section_variants():
    for x in (.53, .56):
        asset = graph(block("title", [.05,.34,.46,.28]), block("media", [x,.06,.42,.92]))
        s = layout_signature(asset)
        assert s["template_category"] == "section" and s["label"] == "章节｜左标题右图"
        assert s["skeleton"]["type"] == "split" and "cover" in s["compatible_categories"]


@pytest.mark.parametrize("name", LEGACY)
def test_legacy(name):
    s = layout_signature(dict(schema="memoppt.blueprint/1", archetype=name,
                              regions=[dict(id="a", role="title", box=[.05,.02,.8,.11]),
                                       dict(id="b", role="metrics", box=[.1,.2,.8,.5])]))
    assert s["template_category"] == LEGACY[name] and s["classification_basis"] == "explicit_hint"
    assert s["capacity"]["slot_count"] == 2


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    db = tmp_path / "library.sqlite"
    asset = chart_graph()
    asset["source_ref"] = {"doc_tag": PRIVATE, "page_num": 9}
    layout = dict(intent="metrics", nodes=[
        dict(id=PRIVATE, kind="text", box=[64,36,640,72], slot=PRIVATE, capacity=18, role="title"),
        dict(id="v", kind="text", box=[64,180,640,360], slot="value", role="value", text=BAD)],
        relations=[{"kind": "metric_note", "from": PRIVATE, "to": "v"}])
    with closing(sqlite3.connect(db)) as con, con:
        image_store.initialize(con)
        personal_library._initialize(con)
        con.execute("""INSERT INTO image_archetypes(archetype_id,genre,archetype,origin,geometry_basis,
                    spec_json,verification_json,source_digest,compiler_version)
                    VALUES('arc_123456789abc','technical','block_graph','x','x',?,'{}','x','v5')""", (json.dumps(asset),))
        con.execute("INSERT INTO personal_layouts VALUES(?, 'academic','metrics',?,1)", (PRIVATE,json.dumps(layout)))
        con.execute("INSERT INTO image_styles(style_id,genre,origin,geometry_basis,tone,palette_json,source_digest) "
                    "VALUES('s','academic','x','x','light','{}','x')")
        con.executescript("""
            CREATE TABLE design_patterns(id,spec,active);
            CREATE TABLE design_origins(id,digest,page,genre);
            CREATE TABLE pptx_style_dna(style_id,genre,dna,active);
            INSERT INTO pptx_style_dna VALUES('a','technical','{}',1);
            CREATE TABLE html_templates(tpl_id,genre,intent,html_path,html,status);
        """)
        for kind, page in (("metrics", 2), ("takeaway", 2), ("figure", 3)):
            spec = dict(kind=kind, rules=dict(count=2, private=BAD))
            con.execute("INSERT INTO design_patterns VALUES(?,?,1)", (kind, json.dumps(spec)))
            con.execute("INSERT INTO design_origins VALUES(?,?,?,'technical')", (kind, PRIVATE,page))
        con.execute("INSERT INTO html_templates VALUES(?,'academic','table',?,?,'active')",
                    (PRIVATE, str(tmp_path), "<p>" + PRIVATE + BAD))
    return db


def test_read_only_aggregation_filters_and_privacy(library, monkeypatch):
    before = library.read_bytes(), library.stat().st_mtime_ns
    real = sqlite3.connect
    calls = []
    def reader(url, **kwargs):
        assert url.endswith("?mode=ro") and kwargs["uri"]
        calls.append(url)
        return real(url, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", reader)
    d = catalog.build_catalog(library)
    assert len(calls) == 1 and d["counts"]["learned_templates"] == 2
    assert d["counts"]["learned_patterns"] == 3 and d["counts"]["learned_styles"] == 2
    d = catalog.build_catalog(library, library, origin="learned")
    assert d["counts"]["learned_templates"] == 3
    layout = next(e for e in d["entries"] if e["asset_type"] == "personal_layout")
    assert layout["wireframe_boxes"][0]["box"] == [.05,.05,.5,.1]
    assert layout["capacity"]["slots"][0]["max_chars"] == 18
    assert layout["relations_explicit"][0]["from"] == 0
    assert all(set(w) == {"box","kind","frame","role_tag"} for w in layout["wireframe_boxes"])
    pats = [e for e in d["entries"] if e["asset_type"] == "pattern"]
    assert sum(bool(p["cooccurrence"]) for p in pats) == 2
    assert next(p for p in pats if p["components"] == ["metrics"])["rules"] == {"count": 2}
    for rendered in (catalog.render_catalog_html(d), json.dumps(d, ensure_ascii=False)):
        for token in (PRIVATE, "base64", "<img", "http://", "https://", "data:image", "html_path", "file://", str(library.parent)):
            assert token not in rendered
    hit = catalog.build_catalog(library, genre="technical", component="chart", training_role="evidence",
                                origin="learned", intent="chart")["entries"]
    assert len(hit) == 1 and hit[0]["source_page"] == 9
    assert catalog.build_catalog(library, entry_id=hit[0]["entry_id"])["entries"] == hit
    assert not catalog.build_catalog(library, origin="learned", genre="academic", component="chart")["entries"]
    assert before == (library.read_bytes(), library.stat().st_mtime_ns)
    missing = library.with_name("missing.db")
    assert not catalog.build_catalog(missing, missing, origin="learned")["entries"] and not missing.exists()


def test_isolation_and_builtin(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("local access")
    monkeypatch.setattr(sqlite3, "connect", fail)
    monkeypatch.setattr(personal_library, "library_path", fail)
    for kw in (dict(no_local_store=True), dict(store="none")):
        recipes = catalog.build_catalog("ignored", "ignored", **kw)["entries"]
        assert 12 <= len(recipes) <= 16 and all(r["origin"] == "builtin" for r in recipes)
        assert {r["id"] for r in hermes_ppt.COMPOSITION_RECIPES} <= {r["recipe_id"] for r in recipes}
        assert {role for r in recipes for role in r["training_roles"]} == catalog.TRAINING.keys()
        assert all(r["capacity"]["slot_count"] == len(r["wireframe_boxes"]) for r in recipes)
        assert all(r["visual_consistency_override"] for r in recipes if r["template_category"] == "compare")
    assert any(r["template_category"] == "table" for r in catalog.build_catalog(store="none",intent="metrics")["entries"])
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(dict(chart_graph(), label=PRIVATE)), encoding="utf-8")
    d = catalog.build_catalog(store="none", snapshot=snap)
    assert d["counts"]["learned_templates"] == 1 and PRIVATE not in json.dumps(d)
    prep = hermes_ppt.cmd_prepare(tmp_path, "technical", no_local_store=True)
    assert prep["context"]["catalog_summary"]["counts"]["builtin_recipes"] == len(recipes)


def test_harness_and_offline_html(tmp_path):
    def invoke(action, **params):
        _, report, code = agent_harness._execute(json.dumps(dict(schema="memoppt.agent/1", action=action, parameters=params)))
        assert code == 0, report
        return report["metrics"]
    caps = invoke("capabilities")
    assert "catalog" in caps["actions"] and catalog.SCHEMA in caps["formats"]
    dest = tmp_path / "gallery.html"
    d = invoke("catalog", no_local_store=True, html=str(dest), training_role="contrast")
    assert d["schema"] == catalog.SCHEMA and d["entries"]
    html = dest.read_text(encoding="utf-8")
    assert "<svg" in html and "<button" in html and str(tmp_path) not in html and "http" not in html
    assert all(e["schema"] == catalog.ENTRY and "contrast" in e["training_roles"] for e in d["entries"])


def test_real_uid_events_survive_reordering(tmp_path):
    deck = Presentation()
    for i in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(100,100,300000,400000).text = PRIVATE
    scene = dict(slides=[dict(archetype_id=f"arc_{i}", elements=[]) for i in range(2)])
    mapping = edit_events.attach_edit_map(deck, scene, requested=True)
    original, final = tmp_path/"original.pptx", tmp_path/"final.pptx"
    deck.save(original)
    order = deck.slides._sldIdLst
    order.insert(0, order[1])
    deck.save(final)
    payload = edit_events.diff_pptx_edits(original, final, edit_map=mapping)
    assert all("page_uid" in e and "page" not in e and "page_num" not in e for e in payload["events"])
    assert PRIVATE not in json.dumps(payload)
    db = tmp_path / "votes.sqlite"
    assert image_store.ingest_edit_events(db, payload)["outcomes_recorded"] == 2
    assert image_store.ingest_edit_events(db, payload)["outcomes_recorded"] == 0
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT page,archetype_id,outcome FROM image_outcomes ORDER BY page").fetchall() == [
            (1,"arc_0","adopted"), (2,"arc_1","adopted")]
    mapping["pages"][0]["slide_index"] = 1
    with pytest.raises(ValueError, match="mismatch"):
        edit_events.diff_pptx_edits(original, final, edit_map=mapping)


def test_verified_slot_map_fallback(library, monkeypatch):
    # A legacy unanchored delivery has only native slide IDs. Use the validated
    # slot map to recover archetype lineage and retain original page numbers.
    deck = Presentation()
    for i in range(2):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(100, 100, 300000, 400000).text = PRIVATE
    original = library.with_suffix(".pptx")
    deck.save(original)
    slots = library.with_suffix(".json")
    slots.write_text(json.dumps(dict(slides=[dict(page_num=2, archetype_id="arc_right")])), encoding="utf-8")
    monkeypatch.setattr(layout_feedback, "record_feedback",
                        lambda *a: dict(delivery="delivery", recorded=0, modules=[]))
    parser, _ = hermes_ppt.create_parser()
    args = parser.parse_args(["feedback", "--library", str(library), "--generated", str(original),
                              "--final", str(original), "--slot-map", str(slots), "--confirmed",
                              "--accepted-as-is", "--sha256", "placeholder"])
    first = personal_library.dispatch(args)["metrics"]
    assert first["archetype_feedback"]["status"] == "recorded"
    assert first["v5_edit_ingest"]["outcomes_recorded"] == 1
    assert personal_library.dispatch(args)["metrics"]["archetype_feedback"]["reason"] == "duplicate_events"
    with closing(sqlite3.connect(library)) as con:
        assert con.execute("SELECT page,archetype_id FROM image_outcomes").fetchall() == [(2, "arc_right")]


def test_no_untrusted_votes(tmp_path):
    db = tmp_path / "votes.db"
    events = [dict(event_id=f"e{i}", signal="adopted", page_uid=uid, confidence=grade,
                   is_repair=repair, archetype_id="arc_a")
              for i, (uid, grade, repair) in enumerate([("missing", "A", False), ("p1", "C", False),
                                                       ("p1", "A", True)])]
    payload = dict(delivery_id="d1", delivery_pages={"p1": 1}, events=events)
    assert image_store.ingest_edit_events(db, payload)["outcomes_recorded"] == 0


def test_feedback_channels_report_failure(library, monkeypatch):
    parser, _ = hermes_ppt.create_parser()
    slots = library.with_suffix(".json")
    slots.write_text('{"slides":[]}', encoding="utf-8")
    args = parser.parse_args(["feedback", "--library", str(library), "--generated", "original.pptx",
                              "--final", "final.pptx", "--slot-map", str(slots), "--confirmed",
                              "--sha256", "placeholder"])
    monkeypatch.setattr(layout_feedback, "record_feedback",
                        lambda *a: dict(delivery="d1", recorded=1, modules=[{}]))
    def fail(*a, **kw):
        raise RuntimeError(PRIVATE)
    monkeypatch.setattr(edit_events, "diff_pptx_edits", fail)
    m = personal_library.dispatch(args)["metrics"]
    assert m["layout_feedback"]["status"] == "skipped"
    assert m["module_feedback"]["status"] == "recorded"
    assert m["archetype_feedback"] == dict(status="failed", count=0, reason="RuntimeError")
    assert PRIVATE not in json.dumps(m)
    monkeypatch.setattr(layout_feedback, "record_feedback", fail)
    report, code = hermes_ppt.execute(args)
    assert code != 0
    assert report["metrics"]["layout_feedback"]["status"] == "failed"
    assert report["metrics"]["module_feedback"]["status"] == "failed"
    assert report["metrics"]["archetype_feedback"]["status"] == "skipped"


def test_prepare_reuses_decoded_graphs(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    db = tmp_path / "profile.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        image_store.initialize(con)
        con.execute("""INSERT INTO image_archetypes(archetype_id,genre,archetype,origin,geometry_basis,
                    spec_json,verification_json,source_digest,compiler_version)
                    VALUES('arc_123456789abc','technical','block_graph','x','x',?,'{}','x','v5')""",
                    (json.dumps(chart_graph()),))
    original = image_store.read_archetypes
    assert "blocks" not in original(db)[0]
    calls = []
    def read(*a, **kw):
        calls.append(1)
        return original(*a, **kw)
    monkeypatch.setattr(image_store, "read_archetypes", read)
    prep = hermes_ppt.cmd_prepare(tmp_path, "technical", library=db)["context"]
    assert len(calls) == 1
    selected = prep["catalog_summary"]["featured"][0]
    assert selected["origin"] == "learned" and selected["template_category"] == "chart"
    assert "blocks" not in prep["personal_image_archetypes"][0]
    assert "wireframe_boxes" not in json.dumps(prep["catalog_summary"])


def test_audit_regressions_cover_title_and_style_grouping(library):
    # Cover with hero title at y=0.15 beside media must not lose its title to top-banner stripping.
    cov = graph(block("title", [.05, .15, .42, .25]), block("media", [.50, .06, .45, .88]))
    s = layout_signature(cov)
    assert s["template_category"] == "section" and s["label"] == "章节｜左标题右图"
    assert s["skeleton"]["type"] == "split"
    # Style entries must not pollute by_category['unknown'] or render under 未分类 in HTML gallery.
    d = catalog.build_catalog(library, origin="learned")
    assert d["counts"]["learned_styles"] == 2
    assert d["counts"]["by_category"].get("unknown", 0) == 0
    html = catalog.render_catalog_html(d)
    assert "个人已学 / 视觉风格" in html and "个人已学 / 未分类" not in html
    # Co-occurrence works when pattern_store-style sources supply (sha256, page) without page_group.
    pats = list(catalog._patterns([
        dict(pattern_id="pat_" + "a"*64, kind="metrics", rules=dict(count=2),
             sources=[dict(sha256="deadbeef", page=2, genre="technical")]),
        dict(pattern_id="pat_" + "b"*64, kind="takeaway", rules=dict(height=40),
             sources=[dict(sha256="deadbeef", page=2, genre="technical")]),
    ]))
    assert all(p["cooccurrence"] and "deadbeef" not in json.dumps(p) for p in pats)
