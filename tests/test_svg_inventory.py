import ast
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from svg_inventory import inspect_html_svgs, inspect_svg


def _architecture_html():
    sample = ROOT / "samples/v35_showcase/run_v35_html_primary_demo.py"
    tree = ast.parse(sample.read_text(encoding="utf-8"))
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", None) == "SLIDE_02_BP_HYBRID_HTML")


def test_real_hermes_architecture_includes_resources_without_counting_arrowheads_as_lines():
    report, = inspect_html_svgs(_architecture_html())
    assert report["root"]["viewBox"] == "0 0 690 446"
    assert report["counts"] == {"rect": 6, "line": 3, "path": 2}
    assert report["defs_counts"]["path"] == report["marker_count"] == 2
    assert report["connector_count"] == 5
    assert report["primitive_count"] == 11
    assert set(report["definitions"]) == {"cyanArr", "mintArr"}
    assert len(report["references"]) == 5 and all(r["resolved"] for r in report["references"])
    assert report["nodes"][-1]["markers"]["marker-end"] == "mintArr"
    assert report["nodes"][-1]["geometry"]["x2"] == "374"
    assert report["nodes"][1]["attrs"]["refX"] == "8"
    assert not report["risks"]


def test_diagram_lane_keeps_inline_wrapped_and_multiple_svg_subtrees():
    pw = pytest.importorskip("playwright.sync_api")
    from html_to_scene import _EXTRACT_JS

    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(timeout=15000)
        try:
            page = browser.new_page(offline=True)

            def diagrams(source):
                page.set_content(source)
                return [e for e in page.evaluate(_EXTRACT_JS)["elements"] if e["kind"] == "diagram"]

            arch, = diagrams(_architecture_html())
            assert arch["id"] == "arch-connectors"
            assert arch["diagram_texts"] == []
            assert arch["svg_markups"] == [arch["svg_markup"]]
            saved = inspect_svg(arch["svg_markup"])
            assert saved["root"]["viewBox"] == "0 0 690 446"
            assert saved["counts"]["rect"] == 6
            assert saved["connector_count"] == 5 and saved["marker_count"] == 2

            direct, grouped, none = diagrams("""
              <main data-ppt-slide="1">
                <svg width="100" height="80"><text>direct</text></svg>
                <div data-ppt="diagram">
                  <svg id="a"><svg><text>inner</text></svg></svg>
                  <div><svg id="b"><text>second</text></svg></div>
                </div>
                <div data-ppt="diagram">HTML only</div>
              </main>""")
            assert direct["svg_markup"] == direct["svg_markups"][0]
            assert direct["diagram_texts"] == ["direct"]
            assert grouped["svg_markup"] == grouped["svg_markups"][0]
            assert [inspect_svg(x)["root"]["id"] for x in grouped["svg_markups"]] == ["a", "b"]
            assert {"inner", "second"} <= set(grouped["diagram_texts"])
            assert none["svg_markup"] is None and not none["svg_markups"]
        finally:
            browser.close()


def test_nested_geometry_text_styles_and_resource_links():
    source = """<svg width="100%" viewBox="0 0 100 30" font-family="黑体" fill="blue">
      <title>产品示意图</title>
      <defs><linearGradient id="paint" gradientUnits="userSpaceOnUse">
        <stop offset="0%" style="stop-color: red"/></linearGradient>
        <clipPath id="c"><rect width="30" height="30"/></clipPath></defs>
      <g id="group" transform="translate(10 20) scale(2)" font-size="12">
        <rect x="2" style="fill:url('#paint'); clip-path:url(#c)" transform="rotate(90 1 2)"/>
        <text x="3" font-size="10" style="font-size:14px">节点<tspan> A</tspan></text>
      </g>
    </svg>"""
    report = inspect_svg(source.encode())
    assert report["title"] == "产品示意图"
    assert report["root"]["width"] == "100%"
    assert report["counts"]["rect"] == report["defs_counts"]["rect"] == 1
    assert report["definitions"]["paint"]["kind"] == "linearGradient"
    assert report["definitions"]["c"]["kind"] == "clipPath"
    assert {r["target"] for r in report["references"]} == {"paint", "c"}
    group, rect, text, span = report["nodes"][-4:]
    assert group["id"] == "group" and rect["parent"] == group["order"]
    assert rect["matrix"] == pytest.approx([0, 2, -2, 0, 16, 22])
    assert rect["geometry"]["x"] == "2"
    assert span["depth"] == 3 and span["parent"] == text["order"]
    assert text["text"] == "节点 A"
    assert span["style"]["font-size"] == "14px" and span["style"]["font-family"] == "黑体"
    assert span["style"]["fill"] == "blue"
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_mixed_html_handles_inline_nested_and_multiple_svg():
    html = """<html><head><script>const a = '<svg id="inert"/>';</script></head>
      <body><!-- <svg/> --><div title="t">
        <svg viewBox="0 0 8 8"><title>甲</title><svg><circle r="1"/></svg></svg></div>
        <svg width="10" height="12"/>
        <textarea><svg/></textarea>
      </body></html>"""
    a, b = inspect_html_svgs(html.encode())
    assert a["root"]["attrs"]["viewBox"] == "0 0 8 8"
    assert a["counts"]["svg"] == a["counts"]["circle"] == 1
    assert a["title"] == "甲" and b["root"]["height"] == "12"
    assert inspect_html_svgs("<div>no graphics</div>") == []
    with pytest.raises(ValueError):
        inspect_html_svgs("<div><svg><g/></div>")


@pytest.mark.parametrize("source", [
    "<html/>", "<svg><g></svg>", "<svg xmlns='urn:other'/>",
    '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///nonexistent.txt">]><svg><text>&x;</text></svg>',
    '<!DOCTYPE svg SYSTEM "https://example.invalid/a.dtd"><svg/>',
])
def test_invalid_or_unsafe_xml_is_rejected(source):
    with pytest.raises(ValueError):
        inspect_svg(source)


def test_external_resources_and_script_are_reported_not_followed():
    report = inspect_svg("""<svg xmlns:xlink="http://www.w3.org/1999/xlink" onload="f()">
      <script>forbidden()</script><image xlink:href="https://example.invalid/remote.png"/>
      <use href="#missing"/><rect id="a"/><rect id="a"/>
      <g transform="translate(12px)"><path d="M1,2L3,4"/></g>
    </svg>""")
    assert {"external_reference", "script", "event_handler", "unresolved_reference",
            "duplicate_id", "unsupported_transform"} <= set(report["risks"])
    assert report["references"][0]["attr"] == "xlink:href"
    assert not any(r["resolved"] for r in report["references"])
    assert "forbidden()" not in json.dumps(report)
    assert report["nodes"][-1]["matrix"] is None
