"""Reuse approved pieces, including a photo supplied by a different agent."""

import hashlib
import json
import sys
from pathlib import Path

from pptx import Presentation
from pptx.util import Pt
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
ARCH = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
MEDIA = ROOT / "samples/showcase_svg/renders"
NEW = MEDIA / "soc_floorplan.png"
OLD = MEDIA / "architecture_blueprint.png"


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
    return path


def load(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def specimen(path):
    deck = Presentation()
    deck.slide_width, deck.slide_height = 1280 * 9525, 720 * 9525
    page = deck.slides.add_slide(deck.slide_layouts[6])
    page.shapes.add_picture(str(OLD), 60 * 9525, 150 * 9525, 640 * 9525, 360 * 9525)
    for y, pt, content in [(522, 13, "图 1 旧样本示意图"), (552, 10, "来源：某公司产品清单")]:
        box = page.shapes.add_textbox(60 * 9525, y * 9525, 640 * 9525, 24 * 9525)
        box.text = content
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(pt)
    deck.save(str(path))
    return path


@pytest.fixture
def prepared(commands, tmp_path):
    other = specimen(tmp_path / "source.pptx")
    for source, page, genre in [(ARCH, 2, "bp"), (other, 1, "technical")]:
        result = commands(
            "learn",
            source,
            "--scope",
            "modules",
            "--sha256",
            sha(source),
            "--confirmed",
            "--pages",
            page,
            "--genre",
            genre,
        )
        assert result["modules"]["added"]
    p = tmp_path / "work"
    commands(
        "prepare",
        "--project",
        p,
        "--genre",
        "executive_report",
        "--mix-genres",
        "--theme",
        "executive_dark",
    )
    facts = dump(p / "facts.json", {f"F{i}": {"value": i + 41, "unit": "%"} for i in range(1, 4)})
    items = [{"fact": f"F{i}", "label": label, "note": "同批次样本"} for i, label in enumerate("甲乙丙", 1)]
    bindings = dump(
        p / "bindings.json",
        {
            "page_id": "p03",
            "intent": "metrics",
            "title": "A < B & C",
            "modules": [
                {"kind": "metrics", "items": items, "axis": "row"},
                {
                    "kind": "figure",
                    "caption": "新样本布局",
                    "credit": "项目组提供",
                    "asset_id": "chip",
                    "entity_id": "chipA",
                    "aside": {"heading": "抽样结果", "body": "三组均按同一周统计。"},
                },
                {"kind": "takeaway", "text": "下一步复核异常样本。"},
            ],
        },
    )
    return p, bindings, facts


def test_two_sources_one_theme_and_private_receipt(prepared, commands, tmp_path):
    p, bindings, facts = prepared
    args = ["compose", "--project", p, "--bindings", bindings, "--facts", facts]
    result = commands(*args)
    assert result["layout_id"].startswith("mix_")
    assert result["image_request"]["page_id"] == "p03"
    assert result["image_request"]["aspect"] == pytest.approx(16 / 9, abs=0.001)
    assert result["image_request"]["entity_id"] == "chipA"
    modules = result["modules"]
    assert [m["kind"] for m in modules] == ["metrics", "figure", "takeaway"]
    assert all(m["objects"] and m["why"] for m in modules)
    assert modules[0]["rules"]["value_pt"] == 21
    number_name = next(s for s in modules[0]["objects"] if s.endswith("_value0"))
    trace = load(result["receipt"])["modules"]
    measured = trace[0]["rendered"][number_name]
    assert measured["points"] == [28, 13] and measured["box_px"][2] > 150
    assert "text" not in measured and measured["align"] == "left"
    assert (
        trace[1]["rendered"][next(n for n in modules[1]["objects"] if n.endswith("_image"))]["kind"]
        == "picture"
    )
    assert {m["sources"][0]["sha256"] for m in modules} == {sha(ARCH), sha(tmp_path / "source.pptx")}
    raw = Path(result["html"]).read_text(encoding="utf8")
    assert "A &lt; B &amp; C" in raw and "旧样本" not in raw and "NEBULA" not in raw
    assert load(p / "prepare.json")["theme"]["bg"] in raw and raw.count('data-fact="F') == 3
    assert "object-position:0% 100%" in raw
    import re

    body_height = float(re.search(r'aside_body" style="[^"]*?height:([0-9.]+)px', raw)[1])
    assert 22 < body_height < 32
    assert "新样本布局".encode() not in (tmp_path / "user-a/layouts.sqlite").read_bytes()
    assert "page_exists" in str(commands(*args, code=2))
    f = load(facts)
    f["F1"]["value"] = 0
    dump(facts, f)
    from personal_library import check_fills

    with pytest.raises(ValueError, match="facts_changed"):
        check_fills(p, p / "html", {"p03": {}}, facts)


def test_overflow_bad_facts_unknown_keys_and_retirement_leave_no_page(prepared, commands):
    p, bindings, facts = prepared
    args = ["compose", "--project", p, "--bindings", bindings, "--facts", facts]
    data = load(bindings)
    for patch, reason in [
        ({"title": "太长" * 180}, "overflow"),
        ({"page_id": "../x"}, "page_id"),
        ({"extra": 3}, "invalid"),
        ({"modules": data["modules"][:1] * 2}, "repeated"),
    ]:
        dump(bindings, {**data, **patch})
        assert reason in str(commands(*args, code=2))
    data["modules"][0]["items"][0]["fact"] = "F9"
    dump(bindings, data)
    assert "unknown_fact" in str(commands(*args, code=2))
    key = next(
        x["pattern_id"] for x in load(p / "prepare.json")["personal_patterns"] if x["kind"] == "metrics"
    )
    commands("patterns", "--retire", key, "--confirmed")
    assert "no_compatible" in str(commands(*args, code=2))
    assert not (p / "html/p03.html").exists() and not (p / "layout_fills/p03.json").exists()


def test_supplied_image_is_pinned_to_slot_and_bytes(prepared, commands):
    p, bindings, facts = prepared
    commands("compose", "--project", p, "--bindings", bindings, "--facts", facts)
    spec = {
        "page_id": "p03",
        "asset_id": "chip",
        "entity_id": "chipA",
        "path": str(NEW),
        "sha256": sha(NEW),
        "license": "internal",
    }
    payload = dump(
        p / "payload.json",
        {
            "genre": "executive_report",
            "slides": [
                {"page_id": "p03", "intent": "metrics", "media": {"entity_id": "chipA", "asset_id": "chip"}}
            ],
        },
    )
    supplied = p / "assets-input.json"
    args = ["resolve", "--project", p, "--payload", payload, "--supplied", supplied]
    for changed in [
        {"entity_id": "wrong"},
        {"page_id": "p04"},
        {"asset_id": "different"},
        {"path": str(OLD)},
        {"license": ""},
    ]:
        dump(supplied, {"schema": "memoppt.assets/1", "assets": [{**spec, **changed}]})
        commands(*args, code=2)
    assert not (p / "payload.resolved.json").exists()
    dump(supplied, {"schema": "memoppt.assets/1", "assets": [spec]})
    result = commands(*args)
    media = load(result["resolved_payload"])["slides"][0]["media"]
    assert media["sha256"] == sha(NEW) and media["asset_id"] == "chip"
    from personal_library import check_fills

    asset = {"id": "chip", "path": str(NEW), "entity_id": "chipA", "sha256": sha(NEW)}
    assert "p03.html" in check_fills(p, p / "html", {"p03": asset}, facts)
    preview = commands("preview", "--project", p, "--facts", facts, "--payload", result["resolved_payload"])
    assert preview["slides"] == 1 and preview["assets_bound"] == 1 and preview["facts_injected"] == 3
    assert preview["visual_verified"] is False
    preview_html = Path(preview["html"]).read_text(encoding="utf8")
    assert "data:image/png;base64," in preview_html and "新样本布局" in preview_html
    assert "42" in preview_html and "file:///" not in preview_html and "sandbox" in preview_html
    assert "旧样本" not in preview_html and str(NEW) not in preview_html
    for change in ({"id": "unknown"}, {"sha256": sha(OLD), "path": str(OLD)}, {"entity_id": "other"}):
        with pytest.raises(ValueError, match="image"):
            check_fills(p, p / "html", {"p03": {**asset, **change}}, facts)
    target = p / "html/p03.html"
    target.write_bytes(target.read_bytes() + b" ")
    assert check_fills(p, p / "html", {"p03": asset}, facts) == {}
    commands(
        "preview",
        "--project",
        p,
        "--facts",
        facts,
        "--payload",
        result["resolved_payload"],
        "--force-overwrite",
        code=2,
    )


def test_native_contained_image_stays_pinned_to_caption():
    from scene_to_pptx import _emit_image, _px_to_emu

    pr = Presentation()
    slide = pr.slides.add_slide(pr.slide_layouts[6])
    _emit_image(
        slide,
        dict(
            id="pic",
            image_path=NEW.name,
            natural_width=1488,
            natural_height=1024,
            object_fit="contain",
            object_position="0% 100%",
            bbox={"x": 30, "y": 240, "w": 620, "h": 180},
        ),
        MEDIA,
    )
    pic = slide.shapes[0]
    assert pic.left == _px_to_emu(30)
    assert abs(pic.top + pic.height - _px_to_emu(420)) <= 1


def test_export_metadata_follows_the_kit_instead_of_the_source_template(tmp_path):
    from _ooxml import KIT_VERSION
    from scene_to_pptx import build_pptx

    scene = dump(tmp_path / "scene.json", {"slides": []})
    native = tmp_path / "export.pptx"
    build_pptx(scene, native)
    props = Presentation(native).core_properties
    assert props.author == props.last_modified_by == f"MemoPPT {KIT_VERSION}"
    assert props.created == props.modified and props.created.year != 2013


def test_candidate_limit_does_not_starve_the_first_module(monkeypatch):
    import composition

    # Each type has eight alternatives. A nested 8x8x8 traversal with a limit
    # of 64 misses every possible fallback to a different first column.
    options = []
    for kind in ("metrics", "figure", "takeaway"):
        for index in range(8):
            options.append(
                dict(
                    kind=kind,
                    pattern_id=kind + str(index),
                    rules=dict(count=1, axis="row", note_pt=0)
                    if kind == "metrics"
                    else dict(credit_pt=0)
                    if kind == "figure"
                    else {},
                )
            )
    monkeypatch.setattr(composition, "read_patterns", lambda *args: options)
    modules = [dict(kind="metrics", items=[{}]), dict(kind="figure"), dict(kind="takeaway")]
    choices = list(composition._candidates(dict(personal_patterns=options, genre="bp"), modules, None))
    assert len(choices) == 64
    assert all(len({combo[i]["pattern_id"] for combo in choices[:4]}) > 1 for i in range(3))
