"""Offline rendering from navigation through late screenshot requests."""
import base64
import json
from pathlib import Path
import sys

from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from browser_policy import install_offline_policy
from test_design_plan_lint_and_feedback import approval  # noqa: F401 - byte identity fixture

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def page():
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            yield browser.new_page(service_workers="block")
        finally:
            browser.close()


def test_file_and_embedded_images(page, tmp_path):
    policy = install_offline_policy(page)
    local = tmp_path / "green.png"
    Image.new("RGB", (13, 11), "green").save(local)
    data = base64.b64encode(local.read_bytes()).decode("ascii")
    html = tmp_path / "local.html"
    html.write_text(f'<img src="green.png"><img src="data:image/png;base64,{data}">', encoding="utf-8")
    page.goto(html.as_uri())
    page.evaluate("""async () => {
      const blob = URL.createObjectURL(await (await fetch(document.images[1].src)).blob());
      const img = new Image(); document.body.append(img); img.src = blob; await img.decode();
    }""")
    assert page.evaluate("Array.from(document.images, i => i.naturalWidth)") == [13, 13, 13]
    assert policy.summary() == {"blocked_requests": 0, "blocked_urls": []}


def test_protocol_relative_on_file_page(page, tmp_path):
    policy = install_offline_policy(page.context)
    html = tmp_path / "remote.html"
    html.write_text('<img src="//127.0.0.1/remote.png">', encoding="utf-8")
    page.goto(html.as_uri())
    assert policy.blocked_urls == [dict(url="file://127.0.0.1/remote.png", resource_type="image")]
    assert page.evaluate("document.images[0].naturalWidth") == 0


def test_remote_styles_font_images_and_late_fetch(page, tmp_path):
    policy = install_offline_policy(page.context)
    html = tmp_path / "remote.html"
    html.write_text("""<base href="https://assets.invalid/"><style>
        @import url("https://assets.invalid/base.css");
        @font-face {font-family: remote; src:url(http://assets.invalid/head.woff2)}
        body {font:24px remote; background-image:url(//assets.invalid/bg.png)}
        </style>Test<img src="https://assets.invalid/remote.png">""", encoding="utf-8")
    page.goto(html.as_uri())
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.images[0].naturalWidth") == 0
    assert {(r["url"], r["resource_type"]) for r in policy.blocked_urls} == {
        ("https://assets.invalid/base.css", "stylesheet"),
        ("http://assets.invalid/head.woff2", "font"),
        ("https://assets.invalid/bg.png", "image"),
        ("https://assets.invalid/remote.png", "image"),
    }
    page.screenshot()
    with page.expect_event("requestfailed", predicate=lambda r: r.url.endswith("/late.png")):
        page.add_style_tag(content="body {background-image:url(https://assets.invalid/late.png)}")
        page.screenshot()
    assert policy.blocked_urls[-1] == dict(url="https://assets.invalid/late.png", resource_type="image")


@pytest.mark.parametrize("scheme", ["ws", "wss"])
def test_socket_never_connected(page, scheme):
    policy = install_offline_policy(page)
    url = scheme + "://assets.invalid/channel"
    # A mocked socket can open without a server. Its URL must reach the policy.
    assert page.evaluate("""url => new Promise(done => {
        setTimeout(() => done(false), 2500);
        const ws = new WebSocket(url);
        ws.onopen = () => { ws.close(); done(true); };
    })""", url)
    assert policy.blocked_urls == [dict(url=url, resource_type="websocket")]


def test_extractor_rejects_remote_image_and_reports_css(tmp_path, approval):
    from html_to_scene import extract_deck

    src = tmp_path / "01.html"
    src.write_text("""<style>body {background:url(https://assets.invalid/bg.png)}</style>
        <img width="160" height="120" src="https://assets.invalid/pic.png">""", encoding="utf-8")
    result = extract_deck(src, tmp_path / "out")
    assert result["status"] == "failed"
    assert any("remote HTTP(S)" in problem for problem in result["problems"])
    assert {w["url"] for w in result["warnings"] if w["code"] == "offline_resource_blocked"} == {
        "https://assets.invalid/pic.png", "https://assets.invalid/bg.png"}
    assert (tmp_path / "out/ref/ref_01.png").is_file()


def test_other_entrypoints_report_blocks(tmp_path, monkeypatch):
    import adaptive_render
    from pptx_text_coverage import _extract_html_units_playwright
    from template_fill import measurement_page
    from visual_critic import critique_html_dir

    url = "https://assets.invalid/pic.png"
    doc = f'<body>Local text<img src="{url}"></body>'
    src = tmp_path / "01.html"
    src.write_text(doc, encoding="utf-8")
    warning = dict(code="offline_resource_blocked", resource_type="image", url=url)
    with_page = dict(warning, page=1)
    notices = []
    assert _extract_html_units_playwright({1: src}, warnings=notices) == {1: ["Local text"]}
    assert notices == [with_page]
    with measurement_page(resource_warnings=notices) as preview:
        preview.set_content(doc)
    assert notices[-1] == warning
    assert with_page in critique_html_dir(src)["warnings"]
    payload = tmp_path / "payload.json"
    payload.write_text(json.dumps(dict(slides=[dict(intent="metrics")])), encoding="utf-8")
    monkeypatch.setattr(adaptive_render, "_render_slide_html", lambda *args, **kwargs: doc)
    report = adaptive_render.render_adaptive_deck(payload, tmp_path / "render")
    assert with_page in report["warnings"]
