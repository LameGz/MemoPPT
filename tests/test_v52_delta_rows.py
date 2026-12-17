"""A native horizontal chart and the independent text beside it must read as one table."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from lxml import etree
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import block_compiler
import delta_alignment
import html_fact_inject
import html_to_scene
import scene_to_pptx as ppt

CATEGORIES = ["来料", "固晶", "键合", "塑封", "终测", "出货"]
NOW = [99, 97, 96, 94, 89, 96]
PREV = [98, 94, 94, 91, 82, 93]
DELTA = [a - b for a, b in zip(NOW, PREV)]
FACTS = {f"{key}{i}": {"value": v, "unit": unit}
         for key, values, unit in (("N", NOW, "%"), ("P", PREV, "%"), ("D", DELTA, ""), ("B", range(6), ""))
         for i, v in enumerate(values)}
NS = {"c": ppt.C, "a": ppt.A, "p": ppt.P}


def compile_chart(values, *, extra=False):
    cols = [{"header": "增幅", "values": values}]
    if extra:
        cols.append({"header": "次序", "values": {cat: {"fact": f"B{i}"} for i, cat in reversed(list(enumerate(CATEGORIES)))}})
    bp = {
        "schema": "memoppt.blueprint/2", "source_content": "excluded",
        "style": {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF",
                  "primary": "#1E3A8A", "accent": "#DC2626", "text": "#0F172A", "muted": "#475569"},
        "blocks": [
            {"id": "b01", "kind": "text", "box": [.03, .02, .94, .13], "props": {"variant": "title"}},
            {"id": "b02", "kind": "chart", "box": [.03, .16, .51, .76], "header": "tab",
             "props": {"chart_kind": "bar_grouped", "count": 6, "series_count": 2, "gap_width": 85,
                       "delta_cols": len(cols)}}], "relations": []}
    chart = {"header": "完成率", "categories": CATEGORIES, "delta_columns": cols,
             "series": [{"name": name, "values": [{"fact": f"{key}{i}"} for i in range(6)]}
                        for name, key in (("本周", "N"), ("上周", "P"))]}
    binding = {"page_id": "test", "blocks": {"b01": {"title": "模拟数据"}, "b02": chart}}
    return block_compiler.compile_block_graph_html(bp, binding, page_id="test", fact_values=FACTS)["html"]


def test_delta_keys_override_input_order():
    keys = {cat: {"fact": f"D{i}"} for i, cat in reversed(list(enumerate(CATEGORIES)))}
    expected = compile_chart([{"fact": f"D{i}"} for i in range(6)])
    assert compile_chart(keys) == expected
    assert compile_chart([dict(v, category=k) for k, v in keys.items()]) == expected
    with pytest.raises(ValueError, match="delta_category_mismatch"):
        compile_chart({**keys, "other": keys["终测"]})
    with pytest.raises(ValueError, match="delta_category_mismatch"):
        compile_chart([dict(category="终测", fact="D4")] * 6)
    with pytest.raises(ValueError, match="delta_category_mismatch"):
        compile_chart([dict(category="终测", fact="D4")])
    with pytest.raises(ValueError, match="delta_category_mismatch"):
        compile_chart({**keys, "终测": {"category": "出货", "fact": "D5"}})


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    api = pytest.importorskip("playwright.sync_api")
    folder = tmp_path_factory.mktemp("rows")
    raw, facts = folder / "sample.html", folder / "data.json"
    raw.write_text(compile_chart([{"fact": f"D{i}"} for i in range(6)], extra=True), encoding="utf-8")
    facts.write_text(json.dumps({"facts": FACTS}), encoding="utf-8")
    result = html_fact_inject.inject_html_dir(raw, folder, facts_path=facts)
    assert result["status"] == "passed", result
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.set_content((folder / "html" / raw.name).read_text(encoding="utf-8"))
        page.evaluate("document.fonts.ready")
        elements = page.evaluate(html_to_scene._EXTRACT_JS)["elements"]
        centers = page.locator('svg[data-ppt-auto-chart] > rect').evaluate_all(
            "els => els.map(el => { const r = el.getBoundingClientRect(); return r.y + r.height/2 })")
        browser.close()
    slide = {"page": 1, "background": {"path": "unused.jpg"},
             "elements": [e for e in elements if e["kind"] in ("chart", "text")]}
    scene = {"viewport": {"width": 1280, "height": 720}, "slides": [slide]}
    path = folder / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf-8")
    deck = folder / "sample.pptx"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ppt, "_set_slide_background_image", lambda *args: None)
        result = ppt.build_pptx(path, deck)
        assert result["status"] == "passed", result
    return slide, centers, deck


def column(slide, number=0):
    return sorted((e for e in slide["elements"] if e.get("delta_column") == str(number)),
                  key=lambda e: e["bbox"]["y"])


def test_svg_clusters_share_actual_browser_row_centers_with_both_columns(built):
    slide, centers, _ = built
    assert len(centers) == 12
    assert delta_alignment.check_rows(slide) == (12, [])
    for j, values in enumerate((DELTA, range(6))):
        cells = column(slide, j)
        assert [c["delta_category"] for c in cells] == CATEGORIES
        assert [int(c["text"]) for c in cells] == list(values)
        for i, cell in enumerate(cells):
            rect = cell["bbox"]
            center = sum(centers[2*i:2*i+2]) / 2
            assert abs(center - rect["y"] - rect["h"]/2) <= 1


def test_scene_rejects_shifted_rows_and_lost_keys(built):
    slide = deepcopy(built[0])
    cell = column(slide)[4]
    cell["bbox"]["y"] += 10
    assert delta_alignment.check_rows(slide)[1][0]["code"] == "delta_row_misaligned"
    del cell["delta_category"]
    assert delta_alignment.check_rows(slide)[1][0]["code"] == "delta_category_mismatch"


def test_native_rows_and_regressions(built):
    slide, _, deck = built
    part = "ppt/slides/slide1.xml"
    chart = "ppt/charts/chart1.xml"
    with ZipFile(deck) as archive:
        assert delta_alignment.check_native_rows(archive, part, slide) == (12, [])
        files = {n: archive.read(n) for n in archive.namelist()}

    def issues(name, xml):
        stream = BytesIO()
        with ZipFile(stream, "w") as z:
            for n, data in files.items():
                z.writestr(n, etree.tostring(xml) if name == n else data)
        with ZipFile(stream) as z:
            _, errors = delta_alignment.check_native_rows(z, part, slide)
            return [e["code"] for e in errors]

    root = etree.fromstring(files[chart])
    axis = root.find(".//c:catAx/c:scaling/c:orientation", NS)
    axis.set("val", "minMax")
    assert "delta_native_axis_reversed" in issues(chart, root)
    axis.set("val", "maxMin")
    root.find(".//c:barChart/c:ser/c:cat//c:pt/c:v", NS).text = "出货"
    assert "delta_native_categories" in issues(chart, root)
    root = etree.fromstring(files[chart])
    layout = root.find(".//c:manualLayout", NS)
    layout.remove(layout.find("c:h", NS))
    assert issues(chart, root) == ["delta_native_layout_missing"]
    root.find(".//c:barChart/c:barDir", NS).set("val", "col")
    assert issues(chart, root) == ["delta_native_chart_direction"]
    root = etree.fromstring(files[part])
    shapes = {el.find(".//p:cNvPr", NS).get("name"): el for el in root.findall(".//p:sp", NS)}
    first, fifth = (shapes[column(slide)[i]["id"]] for i in (0, 4))
    a, b = first.find(".//a:t", NS), fifth.find(".//a:t", NS)
    a.text, b.text = b.text, a.text  # The text multiset is unchanged.
    assert issues(part, root) == ["delta_native_value"] * 2
    a.text, b.text = b.text, a.text
    first.find(".//a:off", NS).set("y", "0")
    assert issues(part, root) == ["delta_native_row_misaligned"]
    root.find(".//p:graphicFrame//p:cNvPr", NS).set("name", "renamed")
    assert issues(part, root) == ["delta_native_chart_missing"]


def test_thin_outer_stack_clears_target():
    spec = {"bar_plot": {"left": 50, "right": 500}, "target_line": {"value": 100},
            "data_labels": True, "number_format": '0"批"', "series": [{"values": [81, 97]}, {"values": [19, 3]}]}
    offsets = html_fact_inject.stacked_label_offsets(spec)
    assert len(offsets) == 2 and offsets[0] > offsets[1] > 10
    spec["categories"] = ["A", "B", "C"]
    assert not html_fact_inject.stacked_label_offsets(spec)
    spec.pop("categories")
    spec.pop("target_line")
    assert not html_fact_inject.stacked_label_offsets(spec)


@pytest.mark.parametrize("kind", ["line", "combo_column_line"])
def test_trends_use_one_plot_and_scale_in_svg_and_ooxml(kind):
    from pptx import Presentation

    spec = {"type": kind, "categories": ["A", "B"], "plot_size": [538, 259],
            "series": [{"name": name, "values": [{"fact": key + "0"}, {"fact": key + "1"}]}
                       for name, key in (("current", "N"), ("previous", "P"))], "legend": "bottom"}
    errors = []
    obj, _ = html_fact_inject._resolve_chart_json_obj(spec, "test", FACTS, True, set(), errors)
    assert not errors
    svg = html_fact_inject._render_chart_preview_svg(obj)
    assert 'viewBox="0 0 538 259"' in svg and ">100</text>" in svg and ">80</text>" in svg
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    element = dict(obj, id="chart", chart_type=spec["type"], bbox=dict(x=0, y=0, w=538, h=259))
    ppt._emit_chart(slide, element, {})
    chart = slide.shapes[0].chart
    assert chart.value_axis.maximum_scale == 100 and chart.value_axis.major_unit == 20
    manual = chart._chartSpace.find(".//c:manualLayout", NS)
    assert float(manual.find("c:y", NS).get("val")) * 259 == pytest.approx(obj["line_plot"]["top"])


@pytest.mark.parametrize("unit,other", [("批", 88), ("%", 125), ("%", -7), ("%", 12)])
def test_mixed_scales_and_unbounded_percentages_keep_their_axes(unit, other):
    spec = {"type": "combo_column_line", "plot_size": [538, 259], "legend": "bottom",
            "series": [{"values": [96], "unit": "%"}, {"values": [other], "unit": unit}]}
    assert html_fact_inject._line_plot(spec) is None
