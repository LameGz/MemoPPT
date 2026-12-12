"""Content must be opt-in, and a raster fallback is never vector evidence."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from element_inventory import A, NS, P, R
from inspect_source import inspect_deck, inspect_source

SAMPLE = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"


def test_inspect_selected_page_keeps_source_text_out_of_metrics(tmp_path):
    path = tmp_path / "private-filename.PPTX"
    path.write_bytes(SAMPLE.read_bytes())
    no_output = inspect_source(path, [2])
    assert set(tmp_path.iterdir()) == {path}
    output = tmp_path / "project" / "private-review.json"
    metrics = inspect_source(path, [2], output)
    assert no_output == metrics
    assert metrics["sha256"] == sha256(SAMPLE.read_bytes()).hexdigest()
    assert metrics["page_count"] == 3
    slide, = metrics["slides"]
    assert (slide["page"], slide["objects"], slide["runs"], slide["vectors"]) == (2, 38, 33, 0)
    assert slide["relations"] > 0
    summary = json.dumps(metrics, ensure_ascii=False)
    assert "产线实时判定" not in summary and "private-filename" not in summary
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["sha256"] == metrics["sha256"]
    page, = report["slides"]
    assert any(n["text"] == "产线实时判定" for n in page["nodes"])
    assert not page["svgs"] and len(page["relations"]) == slide["relations"]


@pytest.mark.parametrize("extension", [".svg", ".html", ".htm"])
def test_svg_and_inline_html_review(tmp_path, extension):
    path = tmp_path / ("private" + extension)
    svg = '<svg viewBox="0 0 20 20"><text x="2" y="3">秘密</text></svg>'
    html = f'<div data-ppt="diagram">{svg}<svg><line x2="2"/></svg></div>'
    path.write_text(svg if extension == ".svg" else html, encoding="utf-8")
    out = tmp_path / "review.json"
    metrics = inspect_source(path, [1], out)
    assert "秘密" not in json.dumps(metrics, ensure_ascii=False)
    assert metrics["slides"][0]["vectors"] == (1 if extension == ".svg" else 2)
    assert metrics["slides"][0]["svg_connectors"] == (0 if extension == ".svg" else 1)
    full = json.loads(out.read_text(encoding="utf-8"))
    assert full["slides"][0]["svgs"][0]["nodes"][0]["text"] == "秘密"
    with pytest.raises(ValueError):
        inspect_source(path, [2])
    with pytest.raises(ValueError):
        inspect_source(path, [])


@pytest.mark.parametrize("hardlink", [False, True])
def test_source_cannot_be_overwritten(tmp_path, hardlink):
    path = tmp_path / "original.svg"
    original = b"<svg/>"
    path.write_bytes(original)
    output = path
    if hardlink:
        output = tmp_path / "alias.json"
        try:
            output.hardlink_to(path)
        except (OSError, NotImplementedError):
            pytest.skip("Filesystem cannot create hard links")
    with pytest.raises(ValueError, match="overwrite"):
        inspect_source(path, output=output)
    assert path.read_bytes() == original


def _mixed_deck():
    stream = BytesIO()
    namespace = f'xmlns:p="{P}" xmlns:r="{R}" xmlns:a="{A}" xmlns:asvg="{NS["asvg"]}"'
    pictures = "".join(f"""
      <p:pic><p:nvPicPr><p:cNvPr id="{number}"/></p:nvPicPr><p:blipFill>
        <a:blip r:embed="png"><a:extLst><a:ext>
          <asvg:svgBlip r:embed="r{number}"/>
        </a:ext></a:extLst></a:blip></p:blipFill></p:pic>""" for number in (1, 2, 3))
    with ZipFile(stream, "w") as z:
        z.writestr("ppt/presentation.xml", f"""<p:presentation {namespace}>
          <p:sldIdLst><p:sldId id="256" r:id="r1"/></p:sldIdLst>
          <p:sldSz cx="12800000" cy="7200000"/></p:presentation>""")
        z.writestr("ppt/_rels/presentation.xml.rels",
                   '<Relationships><Relationship Id="r1" Target="slides/slide1.xml"/></Relationships>')
        z.writestr("ppt/slides/slide1.xml",
                   f"<p:sld {namespace}><p:cSld><p:spTree>{pictures}</p:spTree></p:cSld></p:sld>")
        z.writestr("ppt/slides/_rels/slide1.xml.rels", """<Relationships>
          <Relationship Id="png" Type="image" Target="../media/fallback.png"/>
          <Relationship Id="r1" Type="image" Target="../media/bad.svg"/>
          <Relationship Id="r2" Type="image" Target="../media/good.svg"/>
          <Relationship Id="r3" Type="image" TargetMode="External" Target="https://example.invalid/a.svg"/>
        </Relationships>""")
        z.writestr("ppt/media/fallback.png", b"png")
        z.writestr("ppt/media/bad.svg", "<svg><g>")
        z.writestr("ppt/media/good.svg", '<svg><line x2="100"/></svg>')
    return stream.getvalue()


def test_invalid_svg_does_not_lose_sibling_vector_or_fallback():
    page, = inspect_deck(_mixed_deck())["slides"]
    assert any(w["code"] == "invalid_embedded_svg" for w in page["warnings"])
    broken, valid, linked = page["nodes"]
    assert broken["media"] == "ppt/media/fallback.png" and broken["vector_source"] is None
    assert linked["svg_part"] is None
    vector, = page["svgs"]
    assert vector["owner"] == valid["id"]
    assert vector["part"] == valid["svg_part"]
    assert vector["counts"]["line"] == 1
