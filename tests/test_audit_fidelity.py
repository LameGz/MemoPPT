"""Native output regressions for the audit showcase."""
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

SAMPLE = Path(__file__).resolve().parents[1] / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}


def part(name):
    with ZipFile(SAMPLE) as package:
        return etree.fromstring(package.read(name))


def test_split_kpi_is_one_nowrap_paragraph_with_two_sizes():
    slide = part("ppt/slides/slide3.xml")
    para, = slide.xpath("//a:p[a:r/a:t='8.5']", namespaces=NS)
    assert para.xpath("a:r/a:t/text()", namespaces=NS) == ["8.5", "个月"]
    assert len(set(para.xpath("a:r/a:rPr/@sz", namespaces=NS))) == 2
    assert para.xpath("../a:bodyPr/@wrap", namespaces=NS) == ["none"]


def test_native_chart_formats_points_and_value_labels():
    chart = part("ppt/charts/chart1.xml")
    assert len(chart.xpath("//c:dPt", namespaces=NS)) == 3
    assert chart.xpath("//c:dLbls/c:showVal/@val", namespaces=NS) == ["1"]

def test_mixed_table_text_and_asymmetric_border(tmp_path):
    import sys
    sys.path.insert(0, str(SAMPLE.parents[3] / "tools"))
    from html_to_scene import extract_deck
    from scene_to_pptx import build_pptx

    html = tmp_path / "01_slide.html"
    html.write_text("""<body style="margin:0;width:1280px;height:720px">
      <div data-ppt="card" data-ppt-name="box" style="width:320px;height:100px;border:1px solid gray;border-top:4px solid blue;background:white"><span>Card</span></div>
      <table><tr><td><strong>bold</strong> normal</td></tr></table></body>""", encoding="utf-8")
    extract_deck(html, tmp_path / "work")
    deck = tmp_path / "out.pptx"
    build_pptx(tmp_path / "work/scene.json", deck)
    with ZipFile(deck) as package:
        slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
    assert slide.xpath("//a:tc//a:r[a:t='bold']/a:rPr/@b", namespaces=NS) == ["1"]
    assert slide.xpath("//a:tc//a:r[contains(a:t,'normal')]/a:rPr/@b", namespaces=NS) == ["0"]
    assert slide.xpath("//p:grpSp//p:spPr/a:ln[@w='9525']", namespaces=NS)
    assert slide.xpath("//p:grpSp//a:xfrm/a:ext[@cy='38100']", namespaces=NS)


def test_fact_locked_chart_rejects_authored_preview(tmp_path):
    import sys
    sys.path.insert(0, str(SAMPLE.parents[3] / "tools"))
    from html_fact_inject import inject_html_dir

    html = tmp_path / "01_slide.html"
    html.write_text("""<div data-ppt="chart"><script type="application/json">{"type":"column","categories":["Q"],"series":[{"name":"y","values":[{"fact":"F1"}]}]}</script><span>999</span></div>""", encoding="utf-8")
    facts = tmp_path / "facts.json"
    facts.write_text('{"facts":{"F1":{"value":2}}}', encoding="utf-8")
    report = inject_html_dir(html, tmp_path / "out", facts_path=facts)
    assert any("hand-authored preview" in msg for msg in report["problems"])
