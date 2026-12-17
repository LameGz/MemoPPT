"""Reproduce the four-block slot-brief leak with an existing, readable local library."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import agent_harness
import edit_events
import image_store
import personal_library


def invoke(action, **parameters):
    _, report, code = agent_harness._execute(json.dumps({
        "schema": "memoppt.agent/1", "action": action, "parameters": parameters,
    }))
    assert code == (0 if report["status"] == "passed" else 2), report
    return report


@pytest.fixture()
def library(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMOPPT_HOST", raising=False)
    monkeypatch.setenv("MEMOPPT_HOME", str(tmp_path))
    bp = {
        "schema": "memoppt.blueprint/2", "source_content": "excluded",
        "style": {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
                  "primary": "#1E3A8A", "accent": "#DC2626", "text": "#0F172A", "muted": "#475569"},
        "blocks": [{"id": f"b{i}", "kind": "text", "box": [0.04, 0.04 + i * .21, .92, .16],
                    "props": {"variant": "prose"}} for i in range(4)], "relations": [],
    }
    (tmp_path / "bp.json").write_text(json.dumps(bp), encoding="utf-8")
    db = tmp_path / "layouts.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        image_store.initialize(con)
        con.execute("""INSERT INTO image_archetypes
            (archetype_id, genre, archetype, origin, geometry_basis, spec_json, verification_json,
             source_digest, compiler_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("arc_a", "general", "flow", "image_host_inferred", "host_estimated",
                     json.dumps(bp), "{}", "", "5.2.0"))
    return str(db)


def forbid_store(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("external mode must not resolve a personal profile or open SQLite")
    monkeypatch.setattr(personal_library, "library_path", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)


@pytest.mark.parametrize("explicit", [True, False])
def test_host_rejects_existing_archetype_before_path_or_sqlite(tmp_path, library, monkeypatch, explicit):
    kwargs = {"library": library} if explicit else {}
    local = invoke("slot-brief", id="arc_a", **kwargs)
    assert len(local["metrics"]["slots_by_id"]) == 4
    forbid_store(monkeypatch)
    monkeypatch.setenv("MEMOPPT_HOST", "hermes")
    for options in ({}, {"no_local_store": True}, {"store": "local"}):
        denied = invoke("slot-brief", id="arc_a", **kwargs, **options)
        assert denied["problems"] == ["no_local_store_requires_blueprint_path"]
        brief = invoke("slot-brief", blueprint=str(tmp_path / "bp.json"), **kwargs, **options)
        assert brief["metrics"]["slots_by_id"] == local["metrics"]["slots_by_id"]


@pytest.mark.parametrize("mode", [{"store": "none"}, {"no_local_store": True}, {"store": "local", "no_local_store": True}])
def test_explicit_isolation_and_external_prefs(tmp_path, library, monkeypatch, mode):
    forbid_store(monkeypatch)
    prefs = tmp_path / "prefs.json"
    prefs.write_text(json.dumps({"schema": "memoppt.prefs/1", "rules": []}), encoding="utf-8")
    for options in (mode, {"prefs": str(prefs)}):
        err = invoke("slot-brief", id="arc_a", library=library, **options)
        assert err["problems"] == ["no_local_store_requires_blueprint_path"]
        assert invoke("slot-brief", blueprint=str(tmp_path / "bp.json"), library=library, **options)["status"] == "passed"


@pytest.mark.parametrize("host,options", [("hermes", {}), ("", {"no_local_store": True}), ("", {"store": "none"})])
def test_host_feedback_and_insights_only_accept_stateless_paths(tmp_path, library, monkeypatch, host, options):
    monkeypatch.setenv("MEMOPPT_HOST", host)
    forbid_store(monkeypatch)
    monkeypatch.setattr(edit_events, "diff_pptx_edits", lambda *a, **kw: {"schema": "memoppt.edit-events/1", "events": []})
    result = invoke("feedback", generated="draft.pptx", final="final.pptx", library=library, **options)
    assert result["metrics"]["schema"] == "memoppt.edit-events/1"
    assert invoke("insights", library=library, **options)["problems"] == ["no_local_store_requires_events"]
    assert invoke("insights", apply="proposal", **options)["problems"] == ["no_local_store_conflicts_with_apply_or_db"]
    events = tmp_path / "events.json"
    events.write_text('{"events":[]}', encoding="utf-8")
    assert invoke("insights", events=str(events), **options)["status"] == "passed"
    for action, args in (("recipe", {"id": "arc_a"}),
                         ("apply-archetype", {"project": str(tmp_path), "id": "arc_a", "bindings": "bind.json"})):
        denied = invoke(action, library=library, **args, **options)
        assert denied["problems"] == ["local_store_required_for_archetype_or_style"]


@pytest.mark.parametrize("fmt", ["json", "jsonl", "array"])
def test_host_insights_preserves_delivery_and_customer_on_event_envelopes(tmp_path, monkeypatch, fmt):
    monkeypatch.setenv("MEMOPPT_HOST", "hermes")
    forbid_store(monkeypatch)
    batches = [{"scope_id": scope, "delivery_group_id": group, "events": [
        {"signal": "text_shortened", "confidence": "A", "role": "title", "after": size}
    ]} for scope, group, size in [("companyA", "g1", 14), ("companyA", "g1", 14), ("companyB", "g2", 8)]]
    source = tmp_path / "events.json"
    text = {"json": json.dumps(batches[0], indent=2), "array": json.dumps(batches),
            "jsonl": "\n".join(json.dumps(batch) for batch in batches)}[fmt]
    source.write_text(text, encoding="utf-8")
    result = invoke("insights", events=str(source), scope="companyA")
    rule, = result["metrics"]["rules"]
    assert (rule["scope"], rule["support"], rule["value"]) == ("companyA", 1, 14)
    other = invoke("insights", events=str(source), scope="companyB")["metrics"]["rules"]
    assert [r["value"] for r in other] == ([] if fmt == "json" else [8])


def test_host_preflight_disallows_an_explicit_db_for_all_build_stages(tmp_path, library, monkeypatch):
    monkeypatch.setenv("MEMOPPT_HOST", "Hermes")
    forbid_store(monkeypatch)
    for action, args in (("prepare", {"genre": "general"}), ("resolve", {"requests_only": True}),
                         ("build", {"output": str(tmp_path / "out.pptx")})):
        report = invoke(action, db=library, project=str(tmp_path), **args)
        assert report["problems"][0].startswith("no_local_store_conflicts_with_db"), report


def test_capabilities_distinguish_host_inputs_from_the_local_adapter(monkeypatch):
    forbid_store(monkeypatch)
    monkeypatch.setenv("MEMOPPT_HOST", "hermes")
    actions = invoke("capabilities")["metrics"]["actions"]
    assert "id" not in actions["slot-brief"]["properties"]
    assert "blueprint" in actions["slot-brief"]["required"]
    assert "events" in actions["insights"]["required"]
    assert actions["feedback"]["if"] is False
    monkeypatch.delenv("MEMOPPT_HOST")
    actions = invoke("capabilities")["metrics"]["actions"]
    assert actions["slot-brief"]["oneOf"] == [{"required": ["id"]}, {"required": ["blueprint"]}]
    assert "events" not in actions["insights"]["required"]
    assert "confirmed" in actions["feedback"]["then"]["required"]
