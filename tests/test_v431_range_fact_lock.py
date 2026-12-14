from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from deck_lint import _extract_fact_numbers, _load_allowed_numbers, lint_scene
from html_fact_inject import inject_html_dir
from portable_preview import _verify_preview_facts


def test_extract_fact_numbers_handles_ranges_and_si_units_without_false_positives() -> None:
    assert _extract_fact_numbers("0.4-2um") == ["0.4", "2"]
    assert _extract_fact_numbers("0.4-2μm") == ["0.4", "2"]
    assert _extract_fact_numbers("0.4~2.0 mm") == ["0.4", "2"]
    assert _extract_fact_numbers("0.4–2.0um") == ["0.4", "2"]
    assert _extract_fact_numbers("10%-20%") == ["10%", "20%"]
    assert _extract_fact_numbers("-5~10°C") == ["-5", "10"]
    assert _extract_fact_numbers("延迟 100-200ms") == ["100", "200"]

    # Existing invariants preserved: model codes, negative deltas, versions, resolution tags
    assert _extract_fact_numbers("型号TF-3721良率提升") == []
    assert _extract_fact_numbers("YoY-12.5% 增长") == ["-12.5%"]
    assert _extract_fact_numbers("TF-3721-98.5%") == ["-98.5%"]
    assert _extract_fact_numbers("出货 2,023 台") == ["2023"]
    assert _extract_fact_numbers("MemoPPT v4.3.1 支持 4K 与 H200") == []


def test_load_allowed_numbers_unpacks_range_and_unit_formatted_values() -> None:
    allowed, _, _ = _load_allowed_numbers({
        "allowed_numbers": ["0.4-2", "0.4-2um", "10%-20%", "-5~10°C", "12.5ms", "42.0", "-8.5%"]
    })
    assert {"0.4", "2", "10%", "20%", "-5", "10", "12.5", "42", "-8.5%"} <= allowed
    assert "0.4-2um" not in allowed


def test_range_fact_lock_passes_end_to_end_and_blocks_fabricated_endpoints(tmp_path: Path) -> None:
    facts_p = tmp_path / "facts.json"
    facts_p.write_text(
        json.dumps(
            {
                "facts": {
                    "F1": {"value": "0.4-2", "unit": "um", "source": "spec"},
                    "F2": {"display": "0.4-2um", "source": "spec"},
                    "F3": {"value": "10%-20%", "source": "spec"},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    html_dir = tmp_path / "html"
    html_dir.mkdir()
    (html_dir / "01_spec.html").write_text(
        """<!doctype html><html><body>
        <h1 data-ppt-role="title">粒径控制指标</h1>
        <div data-ppt-role="body">实测范围 <span data-fact="F1"></span>（拆分：<span data-fact="F1" data-fact-mode="split"></span>）</div>
        <div data-ppt-role="body">目标窗口 <span data-fact="F2"></span>，良率波动 <span data-fact="F3"></span></div>
        </body></html>""",
        encoding="utf-8",
    )

    out_dir = tmp_path / "render"
    inj = inject_html_dir(html_dir, out_dir, facts_path=facts_p)
    assert inj["status"] == "passed", inj
    fact_lock = json.loads(Path(inj["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    rendered_html = (Path(inj["metrics"]["html_dir"]) / "01_spec.html").read_text(encoding="utf-8")

    # 1. portable_preview fact check passes cleanly on range facts
    _verify_preview_facts(rendered_html, "01_spec.html", fact_lock)

    # 2. deck_lint scene check passes cleanly on range facts
    scene_ok = tmp_path / "scene_ok.json"
    scene_ok.write_text(
        json.dumps(
            {
                "viewport": {"width": 1280, "height": 720},
                "slides": [
                    {
                        "page": 1,
                        "source_html": "01_spec.html",
                        "elements": [
                            {
                                "id": "t1",
                                "kind": "text",
                                "role": "body",
                                "text": "实测范围 0.4-2um，目标窗口 0.4-2μm，良率波动 10%-20%",
                                "bbox": {"x": 80, "y": 140, "w": 800, "h": 40},
                                "text_style": {"font_size_px": 18},
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    lint_ok = lint_scene(scene_ok, fact_lock=fact_lock)
    assert [p for p in lint_ok["problems"] if p["code"] == "ungrounded_number"] == []

    # 3. Fabricating a range endpoint ("0.4-9um") or unit-suffixed number ("999um") MUST still be blocked!
    scene_bad = tmp_path / "scene_bad.json"
    scene_bad.write_text(
        json.dumps(
            {
                "viewport": {"width": 1280, "height": 720},
                "slides": [
                    {
                        "page": 1,
                        "source_html": "01_spec.html",
                        "elements": [
                            {
                                "id": "t1",
                                "kind": "text",
                                "role": "body",
                                "text": "实测范围 0.4-9um，极限 999um",
                                "bbox": {"x": 80, "y": 140, "w": 800, "h": 40},
                                "text_style": {"font_size_px": 18},
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    lint_bad = lint_scene(scene_bad, fact_lock=fact_lock)
    bad_nums = {p["number"] for p in lint_bad["problems"] if p["code"] == "ungrounded_number"}
    assert {"9", "999"} <= bad_nums

    tampered_html = rendered_html.replace("0.4-2um", "0.4-9um", 1)
    with pytest.raises(ValueError, match="ungrounded_preview_number"):
        _verify_preview_facts(tampered_html, "01_spec.html", fact_lock)
