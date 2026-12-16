"""Deterministic native-resolution coverage, structure, and overlay checks."""
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from blueprint_audit import AUDIT_SCHEMA, audit_blueprint
from image_inspect import inspect_image, load_rgb_image

SIZE = (800, 450)
BLUE = "#1546BA"
RED = "#DC2626"


def box(x, y, w, h):
    return [x/800, y/450, w/800, h/450]


def block(kind, bounds, **props):
    return {"id": "b01", "kind": kind, "box": bounds, "props": props}


@pytest.fixture
def slide(tmp_path):
    image = Image.new("RGB", SIZE, "white")
    path = tmp_path / "ref.png"

    def audit(*blocks, omitted=(), overlay=None):
        image.save(path)
        bp = {"blocks": list(blocks), "omitted_elements": list(omitted)}
        report = audit_blueprint(path, bp, overlay_out=overlay)
        assert report["schema"] == AUDIT_SCHEMA
        assert "sensitive" not in json.dumps(report, allow_nan=False)
        return report

    return ImageDraw.Draw(image), audit


def test_outer_leaf_accounting_and_overlay(tmp_path, slide):
    draw, audit = slide
    draw.rectangle((50, 50, 249, 149), fill=BLUE)
    draw.rectangle((400, 200, 499, 249), fill="#7E22CE")
    group = {"id": "g", "kind": "group", "box": [0, 0, 1, 1]}
    body = dict(block("text", box(50, 50, 200, 100), variant="title"), parent="g")
    overlay = tmp_path / "nested" / "audit.png"
    report = audit(group, body, overlay=overlay)
    assert report["completeness_status"] == "needs_review"
    assert report["overlay_path"] == str(overlay.resolve())
    assert report["metrics"]["unaccounted_outer_count"] == 1
    finding, = report["findings"]
    assert finding["detector"] == "outer_residual_ink" and finding["ink_px"] == 5000
    assert finding["box"] == pytest.approx(box(400, 200, 100, 50), abs=1e-6)
    with Image.open(overlay) as im:
        assert im.format == "PNG" and im.size == (800, 484)
        assert im.getpixel((50, 134)) == (22, 163, 74)
        assert im.getpixel((400, 254)) == (220, 38, 38)
        assert im.getpixel((420, 254)) == (126, 34, 206)
    item = dict(id="o01", box=finding["box"], status="ignored", reason="sensitive")
    report = audit(group, body, omitted=[item], overlay=overlay)
    assert not report["metrics"]["unaccounted_outer_count"] and report["metrics"]["ignored_count"] == 1
    assert report["findings"] == []
    with Image.open(overlay) as im:
        assert im.getpixel((400, 254)) == (100, 116, 139)
    item.update(status="omitted", importance="critical")
    report = audit(body, omitted=[item])
    assert report["completeness_status"] == "partial_explicit"
    assert report["metrics"]["omitted_count"] == report["metrics"]["omitted_critical_count"] == 1
    resolved = audit(body, dict(block("shape", item["box"]), id="b02"))
    assert resolved["completeness_status"] == "complete" and resolved["overlay_path"] is None
    with pytest.raises(ValueError, match="^overlay_overwrites_source$"):
        audit_blueprint(tmp_path / "ref.png", {}, overlay_out=tmp_path / "ref.png")
    with Image.open(tmp_path / "ref.png") as im:
        assert im.size == SIZE


def test_closing_counts_original_ink_and_limits_findings(slide):
    draw, audit = slide
    for i in range(14):
        for j in range(4):
            x, y = 35+j*11, 30+i*25
            draw.rectangle((x, y, x+4, y+5+i), fill="black")
    report = audit()
    assert len(report["findings"]) == 12
    assert [f["ink_px"] for f in report["findings"]] == [20*k for k in range(19, 7, -1)]


@pytest.mark.parametrize("gradient", ["radial", "linear"])
def test_gradient_suppression(tmp_path, gradient):
    y, x = np.mgrid[-1:1:450j, -1:1:800j]
    intensity = 12 + (80*(1-np.maximum(abs(x), abs(y))) if gradient == "radial" else 45*(1+x))
    path = tmp_path / "dark.png"
    Image.fromarray(intensity.astype("uint8")).convert("RGB").save(path)
    report = audit_blueprint(path, {})
    assert report["metrics"]["background_gradient_suppressed"]
    assert not report["findings"]


def test_card_strip_bands_and_accounting(slide, tmp_path):
    draw, audit = slide
    card = block("text", box(100, 50, 300, 180), variant="prose")
    for y in range(70, 170, 25):
        draw.rectangle((180, y, 360, y+7), fill="black")
    warning, = audit(card)["findings"]
    assert warning["severity"] == "warning" and warning["bands"] == 4
    card["props"]["bullets"] = True
    assert not audit(card)["findings"]
    draw.rectangle((115, 200, 384, 219), fill=RED)
    path = tmp_path / "audit.png"
    finding, = audit(card, overlay=path)["findings"]
    assert finding["detector"] == "card_bottom_strip_and_bands"
    assert finding["severity"] == "high" and finding["block_id"] == "b01"
    assert finding["box"] == pytest.approx(box(115, 200, 270, 20), abs=1e-6)
    with Image.open(path) as im:
        assert im.getpixel((115, 244)) == (234, 88, 12)
    omission = dict(id="o02", status="approximated", box=box(100, 190, 300, 40))
    report = audit(card, omitted=[omission])
    assert report["findings"][0]["accounted_by"] == "o02"
    assert report["metrics"]["accounted_finding_count"] == 1
    assert report["metrics"]["unaccounted_intra_count"] == 0
    assert report["completeness_status"] == "partial_explicit"
    assert not audit(dict(card, frame="solid"))["findings"]


def test_flow_alerts_at_top_edge(slide):
    draw, audit = slide
    flow = block("flow", box(60, 120, 660, 140))
    for x in (150, 340, 550):
        draw.rectangle((x, 107, x+21, 128), fill=RED)
        draw.rectangle((x+8, 111, x+12, 124), fill="white")
    draw.rectangle((400, 170, 417, 187), fill=RED)
    finding, = [f for f in audit(flow)["findings"] if f["scope"] == "intra"]
    assert finding["detector"] == "flow_alert_markers" and finding["count"] == 3
    for pos, badge in zip((150, 340, 550), finding["badge_boxes"]):
        assert badge == pytest.approx(box(pos, 107, 22, 22), abs=1e-6)


def test_stat_sparkline(slide):
    draw, audit = slide
    stat = block("stat", box(40, 80, 300, 140))
    draw.rectangle((80, 100, 145, 131), fill="black")
    draw.line((70, 150, 315, 150), fill=BLUE, width=2)
    assert not audit(stat)["findings"]
    draw.line([(70, 190), (130, 170), (180, 187), (215, 177), (310, 193)], fill=BLUE, width=2)
    finding, = audit(stat)["findings"]
    assert finding["detector"] == "stat_mini_sparkline" and finding["severity"] == "high"
    assert finding["box"] == pytest.approx(box(70, 170, 241, 24), abs=.005)


@pytest.mark.parametrize("width", [6, 24])
def test_line_chart_bars(slide, width):
    draw, audit = slide
    chart = block("chart", box(50, 50, 600, 320), chart_kind="line_series")
    draw.line([(90, 140), (170, 110), (230, 130), (430, 80)], fill=RED, width=3)
    assert not audit(chart)["findings"]
    for i in range(6):
        x = 100+i*85
        draw.rectangle((x, 200-i*8, x+width-1, 330), fill=BLUE)
    finding, = audit(chart)["findings"]
    assert finding["detector"] == "line_chart_has_bars" and finding["count"] == 6


def test_bar_count_and_delta_columns(slide):
    draw, audit = slide
    chart = block("chart", box(50, 50, 600, 320), chart_kind="hbar_compare", categories_count=5)
    for i in range(6):
        y = 115+i*38
        draw.rectangle((120, y, 260+i*25, y+16), fill=BLUE if i else "gray")
        for x in (515, 590):
            draw.rectangle((x, y, x+28, y+10), fill="black")
    by_name = {f["detector"]: f for f in audit(chart)["findings"]}
    assert by_name["chart_bar_count_mismatch"]["observed_count"] == 6
    assert by_name["chart_adjacent_delta_columns"]["rows"] == 6
    chart["props"]["categories_count"] = 6
    assert [f["detector"] for f in audit(chart)["findings"]] == ["chart_adjacent_delta_columns"]


def test_table_grid_with_header(slide):
    draw, audit = slide
    for x in range(100, 501, 100):
        draw.line((x, 60, x, 310), fill="black", width=2)
    for y in range(60, 311, 50):
        draw.line((100, y, 500, y), fill="black", width=2)
    table = block("table", box(100, 60, 400, 247), rows=2, cols=3)
    finding, = audit(table)["findings"]
    assert finding["detector"] == "table_grid_count_mismatch"
    assert finding["observed_grid"] == {"rows": 4, "cols": 4}
    assert finding["declared_grid"] == {"rows": 2, "cols": 3}
    table["props"] = finding["observed_grid"]
    assert not audit(table)["findings"]


def test_accent_components_and_native_loader(tmp_path):
    path = tmp_path / "accent.png"
    image = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 279, 41), fill=BLUE)
    draw.rectangle((310, 85, 410, 122), fill=BLUE)
    for x in (70, 200, 440):
        draw.rectangle((x, 230, x+9, 239), fill=RED)
    image.save(path)
    rgb, alpha = load_rgb_image(path)
    assert alpha and rgb.mode == "RGB" and rgb.size == SIZE and rgb.getpixel((0, 0)) == (255,)*3
    layout = inspect_image(path)["layout_hints"]
    assert [item["hex"] for item in layout["accent_color_coverage"]] == [BLUE]
    components = layout["accent_components"]
    assert [c["shape"] for c in components] == ["strip", "segment", "badge", "badge", "badge"]
    assert components[-1]["id"] == "A5" and components[-1]["hex"] == RED
    assert components[-1]["box"] == pytest.approx(box(440, 230, 10, 10), abs=1e-6)


def test_accent_share_survives_color_variation(tmp_path):
    path = tmp_path / "small_badges.png"
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)
    for x in (70, 200, 440):
        for i in range(10):
            draw.line((x+i, 100, x+i, 105), fill=(150+10*i, 40, 32))
    image.save(path)
    # Exactly 0.05% combined share. No individual RGB bin reaches it.
    accents = inspect_image(path)["layout_hints"]["accent_components"]
    assert len(accents) == 3 and all(c["shape"] == "badge" for c in accents)
