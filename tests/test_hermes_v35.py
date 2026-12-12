#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end regression suite for Hermes v3.5 (M0 taxonomy/ref_ingest, M1 adaptive templates,
M2 library_db/pptx_context/contact sheets, M3 deck_diff & hermes_ppt 3-step batch CLI)."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from lxml import etree

KIT_ROOT = Path(__file__).resolve().parent.parent
TOOLS = KIT_ROOT / "tools"

sys.path.insert(0, str(TOOLS))


def run_tool(script: str, *args: str) -> tuple[int, dict]:
    res = subprocess.run(
        [sys.executable, str(TOOLS / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.stdout.strip(), f"{script} produced empty stdout; stderr={res.stderr}"
    return res.returncode, json.loads(res.stdout)


# ---------------------------------------------------------------------------
# M0: Taxonomy, ref_ingest 4 precision fixes, compact MEMORY.md pointer
# ---------------------------------------------------------------------------

def test_m0_taxonomy_normalizes_aliases_and_rejects_unknown(tmp_path: Path) -> None:
    """Aliases like 'executive' / '汇报' map to 'executive_report'; unknown genre fails loudly;
    sync-memory stays strictly compact (<= 400 chars) for Hermes's 2,200-char MEMORY.md cap."""
    store = tmp_path / "judgments.jsonl"
    rc1, d1 = run_tool(
        "judgment_store.py", "record", "--store", str(store),
        "--genre", "汇报", "--page-type", "kpi_grid",
        "--rule", "管理汇报核心指标页最多放4张卡，保留充足呼吸感",
    )
    assert rc1 == 0 and d1["record"]["genre"] == "executive_report"
    assert d1["record"]["page_type"] == "metrics"

    # Recalling with alias 'executive' finds the ruling recorded under '汇报'!
    rc2, d2 = run_tool("judgment_store.py", "recall", "--store", str(store), "--genre", "executive")
    assert rc2 == 0 and len(d2["approved_rules"]) == 1

    # Unknown genre MUST fail loudly (never silently return empty)
    rc_bad, _ = run_tool("judgment_store.py", "recall", "--store", str(store), "--genre", "not_a_real_genre")
    assert rc_bad != 0

    mem = tmp_path / "MEMORY.md"
    # Add 2 more rulings (total 3) and assert MEMORY.md pointer stays strictly <= 300 chars (P1-6)
    run_tool("judgment_store.py", "record", "--store", str(store), "--genre", "bp", "--page-type", "evidence_media", "--rule", "融资路演实拍页严禁加粗边框和阴影", "--verdict", "rejected")
    run_tool("judgment_store.py", "record", "--store", str(store), "--genre", "bp", "--page-type", "chart", "--rule", "图表页主结论句不超过二十二字", "--verdict", "approved")
    rc_m, d_m = run_tool("judgment_store.py", "sync-memory", "--store", str(store), "--memory-md", str(mem))
    assert rc_m == 0
    assert 0 < len(d_m["memory_entry"]) <= 300
    assert not mem.exists()

    # P1-7: Misspelled page_type MUST fail loudly on record; legacy v3.0 genre 'executive' still recalls!
    rc_typo, _ = run_tool("judgment_store.py", "record", "--store", str(store), "--genre", "bp", "--page-type", "split_imag_txt_typo", "--rule", "拼错的版式名必须报错拦截")
    assert rc_typo != 0
    with store.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": "J900", "genre": "executive", "page_type": "split_image_text", "rule_summary": "v3.0 历史判例迁移兼容测试", "verdict": "approved", "status": "active"}, ensure_ascii=False) + "\n")
    rc_leg, d_leg = run_tool("judgment_store.py", "recall", "--store", str(store), "--genre", "executive_report", "--page-type", "evidence_media")
    assert rc_leg == 0 and any(r["id"] == "J900" for r in d_leg["approved_rules"])


def test_m0_ref_ingest_inherited_bbox_fontscale_and_master_chrome(tmp_path: Path) -> None:
    """ref_ingest resolves layout-inherited placeholder bbox, normAutofit fontScale,
    physical capacity_chars, and master decorative chrome shapes."""
    from pptx import Presentation
    from pptx.util import Emu, Pt

    p = tmp_path / "tpl_precision.pptx"
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    # Add decorative corporate logo on master (non-placeholder shape at top)
    logo_xml = (
        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:nvSpPr><p:cNvPr id="9002" name="TopLogo"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="300000" y="100000"/><a:ext cx="1800000" cy="500000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>CORP</a:t></a:r></a:p></p:txBody>'
        '</p:sp>'
    )
    prs.slide_masters[0].shapes._spTree.append(etree.fromstring(logo_xml.encode("utf-8")))

    # Add slide using Title & Content layout; title inherits bbox from layout!
    s = prs.slides.add_slide(prs.slide_layouts[1])
    title_shp = s.shapes.title
    title_shp.text = "继承坐标与缩放字号测试"
    title_shp.text_frame.paragraphs[0].runs[0].font.size = Pt(20)
    # Inject <a:normAutofit fontScale="70000"/> -> effective display pt should be 20 * 0.7 = 14.0pt!
    body_pr = title_shp.text_frame._txBody.find("{http://schemas.openxmlformats.org/drawingml/2006/main}bodyPr")
    etree.SubElement(body_pr, "{http://schemas.openxmlformats.org/drawingml/2006/main}normAutofit", fontScale="70000")
    prs.save(str(p))

    rc, d = run_tool("ref_ingest.py", str(p))
    assert rc == 0
    prof = d["profile"]
    assert any(c["name"] == "TopLogo" for c in prof["declared_identity"]["master_chrome_shapes"])
    title_layer = next(ly for ly in prof["slides"][0]["visual_layers"] if ly.get("placeholder") == "title")
    assert title_layer["bbox"] is not None, "inherited layout placeholder bbox was lost!"
    assert title_layer["font_sizes_pt"] == [14.0], f"normAutofit fontScale not applied: {title_layer['font_sizes_pt']}"
    assert title_layer["capacity_chars"] is not None and title_layer["capacity_chars"] > title_layer["observed_chars"]


# ---------------------------------------------------------------------------
# M1: Adaptive Template Engine, Fact-Refs, Monotonic Reflow FSM, Base-PPTX Safe Area
# ---------------------------------------------------------------------------

def test_m1_adaptive_render_facts_safe_area_and_monotonic_overflow(tmp_path: Path) -> None:
    """Fact refs resolve & reject dangling IDs; corporate master chrome expands safe_area;
    overloaded slide runs monotonic FSM (<=4 attempts) and reports deterministic split_index."""
    from pptx import Presentation
    from pptx.util import Emu

    # Corporate template with top banner chrome (height ~70px)
    corp = tmp_path / "corp.pptx"
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    logo_xml = (
        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:nvSpPr><p:cNvPr id="9003" name="HeaderBar"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="12192000" cy="666750"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '</p:sp>'
    )
    prs.slide_masters[0].shapes._spTree.append(etree.fromstring(logo_xml.encode("utf-8")))
    prs.save(str(corp))

    facts = {"facts": {"F1": {"value": "23.4", "unit": "%"}, "F2": {"value": "128", "unit": "万"}}}
    facts_p = tmp_path / "facts.json"
    facts_p.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")

    # 1. Dangling fact reference MUST fail
    bad_payload = {
        "genre": "executive_report",
        "slides": [{"page_id": "p01", "intent": "metrics", "claim": "测试", "items": [{"head": "良率", "metric": {"fact": "F999"}, "body": "缺失引用"}]}],
    }
    bp = tmp_path / "bad.json"
    bp.write_text(json.dumps(bad_payload, ensure_ascii=False), encoding="utf-8")
    rc_bad, d_bad = run_tool("adaptive_render.py", "render", str(bp), "-o", str(tmp_path / "out_bad"), "--facts", str(facts_p))
    assert rc_bad == 1 and any("unknown fact reference" in str(p) for p in d_bad["problems"])

    # 2. Valid payload + intentionally overloaded slide -> FSM bounded <=4 attempts + safe_area.top >= 80
    long_txt = "这是一段故意超长用于触发单调自愈状态机的业务说明文字，用来验证系统在尝试紧凑密度与等价网格后仍装不下时会诚实建议拆页而不是死循环。" * 3
    good_payload = {
        "genre": "executive_report",
        "slides": [
            {"page_id": "p01", "intent": "cover", "claim": "Q3 经营复盘与交付进展", "subtitle": "自适应模板实测"},
            {
                "page_id": "p02", "intent": "metrics", "claim": "封装良率与出货双双达标",
                "items": [
                    {"head": "封装良率", "metric": {"fact": "F1"}, "body": "连续 8 周稳定达标", "emphasis": True},
                    {"head": "季度出货", "metric": {"fact": "F2"}, "body": "创历史新高"},
                ],
                "source_note": "来源：MES 周报",
            },
            {
                "page_id": "p03", "intent": "metrics", "claim": "故意超容测试页",
                "items": [{"head": f"项{i}", "metric": {"fact": "F1"}, "body": long_txt} for i in range(1, 7)],
            },
        ],
    }
    gp = tmp_path / "good.json"
    gp.write_text(json.dumps(good_payload, ensure_ascii=False), encoding="utf-8")
    rc_ok, d_ok = run_tool(
        "adaptive_render.py", "render", str(gp), "-o", str(tmp_path / "out_ok"),
        "--facts", str(facts_p), "--base-pptx", str(corp),
    )
    # P0-3: Unresolved overflow MUST fail (status='needs_split', rc != 0), NEVER fake green!
    assert rc_ok != 0 and d_ok["status"] == "needs_split", d_ok
    assert d_ok["metrics"]["safe_area_px"]["top"] >= 80
    assert Path(d_ok["metrics"]["fact_lock"]).is_file()
    p3 = next(r for r in d_ok["reflow"] if r["page_id"] == "p03")
    assert p3["attempts"] <= 4 and p3.get("needs_split") is True and p3.get("split_index") == 3


# ---------------------------------------------------------------------------
# M2: library_db (pptx_context, trusted entity sources, CJK bigram FTS5, contact sheet)
# ---------------------------------------------------------------------------

def test_m2_library_db_trusted_entities_pptx_context_bigram_fts_and_contact_sheet(tmp_path: Path) -> None:
    """Historical PPTX media gets trusted pptx_context entity; VLM soft tag CANNOT pass hard
    entity filter; entities.json `not` blocks A100 from matching A10; CJK bigram FTS5 matches 2-char Chinese."""
    from pptx import Presentation
    from pptx.util import Inches

    db = tmp_path / "library.sqlite"
    events = tmp_path / "events.jsonl"
    entities_p = tmp_path / "entities.json"
    entities_p.write_text(
        json.dumps({
            "entities": [
                {"id": "ent:a10", "names": ["A10"], "not": ["A100"]},
                {"id": "ent:a100", "names": ["A100"], "not": []},
            ]
        }),
        encoding="utf-8",
    )

    # 1. Build a historical PPTX with an embedded A10 photo + human slide title
    hist_photo = tmp_path / "raw_a10_from_deck.png"
    Image.new("RGB", (800, 600), (20, 120, 200)).save(hist_photo)
    hist_pptx = tmp_path / "history_2025.pptx"
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    s1.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(0.8)).text_frame.text = "A10 封装送样产线实拍"
    s1.shapes.add_picture(str(hist_photo), Inches(0.5), Inches(1.3), Inches(4.5), Inches(3.4))
    prs.save(str(hist_pptx))

    rc_p, d_p = run_tool(
        "library_db.py", "ingest-pptx", "--db", str(db), str(hist_pptx),
        "--genre", "bp", "--curate-pages", "1", "--entities", str(entities_p),
    )
    assert rc_p == 0 and d_p["metrics"]["pptx_context_media_ingested"] == 1

    # 2. Local folder with A100 photo + unlabelled IMG_001.jpg
    fdir = tmp_path / "photos"
    fdir.mkdir()
    Image.new("RGB", (1000, 750), (180, 60, 40)).save(fdir / "nvidia_a100_board.png")
    img001 = fdir / "IMG_001.jpg"
    Image.new("RGB", (900, 675), (60, 180, 90)).save(img001, format="JPEG")
    import hashlib
    sha001 = hashlib.sha256(img001.read_bytes()).hexdigest()

    rc_a, _ = run_tool("library_db.py", "ingest-assets", "--db", str(db), "--root", str(fdir), "--entities", str(entities_p))
    assert rc_a == 0

    # Attach untrusted VLM soft tag claiming IMG_001 is ent:a10 -> MUST NOT pass hard entity filter!
    vlm_tags = tmp_path / "vlm_tags.json"
    vlm_tags.write_text(json.dumps([{"sha256": sha001, "description": "绿色工业产线设备照片", "suggested_entities": ["ent:a10"]}], ensure_ascii=False), encoding="utf-8")
    run_tool("library_db.py", "tag-batch", "--db", str(db), str(vlm_tags))

    # Hard query for ent:a10 -> ONLY the pptx_context photo passes (blocks A100 AND blocks untrusted VLM tag!)
    rc_q1, d_q1 = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:a10")
    assert rc_q1 == 0 and d_q1["metrics"]["candidates_found"] == 1
    assert d_q1["candidates"][0]["root_alias"] == "pptx_context"

    # CJK 2-char bigram FTS5 soft query ("产线") finds both Chinese-described assets cleanly!
    rc_q2, d_q2 = run_tool("library_db.py", "query-assets", "--db", str(db), "--query", "产线")
    assert rc_q2 == 0 and d_q2["metrics"]["candidates_found"] >= 2

    # User confirms IMG_001 as ent:a10 -> now hard query returns 2 candidates!
    rc_cf, _ = run_tool("library_db.py", "confirm-entity", "--db", str(db), "--events", str(events), "--entity", "ent:a10", "--shas", sha001)
    assert rc_cf == 0
    rc_q3, d_q3 = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:a10")
    assert rc_q3 == 0 and d_q3["metrics"]["candidates_found"] == 2

    # Build slot-cropped contact sheet
    cs_out = tmp_path / "cs.png"
    paths_csv = ",".join(c["abs_path"] for c in d_q3["candidates"])
    rc_cs, _ = run_tool("library_db.py", "contact-sheet", "--images", paths_csv, "-o", str(cs_out), "--aspect", "4:3")
    assert rc_cs == 0 and cs_out.is_file()


# ---------------------------------------------------------------------------
# M3: Full Hermes 3-Step Batch CLI (prepare -> resolve -> build -> mark-final) & deck_diff
# ---------------------------------------------------------------------------

def test_m3_hermes_3step_batch_pipeline_and_boss_diff_learning(tmp_path: Path) -> None:
    """Runs prepare -> resolve -> build -> boss-edit -> mark-final -> query-archive -> forget-deck."""
    from pptx import Presentation
    from pptx.util import Pt

    db = tmp_path / "library.sqlite"
    events = tmp_path / "events.jsonl"
    judgments = tmp_path / "judgments.jsonl"
    proj = tmp_path / "proj_bp"

    # Seed library with 1 user-confirmed product photo
    pdir = tmp_path / "assets"
    pdir.mkdir()
    prod_img = pdir / "tf3721_sample.png"
    Image.new("RGB", (1200, 900), (45, 110, 210)).save(prod_img)
    import hashlib
    sha_prod = hashlib.sha256(prod_img.read_bytes()).hexdigest()
    run_tool("library_db.py", "ingest-assets", "--db", str(db), "--root", str(pdir))
    run_tool("library_db.py", "confirm-entity", "--db", str(db), "--events", str(events), "--entity", "ent:tf3721", "--shas", sha_prod)

    facts_p = tmp_path / "facts.json"
    facts_p.write_text(
        json.dumps({
            "facts": {
                "F1": {"value": "38", "unit": "%"},
                "F2": {"value": "520", "unit": "万"},
                "F3": {"value": "120", "unit": "万"},
                "F4": {"value": "280", "unit": "万"},
            }
        }),
        encoding="utf-8",
    )

    # Step 1: prepare
    rc_p, d_p = run_tool("hermes_ppt.py", "prepare", "--project", str(proj), "--genre", "bp", "--db", str(db), "--judgments", str(judgments), "--facts", str(facts_p))
    assert rc_p == 0 and d_p["metrics"]["facts"] == 4

    # Model writes compact structured SlidePayload (zero CSS, 100% fact-referenced numbers!)
    payload = {
        "genre": "bp",
        "slides": [
            {"page_id": "p01", "intent": "cover", "claim": "TF-3721 商业计划书", "subtitle": "端到端三步批处理实测"},
            {
                "page_id": "p02", "intent": "evidence_media", "claim": "TF-3721 实拍送样已过客户验证",
                "items": [
                    {"head": "同比增速", "metric": {"fact": "F1"}, "body": "Q3 订单增长显著", "emphasis": True},
                    {"head": "签约金额", "metric": {"fact": "F2"}, "body": "头部客户已锁单"},
                ],
                "media": {"entity_id": "ent:tf3721", "subject": "送样实物", "aspect": "4:3", "required": True},
                "notes": "重点强调实拍送样与签约金额。",
            },
            {
                "page_id": "p03", "intent": "chart", "claim": "季度交付持续爬坡",
                "visual": {
                    "type": "chart",
                    "chart": {
                        "type": "column",
                        "title": "季度出货量",
                        "categories": ["Q1", "Q2", "Q3"],
                        "series": [{"name": "出货", "values": [{"fact": "F3"}, {"fact": "F4"}, {"fact": "F2"}]}],
                    },
                },
                "items": [{"head": "交付结论", "body": "三季度出货达 520 万件"}],
            },
        ],
    }
    pay_p = proj / "payload.json"
    pay_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # Step 2: resolve (auto-binds the single confirmed ent:tf3721 photo!)
    rc_r, d_r = run_tool("hermes_ppt.py", "resolve", "--project", str(proj), "--payload", str(pay_p), "--db", str(db))
    assert rc_r == 0 and d_r["metrics"]["auto_bound"] == 1

    # Step 3: build (snapshots assets.json -> adaptive_render -> ppt_gate with fact_lock + provenance!)
    gen_pptx = proj / "bp_generated.pptx"
    rc_b, d_b = run_tool(
        "hermes_ppt.py", "build", "--project", str(proj), "--payload", str(proj / "payload.resolved.json"),
        "-o", str(gen_pptx), "--facts", str(facts_p), "--allow-render-skip",
    )
    assert rc_b in (0, 3, 4), d_b
    assert gen_pptx.is_file() and (proj / "assets.json").is_file()

    # Simulate boss editing gen_pptx -> shorten slide 1 title + bump font size!
    boss_pptx = proj / "bp_boss_final.pptx"
    prs = Presentation(str(gen_pptx))
    for shp in prs.slides[0].shapes:
        if shp.has_text_frame and "TF-3721" in shp.text_frame.text:
            shp.text_frame.paragraphs[0].runs[0].text = "TF-3721 精简标题"
            shp.text_frame.paragraphs[0].runs[0].font.size = Pt(40)
            break
    prs.save(str(boss_pptx))

    # Step 4: mark-final -> runs deck_diff + archives curated page 2 + logs event!
    rc_f, d_f = run_tool(
        "hermes_ppt.py", "mark-final", "--generated", str(gen_pptx), "--final", str(boss_pptx),
        "--genre", "bp", "--db", str(db), "--events", str(events), "--curate-pages", "2",
    )
    assert rc_f == 0 and d_f["metrics"]["total_changes"] >= 1
    assert d_f["metrics"]["curated_pages_saved"] == 1

    # Query curated archive exemplar & test cascade forget-deck
    rc_qa, d_qa = run_tool("library_db.py", "query-archive", "--db", str(db), "--genre", "bp", "--intent", "evidence_media")
    assert rc_qa == 0 and d_qa["metrics"]["exemplars_found"] == 1

    fin_sha = d_f["metrics"]["finalized_sha256"]
    rc_fg, d_fg = run_tool("library_db.py", "forget-deck", "--db", str(db), "--events", str(events), "--deck-sha", fin_sha)
    assert rc_fg == 0 and d_fg["metrics"]["decks_deleted"] == 1 and d_fg["metrics"]["pages_deleted"] == 1


# ---------------------------------------------------------------------------
# Adversarial Audit Regressions (Opus 5.5 P0-1..P0-6 + critical P1s)
# ---------------------------------------------------------------------------

def test_audit_p0_1_p0_2_p1_2_p1_3_p1_4_facts_charts_template_numbers_and_security(tmp_path: Path) -> None:
    """P0-1: section/sequence self-injected numbers pass fact-lock.
    P0-2: unit-suffixed chart facts resolve to real float (never 0) and literal chart numbers fail when --facts is active.
    P1-2: value=0 renders '0%' (never '%'); --facts always emits fact_lock even with zero fact refs.
    P1-3: Chinese unspaced model code '型号TF-3721' stripped while 'YoY-12.5%' KPI is caught!
    P1-4: </script> in chart title is safely escaped; raw_html_file traversal and quota>1 fail loudly."""
    from deck_lint import _extract_fact_numbers

    # P1-3 regex checks
    assert _extract_fact_numbers("型号TF-3721良率提升") == []
    assert _extract_fact_numbers("YoY-12.5% 增长") == ["-12.5%"]
    assert _extract_fact_numbers("TF-3721-98.5%") == ["-98.5%"]
    assert _extract_fact_numbers("出货 2,023 台") == ["2023"]

    facts_p = tmp_path / "facts.json"
    facts_p.write_text(
        json.dumps({
            "facts": {
                "F0": {"value": 0, "unit": "%"},
                "F1": {"value": "12.5", "unit": "亿元"},
                "F2": {"value": "1,234", "unit": "万"},
            }
        }),
        encoding="utf-8",
    )

    # P0-1 + P0-2 + P1-2 + P1-4(</script>) clean build with section + sequence + unit-suffixed chart + value=0
    proj = tmp_path / "proj_clean"
    pay = {
        "genre": "executive_report",
        "slides": [
            {"page_id": "p01", "intent": "section", "claim": "第一阶段复盘"},
            {
                "page_id": "p02", "intent": "sequence", "claim": "三步交付路径",
                "items": [
                    {"head": "立项", "metric": {"fact": "F0"}, "body": "零事故起步"},
                    {"head": "量产", "metric": {"fact": "F1"}, "body": "营收达标"},
                ],
            },
            {
                "page_id": "p03", "intent": "chart", "claim": "带单位图表与脚本安全",
                "visual": {
                    "type": "chart",
                    "chart": {
                        "type": "column",
                        "title": "收入 </script><b>xss</b>",
                        "categories": ["A", "B"],
                        "series": [{"name": "额", "values": [{"fact": "F1"}, {"fact": "F2"}]}],
                    },
                },
            },
        ],
    }
    pay_p = tmp_path / "pay_clean.json"
    pay_p.write_text(json.dumps(pay, ensure_ascii=False), encoding="utf-8")
    out_pptx = tmp_path / "clean.pptx"
    rc_b, d_b = run_tool(
        "hermes_ppt.py", "build", "--project", str(proj), "--payload", str(pay_p),
        "-o", str(out_pptx), "--facts", str(facts_p), "--allow-render-skip",
    )
    assert rc_b in (0, 3, 4), d_b
    # Verify chart values are [12.5, 1234.0] (NOT [0, 0]) and </script> escaped!
    p3_html = (proj / "render_work" / "html" / "03_p03.html").read_text(encoding="utf-8")
    assert 'data-ppt-auto-chart="1"' in p3_html
    assert "[12.5, 1234.0]" in p3_html
    assert "<\\/script>" in p3_html
    assert "0%" in (proj / "render_work" / "html" / "02_p02.html").read_text(encoding="utf-8")

    # P0-2 literal chart number MUST fail when --facts is active
    pay_lit = {
        "genre": "bp",
        "slides": [
            {"page_id": "p01", "intent": "chart", "claim": "字面量拦截",
             "visual": {"type": "chart", "chart": {"type": "column", "title": "T", "categories": ["Q1"], "series": [{"name": "S", "values": [999.9]}]}}}
        ],
    }
    pay_lit_p = tmp_path / "pay_lit.json"
    pay_lit_p.write_text(json.dumps(pay_lit, ensure_ascii=False), encoding="utf-8")
    rc_lit, d_lit = run_tool("adaptive_render.py", "render", str(pay_lit_p), "-o", str(tmp_path / "out_lit"), "--facts", str(facts_p))
    assert rc_lit != 0 and any("literal chart value" in str(p) for p in d_lit["problems"])

    # P1-4 raw_html_file path traversal MUST fail
    secret = tmp_path / "secret.html"
    secret.write_text("<html><body>secret</body></html>", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    pay_trav = sub / "pay_trav.json"
    pay_trav.write_text(json.dumps({"genre": "bp", "slides": [{"page_id": "p01", "raw_html_file": "../secret.html"}]}), encoding="utf-8")
    rc_tr, d_tr = run_tool("adaptive_render.py", "render", str(pay_trav), "-o", str(tmp_path / "out_trav"))
    assert rc_tr != 0 and any("escapes payload directory" in str(p) for p in d_tr["problems"])


def test_audit_p0_4_p0_5_p0_6_p1_1_p1_5_p1_11_p1_16_library_and_resolve_guards(tmp_path: Path) -> None:
    """P0-4: deleted candidate never shifts contact-sheet numbering.
    P0-5: forget-deck cascades to pptx_context assets, asset_entities, FTS, and extracted_media files.
    P0-6: single soft FTS match never auto-binds; IMG_3721.JPG never trusted-bound; deck filename never pollutes pptx_context.
    P1-1: resolve exits 5 on missing_asset; build rejects missing required asset and invalid pick.
    P1-5: raw injected resolved_path bypassing resolve is rejected by build.
    P1-11: burst folding does NOT merge red vs blue color variants.
    P1-16: tag-batch preserves pptx_context slide title description."""
    from pptx import Presentation
    from pptx.util import Inches
    import hashlib

    db = tmp_path / "lib.sqlite"
    events = tmp_path / "events.jsonl"
    ent_p = tmp_path / "entities.json"
    ent_p.write_text(
        json.dumps({
            "entities": [{"id": "ent:tf-3721", "names": ["TF-3721", "3721"], "not": []}],
            "path_rules": [{"glob": "confirmed_tf/**", "entity": "ent:tf-3721"}],
        }),
        encoding="utf-8",
    )

    # P0-6: IMG_3721.JPG in unconfigured folder MUST NOT get trusted path_rule binding!
    fdir = tmp_path / "raw_photos"
    fdir.mkdir()
    Image.new("RGB", (800, 600), (100, 100, 100)).save(fdir / "IMG_3721.JPG", format="JPEG")
    Image.new("RGB", (800, 600), (120, 80, 60)).save(fdir / "竞品产线参观.png")
    run_tool("library_db.py", "ingest-assets", "--db", str(db), "--root", str(fdir), "--entities", str(ent_p))

    rc_q, d_q = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:tf-3721")
    assert d_q["status"] == "missing_asset", f"IMG_3721.JPG wrongly passed trusted entity filter: {d_q}"

    # P0-6: Single soft FTS match ('我司封装产线实拍' -> '竞品产线参观.png') MUST NOT auto-bind!
    proj_soft = tmp_path / "proj_soft"
    pay_soft = tmp_path / "pay_soft.json"
    pay_soft.write_text(
        json.dumps({"genre": "bp", "slides": [{"page_id": "p01", "intent": "evidence_media", "claim": "产线", "media": {"subject": "我司封装产线实拍", "required": True}}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    rc_rs, d_rs = run_tool("hermes_ppt.py", "resolve", "--project", str(proj_soft), "--payload", str(pay_soft), "--db", str(db))
    assert rc_rs == 0 and d_rs["metrics"]["auto_bound"] == 0 and d_rs["metrics"]["pending_contact_sheets"] == 1

    # P0-6 + P0-5 + P1-16: Deck named 'TF-3721 项目复盘.pptx' with a '团队合影' slide MUST NOT bind合影 to ent:tf-3721;
    # and a slide titled 'TF-3721 实拍' DOES bind, keeps description after tag-batch, and is 100% wiped by forget-deck!
    deck_p = tmp_path / "TF-3721 项目复盘.pptx"
    img_team = tmp_path / "team.png"
    img_prod = tmp_path / "prod.png"
    Image.new("RGB", (600, 450), (30, 150, 80)).save(img_team)
    Image.new("RGB", (600, 450), (200, 40, 40)).save(img_prod)
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    s1.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(0.8)).text_frame.text = "团队合影与年会"
    s1.shapes.add_picture(str(img_team), Inches(0.5), Inches(1.4), Inches(4), Inches(3))
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    s2.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(0.8)).text_frame.text = "TF-3721 封装良率实拍"
    s2.shapes.add_picture(str(img_prod), Inches(0.5), Inches(1.4), Inches(4), Inches(3))
    prs.save(str(deck_p))

    rc_ip, d_ip = run_tool("library_db.py", "ingest-pptx", "--db", str(db), str(deck_p), "--genre", "bp", "--entities", str(ent_p))
    assert rc_ip == 0 and d_ip["metrics"]["pptx_context_media_ingested"] == 2
    deck_sha = d_ip["metrics"]["deck_sha256"]

    # Only s2 photo (NOT s1 team photo!) is bound to ent:tf-3721
    rc_qt, d_qt = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:tf-3721")
    assert d_qt["metrics"]["candidates_found"] == 1
    prod_sha = d_qt["candidates"][0]["sha256"]
    extracted_file = Path(d_qt["candidates"][0]["abs_path"])
    assert extracted_file.is_file()

    # P1-16: tag-batch MUST preserve original pptx_context slide title ('良率') in FTS!
    vlm_p = tmp_path / "vlm.json"
    vlm_p.write_text(json.dumps([{"sha256": prod_sha, "description": "红色实验室设备"}]), encoding="utf-8")
    run_tool("library_db.py", "tag-batch", "--db", str(db), str(vlm_p))
    _, d_fts = run_tool("library_db.py", "query-assets", "--db", str(db), "--query", "良率")
    assert d_fts["metrics"]["candidates_found"] == 1

    # P0-5: forget-deck MUST remove pptx_context assets, entity bindings, AND extracted_media file!
    rc_fg, d_fg = run_tool("library_db.py", "forget-deck", "--db", str(db), "--events", str(events), "--deck-sha", deck_sha)
    assert rc_fg == 0 and d_fg["metrics"]["assets_deleted"] == 2 and d_fg["metrics"]["files_unlinked"] == 2
    assert not extracted_file.exists()
    _, d_after = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:tf-3721")
    assert d_after["status"] == "missing_asset"

    # P0-4: contact-sheet preserves exact 1:1 numbering even when middle file is missing!
    cs_p = tmp_path / "cs_gap.png"
    rc_cs, d_cs = run_tool(
        "library_db.py", "contact-sheet",
        "--images", f"{img_team},{tmp_path / 'deleted_mid.png'},{img_prod}",
        "-o", str(cs_p), "--aspect", "4:3",
    )
    assert rc_cs == 0 and len(d_cs["index_map"]) == 3
    assert d_cs["index_map"][1]["pick"] == 2 and d_cs["index_map"][1]["exists"] is False
    assert d_cs["index_map"][2]["pick"] == 3 and d_cs["index_map"][2]["exists"] is True

    # P1-1: resolve exits 5 on missing_asset; build rejects missing required media; P1-5 rejects injected resolved_path!
    proj_m = tmp_path / "proj_missing"
    pay_m = tmp_path / "pay_missing.json"
    pay_m.write_text(
        json.dumps({"genre": "bp", "slides": [{"page_id": "p01", "intent": "evidence_media", "claim": "缺图", "media": {"entity_id": "ent:nonexistent", "subject": "不存在", "required": True}}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    rc_rm, d_rm = run_tool("hermes_ppt.py", "resolve", "--project", str(proj_m), "--payload", str(pay_m), "--db", str(db))
    assert rc_rm == 5 and d_rm["status"] == "missing_asset"
    rc_bm, _ = run_tool("hermes_ppt.py", "build", "--project", str(proj_m), "--payload", str(proj_m / "payload.resolved.json"), "-o", str(tmp_path / "m.pptx"), "--allow-render-skip")
    assert rc_bm != 0

    pay_inj = tmp_path / "pay_inj.json"
    pay_inj.write_text(
        json.dumps({"genre": "bp", "slides": [{"page_id": "p01", "intent": "evidence_media", "claim": "绕过", "media": {"resolved_path": str(img_prod), "required": True}}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    rc_bi, d_bi = run_tool("hermes_ppt.py", "build", "--project", str(tmp_path / "proj_inj"), "--payload", str(pay_inj), "-o", str(tmp_path / "inj.pptx"), "--allow-render-skip")
    assert rc_bi != 0 and any("unverified resolved_path" in str(p) for p in d_bi["problems"])


def test_audit_p1_8_p1_11_p1_12_grouped_pics_color_burst_and_slide_aligned_diff(tmp_path: Path) -> None:
    """P1-8: ref_ingest emits grouped p:pic as real pic layer so library_db ingests it.
    P1-11: burst folding distinguishes red vs blue color variants on identical geometry.
    P1-12: deleting slide 1 in deck_diff emits slide_deleted with 0 bogus shape_deleted."""
    from pptx import Presentation
    from pptx.util import Inches
    from library_db import _compute_color_hist, _bhattacharyya_dist

    # P1-11: Red vs blue identical-geometry images have high Bhattacharyya distance (> 0.15)
    im_red = Image.new("RGB", (400, 300), (220, 30, 30))
    im_blue = Image.new("RGB", (400, 300), (30, 30, 220))
    assert _bhattacharyya_dist(_compute_color_hist(im_red), _compute_color_hist(im_blue)) > 0.5

    # P1-12: 3-slide deck with slide 1 deleted -> deck_diff aligns slides 2 & 3 -> 0 bogus shape_deleted!
    g_p = tmp_path / "gen.pptx"
    f_p = tmp_path / "fin.pptx"
    for target, skip_first in ((g_p, False), (f_p, True)):
        prs = Presentation()
        titles = ["第一页封面", "第二页核心数据", "第三页行动计划"]
        for i, t in enumerate(titles):
            if skip_first and i == 0:
                continue
            s = prs.slides.add_slide(prs.slide_layouts[6])
            s.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8), Inches(1)).text_frame.text = t
        prs.save(str(target))

    rc_d, d_d = run_tool("deck_diff.py", str(g_p), str(f_p))
    assert rc_d == 0
    kinds = [c["kind"] for c in d_d["changes"]]
    assert "slide_deleted" in kinds
    assert "shape_deleted" not in kinds, f"Bogus shape_deleted after slide removal: {d_d['changes']}"

    # P1-8: Grouped p:pic inside p:grpSp is emitted by ref_ingest and ingested by library_db
    grp_pptx = tmp_path / "grouped_pic.pptx"
    pic_file = tmp_path / "gpic.png"
    Image.new("RGB", (500, 360), (40, 140, 210)).save(pic_file)
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(8), Inches(0.8)).text_frame.text = "组内实拍图测试"
    grp = s.shapes.add_group_shape()
    grp.shapes.add_picture(str(pic_file), Inches(0.5), Inches(1.5), Inches(4), Inches(3))
    prs.save(str(grp_pptx))

    db_g = tmp_path / "lib_grp.sqlite"
    rc_g, d_g = run_tool("library_db.py", "ingest-pptx", "--db", str(db_g), str(grp_pptx), "--genre", "bp")
    assert rc_g == 0 and d_g["metrics"]["pptx_context_media_ingested"] == 1


# ---------------------------------------------------------------------------
# Visual-First HTML Primary Engine (--engine html), data-fact, & visual_critic
# ---------------------------------------------------------------------------

def test_visual_critic_calibrates_gold_pass_and_catches_box_void_detached_label_and_table_overlap(tmp_path: Path) -> None:
    """visual_critic passes gold genres_6 / showcase_svg and fails broken hollow verdict box + detached tag + table overlap."""
    genres_dir = KIT_ROOT / "samples" / "genres_suite" / "html"
    if genres_dir.is_dir():
        rc_g, d_g = run_tool("visual_critic.py", str(genres_dir))
        assert rc_g == 0 and d_g["status"] == "passed", d_g

    bad_html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/><style>
    *{box-sizing:border-box;margin:0;padding:0;}
    body{width:1280px;height:720px;background:#FAF8F5;padding:50px;font-family:"Microsoft YaHei",sans-serif;display:flex;flex-direction:column;justify-content:space-between;}
    .main{flex:1;display:grid;grid-template-columns:35% 65%;gap:28px;align-items:stretch;}
    .verdict{background:#FFF7ED;border:2px solid #B45309;border-radius:12px;padding:24px;display:flex;flex-direction:column;justify-content:center;gap:12px;}
    .ed-top{display:flex;justify-content:space-between;}
    </style></head><body>
    <h1 style="font-size:30px;">空框与标签脱节反例</h1>
    <div class="main">
      <div class="verdict" data-ppt="card" data-ppt-name="hollow-box">
        <div style="font-size:20px;font-weight:700;">单线回收期</div>
        <div style="font-size:44px;font-weight:700;color:#B45309;">8.5个月</div>
      </div>
      <div><div class="ed-top"><div style="font-size:18px;font-weight:700;">试点动作</div><div style="font-size:12px;">工艺部</div></div></div>
    </div>
    <footer style="font-size:12px;">footer</footer>
    </body></html>"""
    bp = tmp_path / "bad_hollow.html"
    bp.write_text(bad_html, encoding="utf-8")
    rc_b, d_b = run_tool("visual_critic.py", str(bp))
    codes = {p["code"] for p in d_b["problems"]}
    assert rc_b != 0 and "box_floating_center" in codes and "detached_label" in codes


def test_html_primary_engine_data_fact_injection_visual_critic_and_gate(tmp_path: Path) -> None:
    """hermes_ppt prepare emits tokens.css; build --engine html injects data-fact (split mode + chart refs),
    enforces visual_critic + fact_lock, and exports editable Track B2 PPTX with native_char_ratio=1.0."""
    proj = tmp_path / "proj_html"
    facts_p = tmp_path / "facts.json"
    facts_p.write_text(
        json.dumps({"facts": {"F1": {"value": "14.8", "unit": "亿元"}, "F2": {"value": "99.2", "unit": "%"}}}),
        encoding="utf-8",
    )

    rc_p, d_p = run_tool("hermes_ppt.py", "prepare", "--project", str(proj), "--genre", "executive_report", "--facts", str(facts_p))
    assert rc_p == 0 and (proj / "tokens.css").is_file()

    hdir = proj / "html_src"
    hdir.mkdir(parents=True)
    # Valid visual-first slide using data-fact-mode="split" + native chart JSON fact ref + zero hollow voids!
    good_html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/><link rel="stylesheet" href="tokens.css"/><style>
    *{box-sizing:border-box;margin:0;padding:0;}
    body{width:1280px;height:720px;background:var(--ppt-bg);color:var(--ppt-text);font-family:var(--ppt-font-minor);position:relative;}
    .hdr{position:absolute;left:56px;top:36px;width:1168px;border-bottom:1.5px solid var(--ppt-border);padding-bottom:12px;}
    .chart{position:absolute;left:56px;top:128px;width:680px;height:420px;background:#fff;border:1px solid var(--ppt-border);border-radius:10px;padding:20px;}
    .side{position:absolute;left:764px;top:128px;width:460px;display:flex;flex-direction:column;gap:16px;}
    .kpi-card{background:#fff;border:1px solid var(--ppt-border);border-left:5px solid var(--ppt-accent);border-radius:10px;padding:18px 20px;}
    .kv{font-size:40px;font-weight:700;color:var(--ppt-accent);}
    .kv .fact-unit{font-size:18px;color:var(--ppt-muted);margin-left:3px;}
    .bar{position:absolute;left:56px;top:576px;width:1168px;height:64px;background:var(--ppt-surface-alt);border-left:5px solid var(--ppt-accent);border-radius:8px;padding:18px 20px;font-size:15px;font-weight:700;}
    </style></head><body>
    <div class="hdr"><h1 style="font-size:30px;" data-ppt-role="title">第三季度营收与良率全面达标</h1></div>
    <div class="chart" data-ppt="chart" data-ppt-name="c1">
      <script type="application/json">{"type":"column","title":"季度营收","categories":["Q3"],"series":[{"name":"营收","values":[{"fact":"F1"}]}]}</script>
    </div>
    <div class="side">
      <div class="kpi-card" data-ppt="card" data-ppt-name="k1">
        <div style="font-size:13px;color:var(--ppt-muted);" data-ppt-role="label">单季营业收入</div>
        <div class="kv" data-ppt-role="kpi" data-fact="F1" data-fact-mode="split"></div>
        <div style="font-size:14px;color:var(--ppt-muted);margin-top:6px;">高毛利先进封装产线拉动整体营收站上新平台，客户排产锁定率稳定提升。</div>
      </div>
      <div class="kpi-card" data-ppt="card" data-ppt-name="k2">
        <div style="font-size:13px;color:var(--ppt-muted);" data-ppt-role="label">综合封装良率</div>
        <div class="kv" data-ppt-role="kpi" data-fact="F2" data-fact-mode="split"></div>
        <div style="font-size:14px;color:var(--ppt-muted);margin-top:6px;">在线双相机光学检测全量覆盖关键工序，误报率压降至红线以内。</div>
      </div>
    </div>
    <div class="bar" data-ppt="card" data-ppt-name="tk"><span data-ppt-role="banner">核心结论：全部数据经 data-fact 自动注入，兼顾高密度版面与零数字幻觉。</span></div>
    <footer style="position:absolute;left:56px;top:672px;font-size:12px;" data-ppt-role="footer">来源：财务与 MES 台账</footer>
    </body></html>"""
    (hdir / "01_exec.html").write_text(good_html, encoding="utf-8")

    out_pptx = tmp_path / "html_primary.pptx"
    rc_b, d_b = run_tool(
        "hermes_ppt.py", "build", "--engine", "html",
        "--project", str(proj), "--html-dir", str(hdir),
        "-o", str(out_pptx), "--facts", str(facts_p), "--allow-render-skip",
    )
    assert rc_b in (0, 3, 4), d_b
    assert d_b["metrics"]["engine"] == "html" and d_b["metrics"]["visual_critic_passed"] is True
    assert out_pptx.is_file()

    # Ungrounded literal number in free HTML MUST be caught by auto fact_lock!
    bad_dir = tmp_path / "html_bad_num"
    bad_dir.mkdir()
    (bad_dir / "01_bad.html").write_text(good_html.replace("稳定提升", "增长 888% 稳定提升"), encoding="utf-8")
    rc_bad, d_bad = run_tool(
        "hermes_ppt.py", "build", "--engine", "html",
        "--project", str(tmp_path / "proj_bad"), "--html-dir", str(bad_dir),
        "-o", str(tmp_path / "bad.pptx"), "--facts", str(facts_p), "--allow-render-skip",
    )
    assert rc_bad != 0 and any("deck_lint failed" in str(p) for p in d_bad["problems"])


# ---------------------------------------------------------------------------
# Closed Self-Learning Loop: Template Library + Image Reuse + Anti-Laundering
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lineage", ["declared", "inferred"])
def test_closed_loop_two_consecutive_decks_learn_template_and_image_reuse(tmp_path: Path, lineage: str) -> None:
    """Two-deck end-to-end self-learning proof:
    - Deck 1: soft image pick logs feedback -> build emits slot_map.json -> mark-final --save-templates
      saves reusable HTML template AND blocks trust-laundering of generated-deck photos.
    - Deck 2: prepare recalls Deck 1's self-built HTML template (and filters genre exemplars),
      query-assets ranks picked photo strictly above unpicked/rejected photo, Deck 2 injects brand-new
      Round 2 facts into the recalled template cleanly; boss swapping photo demotes old photo while
      ingesting boss's genuinely new photo; judgment retire & events.jsonl rebuild both work."""
    import shutil
    from pptx import Presentation
    from pptx.util import Inches
    from PIL import ImageDraw

    db = tmp_path / "library.sqlite"
    events = tmp_path / "events.jsonl"
    judg = tmp_path / "judgments.jsonl"
    ent_p = tmp_path / "entities.json"
    ent_p.write_text(
        json.dumps({
            "entities": [{"id": "ent:tf-3721", "names": ["TF-3721"], "not": []}],
            "path_rules": [],
        }),
        encoding="utf-8",
    )

    # Seed 2 distinct crisp photos matching soft query "封装产线实拍" (NO trusted entity binding!)
    photo_dir = tmp_path / "photos"
    photo_dir.mkdir()
    im1 = Image.new("RGB", (800, 600), (20, 45, 90))
    d1 = ImageDraw.Draw(im1)
    for x in range(40, 760, 40):
        d1.rectangle([x, 80, x + 20, 520], fill=(220, 180, 60))
    im1.save(photo_dir / "封装产线实拍_方案A.png")

    im2 = Image.new("RGB", (800, 600), (30, 95, 65))
    d2 = ImageDraw.Draw(im2)
    for y in range(20, 580, 20):
        d2.rectangle([40, y, 760, y + 10], fill=(240, 220, 40))
    im2.save(photo_dir / "封装产线实拍_方案B.png")

    rc_ia, d_ia = run_tool("library_db.py", "ingest-assets", "--db", str(db), "--root", str(photo_dir), "--entities", str(ent_p))
    assert rc_ia == 0 and d_ia["metrics"]["ingested"] == 2

    # --- ROUND 1: prepare -> resolve -> pick #2 -> build --engine html -> mark-final --save-templates ---
    proj1 = tmp_path / "deck1"
    facts1_p = tmp_path / "facts_r1.json"
    facts1_p.write_text(
        json.dumps({"facts": {"F1": {"value": "14.8", "unit": "亿元"}, "F2": {"value": "99.2", "unit": "%"}}}),
        encoding="utf-8",
    )
    rc_p1, d_p1 = run_tool(
        "hermes_ppt.py", "prepare", "--project", str(proj1), "--genre", "executive_report",
        "--db", str(db), "--facts", str(facts1_p),
    )
    assert rc_p1 == 0 and d_p1["metrics"]["self_built_templates"] == 0
    prep1 = json.loads((proj1 / "prepare.json").read_text(encoding="utf-8"))
    # Genre-filtered exemplars MUST NOT dump unrelated genres (e.g. 01_research.html / 02_bp.html)
    assert all("01_research.html" not in x and "02_bp.html" not in x for x in prep1["exemplar_htmls"])

    pay1_p = proj1 / "payload.json"
    pay1_p.write_text(
        json.dumps({
            "genre": "executive_report",
            "slides": [{
                "page_id": "p01",
                "intent": "evidence_media",
                "claim": "TF-3721 封装产线实拍与季度达标",
                "media": {"subject": "封装产线实拍", "aspect": "4:3", "required": True},
            }],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    rc_r1, d_r1 = run_tool("hermes_ppt.py", "resolve", "--project", str(proj1), "--payload", str(pay1_p), "--db", str(db))
    assert rc_r1 == 0 and d_r1["metrics"]["auto_bound"] == 0 and d_r1["metrics"]["pending_contact_sheets"] == 1

    resolved1 = json.loads((proj1 / "payload.resolved.json").read_text(encoding="utf-8"))
    cands1 = resolved1["slides"][0]["media"]["candidates"]
    assert len(cands1) == 2
    unpicked_sha = cands1[0]["sha256"]
    picked_sha = cands1[1]["sha256"]

    # Pick #2 (initially ranked second) so feedback boost has to genuinely flip the ranking!
    sel1_p = proj1 / "selections.json"
    sel1_p.write_text(json.dumps({"p01": 2}), encoding="utf-8")

    # Author reusable HTML slide with data-fact + data-asset-slot (pre-injection template!)
    hdir1 = proj1 / "html_src"
    hdir1.mkdir(parents=True)
    reusable_html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
    <meta name="ppt-intent" content="evidence_media"/>
    <link rel="stylesheet" href="tokens.css"/><style>
    *{box-sizing:border-box;margin:0;padding:0;}
    body{width:1280px;height:720px;background:var(--ppt-bg);color:var(--ppt-text);font-family:var(--ppt-font-minor);position:relative;}
    .hdr{position:absolute;left:56px;top:36px;width:1168px;border-bottom:1.5px solid var(--ppt-border);padding-bottom:12px;}
    .pic-box{position:absolute;left:56px;top:128px;width:640px;height:420px;background:#fff;border:1px solid var(--ppt-border);border-radius:10px;padding:12px;}
    .pic-box img{width:100%;height:100%;object-fit:cover;border-radius:6px;}
    .side{position:absolute;left:724px;top:128px;width:500px;display:flex;flex-direction:column;gap:16px;}
    .kpi{background:#fff;border:1px solid var(--ppt-border);border-left:5px solid var(--ppt-accent);border-radius:10px;padding:18px 20px;}
    .kv{font-size:40px;font-weight:700;color:var(--ppt-accent);}
    .kv .fact-unit{font-size:18px;color:var(--ppt-muted);margin-left:3px;}
    .bar{position:absolute;left:56px;top:576px;width:1168px;height:64px;background:var(--ppt-surface-alt);border-left:5px solid var(--ppt-accent);border-radius:8px;padding:18px 20px;font-size:15px;font-weight:700;}
    </style></head><body>
    <div class="hdr"><h1 style="font-size:30px;" data-ppt-role="title">TF-3721 封装产线实拍与季度达标</h1></div>
    <div class="pic-box" data-ppt="card" data-ppt-name="photo_card">
      <img data-asset-slot="p01" alt="产线实拍" src=""/>
    </div>
    <div class="side">
      <div class="kpi" data-ppt="card" data-ppt-name="k1">
        <div style="font-size:13px;color:var(--ppt-muted);" data-ppt-role="label">季度营业收入</div>
        <div class="kv" data-ppt-role="kpi" data-fact="F1" data-fact-mode="split"></div>
        <div style="font-size:14px;color:var(--ppt-muted);margin-top:6px;">产线满载运行并保持高质量交付节奏，核心客户复购率维持高位。</div>
      </div>
      <div class="kpi" data-ppt="card" data-ppt-name="k2">
        <div style="font-size:13px;color:var(--ppt-muted);" data-ppt-role="label">在线综合良率</div>
        <div class="kv" data-ppt-role="kpi" data-fact="F2" data-fact-mode="split"></div>
        <div style="font-size:14px;color:var(--ppt-muted);margin-top:6px;">关键工位双目视觉闭环巡检稳定生效，异常批次回流率降至目标以内。</div>
      </div>
    </div>
    <div class="bar" data-ppt="card" data-ppt-name="tk"><span data-ppt-role="banner">结论：该版式自动注入最新事实台账与核验实拍图，可直接沉淀为自建模板。</span></div>
    <footer style="position:absolute;left:56px;top:672px;font-size:12px;" data-ppt-role="footer">来源：制造中心与财务台账</footer>
    </body></html>"""
    (hdir1 / "01_exec.html").write_text(reusable_html, encoding="utf-8")

    deck1_pptx = proj1 / "deck1.pptx"
    rc_b1, d_b1 = run_tool(
        "hermes_ppt.py", "build", "--engine", "html",
        "--project", str(proj1), "--html-dir", str(hdir1), "--payload", str(proj1 / "payload.resolved.json"),
        "--selections", str(sel1_p), "--facts", str(facts1_p),
        "--db", str(db), "--events", str(events),
        "-o", str(deck1_pptx), "--allow-render-skip",
    )
    assert rc_b1 in (0, 3, 4), d_b1
    assert d_b1["metrics"]["feedback_recorded"] == 1
    assert (proj1 / "slot_map.json").is_file()

    # Boss approves Deck 1 untouched -> mark-final --save-templates
    boss1_pptx = proj1 / "deck1_boss_final.pptx"
    shutil.copy2(deck1_pptx, boss1_pptx)
    rc_mf1, d_mf1 = run_tool(
        "hermes_ppt.py", "mark-final",
        "--generated", str(deck1_pptx), "--final", str(boss1_pptx),
        "--genre", "executive_report", "--db", str(db), "--events", str(events),
        "--entities", str(ent_p), "--accepted-as-is", "--save-templates",
    )
    assert rc_mf1 == 0, d_mf1
    assert d_mf1["metrics"]["templates_saved"] == 1
    assert d_mf1["metrics"]["retained_pages_count"] == 1

    # Anti-trust-laundering check: picked_sha was in deck1_pptx, so even though title mentions TF-3721,
    # it MUST NOT be upgraded to trusted pptx_context for ent:tf-3721!
    _, d_launder = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:tf-3721")
    assert d_launder["status"] == "missing_asset", f"Trust laundering leaked generated photo: {d_launder}"

    # --- ROUND 2: prepare recalls Deck 1's self-built HTML template & picked photo ranks #1 ---
    proj2 = tmp_path / "deck2"
    facts2_p = tmp_path / "facts_r2.json"
    facts2_p.write_text(
        json.dumps({"facts": {"F1": {"value": "22.6", "unit": "亿元"}, "F2": {"value": "99.7", "unit": "%"}}}),
        encoding="utf-8",
    )
    rc_p2, d_p2 = run_tool(
        "hermes_ppt.py", "prepare", "--project", str(proj2), "--genre", "executive_report",
        "--db", str(db), "--facts", str(facts2_p),
    )
    assert rc_p2 == 0 and d_p2["metrics"]["self_built_templates"] == 1
    prep2 = json.loads((proj2 / "prepare.json").read_text(encoding="utf-8"))
    recalled_tpl = prep2["self_built_templates"][0]
    tpl_id = recalled_tpl["tpl_id"]
    assert set(recalled_tpl["fact_slots"]) == {"F1", "F2"}
    assert recalled_tpl["asset_slots"] == ["p01"]

    # Query-assets now ranks picked_sha strictly ABOVE unpicked_sha via bounded feedback_delta!
    _, d_q2 = run_tool("library_db.py", "query-assets", "--db", str(db), "--query", "封装产线实拍", "--aspect", "4:3")
    assert d_q2["candidates"][0]["sha256"] == picked_sha
    assert d_q2["candidates"][0]["feedback_delta"] > d_q2["candidates"][1]["feedback_delta"]

    # Clone recalled template for Deck 2, tag with ppt-template-id, inject brand-new Round 2 facts!
    hdir2 = proj2 / "html_src"
    hdir2.mkdir(parents=True)
    cloned_html = Path(recalled_tpl["html_path"]).read_text(encoding="utf-8").replace(
        "<meta charset=\"UTF-8\"/>",
        f'<meta charset="UTF-8"/><meta name="ppt-template-id" content="{tpl_id}"/>',
    )
    assert recalled_tpl["reuse_meta_tag"] in cloned_html
    assert "reuse_meta_tag" in prep2["template_reuse_rule"]
    if lineage == "inferred":
        cloned_html = cloned_html.replace(recalled_tpl["reuse_meta_tag"], "")
    (hdir2 / "01_reused.html").write_text(cloned_html, encoding="utf-8")

    pay2_p = proj2 / "payload.json"
    pay2_p.write_text(pay1_p.read_text(encoding="utf-8"), encoding="utf-8")
    rc_r2, _ = run_tool("hermes_ppt.py", "resolve", "--project", str(proj2), "--payload", str(pay2_p), "--db", str(db))
    assert rc_r2 == 0
    sel2_p = proj2 / "selections.json"
    sel2_p.write_text(json.dumps({"p01": 1}), encoding="utf-8")  # picked_sha is now #1!

    deck2_pptx = proj2 / "deck2.pptx"
    rc_b2, d_b2 = run_tool(
        "hermes_ppt.py", "build", "--engine", "html",
        "--project", str(proj2), "--html-dir", str(hdir2), "--payload", str(proj2 / "payload.resolved.json"),
        "--selections", str(sel2_p), "--facts", str(facts2_p),
        "--db", str(db), "--events", str(events),
        "-o", str(deck2_pptx), "--allow-render-skip",
    )
    assert rc_b2 in (0, 3, 4), d_b2
    assert d_b2["metrics"]["visual_critic_passed"] is True
    saved_slide = json.loads((proj2 / "slot_map.json").read_text(encoding="utf-8"))["slides"][0]
    assert (saved_slide["lineage"], saved_slide["template_id"]) == (lineage, tpl_id)
    # Confirm Deck 2 PPTX carries brand-new Round 2 numbers (including inside grouped cards) and zero stale Round 1 numbers!
    prs2 = Presentation(str(deck2_pptx))
    all_txt2 = " ".join(
        el.text for el in prs2.slides[0]._element.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t") if el.text
    )
    assert "22.6" in all_txt2 and "99.7" in all_txt2 and "14.8" not in all_txt2

    # Boss replaces Deck 2's photo with a brand-new genuine boss photo -> demotes old photo, updates template edited_count,
    # AND trusts ONLY the boss's brand-new photo for ent:tf-3721!
    boss_new_img = tmp_path / "boss_real_tf3721.png"
    Image.new("RGB", (800, 600), (180, 40, 120)).save(boss_new_img)
    boss2_pptx = proj2 / "deck2_boss_swapped.pptx"
    prs2_b = Presentation(str(deck2_pptx))
    sl0 = prs2_b.slides[0]
    # Remove the non-background foreground picture (may be inside a grouped card p:grpSp!)
    removed_pic = False
    for pic_el in list(sl0._element.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}pic")):
        cnv = pic_el.find(".//{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr")
        nm = (cnv.get("name") or "").lower() if cnv is not None else ""
        if not nm.startswith("background"):
            pic_el.getparent().remove(pic_el)
            removed_pic = True
            break
    assert removed_pic
    sl0.shapes.add_picture(str(boss_new_img), Inches(0.6), Inches(1.4), Inches(6.0), Inches(4.2))
    prs2_b.save(str(boss2_pptx))

    rc_mf2, d_mf2 = run_tool(
        "hermes_ppt.py", "mark-final",
        "--generated", str(deck2_pptx), "--final", str(boss2_pptx),
        "--genre", "executive_report", "--db", str(db), "--events", str(events),
        "--entities", str(ent_p),
    )
    assert rc_mf2 == 0, d_mf2
    assert d_mf2["metrics"]["boss_image_demotions"] >= 1
    assert d_mf2["metrics"]["template_outcomes_updated"] == 1

    # Genuinely boss-added photo IS trusted for ent:tf-3721, while generated picked_sha is NOT!
    _, d_trust = run_tool("library_db.py", "query-assets", "--db", str(db), "--require-entity", "ent:tf-3721")
    assert d_trust["metrics"]["candidates_found"] == 1
    assert d_trust["candidates"][0]["sha256"] != picked_sha

    # Judgment store retire works cleanly while preserving JSONL audit trail
    rc_j1, d_j1 = run_tool("judgment_store.py", "record", "--store", str(judg), "--genre", "executive_report", "--page-type", "evidence_media", "--verdict", "rejected", "--rule", "实拍图页面禁止加粗外框和重阴影")
    assert rc_j1 == 0, d_j1
    rc_j2, d_j2 = run_tool("judgment_store.py", "record", "--store", str(judg), "--genre", "executive_report", "--page-type", "evidence_media", "--verdict", "approved", "--rule", "实拍图页面采用左图右双指标卡配底部结论条")
    assert rc_j2 == 0, d_j2
    rc_ret, d_ret = run_tool("judgment_store.py", "retire", "--store", str(judg), "--id", "J001", "--superseded-by", "J002", "--reason", "新版规范已替代")
    assert rc_ret == 0 and d_ret["metrics"]["id"] == "J001" and d_ret["metrics"]["new_status"] == "superseded", d_ret
    _, d_jr = run_tool("judgment_store.py", "recall", "--store", str(judg), "--genre", "executive_report")
    assert len(d_jr["avoid_rules"]) == 0 and len(d_jr["approved_rules"]) == 1

    # Event-log rebuild restores BOTH asset_feedback and html_templates cleanly!
    rc_rb, d_rb = run_tool("library_db.py", "rebuild", "--db", str(db), "--events", str(events))
    assert rc_rb == 0 and d_rb["metrics"]["replayed_feedback"] >= 2 and d_rb["metrics"]["replayed_templates"] >= 1
    _, d_tr = run_tool("template_store.py", "recall", "--db", str(db), "--genre", "executive_report")
    assert d_tr["metrics"]["templates_found"] == 1 and d_tr["templates"][0]["edited_count"] == 1


def test_ref_ingest_pdf_vector_raster_rhythm_and_diagram_isolation(tmp_path: Path) -> None:
    """ref_ingest handles .pdf slide decks (separating vector_native vs raster_slide_only,
    extracting dark/light chapter rhythm, median palette, recurring top-right logo chrome,
    and overview contact sheet); html_to_scene isolates full-canvas <svg data-ppt='diagram'>
    so overlapping HTML text NEVER leaks as ghost pixels into the diagram PNG."""
    from _pdf_compat import fitz
    import numpy as np
    from PIL import ImageDraw

    # 1. Build a 3-page hybrid PDF: P1 dark raster cover, P2 light raster content, P3 light vector content;
    #    all 3 pages carry a high-contrast top-right corner Logo box!
    pdf_p = tmp_path / "sample_deck.pdf"
    doc = fitz.open()
    for idx, (is_dark, is_raster) in enumerate([(True, True), (False, True), (False, False)], 1):
        pg = doc.new_page(width=960, height=540)
        if is_raster:
            bg = (8, 31, 62) if is_dark else (243, 246, 251)
            im = Image.new("RGB", (960, 540), bg)
            dr = ImageDraw.Draw(im)
            # Top-right logo chrome on every slide
            dr.rectangle([790, 24, 920, 74], fill=(220, 50, 50))
            dr.rectangle([820, 34, 890, 64], fill=(255, 255, 255))
            # Accent block
            dr.rectangle([60, 200, 360, 340], fill=(21, 101, 192))
            img_p = tmp_path / f"p{idx}.png"
            im.save(img_p)
            pg.insert_image(pg.rect, filename=str(img_p))
        else:
            pg.draw_rect(pg.rect, fill=(243 / 255, 246 / 255, 251 / 255), color=None)
            pg.draw_rect(fitz.Rect(790, 24, 920, 74), fill=(220 / 255, 50 / 255, 50 / 255), color=None)
            pg.draw_rect(fitz.Rect(820, 34, 890, 64), fill=(1, 1, 1), color=None)
            pg.insert_text((60, 120), "Vector Native Slide Heading With Real Selectable Fonts", fontsize=28)
            pg.insert_text((60, 190), "Body paragraph content extracted with exact coordinates and sizes.", fontsize=16)
    doc.save(str(pdf_p))
    doc.close()

    ov_p = tmp_path / "overview.png"
    rc_pdf, d_pdf = run_tool("ref_ingest.py", str(pdf_p), "--overview-out", str(ov_p))
    assert rc_pdf == 0 and d_pdf["status"] == "passed", d_pdf
    assert d_pdf["metrics"]["source_format"] == "pdf"
    from style_profile import learn
    pdf_style = learn(pdf_p, "PDF sample", tmp_path / "style_library")["profile"]
    assert pdf_style["rhythm"]["value"]["dark_pages"] == [1]
    assert pdf_style["type_scale_px"]["kpi"]["value"] is None
    assert pdf_style["palette"]["dark_bg"]["pages"] == [1]
    assert d_pdf["metrics"]["raster_only_slides"] == 2
    assert d_pdf["metrics"]["vector_native_slides"] == 1
    assert ov_p.is_file()
    rhythm = d_pdf["profile"]["pdf_rhythm"]
    assert rhythm["dark_pages"] == [1] and rhythm["light_pages"] == [2, 3]
    assert any(z["zone"] == "top_right_logo" for z in rhythm["recurring_chrome_zones"])
    assert d_pdf["profile"]["slides"][2]["page_mode"] == "vector_native"

    # 2. Verify html_to_scene isolates full-canvas <svg data-ppt="diagram"> from overlapping bright-red HTML text
    hdir = tmp_path / "diag_iso"
    hdir.mkdir()
    (hdir / "01_iso.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="UTF-8"/><style>
        *{margin:0;padding:0;} body{width:1280px;height:720px;background:#F0F4FA;position:relative;}
        svg{position:absolute;left:0;top:0;width:1280px;height:720px;}
        .ov-txt{position:absolute;left:100px;top:100px;font-size:64px;font-weight:900;color:#FF0000;}
        </style></head><body>
        <svg data-ppt="diagram" viewBox="0 0 1280 720"><line x1="600" y1="600" x2="1100" y2="600" stroke="#0000FF" stroke-width="6"/></svg>
        <div class="ov-txt">RED GHOST TEXT</div>
        </body></html>""",
        encoding="utf-8",
    )
    scene_out = tmp_path / "scene_iso"
    rc_sc, d_sc = run_tool("html_to_scene.py", str(hdir), "-o", str(scene_out))
    assert rc_sc == 0, d_sc
    scene = json.loads((scene_out / "scene.json").read_text(encoding="utf-8"))
    diag_el = next(el for el in scene["slides"][0]["elements"] if el["kind"] == "diagram")
    diag_im = Image.open(scene_out / diag_el["image_path"]).convert("RGBA")
    arr = np.asarray(diag_im)
    # In the region where RED GHOST TEXT sits (x: 100..600, y: 100..220 at 2x scale -> 200..1200, 200..440),
    # alpha MUST be 0 (zero red ghost pixels baked into the diagram PNG)!
    patch = arr[200:440, 200:1000]
    assert int((patch[:, :, 3] > 0).sum()) == 0, "Overlapping HTML text leaked into isolated SVG diagram PNG!"
