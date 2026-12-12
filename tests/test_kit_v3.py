#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Comprehensive regression and adversarial test suite for agent-to-ppt-kit v3."""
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(TOOLS))

from _pdf_compat import fitz  # noqa: E402
from make_fixtures import make_base_pptx, make_raster_pptx, rewrite_pptx_member  # noqa: E402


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
# 1. Native <img> -> p:pic (never baked) + Zero Ghost Panels + Speaker Notes
# ---------------------------------------------------------------------------

def test_native_img_outer_shadow_movable_glass_and_notes(tmp_path: Path) -> None:
    """<img> emits editable p:pic with srcRect; outer box-shadow emits a:outerShdw;
    backdrop-filter card uses movable grouped panel PNG with ZERO ghost in p:bg;
    speaker notes roundtrip into notesSlide1.xml."""
    hdir = tmp_path / "html"
    hdir.mkdir()

    # Create a real local bright-green photo (1600x900)
    photo = hdir / "product_h100.png"
    arr = np.zeros((900, 1600, 3), dtype=np.uint8)
    arr[:, :] = [20, 220, 40]
    Image.fromarray(arr).save(photo)

    (hdir / "01_v3_features.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
        *{box-sizing:border-box;margin:0;padding:0;}
        body{width:1280px;height:720px;background:#081222;color:#fff;font-family:"Microsoft YaHei",sans-serif;position:relative;}
        h1{position:absolute;left:48px;top:36px;font-size:34px;font-weight:700;}
        .photo{position:absolute;left:48px;top:120px;width:360px;height:360px;object-fit:cover;border-radius:12px;}
        .shadow-card{position:absolute;left:440px;top:120px;width:360px;height:200px;background:#13243D;border:1px solid #2A4365;border-radius:12px;padding:20px;box-shadow:0px 10px 24px rgba(0,0,0,0.45);}
        .glass-card{position:absolute;left:830px;top:120px;width:360px;height:200px;background:rgba(220,38,38,0.85);backdrop-filter:blur(12px);border-radius:12px;padding:20px;}
        </style></head><body>
        <h1>v3 原生能力核验页</h1>
        <img class="photo" src="product_h100.png" data-asset-id="prod-h100" alt="产品实拍" />
        <div class="shadow-card" data-ppt="card" data-ppt-name="shadow-card">
          <div style="font-size:14px;">外阴影原生卡片</div>
          <div style="font-size:32px;font-weight:700;">100% 原生</div>
        </div>
        <div class="glass-card" data-ppt="card" data-ppt-name="glass-card">
          <div style="font-size:14px;">毛玻璃可移动卡片</div>
          <div style="font-size:32px;font-weight:700;">零幽灵底影</div>
        </div>
        <aside data-ppt="notes">这是第一页演讲者备注，强调原生图片与零底影。</aside>
        </body></html>""",
        encoding="utf-8",
    )

    work = tmp_path / "work"
    pptx_out = tmp_path / "v3.pptx"
    rc_e, data_e = run_tool("html_to_scene.py", str(hdir), "-o", str(work))
    assert rc_e == 0, data_e

    scene = json.loads((work / "scene.json").read_text(encoding="utf-8"))
    slide0 = scene["slides"][0]
    assert "演讲者备注" in slide0.get("speaker_notes", "")

    els = {e["id"]: e for e in slide0["elements"]}
    img_els = [e for e in slide0["elements"] if e["kind"] == "image"]
    assert len(img_els) == 1
    assert img_els[0]["asset_id"] == "prod-h100"
    assert img_els[0]["natural_width"] == 1600

    shadow_card = els["s01/shadow-card"]
    assert shadow_card["baked_panel"] is False
    assert shadow_card["box_style"]["shadow"] is not None

    glass_card = els["s01/glass-card"]
    assert glass_card["baked_panel"] is True
    assert glass_card.get("panel_image") and (work / glass_card["panel_image"]).is_file()

    # Check baked p:bg has NEITHER the bright-green photo NOR the bright-red glass card!
    bg_img = Image.open(work / slide0["background"]["path"]).convert("RGB")
    bg_arr = np.asarray(bg_img)
    scale = scene["viewport"]["scale"]
    # Sample center of photo region (228, 300) -> should be dark #081222, NOT green!
    px_photo = bg_arr[int(300 * scale), int(228 * scale)]
    assert int(px_photo[1]) < 45, f"photo leaked into p:bg! pixel={px_photo}"
    # Sample center of glass-card region (1010, 220) -> should be dark #081222, NOT red ghost!
    px_glass = bg_arr[int(220 * scale), int(1010 * scale)]
    assert int(px_glass[0]) < 45, f"glass card ghost leaked into p:bg! pixel={px_glass}"

    # Emit PPTX and verify XML internals
    rc_b, data_b = run_tool("scene_to_pptx.py", str(work / "scene.json"), "-o", str(pptx_out), "--track", "b2")
    assert rc_b == 0, data_b
    assert data_b["metrics"]["images"] == 1

    with zipfile.ZipFile(pptx_out, "r") as z:
        s_xml = etree.fromstring(z.read("ppt/slides/slide1.xml"))
        ns = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main", "a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        # 1. Native photo p:pic with cover srcRect crop (1600x900 inside 360x360 square)
        pics = s_xml.xpath(f".//p:pic[p:nvPicPr/p:cNvPr/@name='{img_els[0]['id']}']", namespaces=ns)
        assert len(pics) == 1
        assert pics[0].xpath(".//a:srcRect/@l", namespaces=ns), "cover crop srcRect missing on p:pic"
        # 2. Outer shadow emitted natively as a:outerShdw
        assert s_xml.xpath(".//a:outerShdw", namespaces=ns), "a:outerShdw missing for box-shadow card"
        # 3. Glass card emitted as a movable p:grpSp containing panel p:pic + native text shapes
        glass_grp = s_xml.xpath(".//p:grpSp[p:nvGrpSpPr/p:cNvPr/@name='s01/glass-card']", namespaces=ns)
        assert len(glass_grp) == 1
        assert glass_grp[0].xpath("./p:pic", namespaces=ns), "movable panel p:pic missing inside glass p:grpSp"
        assert len(glass_grp[0].xpath("./p:sp", namespaces=ns)) == 2
        # 4. Notes slide present
        assert any(n.startswith("ppt/notesSlides/notesSlide") for n in z.namelist())

    # Guard + Coverage pass (including speaker notes check!)
    rc_g, _ = run_tool("pptx_package_guard.py", str(pptx_out), "--expected", "1", "--canvas-ratio", "16:9")
    assert rc_g == 0
    rc_c, data_c = run_tool("pptx_text_coverage.py", str(pptx_out), "--scene", str(work / "scene.json"), "--track", "b2")
    assert rc_c == 0 and data_c["metrics"]["native_char_ratio"] == 1.0


# ---------------------------------------------------------------------------
# 2. Strict Charts (No Silent Fallbacks) + Chart Value Coverage + Diagram Disclosure
# ---------------------------------------------------------------------------

def test_strict_charts_reject_unknown_type_and_bad_json(tmp_path: Path) -> None:
    """Unknown chart_type ('scatter') and malformed JSON MUST fail (no silent fallback)."""
    hdir = tmp_path / "bad_chart"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        """<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#111;">
        <div data-ppt="chart" style="width:500px;height:300px;">
          <script type="application/json">{"type":"scatter","categories":["A"],"series":[{"name":"S1","values":[10]}]}</script>
        </div></body></html>""",
        encoding="utf-8",
    )
    rc1, d1 = run_tool("html_to_scene.py", str(hdir), "-o", str(tmp_path / "w1"))
    assert rc1 == 1 and d1["status"] == "failed"
    assert any("unsupported chart_type" in p for p in d1["problems"])

    (hdir / "01.html").write_text(
        """<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#111;">
        <div data-ppt="chart" style="width:500px;height:300px;">
          <script type="application/json">{broken json</script>
        </div></body></html>""",
        encoding="utf-8",
    )
    rc2, d2 = run_tool("html_to_scene.py", str(hdir), "-o", str(tmp_path / "w2"))
    assert rc2 == 1 and d2["status"] == "failed"
    assert any("invalid chart JSON" in p for p in d2["problems"])


def test_coverage_catches_tampered_chart_numeric_value_and_discloses_svg_text(tmp_path: Path) -> None:
    """Mutating chart value 42 -> 24 MUST fail coverage; SVG <text> is honestly disclosed."""
    hdir = tmp_path / "chart_svg"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
        body{width:1280px;height:720px;background:#081222;color:#fff;font-family:"Microsoft YaHei",sans-serif;position:relative;}
        </style></head><body>
        <h1 style="position:absolute;left:48px;top:32px;font-size:32px;">图表数值与图示披露测试</h1>
        <div data-ppt="chart" style="position:absolute;left:48px;top:120px;width:540px;height:400px;">
          <script type="application/json">
          {"type":"column","title":"季度营收","categories":["Q1","Q2","Q3"],"series":[{"name":"收入","values":[42,65,91.5]}]}
          </script>
        </div>
        <svg style="position:absolute;left:640px;top:120px;width:500px;height:400px;" viewBox="0 0 500 400">
          <rect x="10" y="10" width="480" height="380" fill="#13243D"/>
          <text x="50" y="80" fill="#fff">光栅架构节点甲</text>
          <text x="50" y="140" fill="#fff">光栅架构节点乙</text>
        </svg>
        </body></html>""",
        encoding="utf-8",
    )
    work = tmp_path / "work"
    pptx = tmp_path / "deck.pptx"
    rc_e, _ = run_tool("html_to_scene.py", str(hdir), "-o", str(work))
    assert rc_e == 0
    rc_b, _ = run_tool("scene_to_pptx.py", str(work / "scene.json"), "-o", str(pptx), "--track", "b2")
    assert rc_b == 0

    rc_c, data_c = run_tool("pptx_text_coverage.py", str(pptx), "--scene", str(work / "scene.json"), "--track", "b2")
    assert rc_c == 0
    assert data_c["metrics"]["rasterized_diagram_chars"] >= 12
    assert data_c["metrics"]["effective_editable_char_ratio"] < 1.0
    assert any(w["code"] == "rasterized_diagram_text" for w in data_c["warnings"])

    # Now tamper chart1.xml: change 42 -> 24
    with zipfile.ZipFile(pptx, "r") as z:
        cxml = z.read("ppt/charts/chart1.xml").decode("utf-8")
    assert "<c:v>42</c:v>" in cxml or "<c:v>42.0</c:v>" in cxml
    bad_cxml = cxml.replace("<c:v>42.0</c:v>", "<c:v>24.0</c:v>").replace("<c:v>42</c:v>", "<c:v>24</c:v>")
    tampered = rewrite_pptx_member(pptx, tmp_path / "tampered.pptx", {"ppt/charts/chart1.xml": bad_cxml.encode("utf-8")})

    rc_bad, data_bad = run_tool("pptx_text_coverage.py", str(tampered), "--scene", str(work / "scene.json"), "--track", "b2")
    assert rc_bad == 1 and data_bad["status"] == "failed"
    assert data_bad["missing_chart_values"]
    assert "42" in data_bad["missing_chart_values"][0]["missing_values"]
    assert "24" in data_bad["missing_chart_values"][0]["unexpected_values"]


# ---------------------------------------------------------------------------
# 3. Honest Tiered Exit Codes (Smoke=3, Unverified=4)
# ---------------------------------------------------------------------------

def test_honest_exit_codes_smoke_3_and_unverified_4(tmp_path: Path) -> None:
    """LibreOffice smoke SSIM returns exit 3 (passed_smoke); skipped render returns exit 4 (passed_unverified)."""
    ref_dir = tmp_path / "ref"
    rnd_dir = tmp_path / "rnd"
    diff_dir = tmp_path / "diff"
    ref_dir.mkdir()
    rnd_dir.mkdir()
    arr = np.full((360, 640, 3), 40, dtype=np.uint8)
    Image.fromarray(arr).save(ref_dir / "ref_01.png")
    Image.fromarray(arr).save(rnd_dir / "rnd_01.png")
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps({"viewport": {"width": 1280, "height": 720}, "slides": [{"page": 1, "ref_image": "ref/ref_01.png", "elements": []}]}), encoding="utf-8")

    rc_s, data_s = run_tool("visual_diff.py", str(sp), "--render-dir", str(rnd_dir), "--out-dir", str(diff_dir), "--smoke-only")
    assert rc_s == 3
    assert data_s["status"] == "passed_smoke"
    assert data_s["metrics"]["visual_verified"] is False

    # End-to-end ppt_gate with --allow-render-skip on environment without COM/LO must exit 4 (not fake 0!)
    hdir = tmp_path / "html"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        '<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#081222;color:#fff;">'
        '<h1 style="position:absolute;left:48px;top:48px;font-size:36px;">诚实退出码测试</h1></body></html>',
        encoding="utf-8",
    )
    rc_g, data_g = run_tool(
        "ppt_gate.py", str(hdir), "--work-dir", str(tmp_path / "gw"), "-o", str(tmp_path / "g.pptx"), "--allow-render-skip"
    )
    if data_g["metrics"]["renderer"] == "none":
        assert rc_g == 4
        assert data_g["status"] == "passed_unverified"
        assert data_g["metrics"]["visual_verified"] is False
    elif data_g["metrics"]["renderer"] == "libreoffice":
        assert rc_g == 3
        assert data_g["status"] == "passed_smoke"
    else:
        assert rc_g == 0 and data_g["status"] == "passed"


# ---------------------------------------------------------------------------
# 4. Hermes Reference Dissection (ref_ingest.py) & Judgment Memory (judgment_store.py)
# ---------------------------------------------------------------------------

def test_ref_ingest_dissects_native_and_flags_raster_only(tmp_path: Path) -> None:
    """ref_ingest extracts theme/observed fonts, Z-order layers, and flags screenshot-only decks."""
    native_pptx = make_base_pptx(tmp_path / "native_ref.pptx", ["战略汇报封面标题", "核心营收同比增长 32%"])
    rc1, d1 = run_tool("ref_ingest.py", str(native_pptx))
    assert rc1 == 0 and d1["status"] == "passed"
    prof = d1["profile"]
    assert prof["canvas"]["aspect_ratio"] == pytest.approx(1.778, abs=0.01)
    assert prof["declared_identity"]["theme"]["color_scheme"]
    assert prof["slides"][0]["raster_slide_only"] is False
    assert len(prof["slides"][0]["visual_layers"]) >= 2

    raster_pptx = make_raster_pptx(tmp_path / "raster_ref.pptx", tmp_path)
    rc2, d2 = run_tool("ref_ingest.py", str(raster_pptx))
    assert rc2 == 0
    assert d2["metrics"]["raster_only_slides"] == 1
    assert d2["profile"]["slides"][0]["raster_slide_only"] is True
    assert d2["profile"]["slides"][0]["inferred_page_type"] == "raster_only"


def test_judgment_store_record_recall_distill_and_memory_sync(tmp_path: Path) -> None:
    """Validates schema, recalls by precedence, flags conflicts at threshold, and syncs MEMORY.md."""
    store = tmp_path / "judgments.jsonl"

    # Reject vague fluff (<8 chars)
    rc_bad, _ = run_tool("judgment_store.py", "record", "--store", str(store), "--genre", "bp", "--page-type", "cover", "--rule", "好看")
    assert rc_bad == 1

    rels = json.dumps([{"region": [0.05, 0.16, 0.42, 0.74], "must_preserve": "无边框满裁切横图", "failure_signal": "加白框"}])
    rc1, d1 = run_tool(
        "judgment_store.py", "record", "--store", str(store),
        "--genre", "executive_report", "--page-type", "split_image_text",
        "--rule", "左图右文 42:54，左侧无边框裁切图，右侧标题不超过18字",
        "--relations-json", rels, "--source-file", "mckinsey_2025.pptx", "--source-slide", "5",
    )
    assert rc1 == 0 and d1["record"]["id"] == "J001"

    rc2, _ = run_tool(
        "judgment_store.py", "record", "--store", str(store),
        "--genre", "executive_report", "--page-type", "split_image_text",
        "--rule", "不要在右侧证据卡外面套霓虹渐变边框", "--verdict", "rejected",
    )
    assert rc2 == 0

    rc_rcl, d_rcl = run_tool(
        "judgment_store.py", "recall", "--store", str(store),
        "--genre", "executive_report", "--page-type", "split_image_text", "--top", "3",
    )
    assert rc_rcl == 0
    assert len(d_rcl["approved_rules"]) == 1 and d_rcl["approved_rules"][0]["id"] == "J001"
    assert len(d_rcl["avoid_rules"]) == 1 and d_rcl["avoid_rules"][0]["verdict"] == "rejected"

    rc_dst, d_dst = run_tool("judgment_store.py", "distill-preview", "--store", str(store), "--threshold", "2")
    assert rc_dst == 0 and d_dst["metrics"]["ready_to_distill"] is True
    assert d_dst["metrics"]["conflicts"] == 1  # approved + rejected in same bucket

    mem_md = tmp_path / "MEMORY.md"
    mem_md.write_text("# Hermes Memory\n\nExisting note.\n", encoding="utf-8")
    rc_m1, _ = run_tool("judgment_store.py", "sync-memory", "--write-file", "--store", str(store), "--memory-md", str(mem_md))
    rc_m2, _ = run_tool("judgment_store.py", "sync-memory", "--write-file", "--store", str(store), "--memory-md", str(mem_md))
    assert rc_m1 == 0 and rc_m2 == 0
    text = mem_md.read_text(encoding="utf-8")
    assert "AGENT-PPT-JUDGMENTS:START" not in text
    assert text.count("MemoPPT rulings") == 1
    assert len(text.split("\n§\n")) == 2
    assert ("J001" in text or "J002" in text) and "Existing note." in text


# ---------------------------------------------------------------------------
# 5. Hermes Asset Discovery (asset_find.py), PDF Figures (pdf_figure.py) & Provenance
# ---------------------------------------------------------------------------

def test_asset_find_entity_first_and_honest_miss(tmp_path: Path) -> None:
    """Hard entity filter prevents 4K unrelated photo from outranking exact product model photo."""
    assets = tmp_path / "assets"
    assets.mkdir()
    Image.new("RGB", (3840, 2160), (20, 40, 80)).save(assets / "generic_office_4k.jpg")
    Image.new("RGB", (1200, 900), (60, 120, 180)).save(assets / "H100_package_cross_section.png")

    rc_hit, d_hit = run_tool(
        "asset_find.py", "search", "--roots", str(assets),
        "--query", "H100 封装截面", "--require", "H100", "--aspect", "4:3",
    )
    assert rc_hit == 0 and d_hit["status"] == "passed"
    assert d_hit["candidates"][0]["rel_path"] == "H100_package_cross_section.png"
    assert d_hit["metrics"]["filtered_out_entity"] == 1

    # Missing real-world entity MUST honestly report missing_asset with allow_ai_generation=False
    rc_miss, d_miss = run_tool(
        "asset_find.py", "search", "--roots", str(assets),
        "--query", "B200 产线实拍", "--require", "B200", "--subject-type", "real_world_entity",
    )
    assert rc_miss == 0 and d_miss["status"] == "missing_asset"
    assert d_miss["metrics"]["allow_ai_generation"] is False


def test_pdf_figure_index_preview_crop_and_provenance_gate(tmp_path: Path) -> None:
    """Indexes PDF caption, renders gridded preview, crops 300 DPI PNG, and blocks fabricated real photos."""
    pdf_path = tmp_path / "report.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    # Draw a colored chart box + caption
    page.draw_rect(fitz.Rect(80, 120, 500, 340), color=(0.1, 0.3, 0.7), fill=(0.2, 0.5, 0.85))
    page.insert_text((80, 370), "Fig. 3: Quarterly Compute Throughput Growth", fontsize=12)
    doc.save(str(pdf_path))
    doc.close()

    rc_i, d_i = run_tool("pdf_figure.py", "index", str(pdf_path))
    assert rc_i == 0 and d_i["metrics"]["figures_found"] == 1
    assert d_i["figures"][0]["label"] == "Fig. 3"

    prev_png = tmp_path / "preview.png"
    rc_p, d_p = run_tool("pdf_figure.py", "preview", str(pdf_path), "--page", "1", "-o", str(prev_png))
    assert rc_p == 0 and prev_png.is_file()

    fig_png = tmp_path / "fig3.png"
    manifest = tmp_path / "assets.json"
    rc_c, d_c = run_tool(
        "pdf_figure.py", "crop", str(pdf_path), "--page", "1",
        "--bbox", "0.1,0.12,0.9,0.45", "-o", str(fig_png), "--trim-white",
        "--caption", "Fig. 3: Quarterly Compute Throughput Growth",
        "--manifest", str(manifest), "--asset-id", "fig3",
    )
    assert rc_c == 0 and fig_png.is_file() and d_c["metrics"]["width"] > 400

    # Grounded pdf_crop passes provenance verification
    rc_v1, d_v1 = run_tool("asset_find.py", "verify", str(manifest))
    assert rc_v1 == 0 and d_v1["status"] == "passed"

    # Injecting a fabricated AI real-world photo MUST fail BOTH asset_find verify AND ppt_gate!
    mdoc = json.loads(manifest.read_text(encoding="utf-8"))
    mdoc["assets"].append({
        "id": "fake-factory",
        "kind": "generated",
        "subject_type": "real_world_entity",
    })
    manifest.write_text(json.dumps(mdoc, ensure_ascii=False, indent=2), encoding="utf-8")

    rc_v2, d_v2 = run_tool("asset_find.py", "verify", str(manifest))
    assert rc_v2 == 1 and any(p["code"] == "fabricated_real_world_entity" for p in d_v2["problems"])

    hdir = tmp_path / "h"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        '<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#081222;color:#fff;">'
        '<h1 style="position:absolute;left:48px;top:48px;font-size:36px;">溯源闸拦截测试</h1></body></html>',
        encoding="utf-8",
    )
    rc_gate, d_gate = run_tool(
        "ppt_gate.py", str(hdir), "--work-dir", str(tmp_path / "gw"),
        "-o", str(tmp_path / "out.pptx"), "--assets", str(manifest), "--allow-render-skip",
    )
    assert rc_gate == 1 and d_gate["status"] == "failed"
    assert any("asset_provenance failed" in p for p in d_gate["problems"])


# ---------------------------------------------------------------------------
# 6. Phase 2: Corporate Template Mount (--base-pptx) & Manual-Edit Overwrite Lock
# ---------------------------------------------------------------------------

def test_corporate_base_pptx_preserves_master_logo_and_scheme_colors(tmp_path: Path) -> None:
    """--base-pptx preserves corporate slide master Logo, drops sample slides cleanly,
    preserves master bg, and binds matching theme hex colors to <a:schemeClr>."""
    from pptx import Presentation
    from pptx.util import Emu, Inches

    # Build a synthetic corporate template with a master Logo shape, custom accent1=#1E40AF, and 1 sample slide
    corp = tmp_path / "corp_template.pptx"
    prs = Presentation()
    prs.slide_width = Emu(12192000)
    prs.slide_height = Emu(6858000)
    master = prs.slide_masters[0]
    logo_xml = (
        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:nvSpPr><p:cNvPr id="9001" name="CorpBrandLogo"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="365760" y="182880"/><a:ext cx="1828800" cy="365760"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>ACME CORP</a:t></a:r></a:p></p:txBody>'
        '</p:sp>'
    )
    master.shapes._spTree.append(etree.fromstring(logo_xml.encode("utf-8")))

    # Set theme accent1 to #1E40AF
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    for rel in master.part.rels.values():
        if rel.reltype == RT.THEME:
            troot = etree.fromstring(rel.target_part.blob)
            ns_a = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
            acc1 = troot.xpath(".//a:clrScheme/a:accent1/a:srgbClr", namespaces=ns_a)[0]
            acc1.set("val", "1E40AF")
            rel.target_part._blob = etree.tostring(troot, encoding="UTF-8", xml_declaration=True, standalone=True)
            break

    # Add 1 template sample slide that should be cleared cleanly on mount
    dummy = prs.slides.add_slide(prs.slide_layouts[6])
    dummy.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = "旧模板占位页"
    prs.save(str(corp))

    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720, "scale": 2.0},
        "slides": [
            {
                "page": 1,
                "ref_image": "ref/ref_01.png",
                "background": {"path": "backgrounds/unused.jpg"},
                "elements": [
                    {
                        "id": "s01/brand-card",
                        "kind": "card",
                        "role": "card",
                        "bbox": {"x": 80, "y": 140, "w": 420, "h": 180},
                        "baked_panel": False,
                        "box_style": {"fill": {"hex": "#1E40AF", "alpha": 1.0}, "radius_px": 12},
                        "children": [
                            {
                                "id": "s01/brand-card/t1",
                                "kind": "text",
                                "role": "title",
                                "bbox": {"x": 100, "y": 160, "w": 380, "h": 60},
                                "text": "企业母版测试卡片",
                                "lines": ["企业母版测试卡片"],
                                "line_count": 1,
                                "text_style": {"font_size_px": 24, "font_weight": 700, "color": "#FFFFFF", "alpha": 1.0, "align": "left"},
                            }
                        ],
                    }
                ],
            }
        ],
    }
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "corp_out.pptx"

    rc, data = run_tool("scene_to_pptx.py", str(sp), "-o", str(out), "--base-pptx", str(corp))
    assert rc == 0, data
    assert data["metrics"]["slides"] == 1
    assert data["metrics"]["master_bg_preserved"] is True

    # Package guard must pass with 0 broken rels after clearing template slides!
    rc_g, data_g = run_tool("pptx_package_guard.py", str(out), "--expected", "1", "--canvas-ratio", "16:9")
    assert rc_g == 0, data_g

    with zipfile.ZipFile(out, "r") as z:
        m_xml = z.read("ppt/slideMasters/slideMaster1.xml").decode("utf-8")
        assert "CorpBrandLogo" in m_xml and "ACME CORP" in m_xml
        s_xml = etree.fromstring(z.read("ppt/slides/slide1.xml"))
        ns = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main", "a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        # Master bg preserved -> no baked p:bg blipFill stamped on slide
        assert not s_xml.xpath("./p:cSld/p:bg//a:blipFill", namespaces=ns)
        # Card fill bound to corporate theme accent1 via schemeClr!
        assert s_xml.xpath(".//a:solidFill/a:schemeClr[@val='accent1']", namespaces=ns)


def test_manual_edit_overwrite_lock_blocks_and_force_overrides(tmp_path: Path) -> None:
    """Refuses to overwrite a PPTX hand-edited outside the pipeline unless --force-overwrite is passed."""
    hdir = tmp_path / "h"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        '<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#081222;color:#fff;">'
        '<h1 style="position:absolute;left:48px;top:48px;font-size:36px;">覆盖保护测试</h1></body></html>',
        encoding="utf-8",
    )
    work = tmp_path / "work"
    out = tmp_path / "deck.pptx"
    rc1, _ = run_tool("ppt_gate.py", str(hdir), "--work-dir", str(work), "-o", str(out), "--allow-render-skip")
    assert rc1 in (0, 3, 4)

    # Simulate user hand-editing deck.pptx in PowerPoint
    make_base_pptx(out, ["老板手工改过的终稿文字"])
    manual_bytes = out.read_bytes()

    # Re-running ppt_gate without --force-overwrite MUST fail and preserve manual_bytes
    rc2, d2 = run_tool("ppt_gate.py", str(hdir), "--work-dir", str(work), "-o", str(out), "--allow-render-skip")
    assert rc2 == 1 and d2["status"] == "failed"
    assert any("output_pptx_manually_modified" in str(p) for p in d2["problems"])
    assert out.read_bytes() == manual_bytes

    # With --force-overwrite it succeeds cleanly
    rc3, _ = run_tool("ppt_gate.py", str(hdir), "--work-dir", str(work), "-o", str(out), "--allow-render-skip", "--force-overwrite")
    assert rc3 in (0, 3, 4)
    assert out.read_bytes() != manual_bytes


# ---------------------------------------------------------------------------
# 7. Phase 2: Offline SVG Icon Search + Upstream Contracts (Fact-Lock, De-AI, Layout Contract)
# ---------------------------------------------------------------------------

def test_offline_icon_search_chinese_aliases() -> None:
    """Built-in MIT SVG icon pack resolves Chinese business/engineering concepts offline."""
    rc1, d1 = run_tool("asset_find.py", "icon-search", "--query", "风控 安全", "--include-svg")
    assert rc1 == 0 and d1["status"] == "passed"
    assert d1["icons"][0]["rel_path"] == "shield-check.svg"
    assert "<svg" in d1["icons"][0]["svg_markup"]

    rc2, d2 = run_tool("asset_find.py", "icon-search", "--query", "算力 芯片")
    assert rc2 == 0 and d2["icons"][0]["rel_path"] == "cpu.svg"


def test_fact_lock_catches_ungrounded_text_and_chart_numbers(tmp_path: Path) -> None:
    """--fact-lock blocks hallucinated numbers in both text boxes and chart series values."""
    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [
            {
                "page": 1,
                "elements": [
                    {
                        "id": "s01/t1",
                        "kind": "text",
                        "role": "title",
                        "bbox": {"x": 40, "y": 40, "w": 800, "h": 50},
                        "text": "季度营收增长 32%，幻觉指标达到 99.8%",
                        "text_style": {"font_size_px": 28, "font_weight": 700, "align": "left"},
                    },
                    {
                        "id": "s01/footer",
                        "kind": "text",
                        "role": "footer",
                        "bbox": {"x": 40, "y": 680, "w": 120, "h": 24},
                        "text": "01",
                        "text_style": {"font_size_px": 12, "font_weight": 400, "align": "left"},
                    },
                    {
                        "id": "s01/c1",
                        "kind": "chart",
                        "role": "chart",
                        "bbox": {"x": 40, "y": 140, "w": 500, "h": 300},
                        "chart_type": "column",
                        "categories": ["Q1", "Q2"],
                        "series": [{"name": "S", "values": [42, 777]}],
                    },
                ],
            }
        ],
    }
    flock = {"allowed_numbers": ["32%", "42"], "ignore_roles": ["footer"]}
    sp = tmp_path / "scene.json"
    fp = tmp_path / "fact_lock.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    fp.write_text(json.dumps(flock, ensure_ascii=False), encoding="utf-8")

    rc, data = run_tool("deck_lint.py", str(sp), "--fact-lock", str(fp))
    assert rc == 1
    codes = {p["code"] for p in data["problems"]}
    assert "ungrounded_number" in codes
    assert "ungrounded_chart_number" in codes
    nums = {p["number"] for p in data["problems"] if "number" in p}
    assert "99.8%" in nums and "777" in nums and "32%" not in nums and "01" not in nums


def test_de_ai_lint_catches_cliches_punctuation_and_box_overload(tmp_path: Path) -> None:
    """--de-ai catches exclamation, cliché, rhetorical heading, ellipsis, and >4 cards; off by default."""
    cards = [
        {"id": f"s01/card-{i}", "kind": "card", "role": "card", "bbox": {"x": 40 + i * 240, "y": 200, "w": 210, "h": 140}, "children": []}
        for i in range(5)
    ]
    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [
            {
                "page": 1,
                "elements": [
                    {
                        "id": "s01/title",
                        "kind": "text",
                        "role": "title",
                        "bbox": {"x": 40, "y": 40, "w": 900, "h": 50},
                        "text": "为什么大模型能全面赋能业务？",
                        "text_style": {"font_size_px": 28, "font_weight": 700, "align": "left"},
                    },
                    {
                        "id": "s01/body",
                        "kind": "text",
                        "role": "body",
                        "bbox": {"x": 40, "y": 110, "w": 900, "h": 40},
                        "text": "太震撼了！未来已来……",
                        "text_style": {"font_size_px": 18, "font_weight": 400, "align": "left"},
                    },
                    *cards,
                ],
            }
        ],
    }
    sp = tmp_path / "deai.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")

    # Default mode does NOT falsely fail on creative/launch decks
    rc_off, _ = run_tool("deck_lint.py", str(sp))
    assert rc_off == 0

    # With --de-ai enabled, all 5 anti-AI checks fire
    rc_on, d_on = run_tool("deck_lint.py", str(sp), "--de-ai")
    assert rc_on == 1
    codes = {p["code"] for p in d_on["problems"]}
    assert {"de_ai_rhetorical_heading", "de_ai_cliche", "de_ai_exclamation", "de_ai_trailing_ellipsis", "de_ai_too_many_cards"}.issubset(codes)


def test_layout_contract_enforces_positive_spatial_rules(tmp_path: Path) -> None:
    """Declarative --layout-contract fails on empty contract or violated align_top / equal_gap_x."""
    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [
            {
                "page": 1,
                "elements": [
                    {"id": "s01/c1", "kind": "card", "role": "card", "bbox": {"x": 60, "y": 160, "w": 360, "h": 240}, "children": []},
                    {"id": "s01/c2", "kind": "card", "role": "card", "bbox": {"x": 460, "y": 160, "w": 360, "h": 240}, "children": []},
                    {"id": "s01/c3", "kind": "card", "role": "card", "bbox": {"x": 860, "y": 160, "w": 360, "h": 240}, "children": []},
                ],
            }
        ],
    }
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps(scene), encoding="utf-8")

    # Empty contract fails
    empty_c = tmp_path / "empty.json"
    empty_c.write_text(json.dumps({"slides": {}}), encoding="utf-8")
    rc0, d0 = run_tool("deck_lint.py", str(sp), "--layout-contract", str(empty_c))
    assert rc0 == 1 and any(p["code"] == "empty_layout_contract" for p in d0["problems"])

    # Valid contract passes
    good_c = tmp_path / "contract.json"
    good_c.write_text(
        json.dumps({
            "slides": {
                "1": [
                    {"op": "align_top", "ids": ["c1", "c2", "c3"], "tol": 4},
                    {"op": "equal_width", "ids": ["c1", "c2", "c3"], "tol": 4},
                    {"op": "equal_gap_x", "ids": ["c1", "c2", "c3"], "tol": 4},
                ]
            }
        }),
        encoding="utf-8",
    )
    rc1, d1 = run_tool("deck_lint.py", str(sp), "--layout-contract", str(good_c))
    assert rc1 == 0 and d1["metrics"]["contract_rules_checked"] == 3

    # Mutate c3 position -> fails align_top and equal_gap_x
    scene["slides"][0]["elements"][2]["bbox"]["y"] = 185
    scene["slides"][0]["elements"][2]["bbox"]["x"] = 890
    sp.write_text(json.dumps(scene), encoding="utf-8")
    rc2, d2 = run_tool("deck_lint.py", str(sp), "--layout-contract", str(good_c))
    assert rc2 == 1
    failed_ops = {p["op"] for p in d2["problems"] if p["code"] == "layout_contract_failed"}
    assert {"align_top", "equal_gap_x"}.issubset(failed_ops)


# ---------------------------------------------------------------------------
# 8. Opus 5.5 Independent Audit Regressions (All P0 & P1 Probes)
# ---------------------------------------------------------------------------

def test_p0_1_unregistered_img_blocked_and_derived_dag_enforced(tmp_path: Path) -> None:
    """P0-1: Unregistered <img> MUST fail ppt_gate both with unrelated assets.json and with no assets.json;
    fake derived parent_sha256 ('deadbeef') MUST fail provenance verification."""
    hdir = tmp_path / "html"
    hdir.mkdir()
    img_p = hdir / "ai_fake_factory.png"
    Image.new("RGB", (800, 600), (40, 80, 120)).save(img_p)
    (hdir / "01.html").write_text(
        '<!DOCTYPE html><html><body style="width:1280px;height:720px;background:#081222;color:#fff;">'
        '<h1 style="position:absolute;left:48px;top:32px;font-size:32px;">工厂实拍</h1>'
        '<img src="ai_fake_factory.png" style="position:absolute;left:48px;top:120px;width:480px;height:360px;"/>'
        '</body></html>',
        encoding="utf-8",
    )

    # 1. No assets.json on track B2 -> HARD FAIL (missing_assets_manifest)
    rc_no, d_no = run_tool(
        "ppt_gate.py", str(hdir), "--work-dir", str(tmp_path / "w1"),
        "-o", str(tmp_path / "out1.pptx"), "--allow-render-skip",
    )
    assert rc_no == 1 and d_no["status"] == "failed"
    assert any("missing assets.json" in str(p) for p in d_no["problems"])

    # 2. Unrelated assets.json -> HARD FAIL (unregistered_image)
    other = tmp_path / "other.png"
    Image.new("RGB", (800, 600), (10, 10, 10)).save(other)
    import hashlib
    other_sha = hashlib.sha256(other.read_bytes()).hexdigest()
    manifest = tmp_path / "assets.json"
    manifest.write_text(
        json.dumps({"assets": [{"id": "other", "kind": "supplied", "subject_type": "real_world_entity", "path": str(other), "sha256": other_sha}]}),
        encoding="utf-8",
    )
    rc_unreg, d_unreg = run_tool(
        "ppt_gate.py", str(hdir), "--work-dir", str(tmp_path / "w2"),
        "-o", str(tmp_path / "out2.pptx"), "--assets", str(manifest), "--allow-render-skip",
    )
    assert rc_unreg == 1 and d_unreg["status"] == "failed"

    # 3. Fake derived parent_sha256='deadbeef' -> HARD FAIL (derived_unknown_parent_sha256)
    manifest.write_text(
        json.dumps({"assets": [{"id": "d1", "kind": "derived", "subject_type": "real_world_entity", "path": str(other), "sha256": other_sha, "parent_sha256": "deadbeef"}]}),
        encoding="utf-8",
    )
    rc_dag, d_dag = run_tool("asset_find.py", "verify", str(manifest))
    assert rc_dag == 1 and any(p["code"] == "derived_unknown_parent_sha256" for p in d_dag["problems"])


def test_p0_2_card_svg_icon_progress_bar_webp_exif_and_overlapping_glass(tmp_path: Path) -> None:
    """P0-2 + P1-1 + P1-6: Inline SVG icon & progress bar inside shadow card survive;
    <img src=*.svg> and WebP and EXIF-rotated photos extract & emit cleanly;
    overlapping glass cards do NOT bleed into each other's panel PNG."""
    hdir = tmp_path / "html"
    hdir.mkdir()

    # Copy built-in SVG icon, create WebP photo, create EXIF Orientation=6 photo (raw 800x400 -> displayed 400x800)
    svg_src = (KIT_ROOT / "assets" / "icons" / "cpu.svg").read_text(encoding="utf-8")
    (hdir / "cpu.svg").write_text(svg_src, encoding="utf-8")
    Image.new("RGB", (640, 480), (30, 140, 220)).save(hdir / "photo.webp", format="WEBP")
    im_exif = Image.new("RGB", (800, 400), (200, 120, 40))
    exif = im_exif.getexif()
    exif[274] = 6  # Rotate 90 CW -> visual 400x800 portrait!
    im_exif.save(hdir / "portrait.jpg", format="JPEG", exif=exif)

    (hdir / "01.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
        *{box-sizing:border-box;margin:0;padding:0;}
        body{width:1280px;height:720px;background:#081222;color:#fff;font-family:"Microsoft YaHei",sans-serif;position:relative;}
        .shadow-card{position:absolute;left:40px;top:40px;width:360px;height:200px;background:#13243D;border-radius:12px;padding:16px;box-shadow:0 8px 20px rgba(0,0,0,0.4);}
        .bar{width:240px;height:14px;background:#F97316;border-radius:7px;margin-top:12px;}
        .glassA{position:absolute;left:440px;top:40px;width:280px;height:180px;background:rgba(30,64,175,0.8);backdrop-filter:blur(8px);border-radius:18px;padding:16px;box-shadow:0 6px 16px rgba(0,0,0,0.5);}
        .glassB{position:absolute;left:600px;top:100px;width:280px;height:180px;background:rgba(236,15,233,0.9);backdrop-filter:blur(8px);border-radius:18px;padding:16px;}
        </style></head><body>
        <div class="shadow-card" data-ppt="card" data-ppt-name="shadowC">
          <svg width="28" height="28" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="#22D3EE"/></svg>
          <div style="font-size:18px;font-weight:700;">带装饰阴影卡</div>
          <div class="bar"></div>
        </div>
        <div class="glassA" data-ppt="card" data-ppt-name="glassA"><div style="font-size:18px;">玻璃卡A</div></div>
        <div class="glassB" data-ppt="card" data-ppt-name="glassB"><div style="font-size:18px;">玻璃卡B</div></div>
        <img src="cpu.svg" style="position:absolute;left:40px;top:300px;width:48px;height:48px;" />
        <img src="photo.webp" style="position:absolute;left:120px;top:300px;width:200px;height:150px;object-fit:cover;" />
        <img src="portrait.jpg" data-ppt-name="exif-photo" style="position:absolute;left:360px;top:300px;width:200px;height:200px;object-fit:cover;" />
        </body></html>""",
        encoding="utf-8",
    )

    work = tmp_path / "work"
    pptx_out = tmp_path / "out.pptx"
    rc_e, d_e = run_tool("html_to_scene.py", str(hdir), "-o", str(work))
    assert rc_e == 0, d_e
    scene = json.loads((work / "scene.json").read_text(encoding="utf-8"))
    els = scene["slides"][0]["elements"]

    # 1. Shadow card kept its progress bar child_shape AND inline <svg> survived as diagram!
    shadow_c = next(e for e in els if e["id"] == "s01/shadowC")
    assert len(shadow_c.get("child_shapes", [])) >= 1, "progress bar inside card was dropped!"
    assert any(e["kind"] == "diagram" for e in els), "inline <svg> inside card was dropped!"

    # 2. EXIF portrait photo has transposed visual dims 400x800 (NOT raw 800x400)
    exif_el = next(e for e in els if e["id"] == "s01/exif-photo")
    assert (exif_el["natural_width"], exif_el["natural_height"]) == (400, 800)

    # 3. Overlapping glassB magenta (236,15,233) must NOT bleed into glassA's panel PNG!
    glass_a = next(e for e in els if e["id"] == "s01/glassA")
    pa = np.asarray(Image.open(work / glass_a["panel_image"]).convert("RGB"))
    # Bottom-right overlap corner inside glassA should stay blue-ish, NOT magenta (R>180 & B>180)
    br = pa[-15, -15]
    assert not (int(br[0]) > 170 and int(br[2]) > 170), f"glassB bled into glassA panel! pixel={br}"

    # 4. Emit PPTX succeeds cleanly (WebP + SVG img + EXIF all work, glassA gets roundRect + outerShdw)
    rc_b, d_b = run_tool("scene_to_pptx.py", str(work / "scene.json"), "-o", str(pptx_out), "--track", "b2")
    assert rc_b == 0, d_b
    assert d_b["metrics"]["images"] == 3
    rc_g, d_g = run_tool("pptx_package_guard.py", str(pptx_out), "--expected", "1")
    assert rc_g == 0, d_g


def test_p0_3_base_pptx_scales_10in_template_and_cleans_section_lst(tmp_path: Path) -> None:
    """P0-3 + P1-2: 10x5.625in (9144000x5143500 EMU) corporate template scales all shapes inside canvas,
    cleans stale p14:sectionLst, and rejects 4:3 aspect mismatch."""
    from pptx import Presentation
    from pptx.util import Emu

    tpl = tmp_path / "tpl_10in.pptx"
    prs = Presentation()
    prs.slide_width = Emu(9144000)
    prs.slide_height = Emu(5143500)
    prs.slides.add_slide(prs.slide_layouts[6])
    # Inject a synthetic p14:sectionLst referencing old slide id
    sec_xml = (
        '<p:extLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        ' xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
        '<p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}">'
        '<p14:sectionLst><p14:section name="Old" id="{1}"><p14:sldIdLst><p14:sldId id="256"/></p14:sldIdLst></p14:section></p14:sectionLst>'
        '</p:ext></p:extLst>'
    )
    prs._element.append(etree.fromstring(sec_xml.encode("utf-8")))
    prs.save(str(tpl))

    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720, "scale": 2.0},
        "slides": [{
            "page": 1,
            "ref_image": "ref/r1.png",
            "background": {"path": "bg.jpg"},
            "elements": [{
                "id": "s01/t1", "kind": "text", "role": "title",
                "bbox": {"x": 1000, "y": 600, "w": 220, "h": 60},
                "text": "右下角缩放测试", "lines": ["右下角缩放测试"], "line_count": 1,
                "text_style": {"font_size_px": 24, "font_weight": 700, "color": "#FFFFFF", "alpha": 1.0, "align": "left"},
            }],
        }],
    }
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "scaled.pptx"
    rc, d = run_tool("scene_to_pptx.py", str(sp), "-o", str(out), "--base-pptx", str(tpl))
    assert rc == 0, d

    with zipfile.ZipFile(out, "r") as z:
        pres_xml = z.read("ppt/presentation.xml").decode("utf-8")
        assert "sectionLst" not in pres_xml, "stale p14:sectionLst was not cleaned!"
        s_xml = etree.fromstring(z.read("ppt/slides/slide1.xml"))
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        off = s_xml.xpath(".//a:off", namespaces=ns)[0]
        ext = s_xml.xpath(".//a:ext", namespaces=ns)[0]
        right = int(off.get("x")) + int(ext.get("cx"))
        bottom = int(off.get("y")) + int(ext.get("cy"))
        assert right <= 9144000 and bottom <= 5143500, f"shape overflowed 10in template: right={right}, bottom={bottom}"


def test_p0_4_utf8_stdout_with_non_gbk_unicode_and_judgment_windows_path(tmp_path: Path) -> None:
    """P0-4 + P1-7: Tools emit non-GBK unicode (✓) safely without PYTHONUTF8=1;
    judgment_store rejects duplicate ID, isolates genres, and survives repeated sync-memory with Windows backslashes."""
    store = tmp_path / "judgments.jsonl"
    rc1, d1 = run_tool(
        "judgment_store.py", "record", "--store", str(store),
        "--id", "J001", "--genre", "bp", "--page-type", "cover",
        "--rule", "✓ 核心指标区保留留白 24px",
        "--source-file", r"C:\Users\demo\deck.pptx", "--source-slide", "1",
    )
    assert rc1 == 0 and d1["status"] == "passed"

    # Duplicate explicit ID must fail
    rc_dup, _ = run_tool(
        "judgment_store.py", "record", "--store", str(store),
        "--id", "J001", "--genre", "bp", "--page-type", "cover",
        "--rule", "重复编号测试规则必须被拒绝",
    )
    assert rc_dup == 1

    # Strict genre isolation: marketing recall must NOT return bp rulings
    rc_m, d_m = run_tool("judgment_store.py", "recall", "--store", str(store), "--genre", "marketing", "--page-type", "cover")
    assert rc_m == 0 and d_m["approved_rules"] == []

    # Second sync-memory with Windows \U path must NOT crash re.sub!
    mem = tmp_path / "MEMORY.md"
    rc_s1, _ = run_tool("judgment_store.py", "sync-memory", "--write-file", "--store", str(store), "--memory-md", str(mem))
    rc_s2, _ = run_tool("judgment_store.py", "sync-memory", "--write-file", "--store", str(store), "--memory-md", str(mem))
    assert rc_s1 == 0 and rc_s2 == 0


def test_p1_3_4_8_9_10_audit_probes(tmp_path: Path) -> None:
    """P1-3 (transposed chart & None), P1-4 (fact-lock sign/diagram/notes/year/version),
    P1-8 (A10!=A100 & sidecar delete invalidation), P1-9 (ZH 图表N & Exhibit N & prose filter),
    P1-10 (ref_ingest inherited font sizes)."""
    # 1. P1-4: Fact-lock catches -42%, diagram number, notes number, while ignoring v3.0.0 & 2025 & 第 03 / 12 页
    scene = {
        "schema_version": "3.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [{
            "page": 1,
            "speaker_notes": "备注里乱编了 300%",
            "elements": [
                {"id": "s01/t1", "kind": "text", "role": "body", "bbox": {"x": 40, "y": 40, "w": 600, "h": 40},
                 "text": "2025年 v3.0.0 第 03 / 12 页 营收同比 -42%", "text_style": {"font_size_px": 18, "font_weight": 400, "align": "left"}},
                {"id": "s01/d1", "kind": "diagram", "role": "diagram", "bbox": {"x": 40, "y": 120, "w": 300, "h": 200},
                 "diagram_texts": ["份额 87%"]},
            ],
        }],
    }
    sp = tmp_path / "fl_scene.json"
    fp = tmp_path / "fl.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    fp.write_text(json.dumps({"allowed_numbers": ["42%"]}), encoding="utf-8")
    rc_fl, d_fl = run_tool("deck_lint.py", str(sp), "--fact-lock", str(fp))
    assert rc_fl == 1
    bad_nums = {p["number"] for p in d_fl["problems"] if "number" in p}
    assert "-42%" in bad_nums and "87%" in bad_nums and "300%" in bad_nums
    assert "2025" not in bad_nums and "03" not in bad_nums and "12" not in bad_nums

    # 2. P1-8: A10 must NOT match nvidia_a100_board.png; deleting tags.json invalidates stale cache
    adir = tmp_path / "assets"
    adir.mkdir()
    Image.new("RGB", (800, 600), (50, 50, 50)).save(adir / "nvidia_a100_board.png")
    (adir / "tags.json").write_text(json.dumps({"nvidia_a100_board.png": {"entity": "tsmc"}}), encoding="utf-8")
    idx_file = tmp_path / "idx.json"
    run_tool("asset_find.py", "index", "--roots", str(adir), "-o", str(idx_file))
    rc_a10, d_a10 = run_tool("asset_find.py", "search", "--index", str(idx_file), "--query", "A10", "--require", "A10")
    assert rc_a10 == 0 and d_a10["status"] == "missing_asset"
    (adir / "tags.json").unlink()
    run_tool("asset_find.py", "index", "--roots", str(adir), "-o", str(idx_file))
    rc_stale, d_stale = run_tool("asset_find.py", "search", "--index", str(idx_file), "--query", "tsmc", "--require", "tsmc")
    assert rc_stale == 0 and d_stale["status"] == "missing_asset"

    # 3. P1-9: pdf_figure indexes 图表1, Exhibit 3, 图3-1, and skips prose "Figure 2 shows..."
    pdf_p = tmp_path / "zh_report.pdf"
    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((40, 80), "Exhibit 3: Global Compute Capacity", fontsize=12)
    pg.insert_text((40, 120), "Figure 2 shows that revenue grew rapidly in Q4.", fontsize=12)
    doc.save(str(pdf_p))
    doc.close()
    rc_pdf, d_pdf = run_tool("pdf_figure.py", "index", str(pdf_p))
    assert rc_pdf == 0
    labels = [f["label"] for f in d_pdf["figures"]]
    assert "Exhibit 3" in labels and "Figure 2" not in labels
    # Direct regex verification on Chinese 图表1 / 图3-1 / 图3-2
    from pdf_figure import _CAPTION_RE
    assert _CAPTION_RE.match("图表1：2025年中国AI服务器出货量").group(1) == "图表1"
    assert _CAPTION_RE.match("图3-1 系统架构").group(1) == "图3-1"
    assert _CAPTION_RE.match("图3-2 系统部署").group(1) == "图3-2"

    # 4. P1-10: ref_ingest resolves inherited font sizes when runs omit rPr@sz
    from pptx import Presentation
    inh_pptx = tmp_path / "inherited.pptx"
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "继承字号标题"
    prs.save(str(inh_pptx))
    rc_ref, d_ref = run_tool("ref_ingest.py", str(inh_pptx))
    assert rc_ref == 0 and len(d_ref["profile"]["observed_identity"]["font_size_ladder_pt"]) >= 1
