"""v5.2.0 Workstream 3 tests: multi-slot media reuse, pdf_crop bridge, scope isolation, and --no-local-store CLI."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import agent_harness
import hermes_ppt
import html_fact_inject
import image_handoff
import library_db

ENTRY = ROOT / "tools" / "agent_harness.py"


def _make_img(path: Path, size=(800, 600), color=(20, 80, 160), mode="RGB") -> tuple[Path, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new(mode, size, color)
    im.save(path, format="PNG")
    return path, sha256(path.read_bytes()).hexdigest()


def test_multi_slot_media_requests_v2_and_three_images_on_one_page(tmp_path):
    proj = tmp_path / "proj"
    (proj / "archetypes").mkdir(parents=True)
    # One slide with 3 distinct media slots from blueprint/2 archetype
    arc_receipt = {
        "page_id": "p01",
        "archetype_id": "arc_multi3",
        "needs_image": True,
        "html_file": "01_p01.html",
        "html_sha256": "unused",
        "facts_sha256": None,
        "image_requests": [
            {"slot_id": "p01_hero", "block_id": "hero", "box": [0.05, 0.2, 0.28, 0.5], "policy": "photo"},
            {"slot_id": "p01_chart", "block_id": "chart_img", "box": [0.36, 0.2, 0.28, 0.5], "policy": "chart"},
            {"slot_id": "p01_logo", "block_id": "logo", "box": [0.68, 0.2, 0.25, 0.5], "policy": "logo", "transparent_bg": True},
        ],
    }
    (proj / "archetypes" / "p01.json").write_text(json.dumps(arc_receipt), encoding="utf-8")

    reqs = image_handoff.collect_media_requests(proj)
    assert reqs["schema"] == "memoppt.media-requests/2"
    assert [r["slot_id"] for r in reqs["requests"]] == ["p01_hero", "p01_chart", "p01_logo"]
    assert reqs["requests"][1]["suggested_fit"] == "contain"
    assert reqs["requests"][2]["suggested_fit"] == "contain"

    img1, sha1 = _make_img(tmp_path / "a.png", (900, 900), (10, 40, 120))
    img2, sha2 = _make_img(tmp_path / "b.png", (800, 800), (40, 120, 60))
    img3, sha3 = _make_img(tmp_path / "c.png", (600, 600), (200, 20, 20, 180), mode="RGBA")

    manifest_p = tmp_path / "assets_v2.json"
    manifest_p.write_text(
        json.dumps({
            "schema": "memoppt.assets/2",
            "project_id": "proj",
            "scope": "client:alpha",
            "assets": [
                {"request_id": reqs["requests"][0]["request_id"], "page_id": "p01", "slot_id": "p01_hero",
                 "block_id": "hero", "asset_id": "a1", "source": "user_supplied", "path": "a.png",
                 "sha256": sha1, "license": "user_supplied", "fit_mode": "cover", "focal": [0.5, 0.3]},
                {"request_id": reqs["requests"][1]["request_id"], "page_id": "p01", "slot_id": "p01_chart",
                 "block_id": "chart_img", "asset_id": "a2", "source": "pdf_crop", "path": "b.png",
                 "sha256": sha2, "license": "source_document", "fit_mode": "auto"},
                {"request_id": reqs["requests"][2]["request_id"], "page_id": "p01", "slot_id": "p01_logo",
                 "block_id": "logo", "asset_id": "a3", "source": "brand_shared", "path": "c.png",
                 "sha256": sha3, "license": "brand_shared", "fit_mode": "auto"},
            ],
        }),
        encoding="utf-8",
    )

    mv = image_handoff.media_verify(manifest_p, requests_payload=reqs)
    assert mv["status"] == "passed" and mv["verified_slots"] == 3
    assert mv["slots"]["p01_hero"]["effective_fit"] == "cover"
    assert mv["slots"]["p01_chart"]["effective_fit"] == "contain"
    assert mv["slots"]["p01_logo"]["effective_fit"] == "contain"
    assert mv["slots"]["p01_logo"]["has_alpha"] is True

    # Inject all 3 slots into one HTML slide and verify object-fit / object-position and strict failure on missing slot
    html_dir = tmp_path / "html"
    html_dir.mkdir()
    slide_html = (
        '<div class="slide">'
        '<img data-asset-slot="p01_hero" style="width:300px;height:300px;object-fit:contain" />'
        '<img data-asset-slot="p01_chart" style="width:300px;height:300px" />'
        '<img data-asset-slot="p01_logo" style="width:200px;height:200px" />'
        '</div>'
    )
    (html_dir / "01_p01.html").write_text(slide_html, encoding="utf-8")
    resolved = image_handoff.supplied(manifest_p, [], requests_payload=reqs)
    asset_map = {
        sid: {"path": e["resolved_path"], "id": e["asset_id"], "fit_mode": e["fit_mode"], "focal": e["focal"]}
        for sid, e in resolved.items()
    }
    inj = html_fact_inject.inject_html_dir(html_dir, tmp_path / "out_ok", resolved_assets=asset_map, strict_assets=True)
    assert inj["status"] == "passed" and inj["metrics"]["assets_bound"] == 3
    out_txt = (tmp_path / "out_ok" / "html" / "01_p01.html").read_text(encoding="utf-8")
    assert "object-fit:cover" in out_txt and "object-position:50.0% 30.0%" in out_txt
    assert 'data-asset-id="a1"' in out_txt and 'data-asset-id="a2"' in out_txt and 'data-asset-id="a3"' in out_txt

    # Missing required slot fails loudly when strict_assets=True
    partial_map = {k: v for k, v in asset_map.items() if k != "p01_logo"}
    inj_fail = html_fact_inject.inject_html_dir(html_dir, tmp_path / "out_fail", resolved_assets=partial_map, strict_assets=True)
    assert inj_fail["status"] == "failed"
    assert any("unbound data-asset-slot='p01_logo'" in p for p in inj_fail["problems"])


def test_media_verify_blocks_low_ppi_and_stale_request_id(tmp_path):
    tiny, sha_tiny = _make_img(tmp_path / "tiny.png", (120, 90), (80, 80, 80))
    reqs = {
        "schema": "memoppt.media-requests/2",
        "project_id": "p",
        "requests": [
            {"request_id": "req_abc", "page_id": "p01", "slot_id": "p01_hero", "block_id": "hero",
             "box": [0.05, 0.1, 0.60, 0.70], "aspect": 1.52, "min_px": [768, 504],
             "policy": "photo", "suggested_fit": "auto", "transparent_bg": False, "required": True},
        ],
    }
    mf = tmp_path / "tiny_manifest.json"
    mf.write_text(json.dumps({
        "schema": "memoppt.assets/2",
        "assets": [{"request_id": "req_abc", "page_id": "p01", "slot_id": "p01_hero",
                    "asset_id": "a_tiny", "path": "tiny.png", "sha256": sha_tiny, "license": "user_supplied"}],
    }), encoding="utf-8")
    mv = image_handoff.media_verify(mf, requests_payload=reqs)
    assert mv["status"] == "failed"
    assert any("low_effective_ppi" in p for p in mv["problems"])

    # Stale request_id rejected loudly
    mf.write_text(json.dumps({
        "schema": "memoppt.assets/2",
        "assets": [{"request_id": "req_OLD", "page_id": "p01", "slot_id": "p01_hero",
                    "asset_id": "a_tiny", "path": "tiny.png", "sha256": sha_tiny, "license": "user_supplied"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="stale_request_id"):
        image_handoff.supplied(mf, [], requests_payload=reqs)


def test_pdf_crop_to_assets_v2_bridge(tmp_path):
    crop_img, crop_sha = _make_img(tmp_path / "crops" / "fig1.png", (960, 600), (30, 90, 150))
    crop_manifest = tmp_path / "crops" / "assets.json"
    crop_manifest.write_text(json.dumps({
        "assets": [{
            "id": "pdf_p04_f01",
            "kind": "pdf_crop",
            "path": "fig1.png",
            "sha256": crop_sha,
            "license": "source_document",
            "source_pdf": "annual_report.pdf",
            "page": 4,
        }]
    }), encoding="utf-8")
    out_mf = tmp_path / "bridged_assets_v2.json"
    bridged = image_handoff.pdf_crop_to_assets(
        crop_manifest, {"pdf_p04_f01": "p02_fig"}, project_id="q4_deck", scope="client:acme", out_path=out_mf
    )
    assert bridged["schema"] == "memoppt.assets/2"
    assert bridged["assets"][0]["source"] == "pdf_crop"
    assert bridged["assets"][0]["fit_mode"] == "contain"
    assert bridged["assets"][0]["license"] == "source_document"
    mv = image_handoff.media_verify(out_mf)
    assert mv["status"] == "passed" and mv["verified_slots"] == 1


def test_library_db_scope_isolation_zero_cross_client_leak(tmp_path):
    db = tmp_path / "lib.sqlite"
    dir_a = tmp_path / "client_a"
    dir_b = tmp_path / "client_b"
    dir_shared = tmp_path / "shared"
    _make_img(dir_a / "wafer_line_alpha.png", (800, 600), (10, 20, 30))
    _make_img(dir_b / "wafer_line_beta.png", (800, 600), (200, 40, 50))
    _make_img(dir_shared / "wafer_brand_badge.png", (800, 600), (40, 180, 90))

    library_db.ingest_assets_dir(db, dir_a, root_alias="client_a", scope="client:a")
    library_db.ingest_assets_dir(db, dir_b, root_alias="client_b", scope="client:b")
    library_db.ingest_assets_dir(db, dir_shared, root_alias="shared", scope="brand_shared")

    res_a = library_db.query_assets_db(db, query="wafer", scope="client:a")
    rels_a = {c["rel_path"] for c in res_a["candidates"]}
    assert "wafer_line_alpha.png" in rels_a
    assert "wafer_brand_badge.png" in rels_a
    assert "wafer_line_beta.png" not in rels_a

    res_b = library_db.query_assets_db(db, query="wafer", scope="client:b")
    rels_b = {c["rel_path"] for c in res_b["candidates"]}
    assert "wafer_line_beta.png" in rels_b
    assert "wafer_brand_badge.png" in rels_b
    assert "wafer_line_alpha.png" not in rels_b

    res_c = library_db.query_assets_db(db, query="wafer", scope="client:c_unknown")
    rels_c = {c["rel_path"] for c in res_c["candidates"]}
    assert rels_c == {"wafer_brand_badge.png"}


def test_no_local_store_hermes_mode_never_creates_or_reads_sqlite(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("MEMOPPT_HOST", "hermes")

    proj = tmp_path / "hermes_proj"
    rep = hermes_ppt.cmd_prepare(proj, "executive_report", no_local_store=True)
    assert rep["status"] == "passed"
    assert rep["context"]["store_mode"] == "none"
    assert rep["context"]["personal_layouts"] == []
    assert not (fake_home / ".memoppt").exists()

    # Conflict check: passing --db or --library with --no-local-store raises loudly
    with pytest.raises(ValueError, match="no_local_store_conflicts"):
        hermes_ppt.cmd_prepare(proj, "executive_report", library=tmp_path / "x.sqlite", no_local_store=True)

    # resolve --requests-only works with zero payload and zero DB
    (proj / "archetypes").mkdir(parents=True)
    (proj / "archetypes" / "p01.json").write_text(json.dumps({
        "page_id": "p01", "archetype_id": "arc_1", "needs_image": True,
        "image_requests": [{"slot_id": "p01_hero", "block_id": "hero", "box": [0.5, 0.2, 0.4, 0.6]}],
    }), encoding="utf-8")
    r_rep = hermes_ppt.cmd_resolve(proj, None, requests_only=True, no_local_store=True)
    assert r_rep["status"] == "passed"
    assert r_rep["metrics"]["request_count"] == 1
    assert r_rep["metrics"]["media_requests"]["schema"] == "memoppt.media-requests/2"


def test_agent_harness_capabilities_registers_all_v52_formats():
    proc = subprocess.run([sys.executable, str(ENTRY), "capabilities"], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    assert out["status"] == "passed"
    fmts = set(out["metrics"]["formats"])
    for expected in (
        "memoppt.assets/2",
        "memoppt.media-requests/2",
        "memoppt.edit-events/1",
        "memoppt.edit-map/1",
        "memoppt.prefs/1",
    ):
        assert expected in fmts
    assert "media-verify" in out["metrics"]["actions"]
    assert "emit_only" in out["metrics"]["actions"]["feedback"]["properties"]
    assert "no_local_store" in out["metrics"]["actions"]["prepare"]["properties"]
    assert "requests_only" in out["metrics"]["actions"]["resolve"]["properties"]
    assert out["version"] == "5.2.0"


def test_end_to_end_hermes_pure_vs_local_sqlite_parity_and_slot_brief_prefs(tmp_path):
    """Same 3 edit deliveries through Hermes pure path vs local SQLite yield byte-identical proposal_sha256,
    and feeding that prefs/1 into `slot-brief --prefs --no-local-store` tightens title_chars with zero SQLite."""
    import image_store
    import preference_insights

    events = [
        {
            "event_id": f"ev_parity_{i}",
            "delivery_sha": f"deliv_{i}",
            "delivery_group_id": f"group_{i}",
            "scope_id": "client:acme",
            "genre": "executive_report",
            "archetype_id": "arc_demo",
            "block_id": "b01",
            "block_kind": "text",
            "role": "title",
            "signal": "text_shortened",
            "field": "title_chars",
            "before": 28,
            "after": 15,
            "delta_ratio": 0.5357,
            "bucket": "0.4-0.6",
            "confidence": "A",
            "is_repair": False,
        }
        for i in range(1, 4)
    ]

    # 1) Hermes pure-function path (via CLI `insights --events --no-local-store`)
    ev_file = tmp_path / "events.json"
    ev_file.write_text(json.dumps({"schema": "memoppt.edit-events/1", "scope_id": "client:acme", "events": events}), encoding="utf-8")
    p_pure = subprocess.run(
        [sys.executable, str(ENTRY), "insights", "--events", str(ev_file), "--scope", "client:acme", "--no-local-store"],
        capture_output=True, text=True, check=True,
    )
    pure_prefs = json.loads(p_pure.stdout)["metrics"]

    # 2) Coding Agent local SQLite path
    db = tmp_path / "local_layouts.sqlite"
    image_store.ingest_edit_events(db, {"scope_id": "client:acme", "events": events})
    local_prefs = image_store.export_prefs_snapshot(db, scope_id="client:acme")

    assert pure_prefs["proposal_sha256"] == local_prefs["proposal_sha256"]
    assert pure_prefs["rules"] == local_prefs["rules"]
    assert pure_prefs["rules"][0]["status"] == "active"
    assert pure_prefs["rules"][0]["value"] == 15

    # 3) Feed external prefs/1 into `slot-brief --blueprint --prefs --no-local-store`
    bp_file = tmp_path / "bp.json"
    bp_file.write_text(json.dumps({
        "schema": "memoppt.blueprint/2",
        "source_content": "excluded",
        "style": {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
                  "primary": "#1E3A8A", "accent": "#DC2626", "text": "#0F172A", "muted": "#475569"},
        "blocks": [
            {"id": "b01", "kind": "text", "box": [0.04, 0.04, 0.92, 0.14], "props": {"variant": "title"}},
            {"id": "b02", "kind": "text", "box": [0.04, 0.22, 0.92, 0.68], "props": {"variant": "prose"}},
        ],
        "relations": [],
    }), encoding="utf-8")
    prefs_file = tmp_path / "prefs.json"
    prefs_file.write_text(json.dumps({k: v for k, v in pure_prefs.items() if k != "action"}), encoding="utf-8")

    p_brief = subprocess.run(
        [sys.executable, str(ENTRY), "slot-brief", "--blueprint", str(bp_file), "--prefs", str(prefs_file), "--no-local-store"],
        capture_output=True, text=True, check=True,
    )
    brief = json.loads(p_brief.stdout)["metrics"]
    b01_slot = brief["slots_by_id"]["b01"]
    assert b01_slot["budget"]["title_chars"][2] <= 15
    assert pure_prefs["rules"][0]["rule_id"] in brief["prefs_applied"]["rule_ids"]
    assert len(brief["prefs_applied"]["prefs_sha256"]) == 64

