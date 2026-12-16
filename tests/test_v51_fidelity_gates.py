"""Offline reference fidelity checks with synthetic slides and isolated SQLite."""
import json
from pathlib import Path
import sqlite3
import sys

from PIL import Image, ImageDraw
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import block_graph
import image_inspect
import image_learn
import image_store
import topology_lint
import visual_critic


def graph(boxes, color="#6425A4"):
    return {
        "schema": block_graph.SCHEMA_V2, "source_content": "excluded",
        "style": {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
                  "primary": color, "accent": color, "text": "#111111", "muted": "#444444"},
        "blocks": [{"id": f"b{i:02}", "kind": "text", "box": box, "frame": "solid",
                    "props": {"variant": "note"}} for i, box in enumerate(boxes, 1)],
        "relations": [],
    }


def render(path, bp):
    img = Image.new("RGB", (1280, 720), "white")
    draw = ImageDraw.Draw(img)
    for b in bp["blocks"]:
        x, y, w, h = b["box"]
        draw.rectangle((round(x*1280), round(y*720), round((x+w)*1280)-1, round((y+h)*720)-1),
                       fill=bp["style"][b.get("accent_role", "primary")])
    img.save(path)
    return image_inspect.inspect_image(path)


def test_exact_cell_ink_threshold_and_neutral_canvas():
    pixels = np.full((160, 240, 3), 255, dtype=np.uint8)
    pixels[:10, :20] = 232
    pixels[10:20, :20] = 233
    hints = image_inspect._layout(pixels, pixels[-1, -1])
    assert hints["ink_grid"][0][0] == .5
    assert sum(sum(row) for row in hints["ink_grid"]) == .5
    assert hints["accent_color_coverage"] == []
    assert hints["detected_body_columns"] == 0


def test_cross_layout_rejection_and_legacy_regions(tmp_path):
    layouts = [
        graph([[.04+i*.32, .045, .26, .22] for i in range(3)]),
        graph([[.04, .39+i*.08, width, .055] for i, width in enumerate([.92, .62, .45])], "#008577"),
        graph([[.04, .755, .54, .21], [.66, .755, .30, .21]], "#142550"),
    ]
    for i, bp in enumerate(layouts):
        obs = render(tmp_path / f"{i}.png", bp)
        hints = obs["layout_hints"]
        assert len(hints["ink_grid"]) == 8 and all(len(r) == 12 for r in hints["ink_grid"])
        assert hints["accent_color_coverage"][0]["hex"] == bp["style"]["primary"]
        if i == 0:
            assert hints["detected_body_columns"] == 3
            assert hints["accent_color_coverage"][0]["bbox"] == pytest.approx([.04, .045, .90, .22], abs=.003)
        for j, other in enumerate(layouts):
            report = image_inspect.check_blueprint_pixel_support(other, obs)
            if i == j:
                assert report["supported"] and report["reference_alignment_score"] >= .65
                assert report["brand_color_match"] == 1
            else:
                assert not report["supported"] and "low_layout_ink_coverage" in report["blocking_reasons"]
        legacy = {"schema": "memoppt.blueprint/1", "regions": bp["blocks"], "style": bp["style"]}
        del hints["ink_grid"]
        assert image_inspect.check_blueprint_pixel_support(legacy, obs)["supported"]
        assert not image_inspect.check_blueprint_pixel_support(layouts[(i+1) % 3], obs)["supported"]


def test_hallucinated_leaves_and_evidence_warnings(tmp_path):
    bp = graph([[.035+.19*i, .26, .12, .4] for i in range(5)])
    obs = render(tmp_path / "first.png", {**bp, "blocks": bp["blocks"][:1]})
    bp["blocks"].append({"kind": "group", "id": "group", "box": [0, 0, 1, 1]})
    for b in bp["blocks"][:-1]:
        b["parent"] = "group"
    report = image_inspect.check_blueprint_pixel_support(block_graph.validate_block_graph(bp), obs)
    assert report["empty_block_ratio"] == .8
    assert "hallucinated_empty_blocks" in report["blocking_reasons"]
    assert {"zero_relations_on_complex_graph", "header_all_none", "default_confidence_only"} <= set(report["warnings"])


def test_column_and_tone_penalty(tmp_path):
    bp = graph([[.04+.24*i, .22, .19, .44] for i in range(4)])
    obs = render(tmp_path / "columns.png", bp)
    split = graph([[.02, .22, .46, .44], [.52, .22, .46, .44]], "#00AA77")
    match = image_inspect.check_blueprint_pixel_support(split, obs)
    assert match["column_count_delta"] == 2
    assert {"column_count_mismatch", "brand_accent_missing"} <= set(match["warnings"])
    assert not match["supported"]
    assert {"brand_palette_mismatch", "column_structure_mismatch"} <= set(match["blocking_reasons"])
    assert match["reference_alignment_score"] == pytest.approx(.30 + .20 + .25/3 - .15)
    split["style"]["tone"] = "dark"
    assert "tone_and_palette_mismatch" in image_inspect.check_blueprint_pixel_support(split, obs)["blocking_reasons"]


def test_block_siblings_and_spatial_children(tmp_path):
    for i, frame in enumerate(['div data-ppt="shape"', 'svg data-ppt="diagram"']):
        for filled in (False, True):
            child = '<p data-ppt-block-id="child" style="top:340px">Last line</p>' if filled else ""
            html = f"""<style>body,p{{margin:0}}p{{position:absolute;left:70px}}</style>
            <svg data-ppt-texture="dot" width="1200" height="680"></svg>
            <{frame} data-ppt-block-id="b02" data-ppt-block-part="frame"
            style="position:absolute;left:50px;top:80px;width:460px;height:320px;border:1px solid">
            </{frame[:3]}><p data-ppt-block-id="b02" style="top:96px">Tiny</p>{child}"""
            (tmp_path / f"{i}_{int(filled)}.html").write_text(html, encoding="utf-8")
    results = visual_critic.critique_html_dir(tmp_path, max_dead_ratio=1)
    assert len(results["slides"]) == 4
    for slide in results["slides"]:
        assert slide["dom"]["block_frames_checked"] == 1
        assert slide["dom"]["visual_anchor_ratio"] == 0
        if slide["file"].endswith("_0.html"):
            assert [(p["code"], p["block_id"]) for p in slide["problems"]] == [("box_inner_void", "b02")]
        else:
            assert slide["status"] == "passed"


def test_native_chart_frame_and_shadow():
    bp = graph([[.035+.19*i, .26, .15, .4] for i in range(5)])
    bp["blocks"][1].update(kind="chart", props={})
    elements = []
    for b in bp["blocks"]:
        x, y, w, h = b["box"]
        elements.append(dict(kind=b["kind"], block_id=b["id"], block_kind=b["kind"],
                             bbox=dict(x=x*1280, y=y*720, w=w*1280, h=h*720)))
    elements[0].update(kind="shape", block_part="frame", box_style={"shadow": {"blur": 2}},
                       accent_shapes=[dict(kind="shape", role=r, block_part="frame", w=4, h=230)
                                      for r in ("accent_edge", "accent-edge")])
    report = topology_lint.lint_topology({"elements": elements}, bp, strict=True)
    assert report["status"] == "passed" and report["structural_score"] == 1
    assert report["metrics"]["native_chart_count"] == 1
    observed = report["style"]["observed"]
    assert observed["boxed_target"] == observed["shadow_cards"] == observed["native_charts"] == 1
    assert any(w["code"] == "vacuous_relations" for w in report["warnings"])


def test_trial_verification_and_blank_reference(tmp_path):
    bp = graph([[.04+.48*i, .03+.24*j, .44, .20] for i in range(2) for j in range(4)])
    bp["source_ref"] = {"doc_tag": "annual_report", "page_num": 3, "purpose": "reference"}
    bp["style"]["accent"] = "#007877"
    bp["blocks"][0]["accent_role"] = "accent"
    path = tmp_path / "bp.json"
    path.write_text(json.dumps(bp), encoding="utf-8")
    source = tmp_path / "ref.png"
    render(source, bp)
    lib = tmp_path / "preview.sqlite"
    preview = image_learn.learn_image_cmd(lib, source, "technical", blueprint_path=path)
    verified = preview["verification"]
    assert preview["source_ref"] == verified["source_ref"] == bp["source_ref"]
    assert verified["reference_alignment_score"] >= .65
    assert verified["blueprint_trial_passed"] and verified["visual_verified"], verified
    assert verified["brand_color_preserved"] and verified["reference_fidelity"]
    assert all(c["block_frames_checked"] == 8 for c in verified["cases"])
    assert not lib.exists()
    blank = tmp_path / "blank.png"
    Image.new("RGB", (1280, 720), "white").save(blank)
    poor = image_learn.learn_image_cmd(lib, blank, "technical", blueprint_path=path)["verification"]
    assert poor["reference_alignment_score"] < .55 and not poor["reference_fidelity"]
    assert poor["visual_verified"]


def test_hollow_trials_do_not_claim_visual_or_reference_success(tmp_path, monkeypatch):
    bp = graph([[.04, .14, .44, .67], [.52, .14, .44, .67]])
    bp["style"]["accent"] = "#007877"
    original = image_learn.block_compiler.synthetic_block_trial_cases

    def cases(blueprint):
        trials = original(blueprint)
        for trial in trials:
            trial["shrunk_blocks"] = ["b01"]
        return trials

    monkeypatch.setattr(image_learn.block_compiler, "synthetic_block_trial_cases", cases)
    support = image_inspect.check_blueprint_pixel_support(bp, render(tmp_path / "trial.png", bp))
    report = image_learn._verify_blueprint_trials(block_graph.validate_block_graph(bp), pixel_support=support)
    assert report["blueprint_trial_passed"]
    assert not report["visual_verified"] and not report["reference_fidelity"]
    assert all("box_inner_void" in case["visual_problems"] for case in report["cases"])
    assert not report["brand_color_preserved"] and "brand_color_dropped" in report["warnings"]
    assert report["trial_shrunk_blocks"] == 3


def test_brand_variants_and_provenance_roundtrip(tmp_path):
    bp = graph([[.1, .1, .3, .3], [.5, .1, .3, .3]])
    assert image_learn._brand_preserved(bp, '<p style="color:#502080">sample</p>')
    assert not image_learn._brand_preserved(bp, '<p style="color:#000000">#6425A4</p>')
    ref = {"doc_tag": "annual_report", "page_num": 3, "purpose": "reference"}
    bp["source_ref"] = ref
    lib = tmp_path / "library.sqlite"
    ver = dict(blueprint_trial_passed=True, visual_verified=True, reference_fidelity=True,
               reference_alignment_score=.89, brand_color_preserved=False, trial_shrunk_blocks=2)
    saved = image_store.save_archetype(lib, genre="technical", blueprint=bp, verification=ver, source_digest="test")
    with sqlite3.connect(lib) as db:
        details = json.loads(db.execute("SELECT details_json FROM image_verifications").fetchone()[0])
    for result in (details, saved["verification"], image_store.read_archetypes(lib)[0]["verification"],
                   image_store.get_archetype(lib, saved["archetype_id"])["verification"]):
        assert result["source_ref"] == ref and ver.items() <= result.items()
    for value in ("../private.png", "https://example.com", "slide content"):
        with pytest.raises(ValueError, match="invalid_source_ref"):
            image_store.clean_source_ref({**ref, "doc_tag": value})
