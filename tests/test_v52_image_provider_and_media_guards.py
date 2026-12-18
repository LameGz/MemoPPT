"""Option B cherry-pick tests: image provider adapters, evidence vs illustration no-SVG guards, and OOXML fixes."""
from __future__ import annotations

import base64
import copy
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import sys
import threading

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_compiler
import block_graph
import hermes_ppt
import html_fact_inject
import image_handoff
import image_provider
import media_jobs
import pptx_to_block_graph
import visual_media


def _png_bytes(size=(1024, 768), color=(30, 100, 180)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _base_graph(media_block: dict) -> dict:
    return {
        "schema": block_graph.SCHEMA_V2,
        "source_content": "excluded",
        "style": {
            "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
            "primary": "#1E3A8A", "accent": "#C2410C", "text": "#0F172A", "muted": "#475569",
        },
        "blocks": [
            {"id": "b01", "kind": "text", "box": [0.04, 0.04, 0.92, 0.12], "props": {"variant": "title"}},
            media_block,
        ],
        "relations": [],
    }


def test_evidence_never_redrawn_as_svg_or_cropped_and_emib_xsem_stays_micrograph():
    # Even if caller tries to label an Intel EMIB X-SEM micrograph as a technical_illustration,
    # visual_media.bind upgrades it back to micrograph (evidence) and blocks AI generation.
    routed = visual_media.route(
        {"subject": "Intel EMIB X-SEM 截面图", "visual": {"role": "technical_illustration"}},
        "diagram",
        1.5,
    )
    assert routed["visual"]["role"] == "micrograph"
    assert routed["allow_ai_generation"] is False
    assert routed["allow_svg_redraw"] is False
    assert routed["decision"] == "source_required"

    # block_graph rejects cover-crop on evidence slots
    bad_bp = _base_graph({
        "id": "m01", "kind": "media", "box": [0.05, 0.2, 0.5, 0.7],
        "props": {"fit": "cover", "visual": {"role": "micrograph"}},
    })
    with pytest.raises(ValueError, match="evidence_requires_contain"):
        block_graph.validate_block_graph(bad_bp)

    # Trial mode emits dashed placeholder, NOT a fake hand-drawn 3D SVG illustration
    ok_bp = _base_graph({
        "id": "m01", "kind": "media", "box": [0.05, 0.2, 0.5, 0.7],
        "props": {"visual": {"role": "micrograph"}},
    })
    compiled = block_compiler.compile_block_graph_html(ok_bp, {}, page_id="p01", trial_mode=True)
    assert 'data-media-placeholder="trial"' in compiled["html"]
    assert "待配原图" in compiled["html"]
    assert "<path" not in compiled["html"]

    # r_free_svg rejects image-style bindings
    svg_bp = _base_graph({
        "id": "s01", "kind": "free_svg", "box": [0.05, 0.2, 0.5, 0.7],
        "props": {"motif": "rings"},
    })
    with pytest.raises(ValueError, match="image_binding_requires_media_block"):
        block_compiler.compile_block_graph_html(
            svg_bp, {"blocks": {"b01": {"title": "T"}, "s01": {"subject": "芯片实拍图"}}}, page_id="p01"
        )


def test_image_provider_http_and_media_jobs_cache_and_sha256_assets_v2(tmp_path, monkeypatch):
    png_b64 = base64.b64encode(_png_bytes()).decode("ascii")
    calls = {"count": 0, "mode": "ok"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            calls["count"] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if calls["mode"] == "group_disabled":
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"Image generation is not enabled for this group"}}')
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"image_base64": png_b64}).encode("utf-8"))

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("TEST_IMG_KEY", "dummy-key")
        cfg = tmp_path / "provider.json"
        cfg.write_text(json.dumps({
            "type": "http",
            "protocol": "json",
            "url": f"http://127.0.0.1:{port}/gen",
            "key_env": "TEST_IMG_KEY",
            "body": {"prompt": "{prompt}", "size": "{size}"},
            "result_path": "image_base64",
            "result_format": "base64",
        }), encoding="utf-8")

        proj = tmp_path / "proj"
        payload = tmp_path / "payload.json"
        payload.write_text(json.dumps({
            "genre": "executive_report",
            "slides": [
                {
                    "page_id": "p01",
                    "media_slots": {
                        "hero": {
                            "slot_id": "p01_hero",
                            "box": [0.05, 0.15, 0.45, 0.70],
                            "visual": {"role": "technical_illustration", "composition": "exploded"},
                            "subject": "封装基板与铜布线三维爆炸结构",
                        },
                        "sem": {
                            "slot_id": "p01_sem",
                            "box": [0.55, 0.15, 0.40, 0.70],
                            "visual": {"role": "micrograph"},
                            "subject": "X-SEM 截面原图",
                            "required": True,
                        },
                    },
                }
            ],
        }), encoding="utf-8")

        # 1st resolve: generates ONLY the illustration slot (1 call); evidence slot stays missing (0 paid calls!)
        r1 = hermes_ppt.cmd_resolve(proj, payload, provider=cfg, max_images=2, no_local_store=True)
        assert calls["count"] == 1
        assert r1["status"] == "missing_asset"
        assert len(r1["auto_bound"]) == 1 and r1["auto_bound"][0]["slot_id"] == "p01_hero"
        assert r1["auto_bound"][0]["origin"] == "generated"
        assert len(r1["missing_assets"]) == 1 and r1["missing_assets"][0]["slot_id"] == "p01_sem"
        assert r1["missing_assets"][0]["allow_ai_generation"] is False

        # Verify generated manifest uses standard SHA-256 memoppt.assets/2 (no byte_snapshot!)
        resolved_doc = json.loads((proj / "payload.resolved.json").read_text(encoding="utf-8"))
        hero = resolved_doc["slides"][0]["media_slots"]["hero"]
        assert len(hero["sha256"]) == 64
        assert "snapshot" not in hero

        # 2nd resolve with same payload reuses cache -> 0 new HTTP calls!
        r2 = hermes_ppt.cmd_resolve(proj, payload, provider=cfg, max_images=2, no_local_store=True)
        assert calls["count"] == 1
        assert r2["metrics"]["generation_jobs"][0]["status"] == "reused"

        # Circuit breaker: 403 group_disabled stops after 1 attempt across multiple illustration slots
        calls["count"] = 0
        calls["mode"] = "group_disabled"
        proj2 = tmp_path / "proj_403"
        payload2 = tmp_path / "payload2.json"
        payload2.write_text(json.dumps({
            "genre": "executive_report",
            "slides": [{
                "page_id": "p01",
                "media_slots": {
                    "a": {"slot_id": "p01_a", "box": [0.05, 0.2, 0.4, 0.6],
                          "visual": {"role": "technical_illustration"}, "subject": "模块A"},
                    "b": {"slot_id": "p01_b", "box": [0.55, 0.2, 0.4, 0.6],
                          "visual": {"role": "technical_illustration"}, "subject": "模块B"},
                },
            }],
        }), encoding="utf-8")
        r3 = hermes_ppt.cmd_resolve(proj2, payload2, provider=cfg, max_images=5, no_local_store=True)
        assert calls["count"] == 1
        assert all(m["reason"] == "image_provider_group_disabled" for m in r3["missing_assets"])
    finally:
        server.shutdown()


def test_image_provider_local_script_and_credit_injection(tmp_path):
    script = tmp_path / "gen.py"
    png_file = tmp_path / "sample.png"
    png_file.write_bytes(_png_bytes((1000, 700), (180, 90, 40)))
    script.write_text(
        "import json, shutil, sys\n"
        "from pathlib import Path\n"
        "job = json.loads(sys.stdin.read())\n"
        f"dst = Path(job['output_dir']) / 'out.png'\n"
        f"shutil.copy2({str(png_file)!r}, dst)\n"
        "print(json.dumps({'path': 'out.png'}))\n",
        encoding="utf-8",
    )
    cfg = tmp_path / "provider.script.json"
    cfg.write_text(json.dumps({
        "type": "script",
        "argv": [sys.executable, str(script)],
        "result_path": "path",
        "result_format": "path",
    }), encoding="utf-8")

    raw = image_provider.generate(cfg, {"prompt": "test", "size": "1024x1024"}, tmp_path / "work")
    assert raw == png_file.read_bytes()

    # data-asset-credit injection populates AI disclosure cleanly
    hdir = tmp_path / "html"
    hdir.mkdir()
    (hdir / "01_slide.html").write_text(
        '<div class="slide">'
        '<img data-asset-slot="p01_hero" style="width:400px;height:300px" />'
        '<p data-asset-credit="p01_hero"></p>'
        '</div>',
        encoding="utf-8",
    )
    inj = html_fact_inject.inject_html_dir(
        hdir, tmp_path / "out",
        resolved_assets={"p01_hero": {"id": "gen_1", "path": str(png_file), "credit": "AI 生成示意图"}},
        strict_assets=True,
    )
    assert inj["status"] == "passed"
    out_html = (tmp_path / "out" / "html" / "01_slide.html").read_text(encoding="utf-8")
    assert "AI 生成示意图" in out_html


def test_compact_preserves_media_when_surrounded_by_many_icons():
    items = [
        {"id": "m1", "kind": "media", "box": [0.5, 0.2, 0.4, 0.6], "members": [1], "frame": "none", "header": "none", "props": {}},
        *[
            {"id": f"ic{i}", "kind": "icon", "box": [0.02 + (i % 6) * 0.06, 0.05 + (i // 6) * 0.08, 0.04, 0.05],
             "members": [i + 2], "frame": "none", "header": "none", "props": {}}
            for i in range(30)
        ],
    ]
    nodes = {1: {"kind": "picture", "picture_index": 1}, **{i + 2: {"kind": "shape"} for i in range(30)}}
    omitted = pptx_to_block_graph._compact(items, nodes)
    assert len(items) <= 24
    assert any(it["kind"] == "media" for it in items)
    assert any(o["id"] == "deferred_icons" for o in omitted)


def test_block_compiler_accepts_semantic_string_size_tokens():
    graph = {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "style": {
            "tone": "light",
            "background": "#F4F7FB",
            "surface": "#FFFFFF",
            "primary": "#1C5BA8",
            "accent": "#A9C6E8",
            "text": "#0F1E33",
            "muted": "#57677B",
            "type_scale": {"title_px": 34, "subtitle_px": 16, "heading_px": 18, "body_px": 14, "label_px": 13, "footer_px": 12},
        },
        "blocks": [
            {"id": "b01", "kind": "text", "box": [0.06, 0.06, 0.30, 0.05], "frame": "none", "accent_role": "primary",
             "props": {"variant": "kicker", "size": "label"}},
            {"id": "b02", "kind": "text", "box": [0.06, 0.12, 0.70, 0.10], "frame": "none", "accent_role": "primary",
             "props": {"variant": "title", "size": "title", "title_weight": "bold"}},
            {"id": "b03", "kind": "text", "box": [0.06, 0.28, 0.80, 0.16], "frame": "hairline", "accent_role": "primary",
             "props": {"variant": "formula", "size": "large"}},
        ],
        "relations": [],
    }
    compiled = block_compiler.compile_block_graph_html(
        graph,
        {
            "b01": {"body": "SECTION"},
            "b02": {"title": "Semantic Size Token Support"},
            "b03": {"formula": "BW = Density × Rate", "caption": "Interconnect scaling"},
        },
        page_id="p01",
    )
    assert "Semantic Size Token Support" in compiled["html"]
    assert "font-size:34px" in compiled["html"]


def test_normalize_host_blueprint_fixes_llm_friction_but_preserves_safety_guards():
    raw = {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "style": {
            "tone": "light",
            "background": "#F3F6FB",
            "surface": "#FFFFFF",
            "primary": "#1C5BA8",
            "accent": "#0D233D",
            "text": "#0F1E33",
            "muted": "#57677B",
            "density": "airy",
            "ladder": ["#111111", "#222222", "#333333", "#444444", "#555555", "#666666", "#777777", "#888888"],
            "type_scale": {"title_px": 72, "body_px": 14},
        },
        "blocks": [
            {"id": "b01", "kind": "text", "box": [0.05, 0.05, 0.60, 0.08], "frame": "none", "accent_role": "ink",
             "props": {"variant": "title", "title_color_role": "text"}},
            {"id": "g01", "kind": "group", "box": [0.05, 0.20, 0.45, 0.50], "frame": "elevated", "accent_role": "primary",
             "props": {"combinator": "row", "cols": 2, "count": 2}},
            {"id": "b02", "kind": "flow", "box": [0.05, 0.74, 0.90, 0.20], "frame": "none", "accent_role": "primary",
             "props": {"direction": "horizontal", "count": 4, "icons": True}},
            {"id": "b03", "kind": "media", "box": [0.55, 0.20, 0.42, 0.50], "frame": "none", "accent_role": "muted",
             "props": {"visual": "wireframe_chip_diagram", "asset_policy": "decorative", "fit": "contain", "focal": "center"}},
        ],
        "relations": [],
    }
    norm, diag = block_graph.normalize_host_blueprint(raw)
    assert diag
    validated = block_graph.validate_block_graph(norm, strict_props=True)
    assert validated["style"]["density"] == "sparse"
    assert len(validated["style"]["ladder"]) == 6
    assert validated["style"]["type_scale"]["title_px"] == 56
    by_id = {b["id"]: b for b in validated["blocks"]}
    assert by_id["g01"]["props"]["combinator"] == "grid"
    assert by_id["b02"]["props"]["direction"] == "row"
    assert "icons" not in by_id["b02"]["props"]
    assert by_id["b03"]["props"]["asset_policy"] == "new_text_free_asset"
    assert by_id["b03"]["props"]["visual"]["role"] == "technical_illustration"
    assert by_id["b03"]["props"]["focal"] == [0.5, 0.5]

    # Safety invariant: explicit reuse_source MUST still be rejected after normalization!
    raw_copy = copy.deepcopy(raw)
    raw_copy["blocks"][3]["props"]["asset_policy"] = "reuse_source"
    norm_copy, _ = block_graph.normalize_host_blueprint(raw_copy)
    with pytest.raises(ValueError, match="media_requires_new_text_free_asset"):
        block_graph.validate_block_graph(norm_copy, strict_props=True)


def test_collect_validation_errors_returns_all_issues_with_allowed_hints():
    bad = {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "style": {
            "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
            "primary": "#1C5BA8", "accent": "#0D233D", "text": "#0F1E33", "muted": "#57677B",
            "ladder": ["#111111"],
        },
        "blocks": [
            {"id": "b01", "kind": "group", "box": [0.05, 0.10, 0.40, 0.40], "frame": "none", "accent_role": "primary",
             "props": {"combinator": "row"}},
            {"id": "b02", "kind": "media", "box": [0.50, 0.10, 0.40, 0.40], "frame": "none", "accent_role": "primary",
             "props": {"asset_policy": "reuse_source"}},
        ],
        "relations": [],
    }
    errs = block_graph.collect_validation_errors(bad)
    assert any("invalid_style_ladder" in e and "2..6" in e for e in errs)
    assert any("invalid_group_combinator" in e and "block=b01" in e and "grid" in e for e in errs)
    assert any("media_requires_new_text_free_asset" in e and "block=b02" in e for e in errs)


def test_block_compiler_handles_bool_icons_horizontal_direction_and_svg_motif():
    graph = {
        "schema": "memoppt.blueprint/2",
        "origin": "image_host_inferred",
        "geometry_basis": "host_estimated",
        "source_content": "excluded",
        "style": {
            "tone": "light", "background": "#F4F7FB", "surface": "#FFFFFF",
            "primary": "#1C5BA8", "accent": "#0D233D", "text": "#0F1E33", "muted": "#57677B",
        },
        "blocks": [
            {"id": "b01", "kind": "flow", "box": [0.05, 0.10, 0.90, 0.25], "frame": "none", "accent_role": "primary",
             "props": {"direction": "horizontal", "count": 3, "icons": True}},
            {"id": "b02", "kind": "free_svg", "box": [0.05, 0.42, 0.15, 0.04], "frame": "none", "accent_role": "primary",
             "props": {"motif": "accent_rule"}},
            {"id": "b03", "kind": "free_svg", "box": [0.30, 0.42, 0.15, 0.15], "frame": "none", "accent_role": "primary",
             "props": {"motif": "nonexistent_custom_art"}},
        ],
        "relations": [],
    }
    compiled = block_compiler.compile_block_graph_html(
        graph,
        {"b01": {"steps": [{"label": "A", "body": "1"}, {"label": "B", "body": "2"}, {"label": "C", "body": "3"}]}},
        page_id="p01",
    )
    assert "unknown_svg_motif:b03" in compiled["fit_warnings"]
    assert "unknown_svg_motif:b02" not in compiled["fit_warnings"]
    assert "<line " in compiled["html"]


