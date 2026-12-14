from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

from PIL import Image
import pytest

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import agent_harness
from design_patterns import definition
from library_db import (
    asset_feedback_context,
    confirm_entity,
    ingest_assets_dir,
    query_assets_db,
    record_asset_feedback,
    record_outline_outcome,
)
import pattern_store
import personal_library
import preference_insights


def _make_img(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (1600, 900)) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")
    return sha256(path.read_bytes()).hexdigest()


def _seed_pattern_lib(lib_path: Path, genre: str = "executive_report") -> tuple[str, str]:
    """Create a minimal valid pattern + layout library for insight testing."""
    pat = definition(
        "metrics",
        {
            "axis": "row",
            "count": 3,
            "align": "left",
            "label_position": "above",
            "label_pt": 13.0,
            "value_pt": 28.0,
            "unit_pt": 13.0,
            "note_pt": 11.0,
            "gap": 8.0,
            "gutter": 18.0,
        },
    )
    lid = "lay_metrics_001"
    with closing(sqlite3.connect(lib_path)) as conn:
        personal_library._initialize(conn)
        pattern_store.initialize(conn)
        pattern_store.put(conn, pat, "deck_seed_1", 1, genre, "learn")
        layout_doc = {"schema": 1, "intent": "metrics", "nodes": [], "relations": [], "background": "#FFFFFF"}
        conn.execute(
            "INSERT INTO personal_layouts (layout_id, genre, intent, layout, active) VALUES (?,?,?,?,1)",
            (lid, genre, "metrics", json.dumps(layout_doc, ensure_ascii=False)),
        )
        conn.commit()
    return pat["pattern_id"], lid


def _insert_pattern_outcome(
    lib_path: Path,
    *,
    delivery: str,
    group_id: str,
    genre: str,
    pattern_id: str,
    outcome: str,
    changes: list[dict] | None = None,
    page: int = 1,
    module: int = 1,
) -> None:
    with closing(sqlite3.connect(lib_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO delivery_context (delivery, delivery_group_id, genre, confirmed) VALUES (?,?,?,1)",
            (delivery, group_id, genre),
        )
        conn.execute(
            "INSERT OR REPLACE INTO design_outcomes (delivery, page, module, id, outcome, changes) VALUES (?,?,?,?,?,?)",
            (delivery, page, module, pattern_id, outcome, json.dumps(changes or [], ensure_ascii=False)),
        )
        conn.commit()


def _insert_layout_outcome(
    lib_path: Path,
    *,
    delivery: str,
    group_id: str,
    genre: str,
    layout_id: str,
    outcome: str,
    page: int = 1,
) -> None:
    with closing(sqlite3.connect(lib_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO delivery_context (delivery, delivery_group_id, genre, confirmed) VALUES (?,?,?,1)",
            (delivery, group_id, genre),
        )
        conn.execute(
            "INSERT OR REPLACE INTO personal_outcomes (delivery, page, layout_id, outcome) VALUES (?,?,?,?)",
            (delivery, page, layout_id, outcome),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Gap 2: Unified Asset Feedback Context & Hierarchical Bounded Scoring
# ---------------------------------------------------------------------------


def test_asset_feedback_context_priority_and_validation() -> None:
    c1 = asset_feedback_context(entity_id="Board-A", genre="executive_report", query="Factory Photo")
    assert c1["write_scope"] == "entity"
    assert c1["write_key"] == "e:Board-A"
    assert "e:Board-A" in c1["scope_keys"]["entity"]
    assert c1["scope_keys"]["genre"] == ["g:executive_report"]
    assert "q:factory photo" in c1["scope_keys"]["query"]
    assert c1["scope_keys"]["global"] == ["*"]

    c2 = asset_feedback_context(genre="executive_report", query="Factory Photo")
    assert c2["write_scope"] == "query"
    assert c2["write_key"] == "q:factory photo"

    c3 = asset_feedback_context(genre="executive_report")
    assert c3["write_scope"] == "genre"
    assert c3["write_key"] == "g:executive_report"

    c4 = asset_feedback_context()
    assert c4["write_scope"] == "global"
    assert c4["write_key"] == "*"

    # Overlong raw key rejected (no silent [:60] truncation)
    with pytest.raises(ValueError, match="128"):
        asset_feedback_context(raw_context_key="x" * 129)


def test_hierarchical_bounded_scoring_and_entity_rejection_lock(tmp_path: Path) -> None:
    media = tmp_path / "media"
    sha_a = _make_img(media / "board_a_01.png", (30, 80, 140))
    sha_b = _make_img(media / "board_a_02.png", (140, 80, 30))

    db = tmp_path / "library.sqlite"
    ev = tmp_path / "events.jsonl"
    ingest_assets_dir(db, media)
    confirm_entity(db, ev, "board-a", [sha_a, sha_b], evidence="user")

    # Baseline query: deterministic ranking between two identical-score photos
    q0 = query_assets_db(db, require_entity="board-a", genre="executive_report", query="round 1 intro")
    assert q0["status"] == "passed"
    initial_order = [r["sha256"] for r in q0["candidates"]]
    assert len(initial_order) == 2
    first_sha, second_sha = initial_order[0], initial_order[1]

    # Pick the #2 photo under entity scope -> must jump to #1 even under a completely new project/query!
    fb1 = record_asset_feedback(
        db, ev, second_sha, outcome="picked", entity_id="board-a", genre="executive_report", query="round 1 intro"
    )
    assert fb1["status"] == "passed"
    assert fb1["metrics"]["context_key"] == "e:board-a"
    assert fb1["metrics"]["scope"] == "entity"

    q1 = query_assets_db(db, require_entity="board-a", genre="executive_report", query="totally different Q4 deck")
    assert q1["candidates"][0]["sha256"] == second_sha
    assert q1["candidates"][0]["feedback_delta"] > 0
    assert "entity" in q1["candidates"][0]["feedback_scopes"]

    # Explicit entity rejection on first_sha CANNOT be flipped positive by lower scopes (genre / query / global)
    record_asset_feedback(db, ev, first_sha, outcome="rejected", entity_id="board-a", decision_id="rej-e1")
    for idx in range(5):
        record_asset_feedback(db, ev, first_sha, outcome="picked", genre="executive_report", decision_id=f"pick-g{idx}")
        record_asset_feedback(db, ev, first_sha, outcome="picked", query="special query", decision_id=f"pick-q{idx}")
        record_asset_feedback(db, ev, first_sha, outcome="picked", decision_id=f"pick-star{idx}")

    q2 = query_assets_db(db, require_entity="board-a", genre="executive_report", query="special query")
    row_first = next(r for r in q2["candidates"] if r["sha256"] == first_sha)
    assert row_first["feedback_delta"] <= 0, "Lower scopes must NEVER flip explicit entity rejection positive"

    # Zero trust elevation: unconfirmed asset stays untrusted after feedback
    sha_c = _make_img(media / "unconfirmed_board.png", (60, 120, 60))
    ingest_assets_dir(db, media)
    record_asset_feedback(db, ev, sha_c, outcome="picked", entity_id="board-a", decision_id="pick-untrusted")
    with closing(sqlite3.connect(db)) as conn:
        ent_rows = conn.execute("SELECT source FROM asset_entities WHERE sha256 = ?", (sha_c,)).fetchall()
    assert not any(r[0] == "user" for r in ent_rows), "Feedback must NEVER elevate entity trust"


def test_genre_isolation_and_legacy_context_key_compat(tmp_path: Path) -> None:
    media = tmp_path / "media"
    sha_a = _make_img(media / "sensor_a.png", (20, 100, 180))
    sha_b = _make_img(media / "sensor_b.png", (180, 100, 20))
    db = tmp_path / "library.sqlite"
    ev = tmp_path / "events.jsonl"
    ingest_assets_dir(db, media)

    # Pick sha_b under pitch_deck genre only
    record_asset_feedback(db, ev, sha_b, outcome="picked", genre="pitch_deck", decision_id="g-pitch-1")

    q_exec = query_assets_db(db, query="sensor", genre="executive_report")
    row_b_exec = next(r for r in q_exec["candidates"] if r["sha256"] == sha_b)
    assert row_b_exec["feedback_delta"] == 0.0, "pitch_deck genre pick must not leak into executive_report"

    q_pitch = query_assets_db(db, query="sensor", genre="pitch_deck")
    row_b_pitch = next(r for r in q_pitch["candidates"] if r["sha256"] == sha_b)
    assert row_b_pitch["feedback_delta"] > 0.0

    # Legacy raw context_key backward compatibility (exact query match without prefix)
    record_asset_feedback(db, ev, sha_a, "sensor", outcome="picked", decision_id="legacy-q1")
    q_legacy = query_assets_db(db, query="sensor")
    row_a = next(r for r in q_legacy["candidates"] if r["sha256"] == sha_a)
    assert row_a["feedback_delta"] > 0.0


# ---------------------------------------------------------------------------
# Gap 3: Cross-Deck Preference Aggregator & Reversible Restore
# ---------------------------------------------------------------------------


def test_analyze_is_strictly_read_only(tmp_path: Path) -> None:
    missing_lib = tmp_path / "does_not_exist.sqlite"
    rep = preference_insights.analyze(missing_lib)
    assert rep["proposals"] == []
    assert not missing_lib.exists(), "analyze() must never create a missing DB"

    lib = tmp_path / "lib.sqlite"
    _seed_pattern_lib(lib)
    before_bytes = lib.read_bytes()
    rep2 = preference_insights.analyze(lib)
    assert rep2["proposals"] == []
    assert lib.read_bytes() == before_bytes, "analyze() must never mutate an existing DB"


def test_single_delivery_many_edits_equals_one_vote(tmp_path: Path) -> None:
    lib = tmp_path / "lib.sqlite"
    pid, _ = _seed_pattern_lib(lib)

    # 20 identical edits across pages inside ONE delivery
    for pg in range(1, 21):
        _insert_pattern_outcome(
            lib,
            delivery="deliv_01",
            group_id="grp_01",
            genre="executive_report",
            pattern_id=pid,
            outcome="adjusted",
            changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
            page=pg,
        )
    rep = preference_insights.analyze(lib)
    assert len(rep["proposals"]) == 1
    p = rep["proposals"][0]
    assert p["type"] == "refine_pattern"
    assert p["evidence"]["support"] == 1
    assert p["evidence"]["independent_deliveries"] == 1
    assert p["status"] == "insufficient_evidence"
    assert rep["actionable"] == 0


def test_two_vs_three_deliveries_and_rebuild_dedup(tmp_path: Path) -> None:
    lib = tmp_path / "lib.sqlite"
    pid, _ = _seed_pattern_lib(lib)

    # 4 rebuilds of project A (same delivery_group_id) -> still only 1 vote!
    for rev in range(4):
        _insert_pattern_outcome(
            lib,
            delivery=f"projA_rev{rev}",
            group_id="projA",
            genre="executive_report",
            pattern_id=pid,
            outcome="adjusted",
            changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
        )
    # 1 delivery of project B -> total 2 independent deliveries -> insufficient_evidence
    _insert_pattern_outcome(
        lib,
        delivery="projB_rev0",
        group_id="projB",
        genre="executive_report",
        pattern_id=pid,
        outcome="adjusted",
        changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
    )
    rep2 = preference_insights.analyze(lib)
    assert rep2["proposals"][0]["evidence"]["support"] == 2
    assert rep2["proposals"][0]["status"] == "insufficient_evidence"

    # 3rd independent delivery (projC) -> crosses threshold -> requires_confirmation!
    _insert_pattern_outcome(
        lib,
        delivery="projC_rev0",
        group_id="projC",
        genre="executive_report",
        pattern_id=pid,
        outcome="adjusted",
        changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
    )
    rep3 = preference_insights.analyze(lib)
    assert rep3["actionable"] == 1
    p = rep3["proposals"][0]
    assert p["status"] == "requires_confirmation"
    assert p["evidence"]["support"] == 3
    assert p["change"] == {"before": 28.0, "after": 36.0}
    assert p["derived_rules"]["value_pt"] == 36.0


def test_contradictory_single_delivery_ambiguous_and_cross_delivery_conflict(tmp_path: Path) -> None:
    lib = tmp_path / "lib.sqlite"
    pid, _ = _seed_pattern_lib(lib)

    # Inside proj1: contradictory edits (28->36 and 28->20) -> ambiguous
    _insert_pattern_outcome(
        lib, delivery="d1", group_id="g1", genre="executive_report", pattern_id=pid,
        outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}], page=1, module=1,
    )
    _insert_pattern_outcome(
        lib, delivery="d1", group_id="g1", genre="executive_report", pattern_id=pid,
        outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 20.0}], page=1, module=2,
    )
    # 2 clean upward deliveries -> total clean support=2, ambiguous=1 -> insufficient_evidence
    for gid in ("g2", "g3"):
        _insert_pattern_outcome(
            lib, delivery=f"d_{gid}", group_id=gid, genre="executive_report", pattern_id=pid,
            outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
        )
    rep_amb = preference_insights.analyze(lib)
    assert rep_amb["proposals"][0]["evidence"]["ambiguous"] == 1
    assert rep_amb["proposals"][0]["evidence"]["support"] == 2
    assert rep_amb["proposals"][0]["status"] == "insufficient_evidence"

    # Opposite direction delivery g4 (28 -> 20) -> conflict!
    _insert_pattern_outcome(
        lib, delivery="d_g4", group_id="g4", genre="executive_report", pattern_id=pid,
        outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 20.0}],
    )
    rep_conf = preference_insights.analyze(lib)
    assert rep_conf["conflicts"] == 1
    p_conf = rep_conf["proposals"][0]
    assert p_conf["status"] == "conflict"
    with pytest.raises(ValueError, match="proposal_not_actionable"):
        preference_insights.apply_insight(
            lib, p_conf["proposal_id"], sha256_digest=p_conf["proposal_sha256"], confirmed=True
        )


def test_genre_isolation_and_confirmed_apply_with_stale_sha_guard(tmp_path: Path) -> None:
    lib = tmp_path / "lib.sqlite"
    pid, _ = _seed_pattern_lib(lib, genre="executive_report")

    # 2 in executive_report + 2 in pitch_deck -> neither hits 3!
    for gid in ("e1", "e2"):
        _insert_pattern_outcome(
            lib, delivery=f"d_{gid}", group_id=gid, genre="executive_report", pattern_id=pid,
            outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 34.0}],
        )
    for gid in ("p1", "p2"):
        _insert_pattern_outcome(
            lib, delivery=f"d_{gid}", group_id=gid, genre="pitch_deck", pattern_id=pid,
            outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 34.0}],
        )
    rep_iso = preference_insights.analyze(lib)
    assert rep_iso["actionable"] == 0
    assert all(p["status"] == "insufficient_evidence" for p in rep_iso["proposals"])

    # Add 3rd executive_report delivery -> actionable ONLY for executive_report
    _insert_pattern_outcome(
        lib, delivery="d_e3", group_id="e3", genre="executive_report", pattern_id=pid,
        outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 34.0}],
    )
    rep_ready = preference_insights.analyze(lib, genre="executive_report")
    assert rep_ready["actionable"] == 1
    prop = rep_ready["proposals"][0]

    # Unconfirmed apply rejected
    with pytest.raises(ValueError, match="insight_confirmation_required"):
        preference_insights.apply_insight(lib, prop["proposal_id"], sha256_digest=prop["proposal_sha256"], confirmed=False)

    # Wrong sha rejected
    with pytest.raises(ValueError, match="proposal_confirmation_mismatch"):
        preference_insights.apply_insight(lib, prop["proposal_id"], sha256_digest="0" * 64, confirmed=True)

    # New evidence changes digest -> stale sha rejected
    old_id, old_sha = prop["proposal_id"], prop["proposal_sha256"]
    _insert_pattern_outcome(
        lib, delivery="d_e4", group_id="e4", genre="executive_report", pattern_id=pid,
        outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 34.0}],
    )
    with pytest.raises(ValueError):
        preference_insights.apply_insight(lib, old_id, sha256_digest=old_sha, confirmed=True)

    # Fresh apply succeeds, preserves parent pattern, and activates derived pattern
    fresh = preference_insights.analyze(lib, genre="executive_report")["proposals"][0]
    applied = preference_insights.apply_insight(
        lib, fresh["proposal_id"], sha256_digest=fresh["proposal_sha256"], confirmed=True, genre="executive_report"
    )
    assert applied["status"] == "applied"
    assert applied["result"] == "added"
    with closing(sqlite3.connect(lib)) as conn:
        orig_row = conn.execute(
            "SELECT origin FROM design_origins WHERE id = ?", (fresh["derived_pattern_id"],)
        ).fetchone()
    assert orig_row and orig_row[0] == "insight"
    active_ids = {p["pattern_id"] for p in pattern_store.read_patterns(lib, "executive_report")}
    assert pid in active_ids, "Parent pattern must be preserved"
    assert fresh["derived_pattern_id"] in active_ids, "Derived pattern must be active"


def test_retire_pattern_and_layout_with_symmetric_restore(tmp_path: Path) -> None:
    lib = tmp_path / "lib.sqlite"
    pid, lid = _seed_pattern_lib(lib)

    # 4 replaced deliveries (<5) -> insufficient_evidence
    for i in range(4):
        _insert_pattern_outcome(lib, delivery=f"dp{i}", group_id=f"gp{i}", genre="executive_report", pattern_id=pid, outcome="replaced")
        _insert_layout_outcome(lib, delivery=f"dl{i}", group_id=f"gl{i}", genre="executive_report", layout_id=lid, outcome="replaced")
    rep4 = preference_insights.analyze(lib)
    assert rep4["actionable"] == 0
    assert len(rep4["proposals"]) == 2
    assert all(p["status"] == "insufficient_evidence" for p in rep4["proposals"])

    # 5th replaced delivery -> both become requires_confirmation
    _insert_pattern_outcome(lib, delivery="dp4", group_id="gp4", genre="executive_report", pattern_id=pid, outcome="replaced")
    _insert_layout_outcome(lib, delivery="dl4", group_id="gl4", genre="executive_report", layout_id=lid, outcome="replaced")
    rep5 = preference_insights.analyze(lib)
    assert rep5["actionable"] == 2

    p_ret = next(p for p in rep5["proposals"] if p["type"] == "retire_pattern")
    l_ret = next(p for p in rep5["proposals"] if p["type"] == "retire_layout")

    res_p = preference_insights.apply_insight(lib, p_ret["proposal_id"], sha256_digest=p_ret["proposal_sha256"], confirmed=True)
    res_l = preference_insights.apply_insight(lib, l_ret["proposal_id"], sha256_digest=l_ret["proposal_sha256"], confirmed=True)
    assert res_p["status"] == "applied"
    assert res_l["status"] == "applied"
    assert pid not in {p["pattern_id"] for p in pattern_store.read_patterns(lib, "executive_report")}
    assert lid not in {x["layout_id"] for x in personal_library.recall("executive_report", lib)}

    # Unconfirmed restore must fail
    with pytest.raises(ValueError, match="confirmation"):
        pattern_store.catalog(lib, restore=pid, confirmed=False)
    with pytest.raises(ValueError, match="confirmation"):
        personal_library.layout_info(lib, lid, restore=True, confirmed=False)

    # Confirmed symmetric restore re-activates both!
    rest_p = pattern_store.catalog(lib, restore=pid, confirmed=True)
    rest_l = personal_library.layout_info(lib, lid, restore=True, confirmed=True)
    assert rest_p == {"pattern_id": pid, "active": True}
    assert rest_l["active"] is True
    assert pid in {p["pattern_id"] for p in pattern_store.read_patterns(lib, "executive_report")}
    assert lid in {x["layout_id"] for x in personal_library.recall("executive_report", lib)}


def test_outline_ruling_sanitized_aggregation_and_judgment_confirmation(tmp_path: Path) -> None:
    archive_db = tmp_path / "archive.sqlite"
    events = tmp_path / "events.jsonl"
    judgments = tmp_path / "judgments.jsonl"

    # Record 3 independent deliveries (+ 1 rebuild of deck1 sharing delivery_group_id)
    for gen, fin, gid in [
        ("gen1_a", "fin1_a", "grp_deck_1"),
        ("gen1_b", "fin1_b", "grp_deck_1"),  # same delivery_group_id -> deduplicated!
        ("gen2", "fin2", "grp_deck_2"),
        ("gen3", "fin3", "grp_deck_3"),
    ]:
        record_outline_outcome(
            archive_db,
            events,
            {
                "generated_sha256": gen,
                "finalized_sha256": fin,
                "signals": [
                    {
                        "genre": "executive_report",
                        "delivery_group_id": gid,
                        "kind": "slide_moved",
                        "intent": "metrics",
                        "direction": "earlier",
                        "move_scope": "within_part",
                        "from_band": "mid",
                        "to_band": "early",
                    }
                ],
            },
        )

    rep = preference_insights.analyze(None, genre="executive_report", archive_db=archive_db)
    assert rep["actionable"] == 1
    prop = rep["proposals"][0]
    assert prop["type"] == "outline_ruling"
    assert prop["evidence"]["support"] == 3  # 4 rows, 3 independent groups!
    assert prop["status"] == "requires_confirmation"
    # Ensure zero raw titles/paths leak into proposal
    serialized = json.dumps(prop, ensure_ascii=False)
    assert "gen1_a" not in serialized and "fin1_a" not in serialized

    applied = preference_insights.apply_insight(
        None,
        prop["proposal_id"],
        sha256_digest=prop["proposal_sha256"],
        confirmed=True,
        genre="executive_report",
        archive_db=archive_db,
        judgments_path=judgments,
    )
    assert applied["status"] == "applied"
    assert judgments.is_file()
    lines = [json.loads(line) for line in judgments.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["page_type"] == "deck_outline"
    assert lines[0]["genre"] == "executive_report"


def test_agent_harness_insights_capability_and_consent_enforcement(tmp_path: Path) -> None:
    _act, caps, code = agent_harness._execute(json.dumps({"schema": agent_harness.SCHEMA, "action": "capabilities", "parameters": {}}))
    assert code == 0
    actions = caps["metrics"]["actions"]
    assert "insights" in actions
    assert actions["insights"]["if"] == {"required": ["apply"]}
    assert "confirmed" in actions["insights"]["then"]["required"]
    assert "sha256" in actions["insights"]["then"]["required"]

    lib = tmp_path / "lib.sqlite"
    pid, _ = _seed_pattern_lib(lib)
    for i in range(3):
        _insert_pattern_outcome(
            lib, delivery=f"d{i}", group_id=f"g{i}", genre="executive_report", pattern_id=pid,
            outcome="adjusted", changes=[{"field": "value_pt", "before": 28.0, "after": 36.0}],
        )

    # Read-only invocation via agent_harness
    _act, preview_res, code_p = agent_harness._execute(
        json.dumps({"schema": agent_harness.SCHEMA, "action": "insights", "parameters": {"library": str(lib), "genre": "executive_report"}})
    )
    assert code_p == 0 and preview_res["status"] == "passed"
    assert preview_res["metrics"]["actionable"] == 1
    prop = preview_res["metrics"]["proposals"][0]

    # Calling apply without confirmed=True must fail cleanly
    _act, blocked, code_b = agent_harness._execute(
        json.dumps({
            "schema": agent_harness.SCHEMA,
            "action": "insights",
            "parameters": {"library": str(lib), "genre": "executive_report", "apply": prop["proposal_id"], "sha256": prop["proposal_sha256"]},
        })
    )
    assert code_b != 0 and blocked["status"] != "passed"

    # Calling apply with confirmed=True & exact sha256 succeeds
    _act, ok, code_ok = agent_harness._execute(
        json.dumps({
            "schema": agent_harness.SCHEMA,
            "action": "insights",
            "parameters": {
                "library": str(lib),
                "genre": "executive_report",
                "apply": prop["proposal_id"],
                "sha256": prop["proposal_sha256"],
                "confirmed": True,
            },
        })
    )
    assert code_ok == 0 and ok["status"] == "passed"
    assert ok["metrics"]["status"] == "applied"
