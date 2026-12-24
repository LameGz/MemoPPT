#!/usr/bin/env python3
"""Tests for tools/delivery_state.py (evidence invalidation & honest finalization)."""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import delivery_state as ds  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_fake_pptx(path: Path, body: bytes = b"slide-1") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("ppt/slides/slide1.xml", body)
    return _sha(path)


def _seed_project(
    tmp_path: Path,
    *,
    gate_status: str = "passed",
    renderer: str = "powerpoint_com",
    visual_verified: bool = True,
    design_plan_blocking: list[str] | None = None,
    package_guard_status: str = "passed",
    include_review: bool = True,
) -> Path:
    proj = tmp_path / "proj"
    raw_html_dir = proj / "html"
    rend_html_dir = proj / "render_work" / "html"
    assets_dir = proj / "assets"
    gate_dir = proj / "gate_work"
    audit_dir = gate_dir / "audit"
    review_dir = gate_dir / "review"

    for d in (raw_html_dir, rend_html_dir, assets_dir, audit_dir, review_dir):
        d.mkdir(parents=True, exist_ok=True)

    raw_slide = raw_html_dir / "01.html"
    raw_slide.write_text("<html><body><h1>Original</h1></body></html>", encoding="utf-8")
    rend_slide = rend_html_dir / "01.html"
    rend_slide.write_text("<html><body><h1>Original</h1></body></html>", encoding="utf-8")
    facts = proj / "facts.json"
    facts.write_text('{"rev": "100"}', encoding="utf-8")
    tokens = proj / "tokens.css"
    tokens.write_text(":root { --brand: #123456; }", encoding="utf-8")
    asset_img = assets_dir / "hero.png"
    asset_img.write_bytes(b"\x89PNG\r\n\x1a\nfakeimg")
    assets_json = proj / "assets.json"
    assets_json.write_text(json.dumps({"assets": [{"id": "a1", "path": "assets/hero.png"}]}), encoding="utf-8")

    pptx = proj / "out.pptx"
    pptx_sha = _make_fake_pptx(pptx)

    scene = gate_dir / "scene.json"
    scene.write_text('{"slides": [{"source_html": "01.html"}]}', encoding="utf-8")

    manifest = {
        "schema_version": "3.0.0",
        "path_mode": "relative_to_manifest",
        "pptx_path": "../../out.pptx",
        "pptx": {"sha256": pptx_sha, "slides": 1, "slide_fingerprints": {"1": "fp1"}},
        "scene_path": "../scene.json",
        "scene_sha256": _sha(scene),
        "html_dir": "../../render_work/html",
        "sources": {"01.html": _sha(rend_slide)},
        "backgrounds": {},
    }
    (audit_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    stages = {
        "html_to_scene": {"status": "passed"},
        "asset_provenance": {"status": "passed"},
        "deck_lint": {"status": "passed"},
        "scene_to_pptx": {"status": "passed"},
        "pptx_package_guard": {"status": package_guard_status},
        "pptx_text_coverage": {"status": "passed"},
        "export_manifest": {"status": "passed", "metrics": {"pptx_sha256": pptx_sha}},
        "render_pptx": (
            {"status": "skipped", "metrics": {"renderer": "none", "smoke_only": True, "slides_rendered": 0}}
            if gate_status == "passed_unverified"
            else {
                "status": "passed",
                "metrics": {
                    "renderer": renderer,
                    "smoke_only": renderer != "powerpoint_com",
                    "slides_rendered": 1,
                },
            }
        ),
        "visual_diff": (
            {"status": "skipped"}
            if gate_status == "passed_unverified"
            else {"status": "passed" if gate_status == "passed" else "passed_smoke"}
        ),
        **({"contact_sheets": {"status": "passed"}} if include_review else {}),
    }
    if design_plan_blocking is not None:
        (proj / "design_plan.json").write_text(json.dumps({"pages": [{"page_id": "p01"}]}), encoding="utf-8")
        stages["design_plan_lint"] = {
            "status": "failed" if design_plan_blocking else "passed",
            "metrics": {
                "blocking_status": "failed" if design_plan_blocking else "passed",
                "pages": [
                    {
                        "page_id": "p01",
                        "findings": list(design_plan_blocking),
                        "blocking_findings": list(design_plan_blocking),
                    }
                ],
            },
        }

    review_index_path = review_dir / "review_index.json"
    if include_review:
        sheet = review_dir / "contact_01.png"
        sheet.write_bytes(b"\x89PNG\r\n\x1a\nsheet")
        review_index_path.write_text(
            json.dumps({
                "schema": "memoppt.review-index/1",
                "source_kind": "rendered_pptx" if gate_status != "passed_unverified" else "ref_preview",
                "slide_count": 1,
                "sheet_count": 1,
                "sheets": [{"path": "contact_01.png", "slides": [1]}],
                "slides": [{"page": 1, "sheet": "contact_01.png"}],
                "high_risk_slides": [],
            }),
            encoding="utf-8",
        )

    gate = {
        "status": gate_status,
        "metrics": {
            "work_dir": str(gate_dir),
            "renderer": renderer,
            "visual_verified": visual_verified,
            **({"review_index": "review/review_index.json"} if include_review else {}),
        },
        "stages": stages,
    }
    (audit_dir / "gate.json").write_text(json.dumps(gate), encoding="utf-8")

    slot_map_file = proj / "slot_map.json"
    slot_map_file.write_text(
        json.dumps({"output_pptx": str(pptx), "output_sha256": pptx_sha, "slides": [{"page_num": 1, "page_id": "p01"}]}),
        encoding="utf-8",
    )

    ds.write_source_snapshot(
        proj,
        html_dir=raw_html_dir,
        facts_path=facts,
        tokens_path=tokens,
        assets_path=assets_json,
        design_plan_path=(proj / "design_plan.json" if (proj / "design_plan.json").is_file() else None),
        pptx_sha256=pptx_sha,
        slot_map_path=slot_map_file,
    )
    return proj


def test_formal_powerpoint_finalize_and_raw_source_invalidation(tmp_path):
    proj = _seed_project(tmp_path, gate_status="passed", renderer="powerpoint_com", visual_verified=True)
    st = ds.inspect_project(proj)
    assert st["built"] is True
    assert st["source_current"] is True
    assert st["content_verified"] is True
    assert st["visual_verified"] is True
    assert st["review_current"] is True
    assert st["delivery_ready"] is True
    assert st["complete"] is False
    assert st["next_action"] == "finalize"

    rep, code = ds.finalize_project(proj)
    assert code == 0
    assert rep["status"] == "passed"
    assert rep["metrics"]["complete"] is True
    assert rep["metrics"]["delivery_tier"] == "formal"
    assert rep["metrics"]["visual_verified"] is True

    # Editing raw HTML must immediately invalidate source_current, review_current, AND finalized complete state!
    (proj / "html" / "01.html").write_text("<html><body><h1>Edited!</h1></body></html>", encoding="utf-8")
    st2 = ds.inspect_project(proj)
    assert st2["source_current"] is False
    assert st2["review_current"] is False
    assert st2["delivery_ready"] is False
    assert st2["complete"] is False
    assert any("raw_html_changed: 01.html" in r for r in st2["stale_reasons"])
    assert st2["next_action"] == "rebuild_stale_sources"

    # Even --accept-draft MUST NOT waive stale sources.
    rep2, code2 = ds.finalize_project(proj, accept_draft=True)
    assert code2 == 1
    assert rep2["status"] == "failed"


def test_shared_asset_and_facts_edits_invalidate_state(tmp_path):
    proj = _seed_project(tmp_path)
    (proj / "assets" / "hero.png").write_bytes(b"\x89PNG\r\n\x1a\nMODIFIED")
    st = ds.inspect_project(proj)
    assert st["source_current"] is False
    assert st["review_current"] is False
    assert any("asset_changed" in r for r in st["stale_reasons"])

    proj2 = _seed_project(tmp_path / "p2")
    (proj2 / "facts.json").write_text('{"rev": "999"}', encoding="utf-8")
    st2 = ds.inspect_project(proj2)
    assert st2["source_current"] is False
    assert any("source_facts_changed" in r for r in st2["stale_reasons"])


def test_missing_rendered_html_dir_is_not_silently_skipped(tmp_path):
    proj = _seed_project(tmp_path)
    for f in (proj / "render_work" / "html").glob("*"):
        f.unlink()
    (proj / "render_work" / "html").rmdir()
    st = ds.inspect_project(proj)
    assert st["source_current"] is False
    assert any("rendered_html_dir_missing" in r for r in st["stale_reasons"])


def test_wps_smoke_and_unverified_require_explicit_accept_draft_with_honest_codes(tmp_path):
    proj_wps = _seed_project(tmp_path / "wps", gate_status="passed_smoke", renderer="wps_com", visual_verified=False)
    st = ds.inspect_project(proj_wps)
    assert st["delivery_ready"] is False
    assert st["draft_ready"] is True
    assert st["smoke_rendered"] is True
    assert st["requires_user"] is True

    rep_fail, code_fail = ds.finalize_project(proj_wps, accept_draft=False)
    assert code_fail == 1
    assert "visual_not_powerpoint_verified" in rep_fail["blockers"]

    rep_ok, code_ok = ds.finalize_project(proj_wps, accept_draft=True)
    assert code_ok == 3
    assert rep_ok["status"] == "passed_smoke"
    assert rep_ok["metrics"]["complete"] is True
    assert rep_ok["metrics"]["delivery_tier"] == "draft_accepted"
    assert rep_ok["metrics"]["visual_verified"] is False
    assert rep_ok["limitations"]

    proj_skip = _seed_project(tmp_path / "skip", gate_status="passed_unverified", renderer="none", visual_verified=False)
    rep_skip, code_skip = ds.finalize_project(proj_skip, accept_draft=True)
    assert code_skip == 4
    assert rep_skip["status"] == "passed_unverified"
    assert rep_skip["metrics"]["complete"] is True
    assert rep_skip["metrics"]["visual_verified"] is False


def test_accept_draft_cannot_waive_content_or_design_plan_or_manual_edit(tmp_path):
    # 1. Blocking design_plan_lint finding cannot be waived by --accept-draft
    proj_dp = _seed_project(
        tmp_path / "dp",
        gate_status="passed_smoke",
        renderer="wps_com",
        visual_verified=False,
        design_plan_blocking=["missing_chart"],
    )
    rep_dp, code_dp = ds.finalize_project(proj_dp, accept_draft=True)
    assert code_dp == 1
    assert rep_dp["metrics"]["content_verified"] is False

    # 2. Failed package guard cannot be waived by --accept-draft
    proj_pg = _seed_project(
        tmp_path / "pg",
        gate_status="passed_smoke",
        renderer="wps_com",
        visual_verified=False,
        package_guard_status="failed",
    )
    rep_pg, code_pg = ds.finalize_project(proj_pg, accept_draft=True)
    assert code_pg == 1

    # 3. Manual PPTX overwrite outside pipeline cannot be waived by --accept-draft
    proj_ed = _seed_project(tmp_path / "ed", gate_status="passed_smoke", renderer="wps_com", visual_verified=False)
    _make_fake_pptx(proj_ed / "out.pptx", body=b"hand-edited-outside-pipeline")
    rep_ed, code_ed = ds.finalize_project(proj_ed, accept_draft=True)
    assert code_ed == 1
    assert any("pptx_modified_outside_pipeline" in b for b in rep_ed["blockers"])


def test_export_manifest_fails_when_html_dir_is_missing(tmp_path):
    from pptx import Presentation
    from export_manifest import verify_manifest, write_manifest

    proj = tmp_path / "real_manifest_proj"
    html_dir = proj / "html"
    audit_dir = proj / "audit"
    html_dir.mkdir(parents=True)
    audit_dir.mkdir(parents=True)
    slide_html = html_dir / "01.html"
    slide_html.write_text("<html><body>Hi</body></html>", encoding="utf-8")
    scene = proj / "scene.json"
    scene.write_text(json.dumps({"slides": [{"source_html": "01.html"}]}), encoding="utf-8")
    pptx = proj / "deck.pptx"
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.save(pptx)

    manifest = audit_dir / "manifest.json"
    assert write_manifest(manifest, pptx, scene_path=scene, html_dir=html_dir)["status"] == "passed"
    assert verify_manifest(manifest)["status"] == "passed"

    slide_html.unlink()
    html_dir.rmdir()
    rep = verify_manifest(manifest)
    assert rep["status"] == "failed"
    assert any("HTML source directory missing" in p for p in rep["problems"])


def test_agent_harness_finalize_and_status_project_roundtrip(tmp_path):
    import subprocess

    proj = _seed_project(tmp_path, gate_status="passed_smoke", renderer="wps_com", visual_verified=False)
    entry = TOOLS / "agent_harness.py"

    st_res = subprocess.run(
        [sys.executable, str(entry), "status", "--project", str(proj)],
        capture_output=True,
        text=True,
        check=True,
    )
    st_data = json.loads(st_res.stdout)
    assert st_data["metrics"]["project"]["draft_ready"] is True
    assert st_data["metrics"]["next_action"] == "verify_with_powerpoint_or_finalize_draft"

    fin_res = subprocess.run(
        [sys.executable, str(entry), "finalize", "--project", str(proj), "--accept-draft"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fin_res.returncode == 3
    fin_data = json.loads(fin_res.stdout)
    assert fin_data["status"] == "passed_smoke"
    assert fin_data["metrics"]["complete"] is True
    assert fin_data["metrics"]["visual_verified"] is False


def test_audit_regressions_spoofed_gate_deleted_snapshot_tampered_slot_map_and_multirun(tmp_path):
    # P0-1: Stale/spoofed gate.json (visual_diff failed or export_manifest sha mismatch) cannot claim visual_verified
    proj1 = _seed_project(tmp_path / "spoof", gate_status="passed", renderer="powerpoint_com", visual_verified=True)
    gate_p = proj1 / "gate_work" / "audit" / "gate.json"
    gate_obj = json.loads(gate_p.read_text(encoding="utf-8"))
    gate_obj["stages"]["visual_diff"]["status"] = "failed"
    gate_p.write_text(json.dumps(gate_obj), encoding="utf-8")
    st1 = ds.inspect_project(proj1)
    assert st1["visual_verified"] is False
    rep1, code1 = ds.finalize_project(proj1, accept_draft=False)
    assert code1 == 1

    gate_obj["stages"]["visual_diff"]["status"] = "passed"
    gate_obj["stages"]["export_manifest"]["metrics"]["pptx_sha256"] = "0" * 64
    gate_p.write_text(json.dumps(gate_obj), encoding="utf-8")
    rep1b, code1b = ds.finalize_project(proj1, accept_draft=True)
    assert code1b == 1
    assert rep1b["metrics"]["visual_verified"] is False

    # P0-2: Deleting source_snapshot.json MUST invalidate source_current & block finalize --accept-draft
    proj2 = _seed_project(tmp_path / "delsnap")
    (proj2 / "gate_work" / "audit" / "source_snapshot.json").unlink()
    st2 = ds.inspect_project(proj2)
    assert st2["source_current"] is False
    assert "source_snapshot_missing" in st2["stale_reasons"]
    _, code2 = ds.finalize_project(proj2, accept_draft=True)
    assert code2 == 1

    # P0-3: Removing asset_provenance stage when assets.json exists MUST fail content_verified
    proj3 = _seed_project(tmp_path / "noap", gate_status="passed_smoke", renderer="wps_com", visual_verified=False)
    gp3 = proj3 / "gate_work" / "audit" / "gate.json"
    g3 = json.loads(gp3.read_text(encoding="utf-8"))
    del g3["stages"]["asset_provenance"]
    gp3.write_text(json.dumps(g3), encoding="utf-8")
    st3 = ds.inspect_project(proj3)
    assert st3["content_verified"] is False
    _, code3 = ds.finalize_project(proj3, accept_draft=True)
    assert code3 == 1

    # P1-4: Clearing slot_map slides MUST invalidate slot_map_current, source_current, review_current, complete
    proj4 = _seed_project(tmp_path / "slotmap")
    assert ds.finalize_project(proj4)[1] == 0
    sm4 = json.loads((proj4 / "slot_map.json").read_text(encoding="utf-8"))
    sm4["slides"] = []
    (proj4 / "slot_map.json").write_text(json.dumps(sm4), encoding="utf-8")
    st4 = ds.inspect_project(proj4)
    assert st4["slot_map_current"] is False
    assert st4["source_current"] is False
    assert st4["review_current"] is False
    assert st4["complete"] is False

    # P1-5: Multi-run gate_work/run_2 missing review_index MUST NOT fall back to first-run gate_work/review
    proj5 = _seed_project(tmp_path / "multirun")
    run2 = proj5 / "gate_work" / "run_2"
    run2.mkdir()
    gp5 = proj5 / "gate_work" / "audit" / "gate.json"
    g5 = json.loads(gp5.read_text(encoding="utf-8"))
    g5["metrics"]["work_dir"] = str(run2)
    gp5.write_text(json.dumps(g5), encoding="utf-8")
    st5 = ds.inspect_project(proj5)
    assert st5["review_current"] is False

    # P2-10: Malformed nested manifest must not raise AttributeError
    proj6 = _seed_project(tmp_path / "malformed")
    (proj6 / "gate_work" / "audit" / "manifest.json").write_text(json.dumps({"pptx": "bad", "pptx_path": 123}), encoding="utf-8")
    st6 = ds.inspect_project(proj6)
    assert st6["built"] is False
    assert "manifest_malformed_pptx_entry" in st6["stale_reasons"]


def test_second_round_audit_regressions(tmp_path):
    # 1. Missing manifest slides count cannot pass visual_verified or finalize (P0-1)
    p1 = _seed_project(tmp_path / "r1")
    mp1 = p1 / "gate_work" / "audit" / "manifest.json"
    m1 = json.loads(mp1.read_text(encoding="utf-8"))
    del m1["pptx"]["slides"]
    mp1.write_text(json.dumps(m1), encoding="utf-8")
    st1 = ds.inspect_project(p1)
    assert st1["built"] is False
    assert st1["visual_verified"] is False
    assert ds.finalize_project(p1)[1] == 1

    # 2. Clearing html_files in source_snapshot.json MUST invalidate source_current (P0-2)
    p2 = _seed_project(tmp_path / "r2")
    sp2 = p2 / "gate_work" / "audit" / "source_snapshot.json"
    s2 = json.loads(sp2.read_text(encoding="utf-8"))
    s2["html_files"] = {}
    sp2.write_text(json.dumps(s2), encoding="utf-8")
    (p2 / "html" / "01.html").write_text("<html><body>MODIFIED</body></html>", encoding="utf-8")
    st2 = ds.inspect_project(p2)
    assert st2["source_current"] is False
    assert ds.finalize_project(p2)[1] == 1

    # 3. design_plan_lint status=failed with missing metrics OR blocking_findings=True MUST fail cleanly (P0-3, P2-10)
    p3 = _seed_project(tmp_path / "r3", design_plan_blocking=[])
    gp3 = p3 / "gate_work" / "audit" / "gate.json"
    g3 = json.loads(gp3.read_text(encoding="utf-8"))
    g3["stages"]["design_plan_lint"] = {"status": "failed"}
    gp3.write_text(json.dumps(g3), encoding="utf-8")
    assert ds.inspect_project(p3)["content_verified"] is False
    assert ds.finalize_project(p3)[1] == 1

    g3["stages"]["design_plan_lint"] = {
        "status": "passed",
        "metrics": {"blocking_status": "passed", "pages": [{"page_id": "p01", "blocking_findings": True}]},
    }
    gp3.write_text(json.dumps(g3), encoding="utf-8")
    assert ds.inspect_project(p3)["content_verified"] is False

    # 4. Missing slot_map_sha256 in snapshot MUST fail slot_map_current (P1-4)
    p4 = _seed_project(tmp_path / "r4")
    sp4 = p4 / "gate_work" / "audit" / "source_snapshot.json"
    s4 = json.loads(sp4.read_text(encoding="utf-8"))
    del s4["slot_map_sha256"]
    body4 = {k: v for k, v in s4.items() if k not in ("snapshot_sha256", "generated_at", "pptx_sha256")}
    s4["snapshot_sha256"] = ds._sha256_json(body4)
    sp4.write_text(json.dumps(s4), encoding="utf-8")
    assert ds.inspect_project(p4)["slot_map_current"] is False
    assert ds.finalize_project(p4)[1] == 1

    # 5. Absolute review_index pointing to old run outside active work_dir MUST fail review_current (P1-5)
    p5 = _seed_project(tmp_path / "r5")
    run2 = p5 / "gate_work" / "run_2"
    run2.mkdir()
    old_ri = (p5 / "gate_work" / "review" / "review_index.json").resolve()
    gp5 = p5 / "gate_work" / "audit" / "gate.json"
    g5 = json.loads(gp5.read_text(encoding="utf-8"))
    g5["metrics"]["work_dir"] = str(run2)
    g5["metrics"]["review_index"] = str(old_ri)
    gp5.write_text(json.dumps(g5), encoding="utf-8")
    st5 = ds.inspect_project(p5)
    assert st5["review_current"] is False
    assert "review_index_outside_active_work_dir" in st5["stale_reasons"]

    # 6. Asset-swap rebuild refreshing assets.json with pre_snapshot must stay source_current=True (P1-8)
    p6 = _seed_project(tmp_path / "r6")
    pre = ds.capture_source_snapshot(p6, html_dir=p6 / "html", facts_path=p6 / "facts.json", tokens_path=p6 / "tokens.css")
    # Simulate rebuild writing a brand-new delivery asset & assets.json
    new_asset = p6 / "delivery_assets" / "new_pic.png"
    new_asset.parent.mkdir(exist_ok=True)
    new_asset.write_bytes(b"\x89PNG\r\n\x1a\nNEWPIC")
    (p6 / "assets.json").write_text(json.dumps({"assets": [{"id": "a2", "path": "delivery_assets/new_pic.png"}]}), encoding="utf-8")
    pptx_sha = json.loads((p6 / "gate_work" / "audit" / "manifest.json").read_text(encoding="utf-8"))["pptx"]["sha256"]
    ds.write_source_snapshot(p6, assets_path=p6 / "assets.json", tokens_path=p6 / "tokens.css", pptx_sha256=pptx_sha, slot_map_path=p6 / "slot_map.json", pre_snapshot=pre)
    st6 = ds.inspect_project(p6)
    assert st6["source_current"] is True, st6["stale_reasons"]

    # 7. Adaptive-engine build (no raw html_dir, payload.json tracked) MUST stay current and finalize cleanly
    p7 = _seed_project(tmp_path / "r7", gate_status="passed_smoke", renderer="wps_com", visual_verified=False)
    for f in (p7 / "html").glob("*"):
        f.unlink()
    (p7 / "html").rmdir()
    (p7 / "payload.json").write_text('{"slides": [{"page_id": "p01"}]}', encoding="utf-8")
    sm7 = json.loads((p7 / "slot_map.json").read_text(encoding="utf-8"))
    sm7["engine"] = "adaptive"
    (p7 / "slot_map.json").write_text(json.dumps(sm7), encoding="utf-8")
    pptx_sha7 = sm7["output_sha256"]
    pre7 = ds.capture_source_snapshot(p7, html_dir=None, payload_path=p7 / "payload.json", facts_path=p7 / "facts.json")
    ds.write_source_snapshot(p7, assets_path=p7 / "assets.json", tokens_path=p7 / "tokens.css", pptx_sha256=pptx_sha7, slot_map_path=p7 / "slot_map.json", pre_snapshot=pre7)
    st7 = ds.inspect_project(p7)
    assert st7["source_current"] is True, st7["stale_reasons"]
    assert ds.finalize_project(p7, accept_draft=True)[1] == 3

    # 8. design_plan_lint with status=passed & blocking_status=passed but empty/missing pages MUST fail
    p8 = _seed_project(tmp_path / "r8", design_plan_blocking=[])
    gp8 = p8 / "gate_work" / "audit" / "gate.json"
    g8 = json.loads(gp8.read_text(encoding="utf-8"))
    g8["stages"]["design_plan_lint"] = {"status": "passed", "metrics": {"blocking_status": "passed", "pages": []}}
    gp8.write_text(json.dumps(g8), encoding="utf-8")
    assert ds.inspect_project(p8)["content_verified"] is False
    assert ds.finalize_project(p8)[1] == 1


def test_status_project_respects_hermes_no_local_store(tmp_path):
    import os
    import subprocess

    proj = _seed_project(tmp_path / "hermes_proj")
    env = os.environ.copy()
    env["MEMOPPT_HOST"] = "hermes"
    env["MEMOPPT_HOME"] = "relative/invalid/path"  # Would raise if library_path() were called!
    res = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "status", "--project", str(proj)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    data = json.loads(res.stdout)
    assert data["metrics"]["profile"] is None
    assert data["metrics"]["store_mode"] == "none"
    assert data["metrics"]["project"]["delivery_ready"] is True


