"""Wave 2 chart round trips, including an opt-in desktop PowerPoint check."""
import json
import os
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

from lxml import etree
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import html_fact_inject as inject
import html_to_scene
import scene_to_pptx as ppt


NS = {"c": ppt.C, "a": ppt.A, "p": ppt.P}
KINDS = ("bar_stacked", "column_stacked", "combo_column_line", "combo_column_line", "bar", "column")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("native")
    src = root / "src"
    src.mkdir()
    facts = {}
    for i, kind in enumerate(KINDS, 1):
        spec = dict(type=kind, categories=["A", "B", "C"], series=[], data_labels=True,
                    gap_width=75, legend="bottom", number_format="0.0")
        if kind.startswith("combo"):
            spec["line_series_count"] = 2
        else:
            spec["target_line"] = dict(value={"fact": "goal"}, label="目标 28")
        for j, color in enumerate(("#1E40AF", "#BE123C", "#047857")):
            values = []
            for k in range(3):
                key = f"F{i}{j}{k}"
                facts[key] = {"value": (10 + j + k) * (10 if i == 4 and j == 0 else 1)}
                values.append({"fact": key})
            spec["series"].append(dict(name=f"S{j}", values=values, color=color))
        page = ('<meta charset="utf-8"><body style="margin:0;background:white">'
                '<div data-ppt="chart" style="width:1100px;height:530px">'
                f'<script type="application/json">{json.dumps(spec)}</script></div>')
        (src / f"{i:02}.html").write_text(page, encoding="utf8")
    facts["goal"] = {"value": 28}
    path = root / "facts.json"
    path.write_text(json.dumps(facts), encoding="utf8")
    report = inject.inject_html_dir(src, root, facts_path=path)
    assert report["status"] == "passed", report
    result = html_to_scene.extract_deck(root / "html", root / "work", scale=1)
    assert result["status"] == "passed", result
    ppt.build_pptx(root / "work/scene.json", root / "native.pptx")
    return root


def test_combo_scale_boundary_and_fact_units():
    series = [dict(values=[30]), dict(values=[10])]
    assert inject.combo_axes(series, 1) == (1, False)
    spec = dict(type="combo_column_line", series=[dict(values=[{"fact": k}]) for k in ("a", "b")])
    facts = {"a": dict(value=30, unit="元"), "b": dict(value=10, unit="%")}
    errors = []
    inject._resolve_chart_json_obj(spec, "test", facts, True, set(), errors)
    assert not errors
    assert inject.combo_axes(spec["series"], 1) == (1, True)


def test_lock_preview_scene(built):
    lock = json.loads((built / "fact_lock.json").read_text("utf8"))
    scene = json.loads((built / "work/scene.json").read_text("utf8"))
    for i, kind in enumerate(KINDS, 1):
        chart, = [e for e in scene["slides"][i-1]["elements"] if e["kind"] == "chart"]
        assert chart["chart_type"] == kind
        name = f"{i:02}.html"
        html = (built / "html" / name).read_text("utf8")
        if kind.startswith("combo"):
            assert chart["line_series_count"] == 2
            assert html.count("<polyline") == 2 and html.count("<circle") >= 6
        else:
            assert "28" in lock["numbers_by_source"][name]
            assert chart["target_line"] == dict(value=28.0, label="目标 28")
            assert "stroke-dasharray" in html and "目标 28" in html


@pytest.mark.parametrize("i,kind", list(enumerate(KINDS, 1)))
def test_native_plots(built, i, kind):
    with ZipFile(built / "native.pptx") as z:
        root = etree.fromstring(z.read(f"ppt/charts/chart{i}.xml"))
        slide = etree.fromstring(z.read(f"ppt/slides/slide{i}.xml"))
        if kind.startswith("combo"):
            book = next(n for n in z.namelist() if n.endswith(f"{i}.xlsx"))
            with ZipFile(BytesIO(z.read(book))) as workbook:
                assert b'D4' in workbook.read("xl/worksheets/sheet1.xml")
    area = root.find(".//c:plotArea", NS)
    axes = area.findall("c:catAx", NS) + area.findall("c:valAx", NS)
    ids = {ax.find("c:axId", NS).get("val") for ax in axes}
    assert len(ids) == len(axes) and all(0 < int(n) < 2**32 for n in ids)
    assert set(root.xpath("//c:axId/@val | //c:crossAx/@val", namespaces=NS)) == ids
    bars = area.find("c:barChart", NS)
    assert bars.find("c:gapWidth", NS).get("val") == "75"
    if kind.startswith("combo"):
        lines = area.find("c:lineChart", NS)
        assert len(bars.findall("c:ser", NS)) == 1
        assert len(lines.findall("c:ser", NS)) == 2
        assert lines.find("c:dLbls", NS) is not None
        assert lines.xpath("c:ser/c:spPr/a:ln/a:solidFill/a:srgbClr/@val", namespaces=NS) == ["BE123C", "047857"]
        assert len(lines.findall("c:ser/c:marker", NS)) == 2
        assert len(axes) == (3 if i == 4 else 2)
        if i == 4:
            assert axes[-1].find("c:axPos", NS).get("val") == "r"
            assert axes[-1].find("c:crosses", NS).get("val") == "max"
        return
    if kind.endswith("stacked"):
        assert bars.find("c:grouping", NS).get("val") == "stacked"
        assert bars.find("c:overlap", NS).get("val") == "100"
        assert bars.find("c:dLbls/c:dLblPos", NS).get("val") == "ctr"
    expected = (39 if kind.endswith("stacked") else 28) * 1.1
    assert float(area.find("c:valAx/c:scaling/c:max", NS).get("val")) == pytest.approx(expected)
    assert slide.find(".//p:cxnSp/p:spPr/a:ln/a:prstDash", NS).get("val") == "dash"
    assert slide.find(".//p:cxnSp/p:spPr/a:xfrm/a:ext", NS).get("cx" if kind.startswith("bar") else "cy") == "0"


@pytest.mark.skipif(os.getenv("PPT_COM") != "1", reason="set PPT_COM=1 on Windows with PowerPoint")
def test_desktop_export(built):
    import subprocess

    script = r"""
    [Console]::OutputEncoding=[System.Text.Encoding]::UTF8
    $ErrorActionPreference = 'Stop'
    $app = New-Object -ComObject PowerPoint.Application
    if ((Test-Path -LiteralPath (Join-Path $app.Path 'wpp.exe')) -or
        !(Test-Path -LiteralPath (Join-Path $app.Path 'POWERPNT.EXE'))) { exit 77 }
    $deck = $app.Presentations.Open((Join-Path $pwd 'native.pptx'), -1, 0, 0)
    try {
        if ($deck.Slides.Count -ne $env:EXPECTED_SLIDES) { throw 'Slide count changed' }
        foreach ($slide in $deck.Slides) {
            $charts = @($slide.Shapes | Where-Object { $_.HasChart -eq -1 })
            if ($charts.Count -ne 1 -or $charts[0].Chart.SeriesCollection().Count -ne 3) {
                throw 'Native chart or series missing'
            }
            $slide.Export((Join-Path $pwd ($slide.SlideIndex.ToString() + '.png')), 'PNG', 1280, 720)
        }
    } finally {
        $deck.Close()
    }
    """
    export = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                            cwd=built, env=dict(os.environ, EXPECTED_SLIDES=str(len(KINDS))), timeout=90)
    if export.returncode == 77:
        pytest.skip("PowerPoint.Application is registered to a non-Microsoft or unidentified application")
    export.check_returncode()
    for i in range(1, len(KINDS)+1):
        assert (built / f"{i}.png").stat().st_size > 1000
