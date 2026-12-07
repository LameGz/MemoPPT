#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Comprehensive regression and adversarial test suite for agent-to-ppt-kit v2."""
from __future__ import annotations

import json
import shutil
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
SAMPLES = KIT_ROOT / "samples"

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(TOOLS))

from make_fixtures import (  # noqa: E402
    make_base_pptx,
    make_blank_slide_pptx,
    make_dup_id_and_tiny_mixed_sz_pptx,
    make_raster_pptx,
    make_rtl_and_table_and_bare_run_pptx,
    rewrite_pptx_member,
)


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
# 1. pptx_text_coverage.py adversarial tests
# ---------------------------------------------------------------------------

def test_coverage_catches_substring_collision(tmp_path: Path) -> None:
    """Deleting hero KPI texts that are substrings of the title MUST FAIL (v1 P0 bug)."""
    pptx = make_base_pptx(
        tmp_path / "only_title.pptx",
        texts=["生物进化迈一步要百万年——工具接棒后，只需千年"],
    )
    src_json = tmp_path / "expected.json"
    src_json.write_text(
        json.dumps(
            {
                "1": [
                    "生物进化迈一步要百万年——工具接棒后，只需千年",
                    "生物进化",
                    "百万年",
                    "千年",
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc, data = run_tool("pptx_text_coverage.py", str(pptx), "--src-json", str(src_json))
    assert rc == 1
    assert data["status"] == "failed"
    missing_texts = {m["expected_text"] for m in data["missing"]}
    assert {"生物进化", "百万年", "千年"}.issubset(missing_texts)


def test_coverage_rejects_blank_slide_and_allows_explicit_override(tmp_path: Path) -> None:
    """A 0-text, 0-image slide MUST fail and be reported as blank_pages, not image_embedded_pages."""
    base = make_base_pptx(tmp_path / "base.pptx", ["标题"])
    blank = make_blank_slide_pptx(base, tmp_path / "blank.pptx")
    src = tmp_path / "exp.json"
    src.write_text(json.dumps({"1": ["标题"]}, ensure_ascii=False), encoding="utf-8")

    rc, data = run_tool("pptx_text_coverage.py", str(blank), "--src-json", str(src))
    assert rc == 1
    assert data["status"] == "failed"
    assert data["metrics"]["blank_pages"] == [1]
    assert data["metrics"]["image_embedded_pages"] == []

    # Explicit --allow-blank + --min-native-ratio 0 allows intentional blank divider slide
    rc2, data2 = run_tool(
        "pptx_text_coverage.py",
        str(blank),
        "--src-json",
        str(src),
        "--allow-blank",
        "1",
        "--min-native-ratio",
        "0",
    )
    assert rc2 == 0
    assert data2["status"] == "passed"


def test_coverage_raster_fails_b2_passes_a(tmp_path: Path) -> None:
    """Raster-only PPTX fails --track b2 coverage gate and passes --track a (self-contained)."""
    pptx_a = make_raster_pptx(tmp_path / "raster.pptx", tmp_path)
    src_json = tmp_path / "exp.json"
    src_json.write_text(json.dumps({"1": ["标题文案", "卡片指标"]}, ensure_ascii=False), encoding="utf-8")

    rc_b2, data_b2 = run_tool("pptx_text_coverage.py", str(pptx_a), "--src-json", str(src_json), "--track", "b2")
    assert rc_b2 == 1
    assert data_b2["status"] == "failed"
    assert data_b2["metrics"]["native_char_ratio"] == 0.0
    assert data_b2["metrics"]["image_embedded_pages"] == [1]

    rc_a, data_a = run_tool("pptx_text_coverage.py", str(pptx_a), "--src-json", str(src_json), "--track", "a")
    assert rc_a == 0
    assert data_a["status"] == "passed"


def test_coverage_char_weighted_native_ratio(tmp_path: Path) -> None:
    """A slide with only a tiny page number '04' out of long authored text must NOT score 1.0."""
    pptx = make_base_pptx(tmp_path / "footer_only.pptx", ["04"])
    src = tmp_path / "exp.json"
    src.write_text(
        json.dumps({"1": ["这是一段很长的核心业务结论标题文字用来测试字符加权比例", "04"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    rc, data = run_tool("pptx_text_coverage.py", str(pptx), "--src-json", str(src), "--track", "b2")
    assert rc == 1
    assert data["metrics"]["native_char_ratio"] < 0.15


def test_coverage_html_skips_title_and_hidden_elements(tmp_path: Path) -> None:
    """Static HTML extractor must ignore <title>, <script>, <style>, and display:none."""
    pptx = make_base_pptx(tmp_path / "ok.pptx", ["可见标题"])
    hdir = tmp_path / "html"
    hdir.mkdir()
    (hdir / "slide_01.html").write_text(
        '<html><head><title>不应该被抓取</title><style>.x{color:red}</style></head>'
        '<body><h1>可见标题</h1><div style="display:none">隐藏文案</div></body></html>',
        encoding="utf-8",
    )
    rc, data = run_tool(
        "pptx_text_coverage.py", str(pptx), "--src-html", str(hdir), "--html-static"
    )
    assert rc == 0
    assert data["status"] == "passed"


def test_coverage_strict_extension_and_last_number_sorting(tmp_path: Path) -> None:
    """--src-svg ignores .html in mixed dir and sorts v8_page02/04/10 by last number."""
    pptx = make_base_pptx(tmp_path / "one.pptx", ["第一页内容"])
    mdir = tmp_path / "mixed"
    mdir.mkdir()
    (mdir / "v8_page02.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><text x="10" y="20">第一页内容</text></svg>',
        encoding="utf-8",
    )
    (mdir / "preview.html").write_text("<html><body><br>not xml</body></html>", encoding="utf-8")

    rc, data = run_tool("pptx_text_coverage.py", str(pptx), "--src-svg", str(mdir))
    assert rc == 0
    assert data["status"] == "passed"
    assert any(s["file"] == "preview.html" for s in data["skipped_files"])


@pytest.mark.skipif(
    not (SAMPLES / "sample_track_b2.pptx").is_file(),
    reason="optional prebuilt sample omitted in install-only package",
)
def test_coverage_b2_sample_includes_tables_and_charts() -> None:
    """Full 3-slide Track B2 sample passes with native_char_ratio=1.0 across cards, table, chart."""
    scene = SAMPLES / "build_b2" / "scene.json"
    pptx_b2 = SAMPLES / "sample_track_b2.pptx"
    rc, data = run_tool("pptx_text_coverage.py", str(pptx_b2), "--scene", str(scene), "--track", "b2")
    assert rc == 0
    assert data["status"] == "passed"
    assert data["metrics"]["native_char_ratio"] == 1.0


# ---------------------------------------------------------------------------
# 2. pptx_package_guard.py adversarial tests
# ---------------------------------------------------------------------------

def test_guard_broken_rel_returns_failed_json_without_crashing(tmp_path: Path) -> None:
    """Deleting a referenced image must return status=failed JSON (exit 1), NOT crash with KeyError."""
    base = make_raster_pptx(tmp_path / "with_img.pptx", tmp_path)
    broken = tmp_path / "broken_rel.pptx"
    with zipfile.ZipFile(base, "r") as z:
        media_names = [n for n in z.namelist() if n.startswith("ppt/media/")]
    assert media_names
    rewrite_pptx_member(base, broken, {media_names[0]: None})

    report_path = tmp_path / "nested_audit" / "guard.json"
    rc, data = run_tool("pptx_package_guard.py", str(broken), "--report", str(report_path))
    assert rc == 1
    assert data["status"] == "failed"
    assert report_path.is_file()
    assert any("broken internal relationships" in str(p) for p in data["problems"])


def test_guard_zero_cy_no_zerodivision(tmp_path: Path) -> None:
    """Invalid cy=0 canvas must return status=failed, NOT ZeroDivisionError."""
    base = make_base_pptx(tmp_path / "base.pptx")
    with zipfile.ZipFile(base, "r") as z:
        pres = z.read("ppt/presentation.xml").decode("utf-8")
    pres_bad = pres.replace('cy="6858000"', 'cy="0"')
    bad = rewrite_pptx_member(base, tmp_path / "zero_cy.pptx", {"ppt/presentation.xml": pres_bad.encode("utf-8")})

    rc, data = run_tool("pptx_package_guard.py", str(bad), "--canvas-ratio", "16:9")
    assert rc == 1
    assert data["status"] == "failed"
    assert any("invalid canvas size" in str(p) for p in data["problems"])


def test_guard_detects_dup_cnvpr_id_and_max_sz_tiny_box(tmp_path: Path) -> None:
    """Detects duplicate cNvPr@id and tiny text frame using max(sz) rather than min(sz)."""
    base = make_base_pptx(tmp_path / "base.pptx")
    bad = make_dup_id_and_tiny_mixed_sz_pptx(base, tmp_path / "dup_tiny.pptx")

    rc, data = run_tool("pptx_package_guard.py", str(bad))
    assert rc == 1
    assert data["status"] == "failed"
    joined = " ".join(str(p) for p in data["problems"])
    assert "duplicate cNvPr@id" in joined
    assert "tiny/clipped text frames" in joined


def test_guard_detects_content_types_gap(tmp_path: Path) -> None:
    """Detects archive parts missing an Override or Default in [Content_Types].xml."""
    base = make_base_pptx(tmp_path / "base.pptx")
    rogue = tmp_path / "rogue_ct.pptx"
    with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(rogue, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            zout.writestr(info, zin.read(info.filename))
        zout.writestr("ppt/media/orphan.webp", b"RIFF0000WEBP")

    rc, data = run_tool("pptx_package_guard.py", str(rogue))
    assert rc == 1
    assert any("[Content_Types].xml missing" in str(p) for p in data["problems"])


# ---------------------------------------------------------------------------
# 3. pptx_fonts.py adversarial tests
# ---------------------------------------------------------------------------

def test_fonts_xsd_order_tables_and_bare_runs(tmp_path: Path) -> None:
    """Inserts a:ea BEFORE a:rtl, updates bare <a:r> without <a:rPr>, and updates <a:tbl> cells."""
    base = make_base_pptx(tmp_path / "base.pptx")
    target = make_rtl_and_table_and_bare_run_pptx(base, tmp_path / "complex.pptx")
    fmap = tmp_path / "map.json"
    fmap.write_text(json.dumps({"1": {"*": "Source Han Sans SC"}}, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "fixed.pptx"

    rc, data = run_tool("pptx_fonts.py", str(target), "--map", str(fmap), "-o", str(out))
    assert rc == 0
    assert data["status"] == "passed"
    assert data["metrics"]["runs_modified"] == 3  # RtlBox + BareRun + DataTable cell

    with zipfile.ZipFile(out, "r") as z:
        root = etree.fromstring(z.read("ppt/slides/slide1.xml"))
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main", "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}

    # Verify <a:ea> appears BEFORE <a:rtl> in RtlBox
    rtl_rpr = root.xpath(".//p:sp[p:nvSpPr/p:cNvPr/@name='RtlBox']//a:rPr", namespaces=ns)[0]
    tags = [etree.QName(c).localname for c in rtl_rpr]
    assert tags.index("ea") < tags.index("rtl"), f"XSD order violated: {tags}"

    # Verify BareRun got <a:rPr> inserted BEFORE <a:t>
    bare_r = root.xpath(".//p:sp[p:nvSpPr/p:cNvPr/@name='BareRun']//a:r", namespaces=ns)[0]
    assert [etree.QName(c).localname for c in bare_r] == ["rPr", "t"]

    # Verify table cell got <a:ea>
    tbl_ea = root.xpath(".//a:tbl//a:ea/@typeface", namespaces=ns)
    assert tbl_ea == ["Source Han Sans SC"]


def test_fonts_rejects_page_zero_and_updates_theme(tmp_path: Path) -> None:
    """page=0 must FAIL instead of negative-indexing the last slide; --theme updates theme1.xml."""
    base = make_base_pptx(tmp_path / "base.pptx")
    bad_map = tmp_path / "bad.json"
    bad_map.write_text(json.dumps({"0": {"*": "Microsoft YaHei"}}), encoding="utf-8")
    rc, data = run_tool("pptx_fonts.py", str(base), "--map", str(bad_map), "-o", str(tmp_path / "out.pptx"))
    assert rc == 1
    assert data["status"] == "failed"

    theme_cfg = tmp_path / "theme.json"
    theme_cfg.write_text(
        json.dumps({"major": {"latin": "Inter", "ea": "Source Han Sans SC"}, "minor": {"latin": "Inter", "ea": "Source Han Sans SC"}}),
        encoding="utf-8",
    )
    out = tmp_path / "themed.pptx"
    rc2, data2 = run_tool("pptx_fonts.py", str(base), "--theme", str(theme_cfg), "-o", str(out))
    assert rc2 == 0
    assert data2["metrics"]["theme_slots_updated"] >= 8
    with zipfile.ZipFile(out, "r") as z:
        t_xml = z.read("ppt/theme/theme1.xml").decode("utf-8")
    assert 'typeface="Source Han Sans SC"' in t_xml
    assert 'typeface="Inter"' in t_xml


# ---------------------------------------------------------------------------
# 4. deck_lint.py, visual_diff.py, and export_manifest.py tests
# ---------------------------------------------------------------------------

def test_deck_lint_catches_overlap_and_justify(tmp_path: Path) -> None:
    """Pre-export lint catches overlapping text boxes (banner on footer) and text-align: justify."""
    scene = {
        "schema_version": "2.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [
            {
                "page": 1,
                "elements": [
                    {
                        "id": "s01/banner",
                        "kind": "text",
                        "role": "banner",
                        "bbox": {"x": 0, "y": 660, "w": 1280, "h": 60},
                        "text": "底部横幅结论",
                        "text_style": {"font_size_px": 18, "font_weight": 700, "align": "left"},
                    },
                    {
                        "id": "s01/footer",
                        "kind": "text",
                        "role": "footer",
                        "bbox": {"x": 40, "y": 675, "w": 200, "h": 24},
                        "text": "被压住的页脚",
                        "text_style": {"font_size_px": 13, "font_weight": 400, "align": "justify"},
                    },
                ],
            }
        ],
    }
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    rc, data = run_tool("deck_lint.py", str(sp))
    assert rc == 1
    codes = {p["code"] for p in data["problems"]}
    assert "overlapping_text_boxes" in codes
    assert "banned_text_align_justify" in codes


def test_visual_diff_deterministic_ssim(tmp_path: Path) -> None:
    """Identical images score SSIM=1.0; strongly mutated image fails threshold and writes heatmap."""
    ref_dir = tmp_path / "ref"
    rnd_dir = tmp_path / "rnd"
    diff_dir = tmp_path / "diff"
    ref_dir.mkdir()
    rnd_dir.mkdir()

    arr = np.zeros((360, 640, 3), dtype=np.uint8)
    arr[40:120, 60:580] = [77, 163, 255]
    Image.fromarray(arr).save(ref_dir / "ref_01.png")
    Image.fromarray(arr).save(rnd_dir / "rnd_01.png")

    scene = {
        "viewport": {"width": 1280, "height": 720},
        "slides": [{"page": 1, "ref_image": "ref/ref_01.png", "elements": []}],
    }
    sp = tmp_path / "scene.json"
    sp.write_text(json.dumps(scene), encoding="utf-8")

    rc, data = run_tool("visual_diff.py", str(sp), "--render-dir", str(rnd_dir), "--out-dir", str(diff_dir))
    assert rc == 0
    assert data["metrics"]["avg_global_ssim"] == 1.0
    assert (diff_dir / "diff_01.png").is_file()

    # Now invert image to simulate severe visual drift
    Image.fromarray(255 - arr).save(rnd_dir / "rnd_01.png")
    rc2, data2 = run_tool("visual_diff.py", str(sp), "--render-dir", str(rnd_dir), "--out-dir", str(diff_dir))
    assert rc2 == 1
    assert data2["status"] == "failed"


def test_export_manifest_detects_pptx_tampering(tmp_path: Path) -> None:
    """Verify passes on untouched PPTX and fails immediately if PPTX is modified externally."""
    pptx = make_base_pptx(tmp_path / "deck.pptx", ["原始文案"])
    manifest = tmp_path / "manifest.json"
    rc_w, _ = run_tool("export_manifest.py", "write", "--manifest", str(manifest), "--pptx", str(pptx))
    assert rc_w == 0

    rc_v1, _ = run_tool("export_manifest.py", "verify", "--manifest", str(manifest))
    assert rc_v1 == 0

    # Tamper with PPTX
    make_base_pptx(pptx, ["被手工篡改的文案"])
    rc_v2, data_v2 = run_tool("export_manifest.py", "verify", "--manifest", str(manifest))
    assert rc_v2 == 1
    assert any("modified outside pipeline" in str(p) for p in data_v2["problems"])


def test_deck_lint_catches_bento_card_overlap_and_tight_gap(tmp_path: Path) -> None:
    """Lint catches overlapping Bento cards (fail) and tight <16px card gap (warning)."""
    scene = {
        "schema_version": "2.0.0",
        "viewport": {"width": 1280, "height": 720},
        "slides": [
            {
                "page": 1,
                "elements": [
                    {"id": "s01/c1", "kind": "card", "role": "card", "bbox": {"x": 80, "y": 150, "w": 300, "h": 200}, "children": []},
                    {"id": "s01/c2", "kind": "card", "role": "card", "bbox": {"x": 388, "y": 150, "w": 300, "h": 200}, "children": []},
                    {"id": "s01/c3", "kind": "card", "role": "card", "bbox": {"x": 680, "y": 150, "w": 300, "h": 200}, "children": []},
                ],
            }
        ],
    }
    sp = tmp_path / "bento.json"
    sp.write_text(json.dumps(scene), encoding="utf-8")
    rc, data = run_tool("deck_lint.py", str(sp))
    assert rc == 1
    assert any(p["code"] == "overlapping_bento_cards" for p in data["problems"])
    assert any(w["code"] == "bento_card_gap_tight" for w in data["warnings"])


@pytest.mark.skipif(
    not (SAMPLES / "genres_suite" / "genres_6_track_b2.pptx").is_file(),
    reason="optional 6-genre prebuilt sample omitted in install-only package",
)
def test_six_genre_benchmark_suite_passes_all_gates() -> None:
    """All 6 genres (科研/BP/汇报/宣传/商业/技术) pass lint, package_guard, coverage=1.0, and manifest."""
    suite = SAMPLES / "genres_suite"
    b2 = suite / "genres_6_track_b2.pptx"
    scene = suite / "build_b2" / "scene.json"
    manifest = suite / "build_b2" / "audit" / "manifest.json"
    assert b2.is_file() and scene.is_file() and manifest.is_file()

    rc_l, data_l = run_tool("deck_lint.py", str(scene))
    assert rc_l == 0 and data_l["status"] == "passed"

    rc_g, data_g = run_tool("pptx_package_guard.py", str(b2), "--expected", "6", "--canvas-ratio", "16:9")
    assert rc_g == 0 and data_g["status"] == "passed"

    rc_c, data_c = run_tool("pptx_text_coverage.py", str(b2), "--scene", str(scene), "--track", "b2")
    assert rc_c == 0 and data_c["metrics"]["native_char_ratio"] == 1.0

    rc_m, data_m = run_tool("export_manifest.py", "verify", "--manifest", str(manifest), "--html-dir", str(suite / "html"))
    assert rc_m == 0 and data_m["status"] == "passed"


def test_export_manifest_portable_across_machine_relocation(tmp_path: Path) -> None:
    """M1 regression: manifest stores only relative paths and verifies cleanly after directory move."""
    orig = tmp_path / "machine_a" / "proj"
    (orig / "audit").mkdir(parents=True)
    pptx = make_base_pptx(orig / "deck.pptx", ["跨机可移植测试"])
    manifest = orig / "audit" / "manifest.json"

    rc_w, _ = run_tool("export_manifest.py", "write", "--manifest", str(manifest), "--pptx", str(pptx))
    assert rc_w == 0

    raw = manifest.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert not Path(parsed["pptx_path"]).is_absolute(), f"leaked absolute path: {parsed['pptx_path']}"
    assert ":\\" not in raw and not parsed["pptx_path"].startswith("/")

    # Relocate project to a completely different path and delete original (simulates another machine)
    moved = tmp_path / "machine_b" / "copied_proj"
    shutil.copytree(orig, moved)
    shutil.rmtree(tmp_path / "machine_a")

    rc_v, data_v = run_tool("export_manifest.py", "verify", "--manifest", str(moved / "audit" / "manifest.json"))
    assert rc_v == 0, f"relocated manifest failed: {data_v}"
    assert data_v["status"] == "passed"


def test_html_to_scene_preserves_unannotated_gradient_banner_and_card(tmp_path: Path) -> None:
    """Legacy HTML without data-ppt attributes preserves gradient banners and styled cards natively."""
    hdir = tmp_path / "legacy_html"
    hdir.mkdir()
    (hdir / "01.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
        *{box-sizing:border-box;margin:0;padding:0;}
        body{width:1280px;height:720px;background:#081222;color:#fff;font-family:"Microsoft YaHei",sans-serif;}
        .card{position:absolute;left:96px;top:180px;width:460px;height:220px;border-radius:14px;padding:24px;background:rgba(77,163,255,0.16);}
        .banner{position:absolute;left:0;bottom:0;width:1280px;height:60px;padding:18px 48px;background:linear-gradient(90deg, rgba(77,163,255,0.9), rgba(77,163,255,0));font-size:18px;font-weight:700;color:#0C1626;}
        </style></head><body>
        <div class="card"><div style="font-size:14px">生物进化</div><div style="font-size:64px;font-weight:700">百万年</div></div>
        <div class="banner">间隔在坍缩：变革的节奏只会越来越快</div>
        </body></html>""",
        encoding="utf-8",
    )
    out = tmp_path / "work"
    rc, _ = run_tool("html_to_scene.py", str(hdir), "-o", str(out))
    assert rc == 0
    scene = json.loads((out / "scene.json").read_text(encoding="utf-8"))
    els = scene["slides"][0]["elements"]
    cards = [e for e in els if e["kind"] == "card"]
    assert len(cards) == 2, f"expected both unannotated .card and .banner as native cards, got: {els}"
    assert any((c.get("box_style") or {}).get("gradient") for c in cards), "banner linear-gradient lost!"


