"""v5.2 Workstream 1: consulting typography scale, heavy title channel, density discipline, inline-lead bullets,
borderless elevation, header-above-rule tinted columns, horizontal bracket callouts, nav/chart/footer polish."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_compiler  # noqa: E402
from block_compiler import BLOCK_COMPILER_VERSION, compile_block_graph_html  # noqa: E402
import block_graph  # noqa: E402


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


def _graph(style, blocks, relations=()):
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": style, "blocks": blocks, "relations": list(relations)}


STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#1F3A5F", "accent": "#2A9D8F",
    "accent_2": "#C2410C", "text": "#111827", "muted": "#4B5563",
}
KPMG_STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#E7F8FE", "primary": "#00338D", "accent": "#7213EA",
    "accent_2": "#1E49E2", "text": "#00338D", "muted": "#333333",
}
TITLE = {"id": "t", "kind": "text", "box": px(48, 24, 1184, 110), "props": {"variant": "title"}}


def _compile(graph, bindings, facts=None, **kw):
    return compile_block_graph_html(graph, bindings, fact_values=facts, **kw)


def _ps(html, bid):
    """``(style, inner)`` for every native ``<p>`` of block ``bid``."""
    return [(s, t) for _, s, t in _tags(html, bid)]


def _tags(html, bid):
    """``(attrs, style, inner)`` for every native ``<p>`` of block ``bid``."""
    return re.findall(rf'<p data-ppt-block-id="{bid}"([^>]*?)style="([^"]*)">(.*?)</p>', html)


def _num(style, prop):
    m = re.search(rf"(?:^|;){prop}:(-?[\d.]+)px", style)
    return float(m.group(1)) if m else None


def _weight(style):
    return int(re.search(r"font-weight:(\d+)", style).group(1))


def _frame_style(html, bid):
    m = re.search(rf'<div data-ppt="shape" data-ppt-block-id="{bid}"[^>]*part="frame" style="([^"]+)"', html)
    return m.group(1) if m else None


def _pipeline(tmp_path, html, facts):
    from deck_lint import lint_scene
    from html_fact_inject import inject_html_dir
    from html_to_scene import extract_deck
    from scene_to_pptx import build_pptx

    src = tmp_path / "source"
    src.mkdir()
    (src / "p01.html").write_text(html, encoding="utf-8")
    fp = tmp_path / "facts.json"
    fp.write_text(json.dumps({"facts": facts}, ensure_ascii=False), encoding="utf-8")
    report = inject_html_dir(src, tmp_path / "resolved", facts_path=fp)
    assert report["status"] == "passed", report["problems"]
    lock = json.loads(Path(report["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
    scene = extract_deck(report["metrics"]["html_dir"], tmp_path / "work", scale=1)
    assert scene["status"] == "passed", scene["problems"]
    path = tmp_path / "work" / scene["metrics"]["scene_path"]
    lint = lint_scene(path, fact_lock=lock)
    deck = tmp_path / "deck.pptx"
    build_pptx(path, deck)
    slide = json.loads(path.read_text(encoding="utf-8"))["slides"][0]
    with zipfile.ZipFile(deck) as z:
        xml = {n: z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml")}
    return lint, slide, path, xml


# ---------------------------------------------------------------------------
# block_graph contract
# ---------------------------------------------------------------------------

def _base():
    return _graph(STYLE, [TITLE, {"id": "n", "kind": "text", "box": px(48, 200, 600, 120),
                                  "props": {"variant": "prose"}}])


def test_contract_is_additive():
    assert BLOCK_COMPILER_VERSION == "2.0"
    assert "bracket" in block_graph.FRAMES
    assert {"none", "hairline", "tint", "solid", "bubble", "chevron", "elevated", "ruled", "accent_left",
            "dashed"} < set(block_graph.FRAMES)
    g = _base()
    g["blocks"][1]["frame"] = "bracket"
    assert block_graph.validate_block_graph(g)["blocks"][1]["frame"] == "bracket"
    assert "type_scale" not in block_graph.validate_block_graph(_base())["style"]


def test_type_scale_validation_and_bounds():
    ok = {"title_px": 40, "subtitle_px": 16, "heading_px": 18.5, "body_px": 14, "label_px": 11, "footer_px": 10}
    g = _base()
    g["style"] = {**STYLE, "type_scale": ok}
    out = block_graph.validate_block_graph(g)
    assert out["style"]["type_scale"] == ok
    assert block_graph.validate_block_graph(out) == out  # idempotent
    edges = {k: v for k, v in block_graph.TYPE_SCALE_BOUNDS.items()}
    assert edges == {"title_px": (24, 56), "subtitle_px": (13, 30), "heading_px": (14, 32), "body_px": (12, 24),
                     "label_px": (10, 18), "footer_px": (10, 16)}
    for key, (lo, hi) in edges.items():
        for good in (lo, hi):
            block_graph.validate_block_graph({**g, "style": {**STYLE, "type_scale": {key: good}}})
    bad = [{"title_px": 23}, {"title_px": 57}, {"subtitle_px": 12}, {"heading_px": 33}, {"body_px": 11},
           {"body_px": 25}, {"label_px": 9}, {"footer_px": 17}, {"title_px": "36"}, {"title_px": True},
           {"body_px": None}, {"body_px": float("nan")}, {"body_px": [14]}, {"kpi_px": 40}, {"font": 12},
           {"title_px": 36, "css": 1}, "large", ["title_px"], 36]
    for ts in bad:
        with pytest.raises(ValueError):
            block_graph.validate_block_graph({**g, "style": {**STYLE, "type_scale": ts}})


# ---------------------------------------------------------------------------
# Typography scale & density discipline
# ---------------------------------------------------------------------------

def _cards_graph(style=STYLE):
    return _graph(style, [
        TITLE,
        {"id": "a", "kind": "text", "box": px(48, 180, 360, 420), "frame": "elevated", "props": {"variant": "prose"}},
        {"id": "b", "kind": "text", "box": px(460, 180, 360, 420), "frame": "elevated", "props": {"variant": "prose"}},
    ])


CARD_BINDS = {"t": {"title": "三项能力共同决定转型速度", "subtitle": "以人才、技术与生态重塑企业竞争力"},
              "a": {"heading": "人才重塑", "body": "建立持续学习机制，让一线团队掌握新工具，并以季度节奏复盘成效。"},
              "b": {"heading": "全球协同", "body": "统一数据标准。"}}


def _title_style(html):
    title = [s for a, s, _ in _tags(html, "t") if 'data-ppt-role="title"' in a]
    assert len(title) == 1, _tags(html, "t")
    return title[0]


def test_consulting_type_scale_ratios_and_heavy_title():
    # Without a type scale the title keeps weight 700 (deck_lint stays warning-free without a heavy face).
    plain = _title_style(_compile(_cards_graph(), CARD_BINDS)["html"])
    assert _num(plain, "font-size") == 36 and _weight(plain) == 700 and "letter-spacing:-0.4px" in plain
    explicit = deepcopy(_cards_graph())
    explicit["blocks"][0]["props"]["title_weight"] = 800
    assert _weight(_title_style(_compile(explicit, CARD_BINDS)["html"])) == 800
    out = _compile(_cards_graph({**STYLE, "type_scale": {"body_px": 14}}), CARD_BINDS)
    assert out["fit_warnings"] == []
    html = out["html"]
    ts = _title_style(html)
    assert _num(ts, "font-size") == 36 and _weight(ts) == 800 and "letter-spacing:-0.4px" in ts
    assert re.search(r'<p data-ppt-block-id="t"[^>]*data-ppt-role="subtitle"[^>]*font-size:19px', html)
    sizes = {}
    for bid in ("a", "b"):
        (hs, _), (bs, _) = _ps(html, bid)
        assert _weight(hs) == 700 and _num(hs, "font-size") == 20
        assert _weight(bs) == 400 and _num(bs, "font-size") == 14
        assert _num(bs, "line-height") == 19  # crisp CJK lhr 1.32
        sizes[bid] = (_num(hs, "font-size"), _num(bs, "font-size"))
    body = sizes["a"][1]
    assert 36 / body >= 2.4 and sizes["a"][0] / body >= 1.35
    # Sibling cards keep identical type even though "b" holds a fraction of "a"'s copy.
    assert sizes["a"] == sizes["b"]


def test_type_scale_override_and_compact_subtitle_lead():
    style = {**STYLE, "type_scale": {"title_px": 40, "subtitle_px": 16, "heading_px": 22, "body_px": 15}}
    html = _compile(_cards_graph(style), CARD_BINDS)["html"]
    assert re.search(r'<p data-ppt-block-id="t"[^>]*data-ppt-role="title"[^>]*font-size:40px[^>]*font-weight:800', html)
    sub = re.search(r'<p data-ppt-block-id="t"[^>]*data-ppt-role="body"[^>]*style="([^"]+)"', html)
    assert sub and _num(sub.group(1), "font-size") == 16 and _weight(sub.group(1)) == 600
    assert 'data-ppt-role="subtitle"' not in html
    (hs, _), (bs, _) = _ps(html, "a")
    assert _num(hs, "font-size") == 22 and _num(bs, "font-size") == 15
    # The prop also requests the compact lead without a type scale.
    g = _cards_graph()
    g["blocks"][0]["props"]["subtitle_compact"] = True
    html2 = _compile(g, CARD_BINDS)["html"]
    assert re.search(r'<p data-ppt-block-id="t"[^>]*data-ppt-role="body"[^>]*font-size:16px[^>]*font-weight:600', html2)


def test_tall_cards_never_inflate_body_type():
    g = _graph(STYLE, [
        TITLE,
        {"id": "short", "kind": "text", "box": px(48, 160, 380, 500), "frame": "hairline",
         "props": {"variant": "prose"}},
        {"id": "el", "kind": "text", "box": px(460, 160, 380, 500), "frame": "elevated",
         "props": {"variant": "prose"}},
    ])
    html = _compile(g, {"t": {"title": "标题"}, "short": {"heading": "要点", "body": "一句简短说明。"},
                        "el": {"heading": "要点", "body": "一句简短说明。"}})["html"]
    (_, _), (body_short, _) = _ps(html, "short")
    assert _num(body_short, "font-size") == 16  # legacy prose body stays put in a void
    (hs, _), (bs, _) = _ps(html, "el")
    assert _num(hs, "font-size") == 20 and _num(bs, "font-size") == 14
    gap = _num(bs, "top") - (_num(hs, "top") + _num(hs, "line-height"))
    assert 9 <= gap <= 11  # only the paragraph gap relaxes (6 -> 10px)


# ---------------------------------------------------------------------------
# Inline bold lead-in bullets
# ---------------------------------------------------------------------------

BULLETS = {"items": [{"title": "合规自动化", "body": "以规则引擎替代人工核对。"},
                     {"title": "战略导航", "body": "把税务数据纳入经营决策。"},
                     {"title": "人才组合", "body": "组建复合团队。"},
                     {"title": "数据底座", "body": "统一口径与主数据。"}]}


def _bullet_graph(style=STYLE, **props):
    return _graph(style, [TITLE, {"id": "bl", "kind": "text", "box": px(48, 180, 520, 400),
                                  "props": {"variant": "bullets", **props}}])


@pytest.mark.parametrize("variant", [{"inline_lead": True}, {"bullet_style": "inline_lead"}, "dense"])
def test_inline_lead_bullets_are_single_compact_paragraphs(variant):
    if variant == "dense":
        g = _bullet_graph({**STYLE, "density": "dense"})
    else:
        g = _bullet_graph(**variant)
    out = _compile(g, {"t": {"title": "标题"}, "bl": BULLETS})
    assert out["fit_warnings"] == []
    html = out["html"]
    ps = _ps(html, "bl")
    assert len(ps) == 4
    for (style, inner), it in zip(ps, BULLETS["items"]):
        assert inner == f"<strong>{it['title']}：</strong>{it['body']}"
        assert _num(style, "font-size") == 14 and _weight(style) == 400
    markers = re.search(r'data-ppt-block-id="bl"[^>]*part="markers".*?</svg>', html).group(0)
    assert markers.count('r="2.8" fill="#1F3A5F"') == 4
    tops = [_num(s, "top") for s, _ in ps]
    assert max(b - a for a, b in zip(tops, tops[1:])) <= 30  # one line + tight gap per bullet


def test_legacy_bullet_styles_unchanged_without_inline_lead():
    html = _compile(_bullet_graph(bullet_style="dot"), {"t": {"title": "标题"}, "bl": BULLETS})["html"]
    ps = _ps(html, "bl")
    assert len(ps) == 8 and "<strong>" not in html
    assert re.search(r'data-ppt-block-id="bl"[^>]*part="markers".*?r="4"', html)
    inset = _compile(_bullet_graph(bullet_style="inset"), {"t": {"title": "标题"}, "bl": BULLETS})["html"]
    assert len(_ps(inset, "bl")) == 8 and 'rx="8"' in inset


# ---------------------------------------------------------------------------
# Borderless soft-elevation cards
# ---------------------------------------------------------------------------

def test_borderless_elevated_card_with_generous_padding():
    out = _compile(_cards_graph(), CARD_BINDS)
    html = out["html"]
    css = _frame_style(html, "a")
    assert "border:" not in css and "border-radius:4px;" in css and "box-shadow:" in css
    assert css.startswith("position:absolute;left:48px;top:180px;width:360px;height:420px;")
    (hs, _), _ = _ps(html, "a")
    assert _num(hs, "left") == 48 + 24 and _num(hs, "top") == 180 + 22 and _num(hs, "width") == 360 - 48
    # Opt back into the hairline border; custom radius.
    g = _cards_graph()
    g["blocks"][1]["props"]["borderless"] = False
    g["blocks"][2]["props"]["radius_px"] = 8
    html2 = _compile(g, CARD_BINDS)["html"]
    assert "border:1px solid" in _frame_style(html2, "a")
    assert "border-radius:8px;" in _frame_style(html2, "b") and "border:" not in _frame_style(html2, "b")
    # Narrow elevated cards keep the compact 18px gutter.
    g3 = _graph(STYLE, [TITLE, {"id": "s", "kind": "text", "box": px(48, 180, 220, 200), "frame": "elevated",
                                "props": {"variant": "prose"}}])
    html3 = _compile(g3, {"t": {"title": "标题"}, "s": {"heading": "要点", "body": "说明。"}})["html"]
    assert _num(_ps(html3, "s")[0][0], "left") == 48 + 18


# ---------------------------------------------------------------------------
# Header-above-rule + tinted body panel
# ---------------------------------------------------------------------------

def _ruled_graph(**props):
    cols = [{"id": f"col{i + 1}", "kind": "text", "box": px(48 + i * 400, 170, 370, 420), "frame": "ruled",
             "accent_role": "accent", "props": {"variant": "bullets", "inline_lead": True, **props}}
            for i in range(3)]
    return _graph(KPMG_STYLE, [TITLE, *cols])


RULED_BINDS = {"t": {"title": "税务职能的三项转型优先事项", "subtitle": "从合规走向价值创造"},
               **{f"col{i + 1}": {"heading": h, **BULLETS} for i, h in enumerate(("合规自动化", "战略导航", "人才组合"))}}


@pytest.mark.parametrize("props", [{"body_fill": "tint", "icon_kind": "check"}, {"header_above_rule": True}])
def test_header_above_rule_tinted_columns(props):
    out = _compile(_ruled_graph(**props), RULED_BINDS)
    assert out["fit_warnings"] == []
    html = out["html"]
    band = 76 if "icon_kind" in props else 36
    for i in (1, 2, 3):
        bid = f"col{i}"
        css = _frame_style(html, bid)
        top = _num(css, "top")
        assert top == 170 + band
        assert "background:#E7F8FE;" in css and "border-top:2px solid #7213EA;" in css
        assert "border-bottom:1.5px solid #7213EA;" in css
        heads = [s for a, s, t in _tags(html, bid) if 'part="header"' in a]
        assert [t for a, _, t in _tags(html, bid) if 'part="header"' in a] == [RULED_BINDS[bid]["heading"]]
        hs = heads[0]
        assert _weight(hs) == 700 and _num(hs, "font-size") == 20
        assert _num(hs, "top") + _num(hs, "line-height") <= top  # heading sits ABOVE the rule
        assert re.search(rf'<p data-ppt-block-id="{bid}"[^>]*part="header"[^>]*color:#7213EA', html)
        bullets = [s for s, t in _ps(html, bid) if t.startswith("<strong>")]
        assert len(bullets) == 4
        assert all(_num(s, "top") >= top + 14 and _num(s, "left") >= _num(css, "left") + 16 for s in bullets)
        assert all(_num(s, "top") + _num(s, "line-height") <= top + _num(css, "height") for s in bullets)
        icon = re.search(rf'<svg data-ppt="diagram" data-ppt-block-id="{bid}"[^>]*part="icon" style="[^"]*top:(\d+)px;'
                         rf'width:(\d+)px', html)
        if "icon_kind" in props:
            assert icon and int(icon.group(1)) == 170 and int(icon.group(2)) in (30, 31)
            assert int(icon.group(1)) + 30 <= _num(hs, "top")
        else:
            assert icon is None


def test_legacy_ruled_columns_unchanged():
    g = _ruled_graph()
    for b in g["blocks"][1:]:
        b["props"] = {"variant": "prose", "icon_kind": "check"}
    binds = {**RULED_BINDS, **{f"col{i}": {"heading": "要点", "body": "说明文字。"} for i in (1, 2, 3)}}
    html = _compile(g, binds)["html"]
    for i in (1, 2, 3):
        css = _frame_style(html, f"col{i}")
        assert "top:170px;" in css and "border-top:3px solid #7213EA;" in css
        assert not re.search(rf'data-ppt-block-id="col{i}"[^>]*part="header"', html)


# ---------------------------------------------------------------------------
# Horizontal bracket callout
# ---------------------------------------------------------------------------

def _bracket_graph():
    return _graph(STYLE, [
        TITLE,
        {"id": "br", "kind": "text", "box": px(48, 470, 1184, 110), "frame": "bracket", "accent_role": "accent",
         "props": {"variant": "note"}},
        {"id": "foot", "kind": "text", "box": px(48, 640, 1184, 56), "props": {"variant": "footer"}},
    ])


BRACKET_BINDS = {"t": {"title": "三大能力共同支撑规模化落地", "subtitle": "从试点走向运营"},
                 "br": {"heading": "核心结论", "body": "先以高频流程证明价值，再按统一治理框架扩大推广范围。"},
                 "foot": {"body": ["资料来源：行业高管调研、公开资料整理", "注：样本覆盖九个行业，按统一口径计算"]}}


def test_bracket_callout_markup():
    out = _compile(_bracket_graph(), BRACKET_BINDS)
    assert out["fit_warnings"] == []
    html = out["html"]
    svg = re.search(r'<svg data-ppt="diagram" data-ppt-block-id="br"[^>]*part="frame"[^>]*>(.*?)</svg>', html)
    assert svg
    inner = svg.group(1)
    block_compiler.sanitize_free_svg(inner)  # text-free vector primitives only
    assert "stroke-dasharray" in inner and 'fill="#FFFFFF"' in inner  # dashed line + canvas mask behind label
    assert 'data-ppt="shape" data-ppt-block-id="br"' not in html
    (hs, ht), (bs, bt) = _ps(html, "br")
    assert ht == "核心结论" and "text-align:center" in hs and _weight(hs) == 700 and 14 <= _num(hs, "font-size") <= 15
    assert bt.startswith("先以高频") and "text-align:center" in bs and _weight(bs) == 600
    assert _num(bs, "font-size") == 14 and _num(bs, "top") > _num(hs, "top") + _num(hs, "line-height")
    left = _num(hs, "left") + _num(hs, "width") / 2
    assert left == pytest.approx(48 + 1184 / 2, abs=2)
    feet = _ps(html, "foot")
    assert [t for _, t in feet] == BRACKET_BINDS["foot"]["body"]
    for s, _ in feet:
        assert _num(s, "font-size") == 12 and _num(s, "line-height") == 15
    assert 1 <= _num(feet[1][0], "top") - (_num(feet[0][0], "top") + 15) <= 3


def test_bracket_pipeline_passes_deck_lint_and_strict_topology(tmp_path):
    from topology_lint import lint_topology

    graph = _bracket_graph()
    out = _compile(graph, BRACKET_BINDS, page_id="p01")
    lint, slide, scene_path, xml = _pipeline(tmp_path, out["html"], {})
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    texts = [e for e in slide["elements"] if e["kind"] == "text" and e.get("block_id") == "br"]
    assert sorted(e["text"] for e in texts) == sorted([BRACKET_BINDS["br"]["heading"], BRACKET_BINDS["br"]["body"]])
    topo = lint_topology(scene_path, graph, strict=True)
    assert topo["status"] == "passed", topo["problems"]
    assert topo["missing_blocks"] == [] and topo["block_recall"] == 1.0


# ---------------------------------------------------------------------------
# Native chart payload defaults
# ---------------------------------------------------------------------------

CATS = ["制造", "零售", "金融", "能源"]
FACTS = {f"F{i + 1}": {"value": v, "unit": "%"} for i, v in enumerate([62, 48, 55, 41, 44, 35, 39, 30, 21, 18, 24, 15])}


def _chart(style=STYLE, **props):
    g = _graph(style, [TITLE, {"id": "ch", "kind": "chart", "box": px(48, 160, 1184, 440), "editable": "native_chart",
                               "props": {"chart_kind": "column_grouped", **props}}])
    binds = {"t": {"title": "标题"}, "ch": {"categories": CATS, "series": [
        {"name": n, "values": [{"fact": f"F{s * 4 + c + 1}"} for c in range(4)]}
        for s, n in enumerate(["领先者", "跟随者", "起步者"])]}}
    return g, binds


def _payload(html):
    return json.loads(re.search(r'<script type="application/json">(.*?)</script>', html).group(1))


@pytest.mark.parametrize("opt_in", ["type_scale", "chart_style"])
def test_consulting_chart_payload_defaults(opt_in):
    if opt_in == "type_scale":
        g, binds = _chart({**STYLE, "type_scale": {"body_px": 14}})
    else:
        g, binds = _chart(chart_style="consulting")
    out = _compile(g, binds, FACTS)
    assert out["fit_warnings"] == []
    p = _payload(out["html"])
    assert p["number_format"] == '0"%"' and p["legend"] == "right"
    assert p["data_labels"] is True and p["value_axis"] is False and p["gridlines"] is False
    assert p["gap_width"] == 65 and p["overlap"] == -12
    assert p["data_label_size_pt"] == 8.5 and p["data_label_bold"] is False
    assert re.fullmatch(r"#[0-9A-F]{6}", p["gridline_color"]) and re.fullmatch(r"#[0-9A-F]{6}", p["axis_color"])


def test_chart_payload_explicit_props_and_legacy_defaults():
    g, binds = _chart()
    p = _payload(_compile(g, binds, FACTS)["html"])
    assert p["gridlines"] is False and p["value_axis"] is False and p["gap_width"] == 65  # automatic consulting defaults
    assert p["number_format"] == '0"%"' and p["legend"] == "right" and p["overlap"] == -12
    g, binds = _chart(chart_style="consulting", data_labels=False, legend="bottom", number_format="0.0",
                      gap_width=80, overlap=0, data_label_size_pt=10, data_label_bold=True)
    p = _payload(_compile(g, binds, FACTS)["html"])
    assert p["data_labels"] is False and p["value_axis"] is True and p["gridlines"] is True
    assert (p["legend"], p["number_format"], p["gap_width"], p["overlap"]) == ("bottom", "0.0", 80, 0)
    assert p["data_label_size_pt"] == 10 and p["data_label_bold"] is True
    # Mixed units: no percent format is invented; single-series bar/column charts suppress redundant legend.
    mixed = {**FACTS, "F1": {"value": 62, "unit": "ms"}}
    g, binds = _chart()
    assert "number_format" not in _payload(_compile(g, binds, mixed)["html"])
    g["blocks"][1]["box"] = px(48, 160, 500, 440)
    binds["ch"]["series"] = binds["ch"]["series"][:1]
    p = _payload(_compile(g, binds, FACTS)["html"])
    assert p["legend"] == "none" and p["overlap"] == 0


# ---------------------------------------------------------------------------
# Navigation polish
# ---------------------------------------------------------------------------

def test_narrow_nav_rail_and_nav_strip_dividers():
    g = _graph(KPMG_STYLE, [
        {"id": "nav", "kind": "text", "box": px(48, 10, 1060, 40), "props": {"variant": "nav_strip", "active_index": 1}},
        {"id": "t", "kind": "text", "box": px(48, 60, 1060, 100), "props": {"variant": "title"}},
        {"id": "rail", "kind": "text", "box": [0.945, 0.0, 0.055, 1.0], "frame": "solid", "accent_role": "accent",
         "props": {"variant": "nav_rail", "active_index": 2, "native_frame": True}},
    ])
    binds = {"nav": {"items": ["概览", "现状", "目标", "路线"]}, "t": {"title": "标题"},
             "rail": {"items": ["概览", "现状", "优先事项", "路线图"]}}
    out = _compile(g, binds)
    assert out["fit_warnings"] == []
    html = out["html"]
    rail = _ps(html, "rail")
    assert len(rail) == 4
    x0 = 0.945 * 1280
    for s, _ in rail:
        assert _num(s, "font-size") == 12 and "text-align:center" in s and "color:#FFFFFF" in s
        assert _num(s, "left") >= x0 and _num(s, "left") + _num(s, "width") <= 1280
    deco = re.search(r'<svg data-ppt="diagram" data-ppt-block-id="rail"[^>]*part="nav"[^>]*>(.*?)</svg>', html).group(1)
    assert deco.count('height="1"') == 3  # dividers between the four items
    assert re.search(r'width="3" height="[\d.]+" rx="1.5" fill="#FFFFFF"', deco)  # active left-edge indicator
    nav = re.search(r'<svg data-ppt="diagram" data-ppt-block-id="nav"[^>]*part="nav"[^>]*>(.*?)</svg>', html).group(1)
    assert nav.count('width="1" height=') == 3 and 'height="1" fill=' in nav
    assert re.search(r'height="3" rx="1.5" fill="#00338D"', nav)


# ---------------------------------------------------------------------------
# End-to-end consulting page (deck_lint + strict topology)
# ---------------------------------------------------------------------------

def test_consulting_page_pipeline(tmp_path):
    from topology_lint import lint_topology

    graph = _ruled_graph(body_fill="tint", icon_kind="check")
    graph["style"] = {**KPMG_STYLE, "type_scale": {"subtitle_px": 16}}
    graph["blocks"][0]["box"] = px(48, 24, 1184, 120)
    graph["blocks"].append({"id": "foot", "kind": "text", "box": px(48, 640, 1184, 56), "props": {"variant": "footer"}})
    binds = {**RULED_BINDS, "foot": BRACKET_BINDS["foot"]}
    out = _compile(graph, binds, page_id="p01")
    assert out["fit_warnings"] == []
    lint, slide, scene_path, xml = _pipeline(tmp_path, out["html"], {})
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    texts = [e for e in slide["elements"] if e["kind"] == "text"]
    title = next(e for e in texts if e.get("block_id") == "t" and e["text"] == RULED_BINDS["t"]["title"])
    assert title["text_style"]["font_weight"] == 800
    topo = lint_topology(scene_path, graph, strict=True)
    assert topo["status"] == "passed", topo["problems"]
    assert topo["missing_blocks"] == [] and topo["block_recall"] == 1.0
