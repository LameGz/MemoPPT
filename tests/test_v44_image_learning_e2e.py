from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import agent_harness
import deck_lint
import hermes_ppt
import html_fact_inject
import html_to_scene
import image_learn
import image_store
import personal_library

SOURCE_INFOGRAPHIC = ROOT / "docs" / "assets" / "transfer_01_source.png"


def _sample_infographic_blueprint() -> dict:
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
            "accent_2": "#F59E0B",
            "text": "#0E2240",
            "muted": "#475569",
            "ladder": ["#16489A", "#18B7BE", "#F58220", "#E24A3B"],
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


def _make_png(path: Path, size: tuple[int, int], color: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    # Paint a contrasting top banner & accent block so palette extraction sees real chromatic contrast
    for y in range(min(80, size[1])):
        for x in range(min(size[0], 400)):
            im.putpixel((x, y), (20, 58, 120))
    im.save(path, format="PNG")
    return path


def test_image_store_strict_isolation_and_retire_restore(tmp_path: Path) -> None:
    missing = tmp_path / "never_created.sqlite"
    assert image_store.read_styles(missing) == []
    assert image_store.read_archetypes(missing) == []
    assert not missing.exists(), "Read-only image_store queries must never create a DB"

    lib = tmp_path / "layouts.sqlite"
    bp = _sample_infographic_blueprint()
    saved_style = image_store.save_style(
        lib,
        genre="technical",
        tone="light",
        palette=bp["style"],
        source_digest="a" * 64,
    )
    assert saved_style["status"] == "added"

    saved_arc = image_store.save_archetype(
        lib,
        genre="technical",
        blueprint=bp,
        verification={"reference_fidelity": True, "transfer_verified": True, "visual_verified": False, "trial_cases_passed": 3, "trial_cases_total": 3},
        source_digest="a" * 64,
    )
    assert saved_arc["status"] == "added"
    assert saved_arc["verification"]["blueprint_trial_passed"] is True
    assert saved_arc["verification"]["reference_fidelity"] is False
    aid = saved_arc["archetype_id"]

    # OOXML personal_layouts MUST stay completely empty / unpolluted
    assert personal_library.recall("technical", lib) == []

    # Recording adopted outcomes NEVER changes image_host_inferred / host_estimated provenance
    image_store.record_image_outcome(lib, delivery="deliv_01", page=1, archetype_id=aid, outcome="adopted")
    recalled = image_store.read_archetypes(lib, "technical")
    assert len(recalled) == 1
    assert recalled[0]["origin"] == "image_host_inferred"
    assert recalled[0]["geometry_basis"] == "host_estimated"
    assert recalled[0]["verification"]["blueprint_trial_passed"] is True
    assert recalled[0]["verification"]["reference_fidelity"] is False
    assert recalled[0]["adopted"] == 1

    # Retire & symmetric restore both require confirmation
    with pytest.raises(ValueError, match="confirmation"):
        image_store.catalog_archetypes(lib, retire=aid, confirmed=False)
    res_ret = image_store.catalog_archetypes(lib, retire=aid, confirmed=True)
    assert res_ret == {"archetype_id": aid, "active": False}
    assert image_store.read_archetypes(lib, "technical") == []

    with pytest.raises(ValueError, match="confirmation"):
        image_store.catalog_archetypes(lib, restore=aid, confirmed=False)
    res_rest = image_store.catalog_archetypes(lib, restore=aid, confirmed=True)
    assert res_rest == {"archetype_id": aid, "active": True}
    assert len(image_store.read_archetypes(lib, "technical")) == 1


def test_tall_poster_rejected_for_archetype_but_allowed_for_style(tmp_path: Path) -> None:
    poster = _make_png(tmp_path / "poster.png", (600, 1600), (244, 248, 251))
    obs = image_learn.inspect_image_cmd(poster, grid_out=tmp_path / "grid.png")
    assert obs["dimensions"]["aspect_class"] == "tall_poster"
    assert obs["dimensions"]["whole_slide_eligible"] is False
    assert (tmp_path / "grid.png").is_file()

    lib = tmp_path / "layouts.sqlite"
    bp_file = tmp_path / "bp.json"
    bp_file.write_text(json.dumps(_sample_infographic_blueprint()), encoding="utf-8")

    # Archetype learning MUST refuse tall vertical poster
    with pytest.raises(ValueError, match="image_not_eligible_for_archetype"):
        image_learn.learn_image_cmd(lib, poster, "technical", blueprint_path=bp_file, scope="archetype")
    assert not lib.exists()

    # Style-only learning succeeds cleanly on tall poster via 2-phase confirmation
    prev = image_learn.learn_image_cmd(lib, poster, "technical", scope="style", confirmed=False)
    assert prev["status"] == "preview"
    assert prev["requires_confirmation"] is True
    assert not lib.exists(), "Preview must be strictly read-only"

    with pytest.raises(ValueError, match="confirmation_mismatch"):
        image_learn.learn_image_cmd(lib, poster, "technical", scope="style", confirmed=True, sha256_digest="0" * 64)

    saved = image_learn.learn_image_cmd(
        lib, poster, "technical", scope="style", confirmed=True, sha256_digest=prev["proposal_sha256"]
    )
    assert saved["status"] == "added"
    assert len(image_store.read_styles(lib, "technical")) == 1
    assert image_store.read_archetypes(lib, "technical") == []


def test_compute_precision_to_kv_cache_and_nev_thermal_e2e_transfer(tmp_path: Path) -> None:
    assert SOURCE_INFOGRAPHIC.is_file(), f"Missing showcase reference image: {SOURCE_INFOGRAPHIC}"
    lib = tmp_path / "layouts.sqlite"
    bp_file = tmp_path / "bp.json"
    bp_file.write_text(json.dumps(_sample_infographic_blueprint(), ensure_ascii=False), encoding="utf-8")

    # 1. Local pixel observation + grid preview
    obs = image_learn.inspect_image_cmd(SOURCE_INFOGRAPHIC, grid_out=tmp_path / "ref_grid.png")
    assert obs["dimensions"]["whole_slide_eligible"] is True
    assert len(obs["source_sha256"]) == 64
    assert (tmp_path / "ref_grid.png").is_file()

    # 2. Phase 1 preview: runs all 3 real Chromium trials (short, long_stress, cross_domain_transfer), zero DB write
    prev = image_learn.learn_image_cmd(
        lib, SOURCE_INFOGRAPHIC, "technical", blueprint_path=bp_file, scope="all", confirmed=False
    )
    assert prev["status"] == "preview"
    assert prev["verification"]["all_passed"] is True
    assert prev["verification"]["blueprint_trial_passed"] is True
    assert prev["verification"]["reference_fidelity"] is False
    assert prev["verification"]["transfer_verified"] is True
    assert prev["verification"]["trial_cases_passed"] == 3
    assert not lib.exists()

    # 3. Phase 2 confirmed commit
    saved = image_learn.learn_image_cmd(
        lib,
        SOURCE_INFOGRAPHIC,
        "technical",
        blueprint_path=bp_file,
        scope="all",
        confirmed=True,
        sha256_digest=prev["proposal_sha256"],
    )
    assert saved["status"] == "saved"
    assert saved["archetype"]["verification"]["blueprint_trial_passed"] is True
    assert saved["archetype"]["verification"]["reference_fidelity"] is False
    aid = saved["archetype"]["archetype_id"]
    fetched = image_store.get_archetype(lib, aid)
    assert fetched["verification"]["blueprint_trial_passed"] is True
    assert fetched["verification"]["reference_fidelity"] is False

    # Verify prepare recalls personal_image_archetypes and personal_image_styles
    proj_kv = tmp_path / "proj_kv"
    prep_rep = hermes_ppt.cmd_prepare(proj_kv, "technical", library=lib)
    assert prep_rep["status"] == "passed"
    prep_doc = json.loads((proj_kv / "prepare.json").read_text(encoding="utf-8"))
    assert any(a["archetype_id"] == aid for a in prep_doc["personal_image_archetypes"])
    assert len(prep_doc["personal_image_styles"]) == 1

    # 4. Regression 1: Compute Precision -> KV Cache transfer
    kv_facts = proj_kv / "facts.json"
    kv_facts.write_text(
        json.dumps(
            {
                "facts": {
                    "F1": {"value": 14, "unit": "GB", "source": "kv_bench"},
                    "F2": {"value": 48, "unit": "GB", "source": "kv_bench"},
                    "F3": {"value": 192, "unit": "GB", "source": "kv_bench"},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    kv_bind = proj_kv / "bindings.json"
    kv_bind.write_text(
        json.dumps(
            {
                "page_id": "p01",
                "title": "大模型推理 KV Cache：为什么对话越长显存越爆？",
                "subtitle": "上下文线性推高缓存体积，HBM 带宽决定解码吞吐",
                "summary": "模型权重固定，但历史键值缓存随窗口与并发倍增。",
                "callouts": ["模型权重", "系统提示", "历史对话", "长窗并发"],
                "metrics": [
                    {"label": "8K 窗口", "fact": "F1"},
                    {"label": "32K 窗口", "fact": "F2"},
                    {"label": "128K 窗口", "fact": "F3"},
                ],
                "cards": [
                    {"title": "GQA / MLA", "body": "压缩键值头规模，从架构源头降低显存占用。"},
                    {"title": "PagedAttention", "body": "离散分页管理缓存块，消除显存碎片浪费。"},
                    {"title": "前缀复用", "body": "共享系统提示缓存，显著降低首字延迟。"},
                ],
                "takeaway": "工业界通过 GQA 与分页注意力协同压缩长上下文显存。",
                "hero_subject": "3D isometric HBM memory stack (text-free)",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    applied_kv = image_learn.apply_archetype_cmd(proj_kv, aid, kv_bind, lib, facts_path=kv_facts)
    assert applied_kv["needs_image"] is True
    assert applied_kv["image_request"]["asset_policy"] == "new_text_free_asset"
    assert Path(applied_kv["html"]).is_file()

    # Supply a fresh synthetic hero PNG (NEVER reusing reference image!) & verify full inject -> scene -> lint
    hero_kv = _make_png(proj_kv / "hero_kv.png", (640, 480), (244, 248, 251))
    inj_kv = html_fact_inject.inject_html_dir(
        proj_kv / "html",
        proj_kv / "render",
        facts_path=kv_facts,
        resolved_assets={"p01": {"path": str(hero_kv.resolve()), "id": "kv_hero"}},
    )
    assert inj_kv["status"] == "passed", inj_kv
    scene_kv = html_to_scene.extract_deck(inj_kv["metrics"]["html_dir"], proj_kv / "scene")
    assert scene_kv["status"] == "passed", scene_kv
    fl_kv = json.loads(Path(inj_kv["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    lint_kv = deck_lint.lint_scene(proj_kv / "scene" / scene_kv["metrics"]["scene_path"], fact_lock=fl_kv)
    assert lint_kv["status"] == "passed", lint_kv["problems"]

    # 5. Regression 2: Completely independent domain -> NEV Thermal Management (zero GPU leakage!)
    proj_ev = tmp_path / "proj_ev"
    ev_facts = proj_ev / "facts.json"
    proj_ev.mkdir()
    ev_facts.write_text(
        json.dumps(
            {
                "facts": {
                    "F1": {"value": -20, "unit": "°C", "source": "ev_lab"},
                    "F2": {"value": 38, "unit": "%", "source": "ev_lab"},
                    "F3": {"value": 12.5, "unit": "min", "source": "ev_lab"},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ev_bind = proj_ev / "bindings.json"
    ev_bind.write_text(
        json.dumps(
            {
                "page_id": "p01",
                "title": "新能源汽车宽温域热管理：为什么低温续航缩水？",
                "subtitle": "热泵耦合余热回收架构，兼顾严寒采暖与快充安全",
                "summary": "低温下电芯内阻升高且座舱采暖耗电激增，需多回路协同控温。",
                "callouts": ["电芯冷板", "双源热泵", "电驱余热", "多通阀体"],
                "metrics": [
                    {"label": "严寒工况", "fact": "F1"},
                    {"label": "续航回升", "fact": "F2"},
                    {"label": "预热快充", "fact": "F3"},
                ],
                "cards": [
                    {"title": "直接式热泵", "body": "直接从环境与电驱吸收低品位热量，降低 PTC 耗电。"},
                    {"title": "集成阀岛", "body": "八通阀切换串联与并联回路，减少管路热损。"},
                    {"title": "脉冲自加热", "body": "高频交变电流快速唤醒低温电芯，缩短充电等待。"},
                ],
                "takeaway": "整车热管理正从分立加热演进为全域耦合热泵系统。",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    applied_ev = image_learn.apply_archetype_cmd(proj_ev, aid, ev_bind, lib, facts_path=ev_facts)
    ev_html = Path(applied_ev["html"]).read_text(encoding="utf-8")
    assert "GPU" not in ev_html and "FP32" not in ev_html and "RTX" not in ev_html
    hero_ev = _make_png(proj_ev / "hero_ev.png", (640, 480), (244, 248, 251))
    inj_ev = html_fact_inject.inject_html_dir(
        proj_ev / "html",
        proj_ev / "render",
        facts_path=ev_facts,
        resolved_assets={"p01": {"path": str(hero_ev.resolve()), "id": "ev_hero"}},
    )
    assert inj_ev["status"] == "passed", inj_ev
    scene_ev = html_to_scene.extract_deck(inj_ev["metrics"]["html_dir"], proj_ev / "scene")
    fl_ev = json.loads(Path(inj_ev["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    lint_ev = deck_lint.lint_scene(proj_ev / "scene" / scene_ev["metrics"]["scene_path"], fact_lock=fl_ev)
    assert lint_ev["status"] == "passed", lint_ev["problems"]

    # 6. Regression 3: 7 metrics into a 3-metric archetype MUST be rejected cleanly!
    overflow_bind = tmp_path / "overflow.json"
    overflow_bind.write_text(
        json.dumps(
            {
                "page_id": "p02",
                "title": "超载测试页",
                "metrics": [{"label": f"指标{i}", "fact": "F1"} for i in range(7)],
                "cards": [{"title": "A", "body": "B"}, {"title": "C", "body": "D"}],
                "takeaway": "结论",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="capacity_exceeded"):
        image_learn.apply_archetype_cmd(proj_ev, aid, overflow_bind, lib, facts_path=ev_facts)


def test_agent_harness_exposes_v44_image_actions_and_consent_schema(tmp_path: Path) -> None:
    _act, caps, code = agent_harness._execute(
        json.dumps({"schema": agent_harness.SCHEMA, "action": "capabilities", "parameters": {}})
    )
    assert code == 0
    actions = caps["metrics"]["actions"]
    assert {"inspect-image", "learn-image", "archetypes", "apply-archetype"} <= set(actions)
    assert "memoppt.blueprint/1" in caps["metrics"]["formats"]
    assert "memoppt.image-observation/1" in caps["metrics"]["formats"]
    assert actions["learn-image"]["if"] == {"required": ["confirmed"], "properties": {"confirmed": {"const": True}}}
    assert actions["learn-image"]["then"] == {"required": ["sha256"]}

    img = _make_png(tmp_path / "sample.png", (1280, 720), (244, 248, 251))
    lib = tmp_path / "layouts.sqlite"

    _a1, r_obs, c1 = agent_harness._execute(
        json.dumps({"schema": agent_harness.SCHEMA, "action": "inspect-image", "parameters": {"source": str(img)}})
    )
    assert c1 == 0 and r_obs["metrics"]["dimensions"]["aspect_class"] == "16:9"

    _a2, r_prev, c2 = agent_harness._execute(
        json.dumps({
            "schema": agent_harness.SCHEMA,
            "action": "learn-image",
            "parameters": {"source": str(img), "genre": "technical", "scope": "style", "library": str(lib)},
        })
    )
    assert c2 == 0 and r_prev["metrics"]["requires_confirmation"] is True
    sha = r_prev["metrics"]["proposal_sha256"]

    _a3, r_ok, c3 = agent_harness._execute(
        json.dumps({
            "schema": agent_harness.SCHEMA,
            "action": "learn-image",
            "parameters": {
                "source": str(img),
                "genre": "technical",
                "scope": "style",
                "library": str(lib),
                "confirmed": True,
                "sha256": sha,
            },
        })
    )
    assert c3 == 0 and r_ok["metrics"]["status"] == "added"
