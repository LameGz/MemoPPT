"""A compatibility COM provider must never grant PowerPoint visual verification."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import render_pptx
import visual_diff


@pytest.mark.parametrize("exe,provider", [("wpp.exe", "wps_com"), ("POWERPNT.EXE", "powerpoint_com"),
                                          ("unknown.exe", "unknown_com")])
def test_com_provider_is_classified_before_visual_gate(tmp_path, monkeypatch, exe, provider):
    (tmp_path / exe).touch()
    assert render_pptx._com_renderer(str(tmp_path)) == provider
    deck = tmp_path / "test.pptx"
    deck.touch()
    export = tmp_path / "rnd_01.png"
    export.touch()
    monkeypatch.setattr(render_pptx, "_render_via_powerpoint_com", lambda *a, **kw: (provider, [str(export)]))
    result = render_pptx.render_pptx(deck, tmp_path, prefer="com")
    assert result["status"] == "passed"
    assert result["metrics"]["renderer"] == provider
    assert result["metrics"]["smoke_only"] == (provider != "powerpoint_com")
    if provider != "powerpoint_com":
        assert result["warnings"][0]["code"] == provider + "_smoke_only"


@pytest.mark.parametrize("provider", ["wps_com", "unknown_com", "libreoffice", None, "powerpoint_com"])
def test_perfect_match_alone_is_insufficient_for_visual_verification(tmp_path, monkeypatch, provider):
    path = tmp_path / "scene.json"
    path.write_text(json.dumps({"slides": [{"page": 1, "ref_image": "ref.png", "elements": []}]}), encoding="utf-8")
    (tmp_path / "ref.png").touch()
    (tmp_path / "rnd_01.png").touch()
    monkeypatch.setattr(visual_diff, "compare_pair", lambda *a, **kw: {"global_ssim": 1, "min_text_bbox_ssim": 1})
    result = visual_diff.run_diff(path, tmp_path, tmp_path, renderer=provider)
    verified = provider == "powerpoint_com"
    assert result["status"] == ("passed" if verified or provider is None else "passed_smoke")
    assert result["metrics"]["visual_verified"] is verified
    if not verified and provider is not None:
        assert result["warnings"][0]["code"] == provider + "_smoke_only"
