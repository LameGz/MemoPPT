"""Read-only deck planning and HTML authoring contracts."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"tools"))
import agent_harness
import design_planner as planner
import design_recipe
import image_store
import personal_library

SAMPLE = ROOT/"samples"/"training"
LIBRARY = ROOT.parent/"_bench_4models"/"memoppt_layouts_18pages.sqlite"
SAFE = dict(top=82, right=68, bottom=55, left=83)
SECRET = "SENTINEL_private_data"
CHART = dict(intent="chart", chart=dict(categories=[SECRET]*5, series=[{}, {}]), points=[SECRET]*4)
MEDIA = dict(subject=SECRET, source="data:image/png;base64," + SECRET)


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def read(project):
    return json.loads((project/"design_plan.json").read_text(encoding="utf-8"))


def invoke(action, **params):
    _, report, code = agent_harness._execute(json.dumps(dict(
        schema="memoppt.agent/1", action=action, parameters=params)))
    assert code == 0, report
    return report["metrics"]


def plan(project, slides, **kw):
    payload = write(project/"payload.json", dict(genre="executive_report", slides=[
        dict(s, page_id=f"p{i}", claim=SECRET) for i, s in enumerate(slides)]))
    summary = planner.recommend_deck(project, payload, **kw)
    result = read(project)
    assert summary == dict(schema=planner.SCHEMA, **result["metrics"])
    encoded = json.dumps([result, summary], ensure_ascii=False)
    for token in (SECRET, "base64", "file://", "source_ref", "sha256", project.name, LIBRARY.name):
        assert token not in encoded
    for page in result["pages"]:
        assert page["fallback"] == "custom_html" and len(page["alternatives"]) <= 2
        for item in [page, *page["alternatives"]]:
            if item["selection"] != "synthesize":
                assert item["score"] == pytest.approx(sum(item["score_breakdown"].values()))
    return result


@pytest.fixture
def sample(monkeypatch):
    if not LIBRARY.is_file():
        pytest.skip("optional local 16-page benchmark not installed")
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    before = LIBRARY.read_bytes()
    real = sqlite3.connect

    def readonly(url, **kw):
        assert kw["uri"] and url.endswith("?mode=ro")
        return real(url, **kw)

    monkeypatch.setattr(sqlite3, "connect", readonly)
    yield LIBRARY
    assert LIBRARY.read_bytes() == before


def test_real_business_deck_and_rhythm(tmp_path, sample):
    write(tmp_path/"prepare.json", dict(safe_area_px=SAFE, theme=dict(
        id="template:"+SECRET, bg="#123456", font_major=SECRET)))
    slides = [dict(intent="cover", media=MEDIA), dict(intent="section", media_slots={"a": MEDIA}),
              dict(intent="sequence", items=[SECRET]*5), CHART, CHART, CHART,
              dict(intent="metrics", points=[SECRET]*3)]
    d = plan(tmp_path, slides, library=sample)
    assert d == plan(tmp_path, slides, library=sample)
    style, pages = d["deck_style"], d["pages"]
    assert style["locked"] == ["palette", "type_ladder", "safe_area"]
    assert style["safe_area_px"] == SAFE and style["palette"]["bg"] == "#123456"
    assert style["source"] == "image_styles"
    assert [p["template_category"] for p in pages[:4]] == ["cover", "section", "sequence", "chart"]
    assert all(p["origin"] == "learned" and p["recipe_command"] for p in pages[:4])
    assert {"flow", "stat"} <= set(pages[2]["components"])
    assert pages[3]["capacity_brief"]["charts"][0]["series_count"] == 2
    assert all(p["capacity_brief"]["safe_area_px"] == SAFE for p in pages)
    assert len({p["skeleton_summary"] for p in pages[3:6]}) > 1
    assert pages[4]["alternatives"][0]["score_breakdown"]["rhythm"] < 0
    assert pages[6]["entry_id"] == "builtin:metric_story"
    assert d["metrics"] == dict(slides=7, learned_selected=5, builtin_selected=2, synthesized=0)


@pytest.mark.parametrize("mixed", [False, True])
def test_training_plan_to_recommend(tmp_path, mixed, request):
    args = dict(project=str(tmp_path))
    invoke("prepare", **args, training=True, genre="technical", no_local_store=True,
           facts=str(SAMPLE/"facts.json"), pages="8-8")
    invoke("plan", **args, outline=str(SAMPLE/"outline.json"))
    flags = dict(no_local_store=True)
    if mixed:
        flags = dict(mix_genres=True, library=str(request.getfixturevalue("sample")))
    result = invoke("recommend", **args, payload=str(tmp_path/"payload.json"), **flags)
    pages = read(tmp_path)["pages"]
    assert [p["page_role"] for p in pages] == [
        "case", "observe", "evidence", "mechanism", "contrast", "boundary", "action", "transfer"]
    assert "flow" in pages[3]["components"] and "chart" in pages[4]["components"]
    assert pages[5]["template_category"] == "compare"
    if mixed:
        assert result["learned_selected"] and pages[4]["origin"] == "learned"
        assert invoke("recommend", **args, payload=str(tmp_path/"payload.json"),
                      library=flags["library"])["learned_selected"] == 0
    else:
        assert result["builtin_selected"] == 8 and not result["learned_selected"]


def test_controlled_contrast_and_original_evidence(tmp_path):
    slides = [dict(intent="compare", teach=dict(role=role), media=MEDIA, supports=[SECRET],
                   evidence_gap=[SECRET]) for role in ("observe", "contrast", "contrast", "evidence")]
    slides[-1]["teach"]["continuous_comparison"] = True
    pages = plan(tmp_path, slides, store="none")["pages"]
    assert len({p["skeleton_summary"] for p in pages}) == 1
    for p in pages[1:]:
        assert p["visual_consistency_override"] and p["score_breakdown"]["rhythm"] > 0
    assert pages[-1]["allow_ai_generation"] is False and pages[-1]["evidence_gap"]
    assert pages[-1]["capacity_brief"]["actual"]["supports"] == 1


def test_controlled_metrics_keep_geometry_until_data_changes(tmp_path):
    slides = [dict(intent="metrics", points=[1, 2, 3], teach={"role": "observe"}),
              dict(intent="compare", points=[1, 2, 3], teach={"role": "contrast"}),
              dict(CHART, teach={"role": "contrast"})]
    a, b, c = plan(tmp_path, slides, store="none")["pages"]
    assert b["visual_consistency_override"] and a["entry_id"] == b["entry_id"]
    assert "chart" in c["components"] and c["score_breakdown"]["intent"] == 35


def test_hard_requirements_and_fallback(tmp_path):
    table = dict(headers=["a","b"], rows=[[1,2]])
    pages = plan(tmp_path, [dict(CHART, intent="summary"), dict(intent="compare", table=table),
                            dict(CHART, table=table), dict(intent="cover"),
                            dict(intent="chart", chart=dict(categories=[SECRET]*50))], store="none")["pages"]
    for i, kind in enumerate(("chart", "table")):
        assert all(kind in e["components"] for e in [pages[i], *pages[i]["alternatives"]])
    for i in (2, 4):
        assert pages[i]["selection"] == "synthesize" and "chart" in pages[i]["components"]
    assert "table" in pages[2]["components"] and "media" not in pages[3]["components"]


def test_recipe_all_16_empty_slots_and_safe_area(sample):
    specs = {}
    image_store.read_archetypes(sample, decoded_specs=specs)
    assert len(specs) == 16
    for graph in specs.values():
        before = json.dumps(graph)
        r = design_recipe.build_recipe_from_block_graph(graph, safe_area_px=SAFE)["recipe"]
        assert r["canvas"]["safe"] == {k[0]: v for k, v in SAFE.items()}
        for block, slot in zip(graph["blocks"], r["slot_contract"]):
            if block["kind"] != "group" and not block.get("slots"):
                assert slot["slots"]["grid"]["content_w_px"] > 0
        assert json.dumps(graph) == before
    base = design_recipe.build_recipe_from_block_graph(graph)["recipe"]
    assert base["space_budget"][0]["box_px"][2] > r["space_budget"][0]["box_px"][2]


def test_prefs_ban_and_demote(tmp_path, sample):
    key = plan(tmp_path, [CHART], library=sample)["pages"][0]["entry_id"]
    for effect in ("demote", "ban"):
        prefs = write(tmp_path/"prefs.json", dict(schema="memoppt.prefs/1", rules=[dict(
            rule_id="r", target_kind="archetype", target=key.split(":")[1],
            effect=effect, value=.15, status="active")]))
        p = plan(tmp_path, [CHART], library=sample, prefs_path=prefs)["pages"][0]
        assert p["origin"] == "builtin"
        if effect == "ban":
            assert key not in json.dumps(p)
        else:
            assert p["alternatives"][0]["score_breakdown"]["demote"] == -15


@pytest.mark.parametrize("flags", [dict(no_local_store=True), dict(store="none"), dict(store="local")])
def test_isolated_snapshot(tmp_path, monkeypatch, flags):
    def fail(*args, **kwargs):
        pytest.fail("local store accessed")
    monkeypatch.setattr(sqlite3, "connect", fail)
    monkeypatch.setattr(personal_library, "library_path", fail)
    if flags.get("store") == "local":
        monkeypatch.setenv("MEMOPPT_HOST", "hermes")
    snap = write(tmp_path/"snapshot.json", dict(schema="memoppt.blueprint/2", genre="executive_report",
        blocks=[dict(id=SECRET, kind="chart", box=[.1,.2,.8,.6], props=dict(count=5, series_count=2)),
                dict(id="a", kind="text", box=[.1,.05,.8,.1], props=dict(variant="title"))]))
    args = dict(library="missing.sqlite", db="archive.sqlite", **flags)
    d = plan(tmp_path, [CHART], **args)
    assert d["deck_style"]["source"] == "project_theme" and d["metrics"]["builtin_selected"] == 1
    p = plan(tmp_path, [CHART], snapshot=snap, **args)["pages"][0]
    assert "archetype:snapshot0" in json.dumps(p)


def test_scoped_local_rules_inactive_entries_and_style_priority(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    db = tmp_path/"isolated.sqlite"
    graph = dict(schema="memoppt.blueprint/2", blocks=[
        dict(id="b1", kind="chart", box=[.1,.2,.8,.6], props=dict(count=5, series_count=2)),
        dict(id="b2", kind="text", box=[.1,.05,.8,.1], props=dict(variant="title"))])
    with closing(sqlite3.connect(db)) as con, con:
        image_store.initialize(con)
        for active, key in enumerate(("arc_12345678", "arc_87654321")):
            con.execute("""INSERT INTO image_archetypes(archetype_id,genre,archetype,origin,geometry_basis,
                        spec_json,verification_json,source_digest,compiler_version,active)
                        VALUES(?,'executive_report','block_graph','x','x',?,?,'x','v5',?)""",
                        (key, json.dumps(graph), json.dumps({"visual_verified": True}), active))
        con.execute("INSERT INTO image_outcomes VALUES('a',1,'arc_87654321','replaced')")
        con.execute("""INSERT INTO edit_rules VALUES('r','team','executive_report','archetype',
                    'arc_87654321','ban',1,2,0,'banned','')""")
        con.execute("""INSERT INTO image_styles(style_id,genre,origin,geometry_basis,tone,palette_json,source_digest)
                    VALUES('imgsty_aaaaaaaa','executive_report','x','x','light','{}','x')""")
        con.execute("CREATE TABLE pptx_style_dna(style_id,genre,dna,active)")
        dna = dict(palette=dict(canvas="#DBF2E5", text=SECRET), type_scale=dict(title=dict(pt=32)))
        con.execute("INSERT INTO pptx_style_dna VALUES('sty_12345678','executive_report',?,1)", (json.dumps(dna),))
    before = db.read_bytes()
    d = plan(tmp_path, [dict(CHART, points=[])], library=db)
    assert d["deck_style"]["source"] == "pptx_style_dna"
    assert d["deck_style"]["palette"]["bg"] == "#DBF2E5"
    assert d["deck_style"]["type_ladder"]["title"] == 32
    assert d["pages"][0]["entry_id"] == "archetype:arc_87654321"
    # 0 adopted / 1 replaced decays via Laplace smoothing: 10 * 1 / 3 = 3.333 (while 0/0 stays neutral 5.0).
    assert d["pages"][0]["score_breakdown"]["history"] == pytest.approx(3.333, abs=1e-3)
    assert d["pages"][0]["alternatives"][0]["score_breakdown"]["history"] == 5
    assert "arc_12345678" not in json.dumps(d)
    scoped = plan(tmp_path, [CHART], scope_id="team", library=db)
    assert "archetype:" not in json.dumps(scoped)
    assert db.read_bytes() == before


def test_missing_store_does_not_create_files(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    plan(tmp_path, [CHART], library=tmp_path/"missing.sqlite", db=tmp_path/"archive.sqlite")
    assert not list(tmp_path.glob("*.sqlite"))


def test_harness_cli_and_invoke(tmp_path):
    caps = invoke("capabilities")
    assert planner.SCHEMA in caps["formats"]
    assert caps["actions"]["recommend"]["required"] == ["project", "payload"]
    payload = write(tmp_path/"payload.json", dict(slides=[dict(CHART, page_id="p")]))
    args = dict(project=str(tmp_path), payload=str(payload), no_local_store=True)
    request = write(tmp_path/"request.json", dict(schema="memoppt.agent/1", action="recommend", parameters=args))
    for argv in (["invoke", str(request)], ["recommend", "--project", str(tmp_path),
                                            "--payload", str(payload), "--no-local-store"]):
        result = subprocess.run([sys.executable, "-B", str(ROOT/"tools"/"agent_harness.py"), *argv],
                                capture_output=True, check=True)
        assert json.loads(result.stdout)["metrics"]["builtin_selected"] == 1
        assert SECRET.encode() not in result.stdout and tmp_path.name.encode() not in result.stdout
    args["payload"] = str(tmp_path/SECRET)
    _, report, code = agent_harness._execute(json.dumps(dict(
        schema="memoppt.agent/1", action="recommend", parameters=args)))
    assert code and SECRET not in json.dumps(report)


def test_audit_rhythm_window_preserves_consistency_beyond_top3():
    # Even if prior entry ranks below top-3 before rhythm bonus, consistency override must keep it eligible.
    def fake_entry(i, verify="visual_verified"):
        return dict(entry_id=f"archetype:arc_{i:08x}", origin="learned", asset_type="archetype",
                    genre="executive_report", genres=["executive_report"], template_category="compare",
                    compatible_categories=[], label=f"L{i}", skeleton_summary=f"S{i}", pairing_summary="P",
                    components=["text"], verification=verify, adopted=0, replaced=0,
                    training_roles=["contrast"], wireframe_boxes=[dict(kind="text", role_tag="text", box=[0,0,1,1], frame="none")],
                    capacity=dict(slot_count=1, slots=[], charts=[]))
    pool = [fake_entry(i, "visual_verified") for i in range(4)] + [fake_entry(9, "unverified")]
    prior = dict(entry_id="archetype:arc_00000009", skeleton_summary="S9", components=["text"],
                 template_category="compare", page_role="observe")
    need = dict(intent="compare", role="contrast", target="compare", required=set(),
                counts=dict(items=1, supports=0, media=0, series=0, categories=0, rows=0, cols=0),
                original=False, stage="contrast", gap=False)
    choices = planner._rank(pool, need, "executive_report", [prior], override=True)
    assert choices[0][0]["entry_id"] == "archetype:arc_00000009" and choices[0][0]["score_breakdown"]["rhythm"] == 20
