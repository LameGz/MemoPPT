"""Contact-sheet geometry, evidence and gate integration."""
import json
from pathlib import Path
import sys

from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from contact_sheet import build_contact_sheets
import ppt_gate
from test_design_plan_lint_and_feedback import approval, document  # noqa: F401


def images(tmp_path, count):
    folder = tmp_path / "rendered"
    folder.mkdir(exist_ok=True)
    paths = []
    for page in range(1, count + 1):
        path = folder / f"rnd_{page:02d}.png"
        Image.new("RGB", (1280, 720), (12, 204, page)).save(path)
        paths.append(path)
    return paths


@pytest.mark.parametrize("count,groups", [(1, [[1]]), (4, [[1, 2, 3, 4]]), (5, [[1, 2, 3, 4], [5]])])
def test_pagination_and_unobscured_tiles(tmp_path, count, groups):
    src = images(tmp_path, count)
    out = tmp_path / "review"
    index = build_contact_sheets(src, out)
    data = (out / "review_index.json").read_text(encoding="utf-8")
    assert json.loads(data) == index and tmp_path.name not in data
    assert index["schema"] == "memoppt.review-index/1" and index["source_kind"] == "rendered_pptx"
    assert index["slide_count"] == count and index["sheet_count"] == len(groups)
    assert index["sheets"] == [dict(path=f"contact_{i:02d}.png", slides=pages)
                               for i, pages in enumerate(groups, 1)]
    assert index["high_risk_slides"] == []
    for i, slide in enumerate(index["slides"]):
        assert slide["page"] == i + 1 and slide["ssim"] is None and slide["risk_level"] == "unknown"
        assert slide["sheet"] == index["sheets"][i // 4]["path"]
        assert not Path(slide["image"]).is_absolute()
        assert (out / slide["image"]).resolve() == src[i]
        with Image.open(out / slide["sheet"]) as sheet:
            assert sheet.size == (1280, 720)
            # 628x348 cells with an 8px gutter and 26px header. The whole
            # 572x322 fitted 16:9 rectangle must retain its exact source color.
            x, y = 8 + (i % 2) * 636, 8 + ((i // 2) % 2) * 356
            tile = sheet.crop((x + 28, y + 26, x + 600, y + 348))
            assert tile.getcolors() == [(572 * 322, (12, 204, i + 1))]
            strip = sheet.crop((x, y, x + 628, y + 26))
            assert strip.getextrema()[0][1] == 255  # white page label


def test_diff_risk_tags_and_effective_smoke_threshold(tmp_path):
    paths = images(tmp_path, 4)
    diff = dict(metrics=dict(min_global_ssim_threshold=.88, smoke_only=True),
                slides=[dict(page=i, global_ssim=s) for i, s in enumerate([.61, .75, .99, .97], 1)],
                problems=["slide 1 global SSIM 0.61 < threshold 0.7", "slide 4: missing ref (private)"],
                warnings=[dict(code="libreoffice_smoke_only", smoke_ssim_threshold=.70),
                          dict(code="low_text_bbox_ssim", page=3)])
    index = build_contact_sheets(paths, tmp_path / "review", diff_report=diff)
    assert index["high_risk_slides"] == [1, 3, 4]
    one, two, three, four = index["slides"]
    assert one["risk_level"] == "high" and one["ssim"] == .61
    assert one["reasons"] == ["low_global_ssim"]
    assert two["risk_level"] == "low" and not two["reasons"]
    assert three["reasons"] == ["low_text_bbox_ssim"]
    assert four["reasons"] == ["visual_diff"] and "private" not in json.dumps(index)
    with Image.open(tmp_path / "review/contact_01.png") as sheet:
        assert sheet.getpixel((8, 8)) != sheet.getpixel((644, 8))
        assert sheet.getpixel((8, 8)) == sheet.getpixel((8, 364))


def test_review_preview_ignores_stale_renders(tmp_path):
    images(tmp_path, 2)
    Image.new("RGB", (200, 100), "white").save(tmp_path / "ref.png")
    scene = dict(slides=[dict(page=1, ref_image="ref.png")])
    report = ppt_gate._review_slides(tmp_path, scene, "skipped", None)
    assert report["metrics"]["review_source"] == "ref_preview"
    index = json.loads((tmp_path / report["metrics"]["review_index"]).read_text(encoding="utf-8"))
    assert index["slides"][0]["image"] == "../ref.png"
    assert index["slide_count"] == 1 and not index["high_risk_slides"]


def test_gate_preserves_sheets_on_actual_diff_failure(tmp_path, monkeypatch, approval):
    pytest.importorskip("playwright.sync_api")
    src = tmp_path / "01.html"
    src.write_text(document(dict(page_id="one", claim="Test slide")), encoding="utf-8")

    def render(candidate, folder, **kwargs):
        folder.mkdir()
        Image.new("RGB", (1280, 720), "black").save(folder / "rnd_01.png")
        return dict(status="passed", metrics=dict(renderer="powerpoint_com", slides_rendered=1))

    monkeypatch.setattr(ppt_gate, "render_pptx", render)
    work = tmp_path / "work"
    gate = ppt_gate.run_pipeline(src, work, tmp_path / "out.pptx")
    assert gate["status"] == "failed" and gate["stages"]["visual_diff"]["status"] == "failed"
    assert gate["stages"]["contact_sheets"]["status"] == "passed"
    metrics = gate["metrics"]
    assert metrics["high_risk_slides"] == [1] and metrics["review_source"] == "rendered_pptx"
    assert metrics["contact_sheets"] == ["review/contact_01.png"]
    assert (work / metrics["contact_sheets"][0]).is_file()
    index = json.loads((work / metrics["review_index"]).read_text(encoding="utf-8"))
    assert index["slides"][0]["image"] == "../rendered/rnd_01.png"
    assert index["slides"][0]["ssim"] == gate["stages"]["visual_diff"]["slides"][0]["global_ssim"]
