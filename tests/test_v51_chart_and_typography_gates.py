"""Exercise chart options from locked facts through Chromium to editable DrawingML."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.util import Pt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import html_fact_inject as inject
import html_to_scene
import scene_to_pptx as ppt
import visual_critic


NS = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart", "a": ppt.A}
PERCENT = '0"%"'


def chart_spec(**options):
    return {
        "type": "column", "categories": list("ABCDEFGHI"),
        "series": [
            {"name": name, "values": [{"fact": f"F{i + j * 9}"} for i in range(9)]}
            for j, name in enumerate(("本期", "上期", "基准"))
        ],
        "data_labels": True, **options,
    }


def chart_html(spec):
    return ('<div data-ppt="chart" style="width:1100px;height:440px">'
            f'<script type="application/json">{json.dumps(spec)}</script></div>')


@pytest.mark.parametrize("units,explicit,expected", [
    (["%", "％", ""], None, PERCENT),
    (["%", "%"], '0.0"%"', '0.0"%"'),
    (["%", "元"], None, None),
    (["", ""], None, None),
])
def test_inference_requires_percentage_evidence(units, explicit, expected):
    facts = {str(i): {"value": 41, "unit": unit} for i, unit in enumerate(units)}
    obj = {"series": [{"values": [{"fact": key}]} for key in facts]}
    if explicit is not None:
        obj["number_format"] = explicit
    errors = []
    resolved, ok = inject._resolve_chart_json_obj(obj, "chart.html", facts, True, set(), errors)
    assert ok and not errors
    assert resolved.get("number_format") == expected
    assert all(s["values"] == [41] for s in resolved["series"])


def test_svg_legend_axes_and_bar_spacing():
    spec = dict(type="column", categories=["A"], data_labels=True, legend="right",
                series=[dict(name="first", values=[41]), dict(name="second", values=[46])],
                gridlines=False, value_axis=False, overlap=-12, number_format=PERCENT)
    svg = etree.fromstring(inject._render_chart_preview_svg(spec))
    assert svg.find("{*}text").text == "41%"
    assert svg.find("{*}text").get("font-weight") == "400"
    assert len(svg.findall("{*}line")) == 1
    a, b = svg.findall("{*}rect")
    legends = svg.findall("{*}g/{*}text")
    assert [node.text for node in legends] == ["first", "second"]
    assert len({node.get("x") for node in legends}) == 1
    assert float(legends[0].get("y")) < float(legends[1].get("y"))
    assert float(a.get("x")) + float(a.get("width")) < float(b.get("x"))
    assert float(b.get("x")) + float(b.get("width")) < float(legends[0].get("x"))
    spec.update(type="bar", legend="none", data_label_bold=True, value_axis=True)
    svg = etree.fromstring(inject._render_chart_preview_svg(spec))
    assert svg.find("{*}g") is None
    assert svg.find("{*}text").text == "0"
    assert svg.find("{*}text[.='41%']").get("font-weight") == "700"
    spec.pop("legend")
    spec.update(gridlines=True, gridline_color="#C0FFEE")
    svg = etree.fromstring(inject._render_chart_preview_svg(spec))
    assert svg.find("{*}g").get("data-legend") == "bottom"
    assert len(svg.findall("{*}line[@stroke='#C0FFEE']")) == 4


def test_consulting_pipeline(tmp_path):
    src = tmp_path / "source"
    src.mkdir()
    specs = [
        chart_spec(value_axis=False, gridlines=False, legend="right", overlap=-12, gap_width=65),
        chart_spec(gridlines=True, data_label_bold=False),
        chart_spec(gridlines=True, gridline_color="#AABBCC", axis_color="#102030",
                   data_label_size_pt=11, data_label_bold=True, legend="none"),
    ]
    for i, spec in enumerate(specs, 1):
        page = '<meta charset="utf-8"><body style="margin:0;background:white;color:#1e293b">'
        (src / f"{i:02}.html").write_text(page + chart_html(spec), encoding="utf-8")
    facts = {f"F{i}": {"value": 41 + i, "unit": "%" if i % 2 else "％"} for i in range(27)}
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(facts), encoding="utf-8")
    report = inject.inject_html_dir(src, tmp_path, facts_path=facts_path)
    assert report["status"] == "passed", report["problems"]
    preview = (tmp_path / "html" / "01.html").read_text(encoding="utf-8")
    assert ">41%</text>" in preview and 'data-legend="right"' in preview
    work = tmp_path / "work"
    result = html_to_scene.extract_deck(tmp_path / "html", work, scale=1)
    assert result["status"] == "passed", result["problems"]
    deck = tmp_path / "charts.pptx"
    ppt.build_pptx(work / "scene.json", deck)
    with ZipFile(deck) as z:
        root, light, custom = [
            etree.fromstring(z.read(f"ppt/charts/chart{i}.xml")) for i in range(1, 4)
        ]

    fmt = root.find(".//c:dLbls/c:numFmt", NS)
    assert fmt.get("formatCode") == PERCENT and fmt.get("sourceLinked") == "0"
    assert root.find(".//c:legendPos", NS).get("val") == "r"
    assert root.find(".//c:legend/c:overlay", NS).get("val") == "0"
    assert root.find(".//c:valAx/c:delete", NS).get("val") == "1"
    assert root.find(".//c:valAx/c:majorGridlines", NS) is None
    assert root.find(".//c:overlap", NS).get("val") == "-12"
    assert root.find(".//c:gapWidth", NS).get("val") == "65"
    font = root.find(".//c:dLbls//a:defRPr", NS)
    assert font.get("sz") == "850" and font.get("b", "0") == "0"
    baseline = root.find(".//c:catAx/c:spPr/a:ln", NS)
    assert int(baseline.get("w")) == Pt(0.75)
    assert baseline.find(".//a:srgbClr", NS).get("val") == "94A3B8"
    grid = ".//c:valAx/c:majorGridlines//a:srgbClr"
    assert light.find(grid, NS).get("val") == "DCE3EC"
    assert light.find(".//c:legendPos", NS).get("val") == "b"
    assert custom.find(grid, NS).get("val") == "AABBCC"
    assert custom.find(".//c:catAx/c:spPr/a:ln//a:srgbClr", NS).get("val") == "102030"
    assert custom.find(".//c:legend", NS) is None
    font = custom.find(".//c:dLbls//a:defRPr", NS)
    assert font.get("sz") == "1100" and font.get("b") == "1"


def test_dark_background_without_text_style(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = tmp_path / "dark.jpg"
    Image.new("RGB", (32, 18), "#112233").save(bg)
    ppt._set_slide_background_image(slide, bg, {})
    ppt._emit_chart(slide, dict(id="dark", chart_type="line", categories=["A", "B"],
                                series=[dict(name="Revenue", values=[1, 2])], data_labels=True,
                                bbox=dict(x=20, y=40, w=640, h=360)), {})
    chart = slide.shapes[-1].chart
    assert not chart.has_legend
    assert str(chart.font.color.rgb) == "E8EEF5"
    assert str(chart.value_axis.major_gridlines.format.line.color.rgb) == "334155"
    assert str(chart.category_axis.format.line.color.rgb) == "475569"
    assert chart.plots[0].data_labels.font.size == Pt(9.5)


@pytest.mark.parametrize("rich", [False, True])
def test_scaled_cjk_soft_wrap_is_one_paragraph(monkeypatch, rich):
    monkeypatch.setattr(ppt, "_CUR_PT_SCALE", 0.75)
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    tf = slide.shapes.add_textbox(0, 0, Pt(100), Pt(40.5)).text_frame
    text = "这一段中文在浏览器中自动换行，但没有显式分段。"
    el = dict(text=text, lines=[text], line_count=3, role="body", bbox={"h": 72},
              text_style=dict(font_size_px=16, line_height_px=24))
    if rich:
        el["runs_by_line"] = [[{"text": text[:5], "font_weight": 700}, {"text": text[5:]}]]
    ppt._populate_text_frame(tf, el, ppt.DEFAULT_FONTS_CFG)
    assert tf.word_wrap and len(tf.paragraphs) == 1 and tf.text == text
    assert tf.vertical_anchor == ppt.MSO_ANCHOR.MIDDLE
    para = tf.paragraphs[0]
    assert para.space_before == para.space_after == Pt(0)
    assert para.line_spacing == Pt(13.5) == 1.5 * para.runs[0].font.size


@pytest.mark.parametrize("lines,height", [(["甲", "乙"], 48), (["甲乙"], 96)])
def test_manual_break_or_oversized_paragraph_stays_top_aligned(lines, height):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    tf = slide.shapes.add_textbox(0, 0, Pt(100), Pt(height * .75)).text_frame
    el = dict(lines=lines, line_count=2, role="body", bbox={"h": height},
              text_style=dict(font_size_px=16, line_height_px=24))
    ppt._populate_text_frame(tf, el, ppt.DEFAULT_FONTS_CFG)
    assert len(tf.paragraphs) == len(lines)
    assert tf.vertical_anchor == ppt.MSO_ANCHOR.TOP
    assert all(p.space_after == Pt(0) for p in tf.paragraphs)


def test_critic_hierarchy_and_chart_warnings_are_advisory(tmp_path):
    for name, title, heading, body in [("flat", 30, 17, 16), ("crisp", 36, 20, 14), ("small", 25, 20, 14)]:
        spec = chart_spec(value_axis=True, gridlines=True)
        if name != "flat":
            spec.update(value_axis=False, gridlines=False, number_format=PERCENT)
        for series in spec["series"]:
            series["values"] = list(range(9))
        page = f"""<meta charset="utf-8"><style>body,p,h1{{margin:0}}
          h1{{font-size:{title}px}}p{{font-size:{body}px}}
          [data-ppt-block-part="text"]{{font-size:{heading}px;font-weight:600}}</style>
          <h1 data-ppt-role="title">占比变化 %</h1>
          <p data-ppt-block-part="text">本期</p><p>第一段</p>
          <p data-ppt-block-part="text">上期</p><p>第二段</p>
          <p hidden>隐藏段落</p>{chart_html(spec)}"""
        (tmp_path / f"{name}.html").write_text(page, encoding="utf-8")
    report = visual_critic.critique_html_dir(tmp_path, strict=True, max_dead_ratio=1)
    assert report["status"] == "passed", report["problems"]
    slides = {s["file"]: s for s in report["slides"]}
    dom = slides["flat.html"]["dom"]
    assert dom["body_count"] == dom["heading_count"] == 2
    assert dom["title_to_body_ratio"] == 30 / 16
    assert dom["heading_to_body_ratio"] == 17 / 16
    assert dom["dense_charts_with_redundant_axis"] == dom["charts_missing_unit_format"] == 1

    def warnings(name):
        return {w["code"] for w in slides[name]["warnings"]
                if w["code"] == "flat_type_hierarchy" or w["code"].startswith("chart_")}

    assert warnings("flat.html") == {"flat_type_hierarchy", "chart_redundant_y_axis", "chart_missing_unit_format"}
    assert warnings("small.html") == {"flat_type_hierarchy"}
    assert not warnings("crisp.html")
