"""v5.2 Workstream 2: ``memoppt.prefs/1`` contract, preference consumption, media fit/focal, local store."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_graph  # noqa: E402
from block_compiler import compile_block_graph_html, resolve_media_fit  # noqa: E402
import design_recipe  # noqa: E402
import image_store  # noqa: E402
import prefs_contract  # noqa: E402
from prefs_contract import (  # noqa: E402
    ALLOWED_EFFECTS, PREFS_SCHEMA, load_prefs_snapshot, resolve_store_mode, validate_prefs,
)
from slot_solver import format_slot_brief, solve_block_slots  # noqa: E402


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


STYLE = {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#E82603", "accent": "#17191B",
         "accent_2": "#595B5B", "text": "#17191B", "muted": "#595B5B"}


def _graph(blocks):
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": STYLE, "blocks": blocks, "relations": []}


def deck_graph(media_props=None, extra=()):
    return _graph([
        {"id": "t", "kind": "text", "box": px(40, 16, 1200, 72), "props": {"variant": "title"}},
        {"id": "card", "kind": "text", "box": px(40, 120, 560, 300), "frame": "hairline", "props": {"variant": "prose"}},
        {"id": "hero", "kind": "media", "box": px(660, 120, 580, 400), "props": dict(media_props or {})},
        {"id": "foot", "kind": "text", "box": px(40, 668, 1200, 32), "props": {"variant": "footer"}},
        *extra,
    ])


def rule(rid, target, effect, value, status="active", kind="role", support=3, contra=0, genre=""):
    return {"rule_id": rid, "scope": "global", "genre": genre, "target_kind": kind, "target": target,
            "effect": effect, "value": value, "support": support, "contra": contra, "status": status}


def prefs(*rules, source="external"):
    return {"schema": PREFS_SCHEMA, "source": source, "scope_id": "global", "revision": "r1", "rules": list(rules)}


def shorten_delivery(n, *, scope="global", repair=False, archetype="arc_demo", before=30, after=12):
    return {"delivery_sha": f"d{n:02d}{'r' if repair else ''}", "delivery_group_id": f"grp{n}{'r' if repair else ''}",
            "scope_id": scope, "genre": "technical", "archetype_id": archetype,
            "events": [{"event_id": f"{scope}-e{n}{'r' if repair else ''}", "block_id": "t", "block_kind": "text",
                        "role": "title", "signal": "text_shortened", "field": "title_chars",
                        "before_val": before, "after_val": after, "bucket": "large", "confidence": "high",
                        "is_repair": repair}]}


# ---------------------------------------------------------------------------
# prefs_contract
# ---------------------------------------------------------------------------

def test_validate_prefs_whitelist_clamp_and_sha():
    assert ALLOWED_EFFECTS == ("budget_scale", "max_chars", "font_shift", "demote", "ban", "avoid_block", "min_area")
    raw = prefs(rule("r1", "title", "budget_scale", 0.1), rule("r2", "title", "max_chars", 2),
                rule("r3", "body", "font_shift", -9), rule("r4", "arc_x", "demote", 0.9, kind="archetype"),
                rule("r5", "media", "min_area", 0.99, kind="block_kind"), rule("r6", "title", "max_chars", 900))
    out = validate_prefs(raw)
    vals = {r["rule_id"]: r["value"] for r in out["rules"]}
    assert vals == {"r1": 0.55, "r2": 6, "r3": -4, "r4": 0.25, "r5": 0.7, "r6": 200}
    assert re.fullmatch(r"[0-9a-f]{64}", out["prefs_sha256"])
    assert validate_prefs(out) == out  # idempotent and self-verifying
    with pytest.raises(ValueError, match="prefs_sha256_mismatch"):
        validate_prefs({**out, "prefs_sha256": "0" * 64})
    with pytest.raises(ValueError, match="unknown_prefs_rule_field"):
        validate_prefs(prefs({**rule("r1", "title", "max_chars", 10), "note": "free text"}))
    with pytest.raises(ValueError, match="unknown_prefs_field"):
        validate_prefs({**prefs(), "comment": "x"})
    with pytest.raises(ValueError, match="invalid_prefs_target"):
        validate_prefs(prefs(rule("r1", "标题 很长", "max_chars", 10)))
    with pytest.raises(ValueError, match="invalid_prefs_effect"):
        validate_prefs(prefs(rule("r1", "title", "rewrite", 1)))
    with pytest.raises(ValueError, match="duplicate_prefs_rule_id"):
        validate_prefs(prefs(rule("r1", "title", "max_chars", 10), rule("r1", "body", "max_chars", 10)))
    with pytest.raises(ValueError, match="invalid_prefs_schema"):
        validate_prefs({"schema": "memoppt.prefs/0", "rules": []})


def test_resolve_store_mode():
    assert resolve_store_mode() in ("local", "none")
    assert resolve_store_mode("auto", env={"MEMOPPT_HOST": "Hermes"}) == "none"
    assert resolve_store_mode("auto", env={}) == "local"
    assert resolve_store_mode("local", env={}) == "local"
    assert resolve_store_mode("local", env={"MEMOPPT_HOST": "hermes"}) == "none"
    assert resolve_store_mode("auto", env={"MEMOPPT_HOST": " Hermes "}) == "none"
    assert resolve_store_mode("none", env={}) == "none"
    assert resolve_store_mode("auto", no_local_store=True, env={}) == "none"
    with pytest.raises(ValueError):
        resolve_store_mode("cloud")


def test_load_prefs_snapshot_no_silent_merge(tmp_path):
    db = tmp_path / "lib.sqlite"
    for n in range(3):
        image_store.ingest_edit_events(db, shorten_delivery(n))
    local = load_prefs_snapshot(db_path=db, env={})
    assert local["source"] == "local" and len(local["rules"]) == 1
    ext = load_prefs_snapshot(prefs=prefs(rule("x1", "body", "max_chars", 40)), db_path=db, env={})
    assert ext["source"] == "external" and [r["rule_id"] for r in ext["rules"]] == ["x1"]
    p = tmp_path / "prefs.json"
    p.write_text(json.dumps(prefs(rule("x2", "body", "max_chars", 40))), encoding="utf-8")
    ext2 = load_prefs_snapshot(prefs_path=p, db_path=db, env={})
    assert [r["rule_id"] for r in ext2["rules"]] == ["x2"]
    # Hermes host / --no-local-store never touch (or create) the DB.
    missing = tmp_path / "never.sqlite"
    for kw in ({"env": {"MEMOPPT_HOST": "hermes"}}, {"no_local_store": True, "env": {}}, {"store_mode": "none"}):
        snap = load_prefs_snapshot(db_path=missing, **kw)
        assert snap["rules"] == [] and snap["source"] == "external"
        assert load_prefs_snapshot(db_path=db, **kw)["rules"] == []
    assert not missing.exists()
    empty = load_prefs_snapshot(db_path=missing, env={})
    assert empty["rules"] == [] and empty["source"] == "local" and not missing.exists()


# ---------------------------------------------------------------------------
# image_store: ingestion, aggregation, export, archetype demote/ban
# ---------------------------------------------------------------------------

def test_ingest_idempotent_votes_and_repair_ignored(tmp_path):
    db = tmp_path / "lib.sqlite"
    first = image_store.ingest_edit_events(db, shorten_delivery(0))
    assert first["inserted"] == 1 and first["hint"] == 1 and first["active"] == 0
    for _ in range(3):  # re-importing the same delivery adds 0 votes
        again = image_store.ingest_edit_events(db, shorten_delivery(0))
        assert again["inserted"] == 0 and again["duplicates"] == 1
        assert again["rules"] == first["rules"] and again["proposal_sha256"] == first["proposal_sha256"]
    for n in (1, 2):
        image_store.ingest_edit_events(db, shorten_delivery(n, repair=True))
    (r,) = image_store.export_prefs_snapshot(db)["rules"]
    assert r["support"] == 1 and r["status"] == "hint"  # repairs are stored but never vote
    for n in (1, 2):
        out = image_store.ingest_edit_events(db, shorten_delivery(n))
    (r,) = out["rules"]
    assert r["status"] == "active" and r["support"] == 3 and r["contra"] == 0 and r["value"] == 12
    assert r["effect"] == "max_chars" and r["target_kind"] == "role" and r["target"] == "title"
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT COUNT(*) FROM edit_signals").fetchone()[0] == 5
        cols = {row[1]: row[2] for row in con.execute("PRAGMA table_info(edit_signals)")}
        assert cols["before_val"] == "REAL" and cols["is_repair"] == "INTEGER"
    with pytest.raises(ValueError, match="invalid_edit_event_token"):
        image_store.ingest_edit_events(db, {"events": [{"event_id": "e9", "role": "整段原文 text"}]})


def test_contra_vote_keeps_hint(tmp_path):
    db = tmp_path / "lib.sqlite"
    for n in range(3):
        image_store.ingest_edit_events(db, shorten_delivery(n))
    lengthen = shorten_delivery(9)
    lengthen["events"][0].update(signal="text_lengthened", before_val=12, after_val=30)
    out = image_store.ingest_edit_events(db, lengthen)
    (r,) = out["rules"]
    assert r["support"] == 3 and r["contra"] == 1 and r["status"] == "hint"


def test_record_image_outcome_wiring(tmp_path):
    db = tmp_path / "lib.sqlite"
    payload = {"delivery_sha": "dlv1", "scope_id": "global", "archetype_id": "arc_a", "events": [
        {"event_id": "p1", "signal": "adopted", "page": 1},
        {"event_id": "p2", "signal": "replaced", "page": 2},
        {"event_id": "p3", "signal": "slide_deleted", "page": 3, "archetype_id": "arc_b"},
    ]}
    out = image_store.ingest_edit_events(db, payload)
    assert out["outcomes_recorded"] == 3
    assert image_store.ingest_edit_events(db, payload)["outcomes_recorded"] == 0
    with closing(sqlite3.connect(db)) as con:
        rows = con.execute("SELECT delivery, page, archetype_id, outcome FROM image_outcomes ORDER BY page").fetchall()
    assert rows == [("dlv1", 1, "arc_a", "adopted"), ("dlv1", 2, "arc_a", "replaced"),
                    ("dlv1", 3, "arc_b", "replaced")]


def test_scope_isolation(tmp_path):
    db = tmp_path / "lib.sqlite"
    for n in range(3):
        image_store.ingest_edit_events(db, shorten_delivery(n, scope="client_a"))
    a = image_store.export_prefs_snapshot(db, scope_id="client_a")
    b = image_store.export_prefs_snapshot(db, scope_id="client_b")
    assert len(a["rules"]) == 1 and a["rules"][0]["status"] == "active" and a["scope_id"] == "client_a"
    assert b["rules"] == [] and b["scope_id"] == "client_b"
    assert load_prefs_snapshot(db_path=db, scope_id="client_b", env={})["rules"] == []
    brief_b = format_slot_brief(deck_graph(), prefs=b)
    assert brief_b["prefs_applied"]["rule_ids"] == [] and brief_b["advisory_hints"] == []


def _save_archetypes(db):
    ids = []
    for hint in ("arch_one", "arch_two", "arch_three"):
        g = {**deck_graph(), "archetype_hint": hint}
        ids.append(image_store.save_archetype(db, genre="technical", blueprint=g, verification={},
                                              source_digest="d" * 8)["archetype_id"])
    return ids


def test_read_archetypes_demote_and_ban(tmp_path):
    db = tmp_path / "lib.sqlite"
    ids = _save_archetypes(db)
    base = image_store.read_archetypes(db, "technical")
    order = [a["archetype_id"] for a in base]
    top = order[0]
    demoted = image_store.read_archetypes(db, "technical", prefs=prefs(rule("d1", top, "demote", 0.9,
                                                                             kind="archetype")))
    assert [a["archetype_id"] for a in demoted][-1] == top
    assert next(a for a in demoted if a["archetype_id"] == top)["pref_penalty"] == 0.15  # capped
    banned = image_store.read_archetypes(db, "technical", prefs=prefs(rule("b1", ids[1], "ban", 1, kind="archetype",
                                                                         status="banned")))
    assert ids[1] not in [a["archetype_id"] for a in banned] and len(banned) == 2
    assert banned.excluded_by_rule[0]["archetype_id"] == ids[1]
    assert banned.excluded_by_rule[0]["excluded_by_rule"] == "b1"
    hint_only = image_store.read_archetypes(db, "technical", prefs=prefs(rule("d2", top, "demote", 0.2,
                                                                              kind="archetype", status="hint")))
    assert [a["archetype_id"] for a in hint_only] == order


def test_confirmed_ban_from_page_events(tmp_path):
    db = tmp_path / "lib.sqlite"
    for n in range(3):
        image_store.ingest_edit_events(db, {"delivery_sha": f"d{n}", "archetype_id": "arc_bad", "events": [
            {"event_id": f"x{n}", "signal": "replaced", "page": 1}]})
    snap = image_store.export_prefs_snapshot(db)
    (r,) = snap["rules"]
    assert r["effect"] == "demote" and r["status"] == "active" and r["value"] == 0.15
    out = image_store.ingest_edit_events(db, [], confirmed_ban=True)
    assert out["banned"] == 1 and image_store.export_prefs_snapshot(db)["rules"][0]["status"] == "banned"


# ---------------------------------------------------------------------------
# slot_solver / slot-brief consumption
# ---------------------------------------------------------------------------

def test_three_deliveries_tighten_fourth_deck_brief(tmp_path):
    db = tmp_path / "lib.sqlite"
    baseline = format_slot_brief(deck_graph())
    phys = baseline["slots_by_id"]["t"]["budget"]["title_chars"]
    assert phys[2] > 12
    image_store.ingest_edit_events(db, shorten_delivery(0))
    single = format_slot_brief(deck_graph(), prefs=load_prefs_snapshot(db_path=db, env={}))
    assert single["slots_by_id"]["t"]["budget"]["title_chars"] == phys  # hint never mutates numbers
    assert len(single["advisory_hints"]) == 1 and "max_chars" in single["advisory_hints"][0]
    assert single["prefs_applied"]["rule_ids"] == []
    for n in (1, 2):
        image_store.ingest_edit_events(db, shorten_delivery(n))
    snap = load_prefs_snapshot(db_path=db, env={})
    fourth = format_slot_brief(deck_graph(), prefs=snap)
    tight = fourth["slots_by_id"]["t"]["budget"]["title_chars"]
    assert tight[2] == 12 and tight[1] <= 10 and tight[0] <= tight[1]
    assert fourth["prefs_applied"]["rule_ids"] == [snap["rules"][0]["rule_id"]]
    assert fourth["prefs_applied"]["prefs_sha256"] == snap["prefs_sha256"]
    assert fourth["slots_by_id"]["t"]["prefs_applied"] == [snap["rules"][0]["rule_id"]]
    assert fourth["advisory_hints"] == [] and "标题 " in fourth["text_brief"]
    assert fourth["slots_by_id"]["card"]["budget"] == baseline["slots_by_id"]["card"]["budget"]


def test_prefs_never_exceed_physical_capacity_or_legibility():
    base = solve_block_slots(deck_graph())
    loose = prefs(rule("a", "title", "max_chars", 200), rule("b", "body", "budget_scale", 1.15),
                  rule("c", "footer", "font_shift", -4), rule("d", "title", "font_shift", 4))
    out = solve_block_slots(deck_graph(), prefs=loose)
    assert out["t"]["budget"]["title_chars"][2] <= base["t"]["budget"]["title_chars"][2]
    for k, tri in out["card"]["budget"].items():
        assert tri[2] <= base["card"]["budget"][k][2]
    assert out["foot"]["type"]["label_px"] >= 12  # legibility floor
    assert out["t"]["type"]["title_px"] == base["t"]["type"]["title_px"] + 4
    assert out["t"]["budget"]["title_chars"][2] < base["t"]["budget"]["title_chars"][2]  # bigger type -> fewer
    shrink = solve_block_slots(deck_graph(), prefs=prefs(rule("s", "body", "budget_scale", 0.01)))
    assert shrink["card"]["budget"]["body_chars"][2] == round(base["card"]["budget"]["body_chars"][2] * 0.6)
    genre_only = solve_block_slots(deck_graph(), prefs=prefs(rule("g", "title", "max_chars", 8, genre="finance")))
    assert genre_only["t"]["budget"] == base["t"]["budget"]
    assert solve_block_slots(deck_graph(), prefs=prefs(rule("g", "title", "max_chars", 8, genre="finance")),
                             genre="finance")["t"]["budget"]["title_chars"][2] == 8


def test_media_slot_solution():
    s = solve_block_slots(deck_graph())["hero"]
    w, h = s["grid"]["box_px"]
    assert s["grid"]["aspect"] == round(s["grid"]["content_w_px"] / s["grid"]["content_h_px"], 4)
    assert s["grid"]["min_px"] == [max(320, w), max(240, h)] and s["grid"]["suggested_fit"] == "contain"
    assert solve_block_slots(deck_graph({"fit": "cover"}))["hero"]["grid"]["suggested_fit"] == "cover"
    line = next(ln for ln in format_slot_brief(deck_graph())["summary_lines"] if ln.startswith("hero "))
    assert line.startswith(f"hero [media] {w}x{h}px aspect=") and "fit=contain" in line


# ---------------------------------------------------------------------------
# design_recipe negative constraints
# ---------------------------------------------------------------------------

def test_design_recipe_negative_constraints():
    p = validate_prefs(prefs(rule("a1", "media", "avoid_block", 1, kind="block_kind"),
                             rule("m1", "title", "max_chars", 14),
                             rule("h1", "body", "budget_scale", 0.9, status="hint", support=1)))
    out = design_recipe.build_recipe_from_block_graph(deck_graph(), prefs=p)
    nc = out["recipe"]["negative_constraints"]
    assert nc["prefs_sha256"] == p["prefs_sha256"]
    assert [e["rule_id"] for e in nc["avoid"]] == ["a1"]
    assert [e["rule_id"] for e in nc["prefer"]] == ["m1"]
    assert [e["rule_id"] for e in nc["hints"]] == ["h1"]
    design_recipe.validate_recipe(out["recipe"])
    assert "negative_constraints" not in design_recipe.build_recipe_from_block_graph(deck_graph())["recipe"]
    assert "negative_constraints" not in design_recipe.build_recipe_from_block_graph(deck_graph(),
                                                                                     prefs=prefs())["recipe"]


# ---------------------------------------------------------------------------
# block_graph / block_compiler media fit & focal + edit-map anchors
# ---------------------------------------------------------------------------

BINDINGS = {"t": {"title": "季度经营回顾"}, "card": {"heading": "要点", "body": "收入稳定增长。"},
            "hero": {"subject": "abstract product render"}, "foot": {"body": "来源：内部"}}


def test_block_graph_fit_focal_validation():
    g = block_graph.validate_block_graph(deck_graph({"fit": "auto", "focal": [0.25, 1]}))
    hero = next(b for b in g["blocks"] if b["id"] == "hero")
    assert hero["props"]["fit"] == "auto" and hero["props"]["focal"] == [0.25, 1.0]
    for bad, err in (({"fit": "fill"}, "invalid_media_fit"), ({"focal": [0.5]}, "invalid_media_focal"),
                     ({"focal": [1.2, 0.5]}, "invalid_media_focal"), ({"focal": [True, 0.5]}, "invalid_media_focal")):
        with pytest.raises(ValueError, match=err):
            block_graph.validate_block_graph(deck_graph(bad))


def test_resolve_media_fit_rules():
    assert resolve_media_fit(None) == resolve_media_fit("auto") == "contain"
    for kind in ("screenshot", "chart", "diagram", "logo", None):
        assert resolve_media_fit("auto", asset_kind=kind, distortion=0.01) == "contain"
    assert resolve_media_fit("auto", asset_kind="photo", distortion=0.05) == "cover"
    assert resolve_media_fit("auto", asset_kind="photo", distortion=0.4) == "contain"
    assert resolve_media_fit("cover") == "cover" and resolve_media_fit("fill") == "contain"


def test_compiler_media_fit_focal_and_anchors():
    res = compile_block_graph_html(deck_graph({"fit": "cover", "focal": [0.3, 0.7]}), BINDINGS, page_id="p05",
                                   archetype_id="arc_demo")
    html = res["html"]
    img = re.search(r'<img [^>]*data-ppt-block-id="hero"[^>]*>', html).group(0)
    assert 'data-ppt-slot-id="p05_hero"' in img and 'data-ppt-fit-mode="cover"' in img
    assert "object-fit:cover;object-position:30% 70%" in img and "fill" not in img
    assert '<body data-ppt-slide data-ppt-archetype-id="arc_demo">' in html and res["archetype_id"] == "arc_demo"
    req = res["image_requests"][0]
    assert req["fit_mode"] == "cover" and req["focal"] == [0.3, 0.7]
    auto = compile_block_graph_html(deck_graph({"fit": "auto"}), BINDINGS)["html"]
    assert 'data-ppt-fit-mode="contain"' in auto and "object-fit:contain;object-position:50% 50%" in auto
    assert "<body data-ppt-slide>" in auto  # default preview graph id is not an archetype
    assert 'data-ppt-archetype-id="bg_x"' in compile_block_graph_html(deck_graph(), BINDINGS, graph_id="bg_x")["html"]


def test_compiler_fit_warning_flag():
    long = {**BINDINGS, "card": {"heading": "要点", "body": "非常长的正文内容需要换行。" * 120}}
    res = compile_block_graph_html(deck_graph(), long)
    assert any(w.endswith(":card") or "card" in w.split(":", 1)[1].split("|") for w in res["fit_warnings"])
    tags = re.findall(r'<\w+[^>]*data-ppt-block-id="card"[^>]*>', res["html"])
    assert tags and all('data-ppt-fit-warning="1"' in t for t in tags)
    assert 'data-ppt-fit-warning="1"' not in "".join(re.findall(r'<\w+[^>]*data-ppt-block-id="t"[^>]*>',
                                                                res["html"]))
    clean = compile_block_graph_html(deck_graph(), BINDINGS)
    assert 'data-ppt-fit-warning' not in clean["html"] or clean["fit_warnings"]


def test_compiler_prefs_metadata_and_avoid_block():
    deco = {"id": "deco", "kind": "icon", "box": px(1180, 600, 48, 48), "required": False,
            "props": {"icon_kind": "check"}}
    g = deck_graph(extra=[deco])
    b = {**BINDINGS, "deco": {"label": "OK"}}
    plain = compile_block_graph_html(g, b)
    assert "deco" in plain["rendered_blocks"] and plain["prefs_sha256"] is None and plain["prefs_applied"] == []
    p = validate_prefs(prefs(rule("av", "icon", "avoid_block", 1, kind="block_kind"),
                             rule("mx", "title", "max_chars", 10),
                             rule("av2", "text", "avoid_block", 1, kind="block_kind")))
    res = compile_block_graph_html(g, b, prefs=p)
    assert "deco" not in res["rendered_blocks"] and res["prefs_skipped_blocks"] == ["deco"]
    assert {"t", "card", "foot"} <= set(res["rendered_blocks"])  # required blocks are never dropped
    assert res["prefs_sha256"] == p["prefs_sha256"] and res["prefs_applied"] == ["av", "mx"]
    assert res["slots"]["t"]["budget"]["title_chars"][2] == 10
    assert 'data-ppt-block-id="deco"' not in res["html"]
