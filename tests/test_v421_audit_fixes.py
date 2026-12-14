"""Regression tests for v4.2.1 joint audit fixes (P1-1..P1-4, P2-1..P2-4, external blind-test metrics)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import design_patterns
import element_diff
import hermes_ppt
import html_fact_inject
import pattern_feedback
import pattern_refine
import pattern_render
import plan_lock
import portable_preview


def test_p1_1_standard_plan_lock_reorders_page_id_htmls_and_keeps_numbered_strict(tmp_path):
    outline = {
        "genre": "executive_report",
        "governing_thought": "分批推广试点流程",
        "page_budget": {"min": 6, "max": 8},
        "cover": {"page_id": "intro", "claim": "试点结果支持分批推广"},
        "parts": [
            {
                "part_id": "trial",
                "part_title": "试点复盘",
                "part_claim": "试点团队已采用新流程",
                "pages": [
                    {
                        "page_id": "adoption",
                        "intent": "metrics",
                        "claim": "一线团队已形成使用习惯",
                        "supports": ["F1"],
                        "points": [{"text": "采用率", "fact": "F1"}],
                    }
                ],
            },
            {
                "part_id": "rollout",
                "part_title": "推广安排",
                "part_claim": "交付周期可控",
                "pages": [
                    {
                        "page_id": "cycle",
                        "intent": "metrics",
                        "claim": "试点交付周期提供排期依据",
                        "supports": ["F2"],
                        "points": [{"text": "周期", "fact": "F2"}],
                    }
                ],
            },
        ],
        "closing": {
            "page_id": "decision",
            "intent": "summary",
            "claim": "批准分批推广并复核周期",
            "supports": ["F2"],
        },
    }
    out_file = tmp_path / "outline.json"
    out_file.write_text(json.dumps(outline, ensure_ascii=False), encoding="utf-8")
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"facts": {"F1": {"value": 86, "unit": "%"}, "F2": {"value": 12, "unit": "天"}}}), encoding="utf-8")
    assert hermes_ppt.cmd_approve(tmp_path, out_file, facts, "user")["status"] == "passed"

    lock = json.loads((tmp_path / "plan_lock.json").read_text(encoding="utf-8"))
    hdir = tmp_path / "html"
    hdir.mkdir()
    for p in lock["pages"]:
        refs = "".join(f'<span data-fact="{fid}"></span>' for fid in p["supports"])
        (hdir / f"{p['page_id']}.html").write_text(
            f'<meta name="ppt-page-id" content="{p["page_id"]}"><h1 data-ppt-role="title">{p["claim"]}</h1>{refs}',
            encoding="utf-8",
        )
    # Alphabetical order starts with adoption.html, while plan_lock starts with intro
    assert sorted(f.stem for f in hdir.glob("*.html"))[0] == "adoption"
    ordered = plan_lock.ordered_html_files(tmp_path, hdir)
    assert [f.stem for f in ordered] == [p["page_id"] for p in lock["pages"]]
    errs, _, _ = plan_lock.check(tmp_path, {"slides": []}, hdir)
    assert errs == []

    inj = html_fact_inject.inject_html_dir(hdir, tmp_path / "render", facts_path=facts, ordered_files=ordered)
    assert inj["status"] == "passed"
    out_names = sorted(p.name for p in (tmp_path / "render" / "html").glob("*.html"))
    assert [n.split("__", 1)[1] for n in out_names] == [f"{p['page_id']}.html" for p in lock["pages"]]

    # Numbered HTML files with swapped order MUST still fail plan_page_order!
    hdir_num = tmp_path / "html_num"
    hdir_num.mkdir()
    swapped = list(reversed(lock["pages"]))
    for i, p in enumerate(swapped, 1):
        refs = "".join(f'<span data-fact="{fid}"></span>' for fid in p["supports"])
        (hdir_num / f"{i:02d}.html").write_text(
            f'<meta name="ppt-page-id" content="{p["page_id"]}"><h1 data-ppt-role="title">{p["claim"]}</h1>{refs}',
            encoding="utf-8",
        )
    errs_num, _, _ = plan_lock.check(tmp_path, {"slides": []}, hdir_num)
    assert "plan_page_order" in errs_num


def test_p1_2_metrics_note_uses_body_role_and_preview_blocks_ungrounded_numbers():
    pat = design_patterns.definition(
        "metrics",
        dict(axis="row", count=2, align="left", label_position="above", label_pt=12, value_pt=28, unit_pt=12, note_pt=10, gap=6, gutter=24),
    )
    req = {
        "page_id": "p01",
        "intent": "metrics",
        "title": "指标对比",
        "modules": [
            {
                "kind": "metrics",
                "items": [
                    {"label": "留存率", "fact": "F1", "note": "同比增长999%"},
                    {"label": "交付率", "fact": "F1", "note": "稳步提升"},
                ],
            }
        ],
    }
    theme = {
        "bg": "#FFFFFF", "surface": "#F8FAFC", "surface_alt": "#F1F5F9", "border": "#CBD5E1",
        "accent": "#0F766E", "accent_soft": "#CCFBF1", "text": "#0F172A", "muted": "#475569",
        "font_major": "Microsoft YaHei", "font_minor": "Microsoft YaHei",
    }
    layout, _, _ = pattern_render.assemble(theme, {"top": 40, "bottom": 40, "left": 60, "right": 60}, req, [pat], {"F1": {"value": 17, "unit": "%"}}, "0" * 24)
    note_nodes = [n for n in layout["nodes"] if n["name"].endswith(("note0", "note1"))]
    assert note_nodes and all(n["role"] == "body" for n in note_nodes)

    html_doc = '<html><body><div data-ppt-role="body">同比增长999%</div></body></html>'
    fl = {"allowed_numbers": ["17%"], "numbers_by_source": {"p01.html": ["17%"]}, "ignore_roles": ["footer", "eyebrow", "label"], "ignore_years": True}
    with pytest.raises(ValueError, match="ungrounded_preview_number"):
        portable_preview._verify_preview_facts(html_doc, "p01.html", fl)


def test_p1_3a_image_resize_keeps_caption_gap_unchanged():
    rules = {"caption_gap": 12.0, "credit_gap": 6.0}
    pairs = {
        "image": ({"box": [60, 100, 400, 225]}, {"box": [60, 100, 400, 249]}),
        "caption_pt": ({"box": [60, 337, 400, 20]}, {"box": [60, 361, 400, 20]}),
    }
    assert list(pattern_feedback._gaps(rules, pairs)) == []


def test_p1_3b_refine_value_pt_preserves_visible_unit_pt():
    parent = design_patterns.definition(
        "metrics",
        dict(axis="row", count=3, align="left", label_position="above", label_pt=9, value_pt=21, unit_pt=9.75, note_pt=8.25, gap=3, gutter=15),
    )
    before_unit = pattern_render.rendered_sizes("metrics", parent["rules"])["unit_pt"]
    child = pattern_refine._propose(parent, [{"field": "value_pt", "before": 28, "after": 32}])
    after_sizes = pattern_render.rendered_sizes("metrics", child["rules"])
    assert after_sizes["value_pt"] == 32
    assert abs(after_sizes["unit_pt"] - before_unit) < 0.05


def test_p1_3c_small_master_pt_scale_unscales_font_edits():
    pat = design_patterns.definition(
        "takeaway",
        dict(accent="left", text_pt=16, height=56, inset=24),
    )
    key = "a" * 24
    pref = pattern_render.prefix(key, 0, pat["pattern_id"])
    nm = pref + "text"
    part = {"pattern_id": pat["pattern_id"], "kind": "takeaway", "index": 0, "objects": {nm: "text_pt"}}
    old = {"id": "1", "source_id": "1", "name": "s01/" + nm, "kind": "text", "box": [60, 500, 900, 50], "runs": [{"text": "结论", "pt": 12.0}], "paragraphs": [{"attributes": {"algn": "l"}}]}
    new = {**old, "runs": [{"text": "结论", "pt": 15.0}]}
    outcome, changes = pattern_feedback._evaluate(part, pat, {nm: old}, {old["name"]: new}, {"1": new}, False, pt_scale=0.75)
    assert outcome == "adjusted"
    assert changes == [{"field": "text_pt", "before": 16.0, "after": 20.0}]


def test_p1_3d_split_runs_on_value_do_not_corrupt_unit_pt():
    pat = design_patterns.definition(
        "metrics",
        dict(axis="row", count=1, align="left", label_position="above", label_pt=12, value_pt=28, unit_pt=13, note_pt=0, gap=6, gutter=0),
    )
    key = "b" * 24
    pref = pattern_render.prefix(key, 0, pat["pattern_id"])
    nm = pref + "value0"
    part = {"pattern_id": pat["pattern_id"], "kind": "metrics", "index": 0, "objects": {nm: "value_pt"}}
    old = {"id": "1", "source_id": "1", "name": "s01/" + nm, "kind": "text", "box": [60, 200, 200, 40], "runs": [{"text": "123", "pt": 28.0}, {"text": "ms", "pt": 13.0}], "paragraphs": [{"attributes": {"algn": "l"}}]}
    new = {**old, "runs": [{"text": "12", "pt": 28.0}, {"text": "3", "pt": 28.0}, {"text": "ms", "pt": 13.0}]}
    outcome, changes = pattern_feedback._evaluate(part, pat, {nm: old}, {old["name"]: new}, {"1": new}, False, pt_scale=1.0)
    assert outcome == "adopted" and changes == []


def test_p2_1_figure_with_aside_fits_standard_16_9_and_wide_aspects():
    theme = {
        "bg": "#FFFFFF", "surface": "#F8FAFC", "surface_alt": "#F1F5F9", "border": "#CBD5E1",
        "accent": "#0F766E", "accent_soft": "#CCFBF1", "text": "#0F172A", "muted": "#475569",
        "font_major": "Microsoft YaHei", "font_minor": "Microsoft YaHei",
    }
    safe = {"top": 40, "bottom": 40, "left": 60, "right": 60}
    for aspect in (1.6, 1.778, 2.0, 2.8):
        pat = design_patterns.definition("figure", dict(aspect=aspect, caption_gap=10, credit_gap=4, caption_pt=13, credit_pt=10, align="left"))
        req = {
            "page_id": "p02",
            "intent": "evidence_media",
            "title": "实拍说明",
            "modules": [{"kind": "figure", "asset_id": "img1", "caption": "图注", "credit": "来源", "aside": {"heading": "核心发现", "body": "简短说明"}}],
        }
        layout, _, _ = pattern_render.assemble(theme, safe, req, [pat], {}, "c" * 24)
        for n in layout["nodes"]:
            _, ny, _, nh = n["box"]
            assert ny + nh <= 720 - safe["bottom"] + 0.5, f"aspect={aspect} overflowed bottom: {n}"


def test_p2_2_alignment_change_detected_and_decoration_delete_not_replaced():
    pat = design_patterns.definition("takeaway", dict(accent="left", text_pt=16, height=56, inset=24))
    key = "d" * 24
    pref = pattern_render.prefix(key, 0, pat["pattern_id"])
    t_name, m_name = pref + "text", pref + "mark"
    part = {"pattern_id": pat["pattern_id"], "kind": "takeaway", "index": 0, "objects": {t_name: "text_pt", m_name: "decoration"}}
    old_t = {"id": "1", "source_id": "1", "name": "s01/" + t_name, "kind": "text", "box": [60, 500, 900, 50], "runs": [{"text": "结论", "pt": 16.0}], "paragraphs": [{"attributes": {"algn": "l"}}]}
    old_m = {"id": "2", "source_id": "2", "name": "s01/" + m_name, "kind": "shape", "box": [60, 500, 5, 50], "runs": [], "paragraphs": []}
    # Alignment changed l -> r
    new_t = {**old_t, "paragraphs": [{"attributes": {"algn": "r"}}]}
    diff = element_diff.compare_slides({"nodes": [old_t]}, {"nodes": [new_t]})
    assert any(c["kind"] == "paragraph_align_changed" for c in diff["changes"])
    outcome1, _ = pattern_feedback._evaluate(part, pat, {t_name: old_t, m_name: old_m}, {old_t["name"]: new_t, old_m["name"]: old_m}, {"1": new_t, "2": old_m}, False)
    assert outcome1 == "adjusted"
    # Decoration mark deleted -> adjusted, NOT replaced!
    outcome2, _ = pattern_feedback._evaluate(part, pat, {t_name: old_t, m_name: old_m}, {old_t["name"]: old_t}, {"1": old_t}, False)
    assert outcome2 == "adjusted"


def test_p2_4_rejects_same_sqlite_for_db_and_personal_library(tmp_path):
    shared = tmp_path / "shared.sqlite"
    shared.write_bytes(b"")
    with pytest.raises(ValueError, match="personal_library_and_archive_must_be_separate"):
        hermes_ppt.cmd_prepare(tmp_path / "proj", "bp", db_path=shared, library=shared)


def test_metrics_clustering_recovers_single_hero_kpi_and_multirow_metrics():
    # Single 54pt "41%" KPI with 14pt note below (real consulting slidewell pattern)
    nodes = {
        "v1": {"id": "v1", "kind": "text", "parent": None, "box": [149, 200, 180, 60], "text": "41%", "runs": [{"text": "41%", "pt": 54.0}], "paragraphs": [{"attributes": {"algn": "l"}}]},
        "n1": {"id": "n1", "kind": "text", "parent": None, "box": [149, 266, 200, 24], "text": "market share in UK", "runs": [{"text": "market share in UK", "pt": 14.0}], "paragraphs": [{"attributes": {"algn": "l"}}]},
    }
    edges = [{"kind": "metric_note", "from": "n1", "to": "v1"}]
    found = [p for p in design_patterns._metrics(nodes, edges) if p]
    assert len(found) == 1 and found[0]["rules"]["count"] == 1 and found[0]["rules"]["value_pt"] == 54.0
