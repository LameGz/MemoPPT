from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import archetype_compiler
import design_recipe
import hermes_ppt
import html_fact_inject
import html_to_scene
import image_learn
import image_store
import style_dna_store

SOURCE_INFOGRAPHIC = ROOT / "docs" / "assets" / "transfer_01_source.png"
SAMPLE_PPTX = ROOT / "samples" / "v35_showcase" / "html_primary" / "html_primary_3slides_b2.pptx"


def _run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "agent_harness.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


def _kv_blueprint() -> dict:
    return {
        "schema": "memoppt.blueprint/1",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "archetype": "central_hero_infographic",
        "canvas": {"aspect": "16:9", "width_px": 1280, "height_px": 720},
        "style": {
            "tone": "light",
            "background": "#F4F8FB",
            "surface": "#FFFFFF",
            "primary": "#143A78",
            "accent": "#18B7BE",
            "accent_2": "#F5892C",
            "text": "#0E2240",
            "muted": "#475569",
            "ladder": ["#13438A", "#19A6B7", "#E75339", "#F5892C"],
        },
        "slots": {
            "metrics_count": 3,
            "cards_count": 3,
            "callout_count": 4,
            "hero_visual_slot": {
                "box": [0.27, 0.16, 0.38, 0.52],
                "asset_policy": "new_text_free_asset",
                "framing": "center",
                "callout_count": 4,
            },
        },
        "regions": [
            {"id": "header", "role": "title", "box": [0.02, 0.02, 0.96, 0.11]},
            {"id": "left", "role": "explanation", "box": [0.02, 0.15, 0.24, 0.56]},
            {"id": "hero", "role": "hero_visual_slot", "box": [0.28, 0.15, 0.38, 0.56]},
            {"id": "right", "role": "metrics", "box": [0.68, 0.15, 0.30, 0.56]},
            {"id": "bottom", "role": "takeaway", "box": [0.02, 0.74, 0.96, 0.24]},
        ],
        "relations": [
            {"from": "left", "to": "hero", "kind": "explains"},
            {"from": "hero", "to": "right", "kind": "evidence"},
            {"from": "hero", "to": "bottom", "kind": "summarizes"},
        ],
    }


def test_agent_capabilities_include_v45_actions_and_preserve_learn_scope() -> None:
    code, rep = _run_cli("capabilities")
    assert code == 0, rep
    actions = rep["metrics"]["actions"]
    for act in ("learn-style", "styles", "recipe"):
        assert act in actions
    assert actions["learn"]["properties"]["scope"]["enum"] == ["layouts", "modules", "both"]
    assert "profile" in actions["apply-archetype"]["properties"]
    assert "emit_recipe" in actions["apply-archetype"]["properties"]
    assert "style_id" in actions["compose"]["properties"]
    assert "memoppt.style-dna/1" in rep["metrics"]["formats"]
    assert "memoppt.design-recipe/1" in rep["metrics"]["formats"]


def test_learn_style_styles_prepare_and_recipe_cli_flow(tmp_path: Path) -> None:
    assert SAMPLE_PPTX.is_file()
    lib = tmp_path / "layouts.sqlite"

    # Phase 1: read-only preview (no DB file created)
    code, prev = _run_cli("learn-style", "--library", str(lib), "--genre", "executive_report", str(SAMPLE_PPTX))
    assert code == 0, prev
    assert prev["metrics"]["status"] == "requires_confirmation"
    sha = prev["metrics"]["proposal_sha256"]
    assert not lib.exists()

    # Phase 2: confirmed save
    code, saved = _run_cli(
        "learn-style", "--library", str(lib), "--genre", "executive_report",
        "--sha256", sha, "--confirmed", str(SAMPLE_PPTX),
    )
    assert code == 0, saved
    assert saved["metrics"]["status"] == "saved"
    style_id = saved["metrics"]["style_id"]
    assert style_id.startswith("sty_")

    # Status reports pptx_styles
    code, st = _run_cli("status", "--library", str(lib))
    assert code == 0
    assert st["metrics"]["pptx_styles"] == 1

    # Prepare recalls personal_pptx_styles with recipe_command
    proj = tmp_path / "proj"
    rep = hermes_ppt.cmd_prepare(proj, "executive_report", library=lib)
    assert rep["status"] == "passed"
    prep = json.loads((proj / "prepare.json").read_text(encoding="utf-8"))
    assert any(s["style_id"] == style_id and "memoppt recipe --style-id" in s["recipe_command"] for s in prep["personal_pptx_styles"])

    # Read-only recipe from PPTX style DNA
    code, rec = _run_cli("recipe", "--library", str(lib), "--style-id", style_id, "--project", str(proj))
    assert code == 0, rec
    assert rec["metrics"]["schema"] == "memoppt.design-recipe/1"
    assert rec["metrics"]["recipe"]["provenance"]["origin"] == "ooxml_measured"
    assert Path(rec["metrics"]["recipe_file"]).is_file()

    # Symmetric retire / restore require --confirmed
    code, bad = _run_cli("styles", "--library", str(lib), "--retire", style_id)
    assert code != 0
    code, ret = _run_cli("styles", "--library", str(lib), "--retire", style_id, "--confirmed")
    assert code == 0 and ret["metrics"]["active"] is False
    code, rst = _run_cli("styles", "--library", str(lib), "--restore", style_id, "--confirmed")
    assert code == 0 and rst["metrics"]["active"] is True


def test_combined_recipe_and_editorial_apply_with_recipe_lint(tmp_path: Path) -> None:
    lib = tmp_path / "layouts.sqlite"

    # Save an image archetype + a PPTX style DNA into the same library
    bp = _kv_blueprint()
    saved_arc = image_store.save_archetype(
        lib,
        genre="technical",
        blueprint=bp,
        verification={"blueprint_trial_passed": True, "reference_fidelity": False, "transfer_verified": True, "visual_verified": False, "trial_cases_passed": 3, "trial_cases_total": 3},
        source_digest="b" * 64,
        compiler_version=archetype_compiler.COMPILER_VERSION,
    )
    aid = saved_arc["archetype_id"]

    prev_sty = style_dna_store.preview_style_dna(lib, SAMPLE_PPTX, genre="technical")
    saved_sty = style_dna_store.save_style_dna(
        lib, prev_sty["dna"], genre="technical", source_digest=prev_sty["source_digest"],
        confirmed=True, sha256_digest=prev_sty["proposal_sha256"],
    )
    sid = saved_sty["style_id"]

    # Build combined recipe with scaffold
    proj = tmp_path / "proj_comb"
    out = design_recipe.build_recipe(lib, archetype_id=aid, style_id=sid, project=proj, with_scaffold=True)
    rec = out["recipe"]
    assert rec["provenance"]["origin"] == "combined_ooxml_and_image"
    assert rec["provenance"]["archetype_id"] == aid
    assert rec["provenance"]["style_id"] == sid
    assert Path(out["recipe_file"]).is_file()
    assert Path(out["scaffold_file"]).is_file()

    # Apply editorial archetype with facts + --emit-recipe and run recipe_lint
    facts_p = proj / "facts.json"
    facts_p.write_text(json.dumps({
        "facts": {
            "F1": {"value": 14, "unit": "GB", "source": "demo"},
            "F2": {"value": 48, "unit": "GB", "source": "demo"},
            "F3": {"value": 192, "unit": "GB", "source": "demo"},
        }
    }, ensure_ascii=False), encoding="utf-8")
    bind_p = proj / "bindings.json"
    bind_p.write_text(json.dumps({
        "page_id": "p01",
        "title": "大模型推理 KV Cache 显存分析",
        "subtitle": "上下文长度线性放大缓存体积",
        "summary": "权重固定，历史键值随窗口倍增。",
        "callouts": [
            {"title": "模型权重", "body": "加载后常驻显存。"},
            {"title": "系统提示", "body": "可跨请求复用。"},
            {"title": "历史对话", "body": "每轮持续累积。"},
            {"title": "长窗并发", "body": "多路并行占满显存。"},
        ],
        "metrics": [
            {"label": "8K 窗口", "fact": "F1"},
            {"label": "32K 窗口", "fact": "F2"},
            {"label": "128K 窗口", "fact": "F3"},
        ],
        "cards": [
            {"title": "GQA 压缩", "body": "共享键值头削减体积。"},
            {"title": "分页管理", "body": "离散块消除显存碎片。"},
            {"title": "前缀复用", "body": "共享提示缓存降延迟。"},
        ],
        "takeaway": "架构压缩与分页管理共同缓解长上下文显存瓶颈。",
    }, ensure_ascii=False), encoding="utf-8")

    applied = image_learn.apply_archetype_cmd(
        proj, aid, bind_p, lib, facts_path=facts_p, profile="editorial", emit_recipe=True, force_overwrite=True
    )
    assert applied["profile"] == "editorial"
    qm = applied["quality_metrics"]
    assert qm["boxed_count"] <= 5
    assert qm["hero_area_pct"] >= 0.20
    assert qm["connector_count"] >= 1
    assert qm["bar_mode"] == "ratio"
    assert Path(applied["recipe_file"]).is_file()

    # Leak validation blocks forbidden keys and <text> inside SVG motifs
    bad = json.loads(json.dumps(rec))
    bad["motifs"]["evil"] = "<text>leaked</text>"
    with pytest.raises(ValueError, match="unsafe_recipe_motif"):
        design_recipe.validate_recipe(bad)

    bad2 = json.loads(json.dumps(rec))
    bad2["provenance"]["source_path"] = "C:/secret/deck.pptx"
    with pytest.raises(ValueError, match="forbidden_recipe_key"):
        design_recipe.validate_recipe(bad2)
