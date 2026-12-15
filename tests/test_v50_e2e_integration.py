"""End-to-end v5.0 integration tests for memoppt.blueprint/2 across CLI, harness, store, recipe, and PPTX blocks."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import block_compiler  # noqa: E402
import block_graph  # noqa: E402
import deck_lint  # noqa: E402
import design_recipe  # noqa: E402
import html_fact_inject  # noqa: E402
import html_to_scene  # noqa: E402
import image_learn  # noqa: E402
import image_store  # noqa: E402
import topology_lint  # noqa: E402


def _make_ref_png(path: Path, bg=(247, 249, 252)) -> Path:
    img = Image.new("RGB", (1280, 720), bg)
    # Paint representative swatches so pixel support overlap is high
    for x in range(40, 260):
        for y in range(40, 140):
            img.putpixel((x, y), (18, 62, 118))
    for x in range(300, 520):
        for y in range(40, 140):
            img.putpixel((x, y), (22, 148, 160))
    for x in range(560, 780):
        for y in range(40, 140):
            img.putpixel((x, y), (217, 107, 47))
    img.save(path, format="PNG")
    return path


def _sample_v2_graph() -> dict:
    """Compact 6-block heterogeneous blueprint/2 graph with bubble, chart, stat, media, chevron, and directed arrows."""
    return {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "source_aspect": "16:9",
        "archetype_hint": "block_graph",
        "style": {
            "tone": "light",
            "background": "#F7F9FC",
            "surface": "#FFFFFF",
            "text": "#0F1E33",
            "primary": "#123E76",
            "accent": "#1694A0",
            "accent_2": "#D96B2F",
            "muted": "#526277",
            "texture": "dot",
            "density": "balanced",
            "pill_headers": 2,
            "boxed_target": 5,
            "dark_fill_ratio": 0.14,
        },
        "blocks": [
            {
                "id": "hdr",
                "kind": "text",
                "box": [0.03, 0.03, 0.56, 0.11],
                "frame": "none",
                "header": "none",
                "props": {"variant": "title"},
            },
            {
                "id": "callout",
                "kind": "text",
                "box": [0.62, 0.03, 0.35, 0.13],
                "frame": "bubble",
                "tail": "bottom_left",
                "header": "pill",
                "accent_role": "primary",
                "props": {"variant": "note", "header_straddle": True},
            },
            {
                "id": "bars",
                "kind": "chart",
                "box": [0.03, 0.22, 0.30, 0.34],
                "frame": "hairline",
                "header": "pill",
                "accent_role": "primary",
                "props": {"chart_kind": "hbar_compare", "count": 2},
            },
            {
                "id": "hero",
                "kind": "media",
                "box": [0.36, 0.20, 0.28, 0.44],
                "frame": "none",
                "header": "none",
                "props": {"pedestal": "glow", "overlay_tag_count": 2},
            },
            {
                "id": "trio",
                "kind": "stat",
                "box": [0.67, 0.22, 0.30, 0.34],
                "frame": "tint",
                "header": "rule",
                "accent_role": "accent",
                "props": {"count": 3, "direction": "row"},
            },
            {
                "id": "banner",
                "kind": "text",
                "box": [0.03, 0.72, 0.94, 0.16],
                "frame": "chevron",
                "header": "none",
                "accent_role": "primary",
                "props": {"variant": "note"},
            },
        ],
        "relations": [
            {"from": "bars", "to": "hero", "kind": "leads_to", "route": "straight", "head": "arrow"},
            {"from": "hero", "to": "trio", "kind": "leads_to", "route": "straight", "head": "arrow"},
            {"from": "trio", "to": "banner", "kind": "leads_to", "route": "straight", "head": "arrow"},
        ],
    }


def _run_harness(args: list[str]) -> dict:
    proc = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    return json.loads(proc.stdout)


def test_harness_capabilities_advertise_v50_actions_and_schema():
    rep = _run_harness(["capabilities"])
    assert rep["status"] == "passed"
    metrics = rep["metrics"]
    assert "memoppt.blueprint/2" in metrics["formats"]
    assert "inspect-blocks" in metrics["actions"]
    assert "learn-blocks" in metrics["actions"]
    lb_schema = metrics["actions"]["learn-blocks"]
    assert lb_schema["if"]["required"] == ["confirmed"]
    assert lb_schema["then"]["required"] == ["sha256"]


def test_v2_learn_image_apply_archetype_recipe_and_topology_e2e(tmp_path: Path):
    ref_png = _make_ref_png(tmp_path / "ref_infographic.png")
    bp_path = tmp_path / "bp_v2.json"
    graph = _sample_v2_graph()
    # Even if caller attempts to forge ooxml_measured in a learn-image JSON, image learning MUST downgrade it!
    forged = dict(graph, origin="ooxml_measured", geometry_basis="ooxml_measured")
    bp_path.write_text(json.dumps(forged, ensure_ascii=False), encoding="utf-8")
    lib_path = tmp_path / "personal.sqlite"

    # Phase 1: strictly read-only preview
    prev = image_learn.learn_image_cmd(
        lib_path, ref_png, "technical", blueprint_path=bp_path, scope="all", confirmed=False
    )
    assert prev["status"] == "preview"
    assert prev["requires_confirmation"] is True
    assert prev["schema"] == "memoppt.blueprint/2"
    assert prev["origin"] == "image_host_inferred"
    assert prev["geometry_basis"] == "host_estimated"
    assert prev["block_count"] == 6
    assert prev["relation_count"] == 3
    assert prev["verification"]["all_passed"] is True
    assert prev["verification"]["topology_score"] == 1.0
    assert not lib_path.exists()

    # Phase 2: confirmed save
    saved = image_learn.learn_image_cmd(
        lib_path,
        ref_png,
        "technical",
        blueprint_path=bp_path,
        scope="all",
        confirmed=True,
        sha256_digest=prev["proposal_sha256"],
    )
    assert saved["status"] == "saved"
    arc_id = saved["archetype"]["archetype_id"]
    assert saved["archetype"]["schema"] == "memoppt.blueprint/2"
    assert saved["archetype"]["origin"] == "image_host_inferred"
    assert saved["archetype"]["geometry_basis"] == "host_estimated"

    # Verify read_archetypes & get_archetype preserve v2 metadata
    listed = image_store.read_archetypes(lib_path, "technical")
    assert len(listed) == 1
    assert listed[0]["schema"] == "memoppt.blueprint/2"
    assert listed[0]["block_count"] == 6
    assert listed[0]["relation_count"] == 3

    # Apply stored v2 archetype with brand-new bindings + --emit-recipe
    proj = tmp_path / "proj"
    facts_p = tmp_path / "facts.json"
    facts_p.write_text(
        json.dumps(
            {
                "facts": {
                    "F1": {"value": "128", "unit": "GB", "source": "bench/v5"},
                    "F2": {"value": "32", "unit": "GB", "source": "bench/v5"},
                    "F3": {"value": "4.0", "unit": "x", "source": "bench/v5"},
                    "F4": {"value": "24", "unit": "ms", "source": "bench/v5"},
                    "F5": {"value": "92", "unit": "%", "source": "bench/v5"},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    bindings_p = tmp_path / "bindings.json"
    bindings_p.write_text(
        json.dumps(
            {
                "page_id": "p01",
                "blocks": {
                    "hdr": {"title": "KV Cache 显存压缩架构总览", "subtitle": "多面板可组合蓝图实测页"},
                    "callout": {"header": "核心结论", "body": "分页管理加量化可将长上下文显存占用压缩至四分之一"},
                    "bars": {
                        "header": "显存占用对比",
                        "items": [
                            {"label": "FP16 基准", "fact": "F1"},
                            {"label": "INT4 分页", "fact": "F2"},
                        ],
                    },
                    "hero": {"subject": "Paged KV Cache", "overlay_tags": ["物理块池", "页表映射"]},
                    "trio": {
                        "header": "实测收益",
                        "items": [
                            {"label": "并发吞吐", "fact": "F3"},
                            {"label": "首字延迟", "fact": "F4"},
                            {"label": "槽位命中", "fact": "F5"},
                        ],
                    },
                    "banner": {"body": "生产部署优先启用分页复用与关键层保留策略，兼顾吞吐与精度"},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    applied = image_learn.apply_archetype_cmd(
        proj, arc_id, bindings_p, lib_path, facts_path=facts_p, emit_recipe=True
    )
    assert applied["schema"] == "memoppt.blueprint/2"
    assert applied["profile"] == "block_graph"
    assert Path(applied["html"]).is_file()
    assert Path(applied["recipe_file"]).is_file()

    # Check emitted recipe preserves all 6 blocks + 3 connectors
    rec_doc = json.loads(Path(applied["recipe_file"]).read_text(encoding="utf-8"))
    assert len(rec_doc["space_budget"]) == 6
    assert len(rec_doc["connectors"]) == 3
    assert rec_doc["provenance"]["archetype_id"] == arc_id

    # Run full HTML -> fact_inject (with real hero PNG bound) -> html_to_scene -> deck_lint -> topology_lint(strict=True)
    assert applied["needs_image"] is True
    slot_id = applied["image_request"]["slot_id"]
    inj = html_fact_inject.inject_html_dir(
        proj / "html",
        proj / "render",
        facts_path=facts_p,
        resolved_assets={slot_id: {"path": str(ref_png), "id": applied["image_request"]["asset_id"]}},
    )
    assert inj["status"] == "passed", inj["problems"]
    scene_rep = html_to_scene.extract_deck(inj["metrics"]["html_dir"], proj / "scene")
    assert scene_rep["status"] == "passed", scene_rep["problems"]
    scene_file = Path(scene_rep["metrics"]["scene_path"])
    if not scene_file.is_absolute():
        scene_file = proj / "scene" / scene_file
    fact_lock = json.loads(Path(inj["metrics"]["fact_lock"]).read_text(encoding="utf-8"))

    lint_rep = deck_lint.lint_scene(scene_file, fact_lock=fact_lock)
    assert lint_rep["status"] == "passed", lint_rep["problems"]

    topo_rep = topology_lint.lint_topology(scene_file, graph, strict=True)
    assert topo_rep["status"] == "passed", topo_rep["problems"]
    assert topo_rep["structural_score"] == 1.0
    style_warns = [w for w in topo_rep["warnings"] if w["code"] == "style_deviation"]
    assert not style_warns, f"Unexpected style_deviation warnings: {style_warns}"

    # Verify recipe --id <v2_arc_id> --with-scaffold works directly too
    rec_sc = design_recipe.build_recipe(
        lib_path, archetype_id=arc_id, project=proj, with_scaffold=True, force_overwrite=True
    )
    assert rec_sc["scaffold_file"] and Path(rec_sc["scaffold_file"]).is_file()


def test_pptx_inspect_blocks_and_learn_blocks_roundtrip_isolated(tmp_path: Path):
    sample_pptx = ROOT / "samples" / "v35_showcase" / "html_primary" / "html_primary_3slides_b2.pptx"
    kv_pptx = ROOT / "samples" / "v43_transfer_demo" / "kv_cache_transfer_native.pptx"
    assert sample_pptx.is_file()
    assert kv_pptx.is_file()

    lib_path = tmp_path / "personal.sqlite"

    # 1. Read-only inspect-blocks via CLI on complex multi-panel KV Cache PPTX
    insp_kv = _run_harness(["inspect-blocks", str(kv_pptx), "--pages", "1"])
    assert insp_kv["status"] == "passed"
    assert insp_kv["metrics"]["extracted_pages"] == 1
    assert insp_kv["metrics"]["origin"] == "ooxml_measured"
    assert insp_kv["metrics"]["slides"][0]["block_count"] >= 12

    # 2. Read-only inspect-blocks on 3-slide native deck
    insp = _run_harness(["inspect-blocks", str(sample_pptx), "--pages", "1,2,3"])
    assert insp["status"] == "passed"
    assert insp["metrics"]["extracted_pages"] == 3

    # 3. Two-phase learn-blocks (preview -> confirmed) on page 1
    prev = image_learn.learn_blocks_cmd(lib_path, sample_pptx, "technical", page=1, confirmed=False)
    assert prev["status"] == "preview"
    assert prev["requires_confirmation"] is True
    assert prev["origin"] == "ooxml_measured"
    assert prev["geometry_basis"] == "ooxml_measured"
    assert prev["verification"]["all_passed"] is True
    assert prev["verification"]["topology_score"] == 1.0
    assert not lib_path.exists()

    saved = image_learn.learn_blocks_cmd(
        lib_path,
        sample_pptx,
        "technical",
        page=1,
        confirmed=True,
        sha256_digest=prev["proposal_sha256"],
    )
    assert saved["status"] == "saved"
    assert saved["archetype"]["origin"] == "ooxml_measured"
    assert saved["archetype"]["geometry_basis"] == "ooxml_measured"

    # 4. Verify complete isolation: personal_layouts table MUST NOT exist or contain this graph!
    with sqlite3.connect(lib_path) as con:
        has_pl = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_layouts'"
        ).fetchone()
        assert has_pl is None
        row = con.execute("SELECT origin, geometry_basis FROM image_archetypes").fetchone()
        assert row == ("ooxml_measured", "ooxml_measured")

    # 5. Guard: image_store.save_archetype blocks provenance spoofing
    with pytest.raises(ValueError, match="image_origin_cannot_claim_ooxml_geometry"):
        image_store.save_archetype(
            lib_path,
            genre="technical",
            blueprint=_sample_v2_graph(),
            verification={"all_passed": True, "transfer_verified": True},
            source_digest="deadbeef",
            origin="image_host_inferred",
            geometry_basis="ooxml_measured",
        )
