"""Regression checks for v5.1 editable chart XML, measured budgets and host CLI."""
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

from lxml import etree
from pptx import Presentation
from pptx.util import Inches, Pt
import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import agent_harness
import block_graph
import html_fact_inject as inject
import image_store
import pptx_to_block_graph as graph
import scene_to_pptx as ppt


NS = {"a": ppt.A, "c": ppt.C}
COLORS = ("E84545", "1677FF", "00A776", "FFAB21")


def chart_xml(kind, count=1, dark=False, **options):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    if dark:
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = ppt.RGBColor(12, 24, 32)
    ppt._emit_chart(slide, dict(
        id="chart", chart_type=kind, categories=["A", "B", "C"],
        series=[dict(name=f"S{i}", color="#" + color, values=[1, 2, 3])
                for i, color in enumerate(COLORS[:count])],
        bbox=dict(x=10, y=20, w=700, h=350), **options), {})
    buf = BytesIO()
    deck.save(buf)
    with ZipFile(buf) as package:
        return etree.fromstring(package.read("ppt/charts/chart1.xml"))


def test_line_strokes_and_markers():
    xml = chart_xml("line", 4)
    series = xml.findall(".//c:lineChart/c:ser", NS)
    assert len(series) == 4
    for s, color in zip(series, COLORS):
        assert int(s.find("c:spPr/a:ln", NS).get("w")) == Pt(2.25)
        for path in ("c:spPr/a:ln", "c:marker/c:spPr", "c:marker/c:spPr/a:ln"):
            assert s.find(path + "/a:solidFill/a:srgbClr", NS).get("val") == color


@pytest.mark.parametrize("kind", ["bar", "column", "line", "area"])
def test_axis_ids_and_single_series_guard(kind):
    xml = chart_xml(kind, legend="bottom")
    assert xml.find(".//c:legend", NS) is None
    preview = inject._render_chart_preview_svg(dict(
        type=kind, legend="bottom", categories=["A", "B"], series=[dict(values=[1, 2])]))
    assert "data-legend" not in preview
    ids = [int(n.get("val")) for n in xml.findall(".//c:axId", NS)]
    refs = [int(n.get("val")) for n in xml.findall(".//c:crossAx", NS)]
    assert len(set(ids)) == 2 and len(refs) == 2
    assert all(0 < value < 2**31 for value in ids + refs)
    assert set(refs) == set(ids)
    for axis in ("catAx", "valAx"):
        node = xml.find(".//c:" + axis, NS)
        assert node.find("c:crossAx", NS).get("val") != node.find("c:axId", NS).get("val")


def test_axis_mapping_reserves_valid_ids_even_if_declared_later():
    xml = etree.Element(f"{{{ppt.C}}}chartSpace")
    for tag, value in zip(["axId", "crossAx", "axId", "axId", "axId", "crossAx"],
                          [-4, 0, 100000001, 2**31, 0, -4]):
        etree.SubElement(xml, f"{{{ppt.C}}}{tag}", val=str(value))
    for _ in range(2):
        ppt._sanitize_chart_axis_ids(xml)
        assert [int(n.get("val")) for n in xml] == [
            100000002, 100000003, 100000001, 100000004, 100000003, 100000002]


@pytest.mark.parametrize("kind", ["pie", "doughnut"])
def test_pie_requires_explicit_legend(kind):
    assert chart_xml(kind).find(".//c:legend", NS) is None
    assert chart_xml(kind, legend="right").find(".//c:legendPos", NS).get("val") == "r"


@pytest.mark.parametrize("color", [None, "#595B5B", "#AABBCC", "#223344"])
def test_dark_gridlines(color):
    xml = chart_xml("column", dark=True, gridlines=True, gridline_color=color)
    rgb = xml.find(".//c:valAx/c:majorGridlines/c:spPr/a:ln/a:solidFill/a:srgbClr", NS)
    if color == "#223344":
        assert rgb.get("val") == "223344"
    else:
        assert rgb.get("val") == "334155"
        assert rgb.find("a:alpha", NS).get("val") == "35000"


@pytest.mark.parametrize("units,expected", [
    (["批", "批"], '0"批"'), (["％", "%"], '0"%"'), (['"ms"', "ms"], '0"ms"'),
    (["批", "天"], None), (["批", ""], None), (["years", "years"], None),
])
def test_infer_uniform_units(units, expected):
    facts = {str(i): dict(value=7, unit=u) for i, u in enumerate(units)}
    obj = dict(categories=["A", "B"], data_labels=True,
               series=[dict(values=[{"fact": key} for key in facts])])
    errors = []
    obj, ok = inject._resolve_chart_json_obj(obj, "test", facts, True, set(), errors)
    assert ok and not errors
    assert obj.get("number_format") == expected
    if expected:
        assert f">7{expected[2:-1]}</text>" in inject._render_chart_preview_svg(obj)


@pytest.mark.parametrize("fmt,expected", [('0.0"万"', "7万"), ("0%", "7%"), ('0"<&"', "7<&")])
def test_preview_suffix(fmt, expected):
    svg = inject._render_chart_preview_svg(dict(
        categories=["A"], series=[dict(values=[7])], number_format=fmt, data_labels=True))
    assert expected in [node.text for node in etree.fromstring(svg).findall("{*}text")]


@pytest.fixture
def measured(tmp_path):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(40 / 3), Inches(7.5)
    shapes = deck.slides.add_slide(deck.slide_layouts[6]).shapes
    table = shapes.add_table(3, 2, *map(Inches, [1, 2, 10, 3])).table
    table.columns[0].width, table.columns[1].width = Inches(3.8), Inches(6.2)
    content = [("SecretCol", "SecretData"), ("abcde", "秘文数据甲"), ("abcdefg", "秘文数据甲乙丙")]
    for i, row in enumerate(table.rows):
        row.height = Inches([.75, 1, 1.5][i])
        for j, cell in enumerate(row.cells):
            cell.text = content[i][j]
            cell.text_frame.paragraphs[0].runs[0].font.size = Pt(18 if i == 0 else 20)
    title = shapes.add_textbox(*map(Inches, [1, .25, 7, 1.4]))
    title.text = "PrivateTitle\n机密段落"
    for paragraph, size in zip(title.text_frame.paragraphs, [24, 15]):
        paragraph.runs[0].font.size = Pt(size)
    stat = shapes.add_textbox(*map(Inches, [9, .3, 2, 1]))
    stat.text = "92873%"
    stat.text_frame.paragraphs[0].runs[0].font.size = Pt(30)
    path = tmp_path / "SecretFile.pptx"
    deck.save(path)
    return graph.extract_block_graph_from_pptx(path)


def test_measured_slots_without_source_text(measured):
    assert block_graph.validate_block_graph(measured) == measured
    slots = {b["kind"]: b["slots"] for b in measured["blocks"]}
    assert all(s["source"] == "ooxml_measured" for s in slots.values())
    table = slots["table"]
    assert table["grid"]["col_ratios"] == pytest.approx([.38, .62])
    assert table["grid"]["header_h_px"] == 72 and table["grid"]["row_h_px"] == 120
    assert table["grid"]["header_rows"] == 1 and table["grid"]["body_rows"] == 2
    assert table["type"] == dict(header_px=24, cell_px=27, lhr=1.35)
    assert table["budget"]["cols"] == [{"chars": [5, 6, 7]}] * 2
    assert slots["text"]["type"] == dict(heading_px=32, body_px=20)
    assert slots["text"]["budget"]["chars"][1] == 16
    assert slots["text"]["budget"]["lines"] == [1, 2]
    assert slots["stat"]["type"]["num_px"] == 40
    payload = json.dumps(measured, ensure_ascii=False)
    for token in ("Secret", "abcde", "秘文", "PrivateTitle", "机密段落", "92873"):
        assert token not in payload


def test_slot_brief_cli_and_invoke(measured, tmp_path, monkeypatch):
    def cli(*argv):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(TOOLS / "agent_harness.py"), *argv],
            cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, (result.stdout, result.stderr)
        report = json.loads(result.stdout)
        assert report["status"] == "passed"
        return report["metrics"]

    spec = cli("capabilities")["actions"]["slot-brief"]
    assert spec["oneOf"] == [{"required": ["id"]}, {"required": ["blueprint"]}]
    path = tmp_path / "bp.json"
    path.write_text(json.dumps(measured), encoding="utf-8")
    brief = cli("slot-brief", "--blueprint", str(path))
    assert brief["archetype_id"] is None and len(brief["summary_lines"]) == 3
    for block in measured["blocks"]:
        slot = brief["slots_by_id"][block["id"]]
        assert slot["source"] == "ooxml_measured"
        for key, value in block["slots"]["budget"].items():
            assert slot["budget"][key] == value
    library = tmp_path / "layouts.sqlite"
    con = sqlite3.connect(library)
    try:
        image_store.initialize(con)
        con.execute("""INSERT INTO image_archetypes
            (archetype_id, genre, archetype, origin, geometry_basis, spec_json,
             verification_json, source_digest, compiler_version)
            VALUES ('arc_test','bp','panel','ooxml_measured','ooxml_measured',?,'{}','','5.1')""",
                    (json.dumps(measured),))
        con.commit()
    finally:
        con.close()
    monkeypatch.setenv("MEMOPPT_HOME", str(tmp_path))
    expected = dict(brief, archetype_id="arc_test")
    assert cli("slot-brief", "--id", "arc_test") == expected
    assert cli("slot-brief", "--library", str(library), "--id", "arc_test") == expected
    for params in ({}, dict(id="x", blueprint="bp.json"), dict(id="arc_test")):
        raw = dict(schema=agent_harness.SCHEMA, action="slot-brief", parameters=params)
        _, report, code = agent_harness._execute(json.dumps(raw))
        if len(params) == 1:
            assert code == 0 and report["metrics"] == expected
        else:
            assert code == 2 and report["problems"]
