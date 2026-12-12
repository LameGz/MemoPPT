"""Inventory invariants against both Office markup and the published demo."""
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from element_inventory import A, NS, P, R, inventory_pptx

SAMPLE = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"


def test_selection_reads_verified_stream_only_and_never_widens_scope():
    stream = BytesIO(SAMPLE.read_bytes())
    stream.seek(0, 2)
    selected = inventory_pptx(stream, [2, 2])
    assert not stream.closed
    assert selected == inventory_pptx(SAMPLE, [2])
    assert [slide["page"] for slide in selected["slides"]] == [2]
    assert "主力产线" not in json.dumps(selected, ensure_ascii=False)
    for invalid in [[], [1, 0], [4], [-1], [True], [1.0], ["2"]]:
        with pytest.raises(ValueError):
            inventory_pptx(stream, invalid)


def test_deck_manifest_is_consistent():
    inv = inventory_pptx(SAMPLE)
    assert inv["page_count"] == len(inv["slides"]) == 3
    with ZipFile(SAMPLE) as data:
        for s in inv["slides"]:
            assert {s["part"], s["layout"], s["master"], s["theme"]["part"]} <= set(data.namelist())
            by_id = {n["id"]: n for n in s["nodes"]}
            assert len(by_id) == len(s["nodes"])
            for n in s["nodes"]:
                siblings = s["roots"] if n["parent"] is None else by_id[n["parent"]]["children"]
                assert siblings[n["z"] - 1] == n["id"]
                if n["kind"] == "picture":
                    assert n["media"] in data.namelist()


def test_real_slide_retains_children_and_exact_run_ownership():
    inv = inventory_pptx(SAMPLE, pages=[2])
    assert len(inv["slides"]) == 1 and inv["page_count"] == 3
    assert (inv["canvas"]["width"], inv["canvas"]["height"]) == (1280, 720)
    slide = inv["slides"][0]
    nodes = slide["nodes"]
    assert slide["page"] == 2
    assert len(slide["roots"]) == 24
    assert len({n["id"] for n in nodes}) == len(nodes) == 38
    assert Counter(n["kind"] for n in nodes) == {"group": 2, "shape": 4, "text": 30, "picture": 2}
    assert sum(len(n["runs"]) for n in nodes) == 33
    assert not slide["warnings"]
    by_name = {n["name"]: n for n in nodes}
    group = by_name["s02/spec-strip"]
    assert [n["id"] for n in nodes if n["parent"] == group["id"]] == group["children"]
    assert len(group["children"]) == 11
    assert by_name["s02/spec-strip/accent-top"]["style"]["geometry"] == "roundRect"
    metric = by_name["s02/spec-strip/kpi-8"]
    assert metric["parent"] == group["id"] and metric["text"] == "6.4ms"
    assert [(r["text"], r["pt"], r["color"], r["font"]) for r in metric["runs"]] == [
        ("6.4", 21, "#38BDF8", "Microsoft YaHei"), ("ms", 9.75, "#CBD5E1", "Microsoft YaHei")]
    assert by_name["s02/label-13"]["runs"][0]["pt"] == 13.5
    assert by_name["s02/footer-24"]["text"] == "02 / 03"
    assert by_name["s02/footer-23"]["runs"][0]["pt"] == 9
    assert by_name["s02/arch-connectors"]["media"].endswith(".png")
    assert by_name["s02/arch-connectors"]["svg_part"] is None
    assert by_name["s02/image-20"]["crop"] == {"t": 0.04401, "b": 0.04401}
    assert slide["background"]["media"].endswith(".jpg")
    json.dumps(inv, allow_nan=False)


def test_real_table_and_chart_have_content_and_structure():
    first, last = inventory_pptx(SAMPLE, [3, 1])["slides"]
    table = next(n["table"] for n in first["nodes"] if n["kind"] == "table")
    assert len(table["columns_emu"]) == 5
    assert table["rows"][0]["cells"][0]["text"] == "主力产线"
    chart = next(n["chart"] for n in last["nodes"] if n["kind"] == "chart")
    assert chart["charts"][0]["kind"] == "barChart"
    assert chart["charts"][0]["series"][0]["data"]["val"] == ["100", "54", "38"]
    assert len(chart["axes"]) == 2
    with pytest.raises(ValueError):
        inventory_pptx(SAMPLE, [0])


def package(folder, shapes, links="", other=None):
    path = folder / "test.pptx"
    ns = f'xmlns:a="{A}" xmlns:p="{P}" xmlns:r="{R}" xmlns:asvg="{NS["asvg"]}"'
    with ZipFile(path, "w") as out:
        out.writestr("ppt/presentation.xml", f"""<p:presentation {ns}>
          <p:sldIdLst><p:sldId id="256" r:id="r1"/></p:sldIdLst>
          <p:sldSz cx="12800000" cy="9600000"/></p:presentation>""")
        out.writestr("ppt/_rels/presentation.xml.rels",
                     '<Relationships><Relationship Id="r1" Target="slides/slide1.xml"/></Relationships>')
        out.writestr("ppt/slides/slide1.xml",
                     f"<p:sld {ns}><p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>")
        out.writestr("ppt/slides/_rels/slide1.xml.rels", f"<Relationships>{links}</Relationships>")
        for part, body in (other or {}).items():
            out.writestr("ppt/" + part, body.replace("$ns", ns))
    return inventory_pptx(path)


def test_nested_group_local_coordinates_and_rotation(tmp_path):
    inv = package(tmp_path, """
    <p:grpSp><p:nvGrpSpPr><p:cNvPr id="1"/></p:nvGrpSpPr>
      <p:grpSpPr><a:xfrm flipH="1">
        <a:off x="1000000" y="1000000"/><a:ext cx="4000000" cy="2000000"/>
        <a:chOff x="10" y="20"/><a:chExt cx="400" cy="200"/>
      </a:xfrm></p:grpSpPr>
      <p:grpSp><p:nvGrpSpPr><p:cNvPr id="2"/></p:nvGrpSpPr>
        <p:grpSpPr><a:xfrm>
          <a:off x="60" y="50"/><a:ext cx="100" cy="100"/>
          <a:chOff x="0" y="0"/><a:chExt cx="200" cy="200"/>
        </a:xfrm></p:grpSpPr>
        <p:sp><p:nvSpPr><p:cNvPr id="3"/></p:nvSpPr>
          <p:spPr><a:xfrm rot="5400000"><a:off x="20" y="20"/><a:ext cx="80" cy="40"/></a:xfrm></p:spPr>
        </p:sp>
      </p:grpSp>
    </p:grpSp>
    <p:cxnSp><p:nvCxnSpPr><p:cNvPr id="4"/><p:cNvCxnSpPr>
      <a:stCxn id="3" idx="1"/><a:endCxn id="1" idx="0"/>
    </p:cNvCxnSpPr></p:nvCxnSpPr><p:spPr><a:ln w="12000"><a:tailEnd type="triangle"/></a:ln></p:spPr></p:cxnSp>""")
    assert inv["canvas"]["height"] == 960
    outer, inner, leaf, line = inv["slides"][0]["nodes"]
    assert outer["box"] == [100, 100, 400, 200]
    assert inner["box"] == [350, 130, 100, 100]
    assert leaf["box"] == [410, 130, 20, 40]
    assert leaf["parent"] == inner["id"]
    assert line["start"] == {"target": leaf["id"], "anchor": "1"}
    assert line["style"]["line"]["children"][0]["attrs"]["type"] == "triangle"
    assert line["box"] is None


def test_embedded_svg_and_png_fallback_external_relationship_not_followed(tmp_path):
    pic = """<p:pic><p:nvPicPr><p:cNvPr id="2"/></p:nvPicPr>
        <p:blipFill><a:blip r:embed="r1"><a:extLst><a:ext>
        <asvg:svgBlip r:embed="r2"/></a:ext></a:extLst></a:blip></p:blipFill></p:pic>"""
    links = """<Relationship Id="r1" Type="image" Target="../media/demo.png"/>
        <Relationship Id="r2" Type="image" Target="../media/figure.svg"/>
        <Relationship Id="r3" Type="image" Target="../media/figure.svg" TargetMode="External"/>"""
    inv = package(tmp_path, pic + pic.replace('id="2"', 'id="3"').replace("r2", "r3"), links,
                  {"media/demo.png": "", "media/figure.svg": "<svg/>"})
    a, b = inv["slides"][0]["nodes"]
    assert a["media"] == "ppt/media/demo.png" and a["svg_part"] == "ppt/media/figure.svg"
    assert b["svg_part"] is None


def test_placeholder_inherits_bbox_and_paragraph_defaults_but_respects_explicit_override(tmp_path):
    inv = package(tmp_path, """
        <p:sp><p:nvSpPr><p:cNvPr id="5"/><p:nvPr><p:ph idx="1"/></p:nvPr></p:nvSpPr>
          <p:txBody><a:bodyPr><a:normAutofit fontScale="80%"/></a:bodyPr>
            <a:p><a:pPr lvl="1"/><a:r><a:t>文字</a:t></a:r><a:br/>
              <a:fld type="slidenum"><a:rPr b="0" sz="1000"/><a:t>1</a:t></a:fld></a:p>
            <a:p><a:r><a:t>Next</a:t></a:r></a:p>
          </p:txBody></p:sp>""",
        '<Relationship Id="L" Type="slideLayout" Target="../layout.xml"/>', {
        "layout.xml": """<p:sldLayout $ns><p:cSld><p:spTree>
           <p:sp><p:nvSpPr><p:nvPr><p:ph idx="1" type="body"/></p:nvPr></p:nvSpPr></p:sp>
           </p:spTree></p:cSld></p:sldLayout>""",
        "_rels/layout.xml.rels": '<Relationships><Relationship Id="M" Type="slideMaster" Target="master.xml"/></Relationships>',
        "master.xml": """<p:sldMaster $ns><p:cSld><p:spTree>
          <p:sp><p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>
            <p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="2000000" cy="1000000"/></a:xfrm></p:spPr>
          </p:sp></p:spTree></p:cSld>
          <p:txStyles><p:bodyStyle><a:lvl2pPr><a:defRPr sz="1450" b="1">
            <a:ea typeface="Foo"/><a:solidFill><a:srgbClr val="aBcDEF"/></a:solidFill>
          </a:defRPr></a:lvl2pPr></p:bodyStyle></p:txStyles></p:sldMaster>"""})
    node = inv["slides"][0]["nodes"][0]
    assert node["geometry_source"] == "master" and node["box"] == [0, 0, 200, 100]
    assert node["text"] == "文字\n1\nNext"
    a, br, field, last = node["runs"]
    assert a["pt"] == 11.6 and a["declared_pt"] == 14.5
    assert a["font"] == "Foo" and a["bold"] is True and a["color"] == "#ABCDEF"
    assert a["sources"]["sz"] == "master_style" and br["kind"] == "br"
    assert field["bold"] is False and field["pt"] == 8 and field["field"]["type"] == "slidenum"
    assert last["pt"] is None and last["paragraph"] == 1
