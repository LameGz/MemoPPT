"""Exercise the separate visual channel, including native scene extraction."""
from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys

import pytest
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from adaptive_render import derive_theme_and_safe_area
from composition import compose_slide
from deck_lint import lint_scene
from design_patterns import definition
from element_inventory import inventory_pptx
from html_to_scene import extract_deck
from pattern_feedback import verified_parts
from pattern_render import assemble
from pattern_store import initialize, put
from style_dna import (aggregate_style_dna, contrast, extract_deck_style_dna, extract_slide_dna,
                       resolve_style_dna, validate_style_dna)
from style_dna_store import (catalog_style_dnas, get_style_dna, preview_style_dna, read_style_dnas,
                             save_style_dna)
from template_fill import compile_layout, fit_contents, measurement_page

SAMPLES = ROOT / "samples/v35_showcase"
COMPLEX = SAMPLES / "html_primary/html_primary_3slides_b2.pptx"
LIGHT, DARK, WARM = [SAMPLES / f"templates/corp_{name}.pptx"
                     for name in ("slate_light", "midnight_dark", "warm_consulting")]


@pytest.mark.parametrize("path,tone,canvas,mark,thickness", [
    (LIGHT, "light", "#F8FAFC", "top_band", 6),
    (DARK, "dark", "#0B1120", "left_stripe", 10),
    (WARM, "light", "#FAF8F5", "top_band", 8),
])
def test_master_only_templates(path, tone, canvas, mark, thickness):
    dna = extract_deck_style_dna(path)
    assert dna["schema"] == "memoppt.style-dna/1" and dna["origin"] == "ooxml_measured"
    assert dna["status"] == "partial" and dna["support_pages"] == 0
    assert dna["tone"] == tone and dna["palette"]["canvas"] == canvas
    assert dna["evidence"]["palette.canvas"]["source"] == "measured"
    assert dna["evidence"]["panel.mode"]["source"] == "unknown"
    marks = {c["kind"]: c for c in dna["chrome"]}
    assert marks[mark]["line_px"] == thickness and "footer_rule" in marks
    assert validate_style_dna(dna) == dna


def _rect(parent, box, rgb):
    shape = parent.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(v*9525 for v in box))
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(rgb)
    shape.line.fill.background()
    return shape


def _sample(mode="flat", complex_text=False, hidden=False):
    p = Presentation()
    p.slide_width, p.slide_height = 1280*9525, 720*9525
    layout = p.slide_layouts[6]
    s = p.slides.add_slide(layout)
    s.notes_slide.notes_text_frame.text = "TOP_SECRET_NOTES"
    _rect(s, (52, 112, 520, 2), "A61111")
    if mode == "divider":
        _rect(s, (639, 178, 2, 390), "456789")
    if mode in ("filled", "outlined", "elevated"):
        panel = _rect(s, (60, 165, 490, 300), "F1F5F9")
        if mode == "elevated":
            effects = OxmlElement("a:effectLst")
            effects.append(OxmlElement("a:outerShdw"))
            panel._element.spPr.append(effects)
        if mode == "outlined":
            panel.line.color.rgb = RGBColor.from_string("334455")
            panel.line.width = Pt(1.5)
    for x, y, pt in [(62, 50, 31), (80, 201, 15), (680, 201, 15)]:
        t = s.shapes.add_textbox(x*9525, y*9525, 430*9525, 50*9525)
        t.name = "TOP_SECRET_NAME"
        for _ in range(13 if complex_text else 1):
            run = t.text_frame.paragraphs[0].add_run()
            run.text = "TOP_SECRET_BODY"
            run.font.name = "TOP_SECRET_FONT"
            run.font.size = Pt(pt)
            run.font.bold = pt > 20
    # Add non-placeholder decorations to real master/layout shape trees.
    for owner, box, hide, text in [
        (p.slide_master, (0, 0, 1280, 6), False, ""),
        (layout, (50, 675, 1180, 2), False, ""),
        (layout, (0, 0, 10, 720), True, ""),
        (layout, (0, 0, 8, 720), False, "TOP_SECRET_LAYOUT"),
    ]:
        shape = _rect(s, box, "2288BB")
        if hide:
            shape._element.nvSpPr.cNvPr.set("hidden", "1")
        if text:
            shape.text = text
        owner._element.cSld.spTree.append(shape._element)
    if hidden:
        s._element.set("showMasterSp", "0")
    out = BytesIO()
    p.save(out)
    return out.getvalue()


@pytest.mark.parametrize("mode", ["flat", "divider", "filled", "outlined", "elevated"])
def test_panel_detection_and_isolated_chrome(mode):
    data = _sample(mode)
    deck = inventory_pptx(BytesIO(data))
    s = deck["slides"][0]
    assert {c["kind"] for c in s["chrome_candidates"]} == {"top_band", "footer_rule"}
    disabled = inventory_pptx(BytesIO(_sample(mode, hidden=True)))["slides"][0]
    assert disabled["chrome_candidates"] == [] and s["nodes"] == disabled["nodes"]
    original = deepcopy(s)
    dna = extract_slide_dna(s, deck["canvas"])
    assert s == original and dna["panel"]["mode"] == mode
    assert dna["type_scale"]["title"]["pt"] == 31 and dna["type_scale"]["body"]["pt"] == 15
    assert {c["kind"] for c in dna["chrome"]} == {"top_band", "title_underline", "footer_rule"}
    assert dna["evidence"]["type_scale.kpi.pt"]["source"] == "unknown"
    if mode == "outlined":
        assert dna["panel"]["border_px"] == 2
    if mode == "elevated":
        assert dna["panel"]["shadow"] == "soft"
    assert aggregate_style_dna([dna, dna])["evidence"]["panel.mode"]["support_pages"] == 2
    assert "TOP_SECRET" not in json.dumps([s["chrome_candidates"], dna])


@pytest.mark.parametrize("reason,page", [("complex_geometry", 1), ("complex_media", 2), ("complex_text", 1)])
def test_layout_rejection_does_not_gate_style(reason, page):
    data = _sample(complex_text=True) if reason == "complex_text" else COMPLEX.read_bytes()
    deck = inventory_pptx(BytesIO(data), [page])
    with pytest.raises(ValueError, match=reason):
        compile_layout(deck["slides"][0], deck["canvas"])
    dna = extract_deck_style_dna(data, [page])
    assert dna["status"] in ("ok", "partial") and dna["support_pages"] == 1
    assert dna["evidence"]["type_scale.title.pt"]["source"] == "measured"
    assert "TOP_SECRET" not in json.dumps(dna)
    with pytest.raises(ValueError):
        extract_deck_style_dna(data, [])


def test_recursive_allowlist_and_contrast():
    dna = extract_deck_style_dna(LIGHT)
    for keys, value in [
        (("notes",), "secret"), (("palette", "text"), "url(https://bad)"),
        (("panel", "mode"), "<svg/>"), (("type_scale", "body", "pt"), True),
        (("type_scale", "body", "font"), "private"), (("space", "gutter_px"), float("nan")),
        (("chrome", 0, "color"), "source.pptx"), (("chrome", 0, "box", 1), "C:/private"),
        (("evidence", "chrome", "confidence"), "<html>"), (("evidence", "raw"), {}),
        (("support_pages",), 1.5), (("panel", "padding_px"), {"sales": 180}),
    ]:
        bad = deepcopy(dna)
        target = bad
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
        with pytest.raises(ValueError, match="invalid_style_dna"):
            validate_style_dna(bad)
    dna["panel"]["mode"] = "filled"
    dna["palette"].update(canvas="#FFFFFF", surface="#121212", primary="#FFFFFF", text="#111111")
    tokens = resolve_style_dna(dna, {"font_major": "private;url()"})
    assert tokens["font_major"] == "Microsoft YaHei"
    assert contrast(tokens["title_color"], "#FFFFFF") >= 4.5
    assert contrast(tokens["palette"]["text"], "#121212") >= 4.5


def test_preview_approval_idempotency_and_retirement(tmp_path):
    library = tmp_path / "layouts.sqlite"
    source = tmp_path / "TOP_SECRET_FILE.pptx"
    source.write_bytes(_sample())
    preview = preview_style_dna(library, source)
    assert not library.exists() and not read_style_dnas(library)
    assert "TOP_SECRET" not in json.dumps(preview) and str(tmp_path) not in json.dumps(preview)
    assert preview["support_pages"] == 1
    args = dict(library=library, genre=preview["genre"], dna=preview["dna"], confirmed=True,
                source_digest=preview["source_digest"], sha256_digest=preview["proposal_sha256"])
    for patch in (dict(confirmed=False), dict(confirmed=1), dict(genre="bp"),
                  dict(sha256_digest="bad", proposal_sha256="bad"), dict(source_digest="0"*64),
                  dict(dna={**preview["dna"], "tone": "dark"})):
        with pytest.raises(ValueError):
            save_style_dna(**{**args, **patch})
    assert not library.exists()
    with closing(sqlite3.connect(library)) as con:
        con.execute("CREATE TABLE personal_layouts(untouched TEXT)")
    original = library.read_bytes()
    assert not catalog_style_dnas(library)["styles"]
    assert preview_style_dna(library, source) == preview and original == library.read_bytes()
    added = save_style_dna(**args)
    key = added["style_id"]
    assert added["added"] and not save_style_dna(**args)["added"]
    assert get_style_dna(library, key)["dna"] == preview["dna"]
    assert not read_style_dnas(library, "technical")
    for action in ("retire", "restore"):
        with pytest.raises(ValueError):
            catalog_style_dnas(library, **{action: key})
        catalog_style_dnas(library, confirmed=True, **{action: key})
        if action == "retire":
            assert not save_style_dna(**args)["active"]
            assert not read_style_dnas(library)
            with pytest.raises(ValueError):
                get_style_dna(library, key)
            assert not get_style_dna(library, key, include_inactive=True)["active"]
    assert len(read_style_dnas(library)) == 1
    with closing(sqlite3.connect(library)) as con:
        assert {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {
            "personal_layouts", "pptx_style_dna", "pptx_style_origins", "pptx_style_outcomes"}
        assert con.execute("SELECT count(*) FROM pptx_style_origins").fetchone()[0] == 1
        assert con.execute("PRAGMA table_info(personal_layouts)").fetchone()[1] == "untouched"
    assert b"TOP_SECRET" not in library.read_bytes()


def test_real_compose_scene_lint_and_feedback(tmp_path):
    pattern = definition("comparison", dict(count=2, heading_pt=22, body_pt=16, gap=12,
                                            gutter=36, align="left"))
    db = tmp_path / "layouts.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        initialize(con)
        put(con, pattern, "example", 1, "technical", "pptx")
    theme, safe = derive_theme_and_safe_area()
    prep = dict(genre="technical", personal_patterns=[pattern], theme=theme, safe_area_px=safe)
    (tmp_path / "prepare.json").write_text(json.dumps(prep), encoding="utf-8")
    bindings = tmp_path / "bindings.json"
    items = [dict(heading="第一阶段", body="核对计划"), dict(heading="第二阶段", body="复核结果")]
    request = dict(title="本期安排", intent="summary", modules=[dict(kind="comparison", items=items)])
    receipts = []
    for i, (mode, source) in enumerate([("flat", LIGHT), ("divider", DARK), ("outlined", WARM),
                                        ("filled", DARK), ("elevated", LIGHT)], 1):
        dna = extract_deck_style_dna(source)
        dna["panel"].update(mode=mode, radius_px=13, border_px=2)
        if mode == "outlined":
            dna["chrome"].append(dict(kind="title_underline", color="#AA4433",
                                      box=[.05, .19, .3, .004], line_px=3))
            dna["space"].update(header_ratio=.28, footer_ratio=.14, gutter_px=64)
            dna["type_scale"]["body"]["pt"] = 14
        if mode == "filled":
            dna["palette"].update(surface="#FFFFFF", text="#F1F1F1", muted="#F2F2F2")
        bindings.write_text(json.dumps(dict(request, page_id=f"p{i:02d}")), encoding="utf-8")
        receipt = compose_slide(tmp_path, bindings, db, style_dna=dna)
        receipts.append((receipt, dna))
        html = Path(receipt["html"]).read_text(encoding="utf-8")
        assert dna["palette"]["canvas"] in html
        assert ("dna_panel_" in html) == (mode not in ("flat", "divider"))
        assert ("dna_comparison_sep1" in html) == (mode == "divider")
        assert ("box-shadow:" in html) == (mode == "elevated")
        assert ("border:2px solid" in html) == (mode == "outlined")
        assert all("dna_"+c["kind"] in html for c in dna["chrome"])
    out = tmp_path / "scene"
    result = extract_deck(tmp_path / "html", out, scale=1)
    assert result["status"] == "passed", result
    report = lint_scene(out / "scene.json")
    assert not report["problems"] and not report["warnings"], report
    assert report["metrics"]["text_boxes_checked"] == 25
    scene = json.loads((out / "scene.json").read_text(encoding="utf-8"))
    assert len(scene["slides"]) == 5
    for slide, (receipt, dna) in zip(scene["slides"], receipts):
        mode = dna["panel"]["mode"]
        elements = slide["elements"]
        stem = f's{slide["page"]:02d}/'
        panels = [e for e in elements if e["id"].startswith(stem+"dna_panel_")]
        assert len(panels) == (0 if mode in ("flat", "divider") else 2)
        for el in panels:
            paint = el["box_style"]
            assert paint["radius_px"] == 13
            assert bool(paint["shadow"]) == (mode == "elevated")
            if mode == "outlined":
                assert paint["border"]["width_px"] == 2
        for el in elements:
            if el["kind"] == "text":
                bg = dna["palette"]["canvas"]
                if panels and el["role"] != "title" and panels[0]["box_style"]["fill"]:
                    bg = panels[0]["box_style"]["fill"]["hex"]
                assert contrast(el["text_style"]["color"], bg) >= 4.5
            else:
                assert el["id"].startswith(stem+"dna_")
        row = dict(template_id=receipt["layout_id"], modules=receipt["modules"], page_num=slide["page"])
        native = dict(page=slide["page"], nodes=[dict(name=e["id"]) for e in elements])
        assert verified_parts(row, native) == receipt["modules"]
        if mode == "outlined":
            bodies = [e for e in elements if e["id"].endswith(("body0", "body1"))]
            assert all(e["text_style"]["font_size_px"]*.75 == pytest.approx(14, abs=.05) for e in bodies)
            first, second = [e["bbox"] for e in panels]
            assert second["x"]-first["x"]-first["w"] == pytest.approx(64, abs=.1)
            assert first["y"] >= .28*720 and first["y"]+first["h"] <= .86*720+.1


def test_none_preserves_legacy_and_styled_metrics_are_flat():
    pattern = definition("metrics", dict(count=2, axis="row", label_position="above", label_pt=12,
                                         value_pt=31, unit_pt=12, note_pt=10, gap=8, gutter=40, align="left"))
    item = dict(fact="F", label="当前值", note="当期口径")
    request = dict(title="进展", intent="metrics", modules=[dict(kind="metrics", items=[item, item])])
    args = (*derive_theme_and_safe_area(), request, [pattern], {"F": {"value": 32, "unit": "%"}}, "t")
    legacy = assemble(*args)
    assert legacy == assemble(*args, style_dna=None)
    assert any(n["id"].endswith("_band") for n in legacy[0]["nodes"])
    layout, _, parts = assemble(*args, style_dna=extract_deck_style_dna(LIGHT))
    assert all(n["id"].startswith("dna_") for n in layout["nodes"] if n["kind"] == "shape")
    assert len(parts[0]["objects"]) == 6 and all(v != "decoration" for v in parts[0]["objects"].values())


def test_mixed_modules_fit_and_missing_evidence_cannot_be_saved(tmp_path):
    empty = aggregate_style_dna([])
    assert empty["status"] == "insufficient_evidence"
    assert all(e["source"] == "unknown" for e in empty["evidence"].values())
    p = Presentation()
    p.slides.add_slide(p.slide_layouts[6])
    stream = BytesIO()
    p.save(stream)
    library = tmp_path / "empty.sqlite"
    preview = preview_style_dna(library, stream.getvalue())
    with pytest.raises(ValueError, match="insufficient_evidence"):
        save_style_dna(library, preview["dna"], genre="general", source_digest=preview["source_digest"],
                       confirmed=True, sha256_digest=preview["proposal_sha256"])
    assert not library.exists()
    patterns = [
        definition("metrics", dict(count=3, axis="row", label_position="below", label_pt=12,
                                   value_pt=31, unit_pt=12, note_pt=10, gap=8, gutter=40, align="left")),
        definition("figure", dict(aspect=1.6, caption_pt=13, caption_gap=8, credit_pt=10,
                                  credit_gap=5, align="left")),
        definition("takeaway", dict(accent="left", text_pt=17, height=60, inset=28)),
    ]
    request = dict(title="本期进展", intent="metrics", page_id="p1", modules=[
        dict(kind="metrics", items=[dict(fact="F", label="进度", note="本期")] * 3),
        dict(kind="figure", caption="结果", credit="项目组", aside=dict(heading="复核", body="按期完成。")),
        dict(kind="takeaway", text="下期复查"),
    ])
    facts = {"F": {"value": 20, "unit": "%"}}
    with measurement_page() as page:
        for mode in ("flat", "divider", "outlined", "filled", "elevated"):
            dna = extract_deck_style_dna(DARK)
            dna["panel"]["mode"] = mode
            layout, fields, parts = assemble(*derive_theme_and_safe_area(), request, patterns, facts, "t", dna)
            assert all(name.startswith("mp_") for part in parts for name in part["objects"])
            fit_contents(page, layout, "trial", "p1", fields, facts, (0, 0))
