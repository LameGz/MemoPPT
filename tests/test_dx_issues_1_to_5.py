"""Regression tests for real-world production DX issues #1-#5 (+ #6 bindings UX)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import zipfile

from lxml import etree
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import agent_harness
import block_compiler
import block_graph
import html_fact_inject
import image_learn
import image_store
import outline_plan
import pptx_package_guard
import scene_to_pptx
import topology_lint


def _sample_v2_graph(*, with_relations: bool = True) -> dict:
    rels = []
    if with_relations:
        rels = [
            {"from": "b_title", "to": "b_stat", "kind": "explains", "route": "straight", "head": "arrow", "visual": False},
            {"from": "b_stat", "to": "b_chart", "kind": "evidence", "route": "elbow", "head": "arrow", "visual": True},
        ]
    return {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "style": {
            "tone": "light",
            "background": "#FFFFFF",
            "surface": "#F8FAFC",
            "primary": "#0F3D5E",
            "accent": "#0F766E",
            "text": "#0F172A",
            "muted": "#475569",
        },
        "blocks": [
            {"id": "b_title", "kind": "text", "box": [0.05, 0.05, 0.90, 0.10], "frame": "none", "props": {"variant": "title"}},
            {"id": "b_stat", "kind": "stat", "box": [0.05, 0.20, 0.35, 0.65], "frame": "hairline", "props": {"count": 2, "direction": "column"}},
            {"id": "b_chart", "kind": "chart", "box": [0.44, 0.20, 0.51, 0.65], "frame": "none", "props": {"chart_kind": "line_series", "count": 3, "series_count": 2}},
        ],
        "relations": rels,
    }


def _store_v2(tmp_path: Path, bp: dict) -> tuple[Path, str]:
    db = tmp_path / "layouts.sqlite"
    saved = image_store.save_archetype(
        db,
        genre="technical",
        blueprint=bp,
        verification={"blueprint_trial_passed": True, "transfer_verified": True, "trial_cases_passed": 3, "trial_cases_total": 3},
        source_digest="a" * 64,
        compiler_version=block_compiler.BLOCK_COMPILER_VERSION,
    )
    return db, saved["archetype_id"]


def test_issue1_and_6_apply_archetype_fails_loudly_on_partial_bindings(tmp_path: Path):
    bp = _sample_v2_graph(with_relations=False)
    db, aid = _store_v2(tmp_path, bp)
    proj = tmp_path / "proj"

    # Only bind 1 of 3 required blocks -> must FAIL loudly (exit code 1), never silent passed!
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({"page_id": "p01", "blocks": {"b_title": {"title": "只填了一块"}}}), encoding="utf-8")
    _, report, code = agent_harness._execute(json.dumps({
        "schema": "memoppt.agent/1",
        "action": "apply-archetype",
        "parameters": {"project": str(proj), "id": aid, "bindings": str(partial), "library": str(db)},
    }))
    assert code == 1 and report["status"] == "failed"
    assert "incomplete_archetype_render" in report["problems"][0]
    assert "slot-brief" in report["problems"][0]
    assert report["metrics"]["unrendered_required_blocks"] == ["b_stat", "b_chart"]
    assert any("b_stat (stat)" in h for h in report["metrics"]["binding_hints"])
    assert not (proj / "html" / "p01.html").exists()

    # Unknown block key gives expected ids + schema hint (Issue #6)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"wrong_key": {"body": "oops"}}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"unknown_binding_block: wrong_key.*b_title\[text\].*slot-brief"):
        block_compiler.compile_block_graph_html(bp, json.loads(bad.read_text(encoding="utf-8")))

    # Explicit --allow-partial permits draft inspection while keeping diagnostics visible
    _, draft_rep, draft_code = agent_harness._execute(json.dumps({
        "schema": "memoppt.agent/1",
        "action": "apply-archetype",
        "parameters": {"project": str(proj), "id": aid, "bindings": str(partial), "library": str(db), "allow_partial": True},
    }))
    assert draft_code == 0 and draft_rep["status"] == "passed"
    assert (proj / "html" / "p01.html").is_file()
    assert draft_rep["metrics"]["unrendered_required_blocks"] == ["b_stat", "b_chart"]


def test_issue2_logical_vs_visual_relations(tmp_path: Path):
    bp = _sample_v2_graph(with_relations=True)
    # Default canonical validation preserves visual=False only when False
    validated = block_graph.validate_block_graph(bp)
    assert validated["relations"][0].get("visual") is False
    assert "visual" not in validated["relations"][1]

    with pytest.raises(ValueError, match="invalid_relation_visual"):
        bad_bp = json.loads(json.dumps(bp))
        bad_bp["relations"][0]["visual"] = "no"
        block_graph.validate_block_graph(bad_bp)

    bindings = {
        "page_id": "p01",
        "blocks": {
            "b_title": {"title": "逻辑关系与视觉连线分离"},
            "b_stat": {"items": [{"label": "良率", "value": "98%"}, {"label": "周期", "value": "4天"}]},
            "b_chart": {"categories": ["Q1", "Q2", "Q3"], "series": [
                {"name": "产线A", "values": [600, 650, 675]},
                {"name": "产线B", "values": [580, 640, 674]},
            ]},
        },
    }
    compiled = block_compiler.compile_block_graph_html(bp, bindings)
    # Only b_stat->b_chart (visual=True) is drawn; b_title->b_stat (visual=False) is NOT drawn
    assert [(r["from"], r["to"]) for r in compiled["rendered_relations"]] == [("b_stat", "b_chart")]
    assert 'data-ppt-relation="b_stat->b_chart"' in compiled["html"]
    assert 'data-ppt-relation="b_title->b_stat"' not in compiled["html"]

    # Suppressing all relation arrows renders zero SVG connectors
    compiled_no_arrows = block_compiler.compile_block_graph_html(bp, bindings, render_relations=False)
    assert compiled_no_arrows["rendered_relations"] == []
    assert "data-ppt-relation=" not in compiled_no_arrows["html"]

    # topology_lint respects visual=False (does not fail on logical-only edge)
    scene = {
        "viewport": {"width": 1280, "height": 720},
        "slides": [{
            "elements": [
                {"kind": "text", "block_id": "b_title", "block_kind": "text", "bbox": {"x": 64, "y": 36, "w": 1152, "h": 72}},
                {"kind": "text", "block_id": "b_stat", "block_kind": "stat", "bbox": {"x": 64, "y": 144, "w": 448, "h": 468}},
                {"kind": "chart", "block_id": "b_chart", "block_kind": "chart", "bbox": {"x": 563, "y": 144, "w": 652, "h": 468}},
                {"kind": "diagram", "relation": "b_stat->b_chart", "bbox": {"x": 510, "y": 350, "w": 55, "h": 12}},
            ],
        }],
    }
    topo = topology_lint.lint_topology(scene, bp, strict=True)
    assert topo["status"] == "passed", topo["problems"]
    assert topo["missing_relations"] == []


def test_issue3_outline_plan_collects_all_errors_with_paths_and_schema_hint():
    bad_outline = {
        "genre": "technical",
        "page_budget": "5-10",
        "governing_thought": "全面排查多处大纲缺项",
        "cover": {"page_id": "p01", "claim": "测试封面主张长度足够"},
        "parts": [{
            "part_id": "A",
            "part_title": "第一章",
            "part_claim": "第一章核心主张",
            "pages": [
                {
                    "page_id": "p03",
                    "intent": "evidence_media",
                    "claim": "这里有一张漏写 subject 的证据图",
                    "supports": [],
                    "points": [{"source": "内部记录"}],  # missing text
                    "media": {"aspect": "4:3"},  # missing subject
                },
                {
                    "page_id": "p04",
                    "intent": "not_a_real_intent",
                    "claim": "这一页故意写错 intent 测试单次全量报错",
                    "supports": [],
                    "points": [{"text": "有文字", "source": "内部记录"}],
                },
            ],
        }],
        "closing": {"page_id": "end", "intent": "summary", "claim": "收尾结论足够清晰明确", "supports": [], "points": [{"text": "行动", "source": "内部记录"}]},
    }
    rep = outline_plan.lint(bad_outline, {})
    assert rep["status"] == "failed"
    joined = "\n".join(rep["problems"])
    # Exact JSON paths collected in a single pass (never bare "invalid outline: 'subject'")
    assert "p03" in joined and "points[0].text" in joined
    assert "p04" in joined and "not_a_real_intent" in joined
    assert any("outline_schema" in w for w in rep["warnings"])

    # Now fix points[0].text so media.subject error surfaces with exact path
    bad_outline["parts"][0]["pages"][0]["points"][0]["text"] = "补上正文"
    rep2 = outline_plan.lint(bad_outline, {})
    joined2 = "\n".join(rep2["problems"])
    assert "media.subject" in joined2 and "p03" in joined2
    assert "p04" in joined2 and "not_a_real_intent" in joined2


def test_issue4_close_line_end_labels_decollide_and_explicit_offsets_in_svg_and_pptx(tmp_path: Path):
    chart_obj = {
        "type": "line",
        "title": "674 vs 675 端点避让测试",
        "categories": ["2024", "2025", "2026"],
        "series": [
            {"name": "方案A", "values": [520, 610, 675], "color": "#0F3D5E"},
            {"name": "方案B", "values": [480, 600, 674], "color": "#D97706"},
        ],
        "data_labels": True,
        "label_offsets": [
            {"series": 0, "point": 1, "dx": 16, "dy": -18, "pos": "right"},
        ],
    }

    # 1) SVG preview automatically separates 675 and 674 at point index 2
    svg = html_fact_inject._render_chart_preview_svg(chart_obj)
    m_a = re.search(r'data-label-series="0" data-label-point="2" x="([\d.-]+)" y="([\d.-]+)"', svg)
    m_b = re.search(r'data-label-series="1" data-label-point="2" x="([\d.-]+)" y="([\d.-]+)"', svg)
    assert m_a and m_b
    y_675, y_674 = float(m_a.group(2)), float(m_b.group(2))
    assert y_674 - y_675 >= 14.0, f"expected >=14px separation between 675 ({y_675}) and 674 ({y_674})"

    # 2) Native OOXML PPTX emits valid c:dLbl with c:manualLayout & c:dLblPos in ECMA-376 order
    from PIL import Image
    bg_file = tmp_path / "bg.jpg"
    Image.new("RGB", (64, 36), (255, 255, 255)).save(bg_file, "JPEG")
    scene = {
        "viewport": {"width": 1280, "height": 720},
        "slides": [{
            "page": 1,
            "background": {"path": "bg.jpg", "color": "#FFFFFF"},
            "elements": [{
                "id": "c1",
                "kind": "chart",
                "role": "chart",
                "bbox": {"x": 80, "y": 100, "w": 1120, "h": 520},
                "chart_type": "line",
                "title": chart_obj["title"],
                "categories": chart_obj["categories"],
                "series": chart_obj["series"],
                "data_labels": True,
                "label_offsets": chart_obj["label_offsets"],
                "style": {"text_color": "#0F172A", "font_family": "Microsoft YaHei"},
            }],
        }],
    }
    scene_file = tmp_path / "scene.json"
    scene_file.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    out_pptx = tmp_path / "chart_decollide.pptx"
    scene_to_pptx.build_pptx(scene_file, out_pptx)

    # Verify OOXML chart XML has c:dLbl entries for point 2 (decollided) & point 1 (explicit offset)
    C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    with zipfile.ZipFile(out_pptx) as zf:
        chart_xml = zf.read("ppt/charts/chart1.xml")
    root = etree.fromstring(chart_xml)
    sers = root.findall(f".//{{{C_NS}}}lineChart/{{{C_NS}}}ser")
    assert len(sers) == 2
    dlbls_0 = {el.find(f"{{{C_NS}}}idx").get("val"): el for el in sers[0].findall(f"{{{C_NS}}}dLbls/{{{C_NS}}}dLbl")}
    dlbls_1 = {el.find(f"{{{C_NS}}}idx").get("val"): el for el in sers[1].findall(f"{{{C_NS}}}dLbls/{{{C_NS}}}dLbl")}
    assert "2" in dlbls_0 and "2" in dlbls_1
    assert "1" in dlbls_0
    # Upper 675 has dLblPos='t' and negative y; lower 674 has dLblPos='b' and positive y
    assert dlbls_0["2"].find(f"{{{C_NS}}}dLblPos").get("val") == "t"
    assert dlbls_1["2"].find(f"{{{C_NS}}}dLblPos").get("val") == "b"
    assert float(dlbls_0["2"].find(f".//{{{C_NS}}}y").get("val")) < 0
    assert float(dlbls_1["2"].find(f".//{{{C_NS}}}y").get("val")) > 0
    # Explicit point 1 override has pos='r' and positive x
    assert dlbls_0["1"].find(f"{{{C_NS}}}dLblPos").get("val") == "r"
    assert float(dlbls_0["1"].find(f".//{{{C_NS}}}x").get("val")) > 0

    # Package guard must pass cleanly
    guard = pptx_package_guard.verify(out_pptx)
    assert guard["status"] == "passed", guard["problems"]


def test_issue5_apply_archetype_inline_chart_preview_and_emit_payload(tmp_path: Path):
    bp = _sample_v2_graph(with_relations=False)
    db, aid = _store_v2(tmp_path, bp)
    facts_file = tmp_path / "facts.json"
    facts_file.write_text(json.dumps({
        "facts": {
            "F1": {"value": 98, "unit": "%", "source": "测试"},
            "F2": {"value": 4, "unit": "天", "source": "测试"},
            "F3": {"value": 600, "source": "测试"},
            "F4": {"value": 650, "source": "测试"},
            "F5": {"value": 675, "source": "测试"},
            "F6": {"value": 580, "source": "测试"},
            "F7": {"value": 640, "source": "测试"},
            "F8": {"value": 674, "source": "测试"},
        }
    }), encoding="utf-8")
    bindings_file = tmp_path / "bindings.json"
    bindings_file.write_text(json.dumps({
        "page_id": "p01",
        "blocks": {
            "b_title": {"title": "直出图表预览与 Payload 测试"},
            "b_stat": {"items": [{"label": "良率", "fact": "F1"}, {"label": "周期", "fact": "F2"}]},
            "b_chart": {
                "categories": ["Q1", "Q2", "Q3"],
                "series": [
                    {"name": "产线A", "values": [{"fact": "F3"}, {"fact": "F4"}, {"fact": "F5"}]},
                    {"name": "产线B", "values": [{"fact": "F6"}, {"fact": "F7"}, {"fact": "F8"}]},
                ],
            },
        },
    }), encoding="utf-8")

    proj = tmp_path / "proj"
    _, rep, code = agent_harness._execute(json.dumps({
        "schema": "memoppt.agent/1",
        "action": "apply-archetype",
        "parameters": {
            "project": str(proj),
            "id": aid,
            "bindings": str(bindings_file),
            "facts": str(facts_file),
            "library": str(db),
            "emit_payload": True,
        },
    }))
    assert code == 0 and rep["status"] == "passed", rep
    out_html = Path(rep["metrics"]["html"]).read_text(encoding="utf-8")
    # Native chart preview SVG is immediately visible in HTML while preserving data-fact JSON!
    assert 'data-ppt-auto-chart="1"' in out_html
    assert '"fact": "F5"' in out_html or '"fact":"F5"' in out_html
    assert "675" in out_html and "674" in out_html

    # Payload emitted cleanly and upserts cleanly
    payload_path = Path(rep["metrics"]["payload"])
    assert payload_path.is_file()
    payload_doc = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload_doc["genre"] == "technical"
    assert [s["page_id"] for s in payload_doc["slides"]] == ["p01"]

    # Downstream html_fact_inject with --facts accepts the auto-chart SVG with ZERO warnings/errors!
    inj = html_fact_inject.inject_html_dir(proj / "html", tmp_path / "inj_out", facts_path=facts_file)
    assert inj["status"] == "passed", inj["problems"]
    assert not [w for w in inj["warnings"] if isinstance(w, dict) and w.get("code") == "chart_manual_preview_replaced"]
