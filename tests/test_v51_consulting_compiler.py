"""v5.1 Workstream 1: consulting visual primitives, native HTML frames, native multi-series charts, honest trials."""

from __future__ import annotations

from collections import Counter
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
from block_compiler import (  # noqa: E402
    BLOCK_COMPILER_VERSION, _THEMES, _clause, compile_block_graph_html, synthetic_block_trial_cases,
)
import block_graph  # noqa: E402


def px(x, y, w, h):
    return [round(x / 1280, 4), round(y / 720, 4), round(w / 1280, 4), round(h / 720, 4)]


def _graph(style, blocks, relations=(), **extra):
    return {"schema": block_graph.SCHEMA_V2, "origin": "image_host_inferred", "geometry_basis": "host_estimated",
            "source_content": "excluded", "style": style, "blocks": blocks, "relations": list(relations), **extra}


BASE_STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#1F3A5F", "accent": "#2A9D8F",
    "accent_2": "#C2410C", "text": "#111827", "muted": "#4B5563",
}


# ---------------------------------------------------------------------------
# Reference blueprints (source-free structure learned from real consulting pages)
# ---------------------------------------------------------------------------

ACCENTURE_STYLE = {
    "tone": "light", "background": "#F7F7F7", "surface": "#FFFFFF", "primary": "#A100FF", "accent": "#7500C0",
    "accent_2": "#460073", "text": "#000000", "muted": "#4D4D4D", "font_family": "Graphik",
}


def accenture_graph():
    cards = []
    for i, (x, icon) in enumerate(zip((64, 460, 856), ("people", "globe", "chart"))):
        cards.append({"id": f"card{i + 1}", "kind": "text", "box": px(x, 220, 360, 400), "frame": "elevated",
                      "props": {"variant": "prose", "icon_kind": icon, "heading_color_role": "primary"}})
    return _graph(ACCENTURE_STYLE, [
        {"id": "kicker", "kind": "text", "box": px(64, 36, 480, 26), "props": {"variant": "kicker"}},
        {"id": "title", "kind": "text", "box": px(64, 70, 1100, 120),
         "props": {"variant": "title", "subtitle_color_role": "primary"}},
        *cards,
        {"id": "footer", "kind": "text", "box": px(64, 652, 1152, 32), "props": {"variant": "footer"}},
    ], source_ref={"doc_tag": "accenture_report", "page_num": 11, "purpose": "layout_learning"})


ACCENTURE_BINDINGS = {"blocks": {
    "kicker": {"body": "Total Enterprise Reinvention"},
    "title": {"title": "以人才、技术与生态重塑企业竞争力", "subtitle": "三项能力共同决定转型速度与可持续增长"},
    "card1": {"heading": "人才重塑", "body": "建立持续学习机制，让一线团队掌握新工具。"},
    "card2": {"heading": "全球协同", "body": "打通跨区域交付网络，统一数据与流程标准。"},
    "card3": {"heading": "价值度量", "body": "以业务成果衡量投入，滚动调整优先级。"},
    "footer": {"body": "资料来源：咨询项目访谈与公开资料整理"},
}}


KPMG_STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#E7F8FE", "primary": "#00338D", "accent": "#7213EA",
    "accent_2": "#1E49E2", "text": "#00338D", "muted": "#333333",
}


def kpmg_graph():
    cols = []
    for i, (x, icon) in enumerate(zip((48, 372, 696), ("check", "compass", "briefcase"))):
        cols.append({"id": f"col{i + 1}", "kind": "text", "box": px(x, 160, 300, 340), "frame": "ruled",
                     "accent_role": "accent", "props": {"variant": "prose", "icon_kind": icon}})
    return _graph(KPMG_STYLE, [
        {"id": "title", "kind": "text", "box": px(48, 32, 1000, 104), "props": {"variant": "title", "size": 32}},
        *cols,
        {"id": "rail", "kind": "text", "box": px(1180, 0, 100, 720), "frame": "solid", "accent_role": "accent",
         "props": {"variant": "nav_rail", "active_index": 2, "native_frame": True}},
        {"id": "callout", "kind": "text", "box": px(48, 524, 948, 120), "frame": "dashed",
         "props": {"variant": "prose"}},
        {"id": "footer", "kind": "text", "box": px(48, 664, 948, 32), "props": {"variant": "footer"}},
    ])


KPMG_BINDINGS = {"blocks": {
    "title": {"title": "税务职能的三项转型优先事项", "subtitle": "从合规走向价值创造"},
    "col1": {"heading": "合规自动化", "body": "以规则引擎替代人工核对，缩短申报周期并降低差错。"},
    "col2": {"heading": "战略导航", "body": "把税务数据纳入经营决策，提前识别政策变化影响。"},
    "col3": {"heading": "人才组合", "body": "组建懂业务、懂数据的复合团队，外部伙伴补位。"},
    "rail": {"items": ["概览", "现状", "优先事项", "路线图"]},
    "callout": {"heading": "关键提示", "body": "转型应从高频、高风险流程切入，先证明价值再扩大范围。"},
    "footer": {"body": "资料来源：行业调研与项目经验整理"},
}}


CAP_STYLE = {
    "tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#0070AD", "accent": "#12ABDB",
    "accent_2": "#0F5257", "text": "#1A1A1A", "muted": "#4A4A4A",
    "ladder": ["#0070AD", "#12ABDB", "#0F5257"],
}


def capgemini_graph():
    return _graph(CAP_STYLE, [
        {"id": "nav", "kind": "text", "box": px(48, 12, 1184, 40), "props": {"variant": "nav_strip", "active_index": 1}},
        {"id": "header", "kind": "text", "box": px(48, 62, 1184, 108), "frame": "accent_left",
         "props": {"variant": "title", "size": 30}},
        {"id": "chart", "kind": "chart", "box": px(48, 180, 1184, 404), "editable": "native_chart",
         "props": {"chart_kind": "column_grouped", "count": 9}},
        {"id": "banner", "kind": "text", "box": px(48, 596, 1184, 76), "frame": "solid", "accent_role": "accent_2",
         "props": {"variant": "note", "align": "left", "native_frame": True}},
        {"id": "footer", "kind": "text", "box": px(48, 684, 800, 28), "props": {"variant": "footer"}},
    ])


CAP_CATS = ["制造", "零售", "金融", "能源", "医疗", "电信", "公共", "汽车", "物流"]
CAP_SERIES = ["领先者", "跟随者", "起步者"]
CAP_FACTS = {f"F{i + 1}": {"value": v, "unit": "%", "source": "survey/v51"}
             for i, v in enumerate([62, 48, 55, 41, 58, 52, 37, 60, 45,
                                    44, 35, 39, 30, 41, 38, 26, 43, 33,
                                    21, 18, 24, 15, 22, 19, 12, 25, 17])}
CAP_BINDINGS = {"blocks": {
    "nav": {"items": ["概览", "成熟度", "投资", "人才", "行动"]},
    "header": {"title": "各行业生成式 AI 采用成熟度对比", "subtitle": "领先企业在九个行业均保持明显差距"},
    "chart": {"categories": CAP_CATS, "series": [
        {"name": CAP_SERIES[s], "values": [{"fact": f"F{s * 9 + c + 1}"} for c in range(9)]} for s in range(3)]},
    "banner": {"body": "领先者已将试点转化为规模化运营，跟随者需在治理与数据基础上加速补课。"},
    "footer": {"body": "资料来源：行业高管调研"},
}}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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
    return report, lint, slide, path, xml


def _all_elements(slide):
    out = []
    for el in slide["elements"]:
        out.append(el)
        out += el.get("children") or []
        out += el.get("child_shapes") or []
        out += el.get("accent_shapes") or []
    return out


def _compile(graph, bindings, facts=None, **kw):
    return compile_block_graph_html(graph, bindings, fact_values=facts, **kw)


def _top_level(html):
    return html.split("<body data-ppt-slide>", 1)[1].rsplit("</body>", 1)[0].split("\n")


# ---------------------------------------------------------------------------
# block_graph contract (strictly additive)
# ---------------------------------------------------------------------------

def test_vocabularies_are_additive_supersets():
    assert set(("none", "hairline", "tint", "solid", "bubble", "chevron")) < set(block_graph.FRAMES)
    assert {"elevated", "ruled", "accent_left", "dashed"} <= set(block_graph.FRAMES)
    assert {"hbar_compare", "vbar_trend", "progress", "column_grouped", "bar_grouped", "line_series"} == \
        set(block_graph.CHART_KINDS)
    assert len(block_graph.ICON_KINDS) == 16 and {"people", "globe", "chart", "check", "spark", "briefcase",
                                                     "heart", "compass"} <= set(block_graph.ICON_KINDS)
    assert {"kicker", "footer", "nav_strip", "nav_rail"} <= set(block_graph.TEXT_VARIANTS)
    assert BLOCK_COMPILER_VERSION == "2.0"
    assert set(block_graph.ICON_KINDS) == set(block_compiler._ICON_PATHS)


@pytest.mark.parametrize("frame", ["elevated", "ruled", "accent_left", "dashed"])
def test_new_frames_validate_and_emit_native_shape(frame):
    graph = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "card", "kind": "text", "box": px(40, 140, 600, 300), "frame": frame, "accent_role": "accent",
         "props": {"variant": "prose"}},
    ])
    assert block_graph.validate_block_graph(graph)["blocks"][1]["frame"] == frame
    out = _compile(graph, {"t": {"title": "标题"}, "card": {"heading": "要点", "body": "说明文字。"}})
    assert out["fit_warnings"] == []
    m = re.search(r'<div data-ppt="shape" data-ppt-block-id="card" data-ppt-block-kind="text" '
                  r'data-ppt-block-part="frame" style="([^"]+)"></div>', out["html"])
    assert m, out["html"]
    style = m.group(1)
    assert "position:absolute;left:40px;top:140px;width:600px;height:300px;" in style
    expect = {"elevated": "box-shadow:0 8px 24px rgba(15,23,42,0.09)", "ruled": "border-top:3px solid #2A9D8F",
              "accent_left": "border-left:4px solid #2A9D8F", "dashed": "border:1.5px dashed #2A9D8F"}[frame]
    assert expect in style
    assert not re.search(r'data-ppt-block-id="card"[^>]*part="frame"[^>]*viewBox', out["html"])


def test_legacy_frames_keep_svg_by_default_and_go_native_on_request():
    blocks = [{"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
              {"id": "a", "kind": "text", "box": px(40, 140, 380, 200), "frame": "hairline",
               "props": {"variant": "prose", "border_role": "accent"}},
              {"id": "b", "kind": "text", "box": px(450, 140, 380, 200), "frame": "tint",
               "props": {"variant": "prose"}},
              {"id": "c", "kind": "text", "box": px(860, 140, 380, 200), "frame": "solid",
               "props": {"variant": "note"}}]
    binds = {"t": {"title": "标题"}, "a": {"heading": "甲", "body": "说明。"}, "b": {"heading": "乙", "body": "说明。"},
             "c": {"body": "结论。"}}
    legacy = _compile(_graph(BASE_STYLE, blocks), binds)["html"]
    assert 'data-ppt="shape"' not in legacy
    assert re.search(r'data-ppt-block-id="a"[^>]*part="frame".*?stroke="#2A9D8F"', legacy)
    native_blocks = deepcopy(blocks)
    for b in native_blocks[1:]:
        b["props"]["native_frame"] = True
    native = _compile(_graph(BASE_STYLE, native_blocks), binds)["html"]
    for bid, css in (("a", "border:1px solid #2A9D8F;border-radius:12px;"), ("b", "border-radius:12px;"),
                     ("c", "background:#1F3A5F;border-radius:12px;")):
        assert re.search(rf'<div data-ppt="shape" data-ppt-block-id="{bid}"[^>]*style="[^"]*{re.escape(css)}', native)


def test_tint_prefers_brand_surface_over_muddy_mix():
    style = {**BASE_STYLE, "surface": "#E7F8FE"}
    blocks = [{"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
              {"id": "p", "kind": "text", "box": px(40, 140, 500, 200), "frame": "tint",
               "props": {"variant": "prose", "native_frame": True}},
              {"id": "q", "kind": "text", "box": px(600, 140, 500, 200), "frame": "tint",
               "props": {"variant": "prose", "native_frame": True, "fill": "tint"}}]
    binds = {"t": {"title": "标题"}, "p": {"heading": "甲", "body": "说明。"}, "q": {"heading": "乙", "body": "说明。"}}
    html = _compile(_graph(style, blocks), binds)["html"]
    assert re.search(r'data-ppt-block-id="p"[^>]*style="[^"]*background:#E7F8FE', html)
    assert not re.search(r'data-ppt-block-id="q"[^>]*style="[^"]*background:#E7F8FE', html)
    # A near-white surface on a near-white canvas keeps the legacy tinted mix (v5.0 behaviour).
    blocks[1]["props"].pop("native_frame")
    soft = _compile(_graph({**BASE_STYLE, "background": "#F6FBFD"}, blocks[:2]),
                    {k: binds[k] for k in ("t", "p")})["html"]
    assert 'fill="#FFFFFF"' not in re.search(r'data-ppt-block-id="p"[^>]*part="frame".*?</svg>', soft).group(0)


def test_style_font_family_and_validation():
    g = _graph({**BASE_STYLE, "font_family": "Source Han Sans-SC"}, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "n", "kind": "text", "box": px(40, 140, 600, 60), "props": {"variant": "note"}}])
    out = _compile(g, {"t": {"title": "标题"}, "n": {"body": "说明"}})
    assert 'font-family:"Source Han Sans-SC","Microsoft YaHei",Arial,sans-serif' in out["html"]
    for bad in ("Arial;}body{color:red", "url(x)", "", " Arial", "A" * 65, "Font\"Name", 12, "Arial,serif"):
        with pytest.raises(ValueError):
            block_graph.validate_block_graph({**g, "style": {**g["style"], "font_family": bad}})


def test_source_ref_provenance_is_source_free():
    g = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "n", "kind": "text", "box": px(40, 140, 600, 60), "props": {"variant": "note"}}])
    ok = block_graph.validate_block_graph({**g, "source_ref": {"doc_tag": "kpmg_tax.v2", "page_num": 17,
                                                                "purpose": "layout_learning"}})
    assert ok["source_ref"] == {"doc_tag": "kpmg_tax.v2", "page_num": 17, "purpose": "layout_learning"}
    assert block_graph.validate_block_graph(ok) == ok
    assert "source_ref" not in block_graph.validate_block_graph(g)
    bad_refs = [
        {"doc_tag": "C:/reports/kpmg.pdf", "page_num": 3}, {"doc_tag": "../secret", "page_num": 3},
        {"doc_tag": "reports\\kpmg", "page_num": 3}, {"doc_tag": "https://x.com/a", "page_num": 3},
        {"doc_tag": "a b", "page_num": 3}, {"doc_tag": "x" * 65, "page_num": 3}, {"doc_tag": "", "page_num": 3},
        {"doc_tag": "ok", "page_num": 0}, {"doc_tag": "ok", "page_num": 2001}, {"doc_tag": "ok", "page_num": "3"},
        {"doc_tag": "ok", "page_num": True}, {"doc_tag": "ok", "page_num": 3.0}, {"doc_tag": "ok"},
        {"doc_tag": "ok", "page_num": 3, "purpose": "has space"}, {"doc_tag": "ok", "page_num": 3, "author": "x"},
        {"doc_tag": "ok", "page_num": 3, "filename": "a.pdf"}, {"doc_tag": "ok", "page_num": 3, "text": "原文"},
        {"doc_tag": "ok", "page_num": 3, "source_path": "a"}, {"doc_tag": "ok", "page_num": 3, "ocr": "x"},
        {"doc_tag": "ok", "page_num": 3, "url": "x"}, {}, "kpmg", ["kpmg", 3],
    ]
    for ref in bad_refs:
        with pytest.raises(ValueError):
            block_graph.validate_block_graph({**g, "source_ref": ref})
    # Forbidden keys stay rejected at the top level too.
    for key in ("filename", "source_path", "text", "ocr"):
        with pytest.raises(ValueError):
            block_graph.validate_block_graph({**g, key: "x"})


def test_new_prop_vocabulary_is_validated():
    base = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "kicker"}},
        {"id": "n", "kind": "text", "box": px(40, 140, 600, 200), "props": {"variant": "prose", "icon_kind": "heart"}},
        {"id": "c", "kind": "chart", "box": px(680, 140, 560, 300), "props": {"chart_kind": "line_series"}}])
    block_graph.validate_block_graph(base)
    for idx, props, code in ((1, {"icon_kind": "logo"}, "invalid_icon_kind"),
                             (1, {"heading_color_role": "#FF0000"}, "invalid_block_color_role"),
                             (1, {"variant": "sidebar"}, "invalid_text_variant"),
                             (2, {"chart_kind": "pie"}, "invalid_chart_kind")):
        g = deepcopy(base)
        g["blocks"][idx]["props"] = props
        with pytest.raises(ValueError, match=code):
            block_graph.validate_block_graph(g)


def test_structural_similarity_reports_relations_flag():
    g = _graph(BASE_STYLE, [
        {"id": "a", "kind": "text", "box": px(40, 20, 500, 80)},
        {"id": "b", "kind": "text", "box": px(600, 20, 500, 80)}])
    s = block_graph.structural_similarity(g, {"a", "b"})
    assert s["has_relations"] is False and s["structural_score"] == 1.0
    g["relations"] = [{"from": "a", "to": "b", "kind": "leads_to"}]
    s = block_graph.structural_similarity(g, {"a"})
    assert s["has_relations"] is True and s["relation_recall"] == 0.0
    assert set(s) == {"required_blocks", "matched_blocks", "missing_blocks", "block_recall", "kind_recall",
                      "relation_recall", "structural_score", "has_relations"}


@pytest.mark.parametrize("icon", ["people", "globe", "chart", "check", "spark", "briefcase", "heart", "compass"])
def test_new_icons_are_text_free_vectors(icon):
    block_compiler.sanitize_free_svg(block_compiler._ICON_PATHS[icon])
    g = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "i", "kind": "icon", "box": px(400, 200, 400, 300), "props": {"icon_kind": icon}}])
    out = _compile(g, {"t": {"title": "标题"}, "i": {"label": "能力"}})
    glyph = re.search(r'data-ppt-block-id="i"[^>]*part="icon".*?</svg>', out["html"]).group(0)
    assert "<text" not in glyph and re.search(r"<(path|circle|rect)", glyph)


# ---------------------------------------------------------------------------
# Text variants and brand colour preservation
# ---------------------------------------------------------------------------

def test_text_variants_kicker_footer_nav_and_alignment():
    g = _graph(BASE_STYLE, [
        {"id": "nav", "kind": "text", "box": px(40, 10, 1200, 40), "props": {"variant": "nav_strip", "active_index": 2}},
        {"id": "kick", "kind": "text", "box": px(40, 60, 600, 26), "accent_role": "accent",
         "props": {"variant": "kicker"}},
        {"id": "rail", "kind": "text", "box": px(1140, 100, 140, 520), "props": {"variant": "nav_rail"}},
        {"id": "ban", "kind": "text", "box": px(40, 520, 1060, 70), "frame": "solid",
         "props": {"variant": "note", "align": "left"}},
        {"id": "ban2", "kind": "text", "box": px(40, 420, 1060, 70), "frame": "solid", "props": {"variant": "note"}},
        {"id": "foot", "kind": "text", "box": px(40, 660, 1000, 30), "props": {"variant": "footer"}},
    ])
    out = _compile(g, {"nav": {"items": ["概览", "现状", "目标", "路线"]}, "kick": {"body": "Strategy brief"},
                       "rail": {"items": ["第一部分", "第二部分", "第三部分"]}, "ban": {"body": "左对齐结论。"},
                       "ban2": {"body": "默认居中结论。"}, "foot": {"body": "资料来源：内部整理"}})
    html = out["html"]
    assert out["fit_warnings"] == []
    navs = re.findall(r'<p data-ppt-block-id="nav"[^>]*part="nav"[^>]*font-weight:(\d+);color:(#[0-9A-F]+)[^>]*>([^<]+)<',
                      html)
    assert [t for _, _, t in navs] == ["概览", "现状", "目标", "路线"]
    assert [w for w, _, _ in navs] == ["400", "400", "700", "400"] and navs[2][1] == "#1F3A5F"
    assert re.search(r'data-ppt-block-id="nav"[^>]*part="nav"[^>]*viewBox[^>]*>.*?height="3" rx="1.5" fill="#1F3A5F"',
                     html)
    assert re.search(r'<p data-ppt-block-id="kick"[^>]*font-size:1[345]px[^>]*font-weight:700;color:#[0-9A-F]+[^>]*>'
                     r'STRATEGY BRIEF<', html)
    assert re.search(r'<p data-ppt-block-id="foot" [^>]*data-ppt-role="label"[^>]*font-size:12px', html)
    assert len(re.findall(r'<p data-ppt-block-id="rail"', html)) == 3
    assert re.search(r'<p data-ppt-block-id="ban"[^>]*text-align:left', html)
    assert re.search(r'<p data-ppt-block-id="ban2"[^>]*text-align:center', html)


def test_title_subtitle_and_heading_colour_roles():
    g = accenture_graph()
    html = _compile(g, ACCENTURE_BINDINGS)["html"]
    sub = re.search(r'<p data-ppt-block-id="title"[^>]*data-ppt-role="subtitle"[^>]*color:(#[0-9A-F]+)', html)
    assert sub.group(1) == "#A100FF"
    heads = re.findall(r'<p data-ppt-block-id="card\d"[^>]*font-weight:700;color:(#[0-9A-F]+)', html)
    assert heads == ["#A100FF"] * 3
    # Non-primary accent role tints the subtitle even without an explicit role.
    g2 = deepcopy(g)
    g2["blocks"][1]["accent_role"] = "accent"
    g2["blocks"][1]["props"] = {"variant": "title"}
    html2 = _compile(g2, ACCENTURE_BINDINGS)["html"]
    assert re.search(r'data-ppt-role="subtitle"[^>]*color:#7500C0', html2)
    # Default primary subtitle stays muted (v5.0 behaviour).
    g2["blocks"][1]["accent_role"] = "primary"
    html3 = _compile(g2, ACCENTURE_BINDINGS)["html"]
    assert re.search(r'data-ppt-role="subtitle"[^>]*color:#4D4D4D', html3)


def test_tall_card_void_is_paced_and_compact_frame_trims():
    g = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "card", "kind": "text", "box": px(40, 140, 400, 420), "frame": "hairline",
         "props": {"variant": "prose"}},
        {"id": "flat", "kind": "text", "box": px(480, 140, 400, 420), "props": {"variant": "prose"}},
        {"id": "trim", "kind": "text", "box": px(920, 140, 320, 420), "frame": "elevated",
         "props": {"variant": "prose", "compact_frame": True, "min_height_px": 120}},
    ])
    binds = {"t": {"title": "标题"}, "card": {"heading": "要点", "body": "一句简短说明。"},
             "flat": {"heading": "要点", "body": "一句简短说明。"}, "trim": {"heading": "要点", "body": "一句简短说明。"}}
    out = _compile(g, binds)
    html = out["html"]
    assert out["fit_warnings"] == []
    assert re.search(r'<p data-ppt-block-id="card"[^>]*font-size:21px', html)
    assert re.search(r'<p data-ppt-block-id="flat"[^>]*font-size:17px', html)  # unframed: unchanged
    h = int(re.search(r'data-ppt-block-id="trim"[^>]*part="frame" style="[^"]*height:(\d+)px', html).group(1))
    assert 120 <= h < 300


def test_inline_card_icon_shifts_text_below():
    html = _compile(accenture_graph(), ACCENTURE_BINDINGS)["html"]
    for i in (1, 2, 3):
        icon = re.search(rf'<svg data-ppt="diagram" data-ppt-block-id="card{i}"[^>]*part="icon" '
                         rf'style="position:absolute;left:\d+px;top:(\d+)px;width:(\d+)px;height:(\d+)px"[^>]*>(.*?)</svg>',
                         html)
        assert icon and icon.group(2) in ("38", "39") and 'stroke="#A100FF"' in icon.group(4)
        text_top = min(int(t) for t in re.findall(rf'<p data-ppt-block-id="card{i}"[^>]*top:(\d+)px', html))
        assert text_top >= int(icon.group(1)) + 38


# ---------------------------------------------------------------------------
# Stats and data honesty
# ---------------------------------------------------------------------------

def _stat_graph(frame="none", **props):
    return _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "s", "kind": "stat", "box": px(40, 160, 1200, 180), "frame": frame,
         "props": {"direction": "row", **props}}])


STAT_BINDS = {"t": {"title": "标题"}, "s": {"items": [{"label": "营收", "fact": "F1"}, {"label": "利润", "fact": "F2"},
                                                     {"label": "客户", "fact": "F3"}]}}
STAT_FACTS = {"F1": {"value": 42, "unit": "%"}, "F2": {"value": 18, "unit": "%"}, "F3": {"value": 7, "unit": "%"}}


def test_stat_row_without_frame_is_an_editorial_strip():
    out = _compile(_stat_graph(), STAT_BINDS, STAT_FACTS)
    html = out["html"]
    assert out["fit_warnings"] == []
    cells = re.search(r'data-ppt-block-id="s"[^>]*part="cells".*?</svg>', html).group(0)
    assert 'rx="10"' not in cells  # no full-height hollow tint boxes
    assert cells.count('width="44" height="3"') == 3 and cells.count('width="1" height=') == 2
    sizes = [int(s) for s in re.findall(r'<p data-ppt-block-id="s"[^>]*data-ppt-role="kpi"[^>]*font-size:(\d+)px', html)]
    assert len(sizes) == 3 and min(sizes) > 34
    tinted = _compile(_stat_graph(cell_frame="tint"), STAT_BINDS, STAT_FACTS)["html"]
    assert re.search(r'data-ppt-block-id="s"[^>]*part="cells".*?rx="10"', tinted)


def _vbar_heights(html, bid="v"):
    plot = re.search(rf'data-ppt-block-id="{bid}"[^>]*part="plot".*?</svg>', html).group(0)
    return [float(h) for h in re.findall(r'height="([\d.]+)" rx="4" fill="url', plot)]


def test_vbar_trend_is_strictly_proportional():
    g = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "v", "kind": "chart", "box": px(40, 140, 600, 420), "props": {"chart_kind": "vbar_trend"}}])
    binds = {"t": {"title": "标题"}, "v": {"items": [{"label": "甲", "fact": "F1"}, {"label": "乙", "fact": "F2"}]}}
    out = _compile(g, binds, {"F1": {"value": 20, "unit": "%"}, "F2": {"value": 40, "unit": "%"}})
    h1, h2 = _vbar_heights(out["html"])
    assert h1 / h2 == pytest.approx(0.5, abs=0.01)  # not 0.18-inflated (would be ~0.59)


@pytest.mark.parametrize("facts", [
    None,  # values unknown
    {"F1": {"value": 20, "unit": "%"}, "F2": {"value": 40, "unit": "ms"}},  # mixed units
    {"F1": {"value": -5, "unit": "%"}, "F2": {"value": 40, "unit": "%"}},  # signed values
])
def test_ratios_refuse_to_invent_rank_trends(facts):
    g = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "v", "kind": "chart", "box": px(40, 140, 600, 420), "props": {"chart_kind": "vbar_trend"}},
        {"id": "h", "kind": "chart", "box": px(680, 140, 560, 200), "props": {"chart_kind": "hbar_compare"}}])
    items = [{"label": "甲", "fact": "F1"}, {"label": "乙", "fact": "F2"}]
    out = _compile(g, {"t": {"title": "标题"}, "v": {"items": items}, "h": {"items": items}}, facts)
    assert "bar_ratio_unknown:v" in out["fit_warnings"] and "bar_ratio_unknown:h" in out["fit_warnings"]
    h1, h2 = _vbar_heights(out["html"])
    assert h1 == h2
    bars = re.search(r'data-ppt-block-id="h"[^>]*part="bars".*?</svg>', out["html"]).group(0)
    fills = re.findall(r'<rect x="[\d.]+" y="[\d.]+" width="([\d.]+)"', bars)[1::2]
    assert fills[0] == fills[1]


# ---------------------------------------------------------------------------
# Native multi-series charts
# ---------------------------------------------------------------------------

def test_native_chart_payload_and_fact_bindings():
    out = _compile(capgemini_graph(), CAP_BINDINGS, CAP_FACTS)
    html = out["html"]
    assert out["fit_warnings"] == []
    m = re.search(r'<div data-ppt="chart" data-ppt-block-id="chart" data-ppt-block-kind="chart" '
                  r'data-ppt-block-part="plot" style="position:absolute;left:\d+px;top:\d+px;width:\d+px;height:\d+px;'
                  r'color:#[0-9A-F]+"><script type="application/json">(.*?)</script></div>', html)
    assert m
    payload = json.loads(m.group(1))
    assert payload["type"] == "column" and payload["categories"] == CAP_CATS
    assert [s["name"] for s in payload["series"]] == CAP_SERIES
    assert [s["color"] for s in payload["series"]] == CAP_STYLE["ladder"]
    assert all(isinstance(v, dict) and set(v) == {"fact"} for s in payload["series"] for v in s["values"])
    assert payload["data_labels"] is True and payload["gridlines"] is True and payload["gap_width"] == 120
    assert set(out["fact_ids"]) == set(CAP_FACTS)
    assert out["native_charts"] == [{"block_id": "chart", "type": "column", "categories": 9, "series": 3}]
    assert not re.search(r'data-ppt-block-id="chart"[^>]*data-ppt="diagram"|<svg[^>]*data-ppt-block-id="chart"', html)


@pytest.mark.parametrize("kind,ctype", [("bar_grouped", "bar"), ("line_series", "line")])
def test_native_chart_kinds_and_auto_detection(kind, ctype):
    g = capgemini_graph()
    g["blocks"][2]["props"]["chart_kind"] = kind
    payload = json.loads(re.search(r'<script type="application/json">(.*?)</script>',
                                   _compile(g, CAP_BINDINGS, CAP_FACTS)["html"]).group(1))
    assert payload["type"] == ctype and ("gap_width" in payload) == (ctype == "bar")
    # series + categories bindings on a legacy chart kind still produce a native chart (no fake bars).
    g["blocks"][2]["props"]["chart_kind"] = "hbar_compare"
    out = _compile(g, CAP_BINDINGS, CAP_FACTS)
    assert 'data-ppt="chart"' in out["html"] and not re.search(r'data-ppt-block-id="chart"[^>]*part="bars"',
                                                                out["html"])


def test_native_chart_rejects_invalid_series_and_flags_literals():
    g = capgemini_graph()
    for bad in ({"categories": CAP_CATS, "series": []},
                {"categories": [], "series": [{"name": "A", "values": []}]},
                {"categories": CAP_CATS, "series": [{"name": "A", "values": [{"fact": "F1"}] * 8}]},
                {"categories": CAP_CATS, "series": [{"name": "A", "values": ["12"] * 9}]},
                {"series": [{"name": "A", "values": [{"fact": "F1"}] * 9}]}):
        out = _compile(g, {**CAP_BINDINGS["blocks"], "chart": bad}, CAP_FACTS)
        assert "chart_series_invalid:chart" in out["fit_warnings"] and 'data-ppt="chart"' not in out["html"]
    literal = {"categories": CAP_CATS, "series": [{"name": "A", "values": list(range(1, 10))}]}
    out = _compile(g, {**CAP_BINDINGS["blocks"], "chart": literal}, CAP_FACTS)
    assert "chart_ungrounded_literal:chart" in out["fit_warnings"]
    trial = _compile(g, {**CAP_BINDINGS["blocks"], "chart": literal}, CAP_FACTS, trial_mode=True)
    assert "chart_ungrounded_literal:chart" not in trial["fit_warnings"]
    with pytest.raises(ValueError, match="invalid_fact_id"):
        _compile(g, {**CAP_BINDINGS["blocks"], "chart": {"categories": ["a"], "series": [
            {"name": "A", "values": [{"fact": "bad id"}]}]}})
    hostile = {"categories": ["</script><script>alert(1)</script>"], "series": [{"name": "A", "values": [{"fact": "F1"}]}]}
    html = _compile(g, {**CAP_BINDINGS["blocks"], "chart": hostile}, CAP_FACTS)["html"]
    assert "<script>alert" not in html and html.count("</script>") == 1


# ---------------------------------------------------------------------------
# Honest synthetic trial fills
# ---------------------------------------------------------------------------

def _authored_strings():
    out = set()
    for _, th in _THEMES:
        for v in th.values():
            for s in (v if isinstance(v, tuple) else (v,)):
                if isinstance(s, str):
                    out |= {s, _clause(s)}
        out.add(th.get("short_formula", ""))
    return out


def _strings(obj, key=None):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in ("fact", "unit"):
                yield from _strings(v, k)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v, key)
    elif isinstance(obj, str):
        yield obj


@pytest.mark.parametrize("make", [accenture_graph, kpmg_graph, capgemini_graph], ids=["accenture", "kpmg", "capgemini"])
def test_trial_cases_never_truncate_copy(make):
    graph = make()
    authored = _authored_strings()
    cases = synthetic_block_trial_cases(graph)
    assert [c["name"] for c in cases] == ["short_cn_en", "long_stress", "cross_domain_transfer"]
    for case in cases:
        assert case["trial_shrunk_blocks"] == 0 and case["shrunk_blocks"] == [] and case["shrink_rounds"] == 0
        for s in _strings(case["bindings"]):
            assert s in authored, s  # complete authored copy only, never a mid-string cut
        out = compile_block_graph_html(graph, case["bindings"], trial_mode=True, fact_values=case["facts"]["facts"])
        assert out["fit_warnings"] == case["fit_warnings"] == [], (case["name"], out["fit_warnings"])
        assert set(out["fact_ids"]) == set(case["facts"]["facts"])
    chart = cases[0]["bindings"]["blocks"].get("chart")
    if chart:
        assert len(chart["categories"]) == 9 and len(chart["series"]) == 3
        assert all(set(v) == {"fact"} for s in chart["series"] for v in s["values"])


def test_overflow_is_reported_not_hidden_and_legacy_shrink_is_explicit():
    tiny = _graph(BASE_STYLE, [
        {"id": "t", "kind": "text", "box": px(40, 20, 1200, 80), "props": {"variant": "title"}},
        {"id": "x", "kind": "text", "box": px(40, 140, 60, 30), "frame": "hairline", "props": {"variant": "prose"}}])
    honest = synthetic_block_trial_cases(tiny)
    for case in honest:
        assert case["trial_shrunk_blocks"] == 0
        assert case["copy_tiers"].get("x") == block_compiler._TIERS[-1]
        assert any(w.endswith(":x") for w in case["fit_warnings"])  # the overflow stays visible
    legacy = synthetic_block_trial_cases(tiny, allow_shrink=True)
    for case in legacy:
        assert case["shrunk_blocks"] == ["x"] and case["shrink_rounds"] >= 1 and case["trial_shrunk_blocks"] == 1


def test_trial_bindings_cover_every_new_kind():
    g = _graph(BASE_STYLE, [
        {"id": "nav", "kind": "text", "box": px(40, 8, 1200, 40), "props": {"variant": "nav_strip", "count": 5}},
        {"id": "kick", "kind": "text", "box": px(40, 56, 600, 26), "props": {"variant": "kicker"}},
        {"id": "card", "kind": "text", "box": px(40, 100, 360, 300), "frame": "ruled",
         "props": {"variant": "prose", "icon_kind": "spark"}},
        {"id": "col", "kind": "chart", "box": px(420, 100, 560, 300), "props": {"chart_kind": "bar_grouped"}},
        {"id": "rail", "kind": "text", "box": px(1000, 100, 240, 300), "frame": "tint",
         "props": {"variant": "nav_rail"}},
        {"id": "line", "kind": "chart", "box": px(40, 420, 940, 220), "props": {"chart_kind": "line_series",
                                                                                 "count": 6, "series_count": 2}},
        {"id": "dash", "kind": "text", "box": px(1000, 420, 240, 220), "frame": "dashed", "props": {"variant": "note"}},
        {"id": "foot", "kind": "text", "box": px(40, 660, 1200, 30), "props": {"variant": "footer"}},
    ])
    for case in synthetic_block_trial_cases(g):
        b = case["bindings"]["blocks"]
        assert len(b["nav"]["items"]) == 5 and len(b["rail"]["items"]) == 4
        assert b["kick"]["body"] and b["foot"]["body"].startswith("资料来源")
        assert len(b["col"]["series"]) == 3 and len(b["col"]["categories"]) == 4
        assert len(b["line"]["series"]) == 2 and all(len(s["values"]) == 6 for s in b["line"]["series"])
        assert case["fit_warnings"] == [], (case["name"], case["fit_warnings"])


# ---------------------------------------------------------------------------
# Real pipeline: html_fact_inject -> html_to_scene -> deck_lint -> scene_to_pptx
# ---------------------------------------------------------------------------

def test_accenture_elevated_cards_render_native_shadow_and_brand_purple(tmp_path):
    graph = accenture_graph()
    out = _compile(graph, ACCENTURE_BINDINGS, page_id="p01")
    assert out["fit_warnings"] == []
    html = out["html"]
    assert html.count('data-ppt="shape"') == 3 and html.count("box-shadow:0 8px 24px") == 3
    assert "#A100FF" in html
    for top in _top_level(html):
        assert re.match(r'<(p|svg|div) ', top) and "data-ppt-block-id=" in top
    report, lint, slide, scene_path, xml = _pipeline(tmp_path, html, {})
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    els = _all_elements(slide)
    frames = [e for e in els if e["kind"] == "shape" and e.get("block_part") == "frame"]
    assert sorted(e["block_id"] for e in frames) == ["card1", "card2", "card3"]
    assert all(e["block_kind"] == "text" and e["box_style"]["shadow"] for e in frames)
    texts = [e for e in els if e["kind"] == "text"]
    assert any(e["text_style"]["color"].upper() == "#A100FF" and e.get("block_id") == "title" for e in texts)
    assert any(e["text_style"]["font_family"] == "Graphik" for e in texts)
    slide_xml = next(v for k, v in xml.items() if re.fullmatch(r"ppt/slides/slide\d+\.xml", k))
    assert slide_xml.count("<a:outerShdw") >= 3
    assert "A100FF" in slide_xml


def test_kpmg_ruled_columns_rail_and_dashed_callout(tmp_path):
    from topology_lint import lint_topology

    graph = kpmg_graph()
    out = _compile(graph, KPMG_BINDINGS, page_id="p01")
    assert out["fit_warnings"] == []
    html = out["html"]
    assert len(re.findall(r'data-ppt-block-id="col\d"[^>]*part="frame" style="[^"]*border-top:3px solid #7213EA;'
                          r'border-bottom:1.5px solid #7213EA;', html)) == 3
    assert re.search(r'<div data-ppt="shape" data-ppt-block-id="rail"[^>]*style="[^"]*background:#7213EA', html)
    assert re.search(r'data-ppt-block-id="callout"[^>]*part="frame" style="[^"]*border:1.5px dashed #00338D', html)
    heads = re.findall(r'<p data-ppt-block-id="col\d"[^>]*font-weight:700;color:(#[0-9A-F]+)', html)
    assert heads == ["#7213EA"] * 3  # ruled + accent role: brand-coloured headings
    report, lint, slide, scene_path, xml = _pipeline(tmp_path, html, {})
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    els = _all_elements(slide)
    edges = Counter((e["block_id"], e["edge_side"]) for e in els if e.get("role") == "accent-edge")
    for i in (1, 2, 3):
        assert edges[(f"col{i}", "top")] == 1 and edges[(f"col{i}", "bottom")] == 1
    assert all(e["box_style"]["fill"]["hex"].upper() == "#7213EA" for e in els if e.get("role") == "accent-edge")
    rail = [e for e in els if e["kind"] == "shape" and e.get("block_id") == "rail" and e.get("block_part") == "frame"]
    assert rail and rail[0]["box_style"]["fill"]["hex"].upper() == "#7213EA"
    rail_text = [e for e in els if e["kind"] == "text" and e.get("block_id") == "rail"]
    assert len(rail_text) == 4 and all(e["text_style"]["color"].upper() == "#FFFFFF" for e in rail_text)
    slide_xml = next(v for k, v in xml.items() if re.fullmatch(r"ppt/slides/slide\d+\.xml", k))
    assert "7213EA" in slide_xml
    topo = lint_topology(scene_path, graph, strict=True)
    assert topo["missing_blocks"] == [] and topo["block_recall"] == 1.0


def test_capgemini_native_clustered_column_chart_in_pptx(tmp_path):
    graph = capgemini_graph()
    out = _compile(graph, CAP_BINDINGS, CAP_FACTS, page_id="p01")
    assert out["fit_warnings"] == []
    html = out["html"]
    assert re.search(r'<p data-ppt-block-id="banner"[^>]*text-align:left', html)
    assert re.search(r'data-ppt-block-id="header"[^>]*part="frame" style="[^"]*border-left:4px solid #0070AD', html)
    report, lint, slide, scene_path, xml = _pipeline(tmp_path, html, CAP_FACTS)
    assert report["metrics"]["charts_resolved"] == 1
    assert lint["status"] == "passed" and not lint["problems"], lint["problems"]
    assert not [p for p in lint["problems"] if "ungrounded" in p["code"]]
    charts = [e for e in slide["elements"] if e["kind"] == "chart"]
    assert len(charts) == 1 and charts[0]["block_id"] == "chart" and charts[0]["chart_type"] == "column"
    assert charts[0]["categories"] == CAP_CATS
    assert [s["values"] for s in charts[0]["series"]] == [
        [float(CAP_FACTS[f"F{s * 9 + c + 1}"]["value"]) for c in range(9)] for s in range(3)]
    chart_xml = [v for k, v in xml.items() if k.startswith("ppt/charts/chart")]
    assert len(chart_xml) == 1
    cx = chart_xml[0]
    assert "<c:barChart>" in cx and '<c:barDir val="col"/>' in cx and '<c:grouping val="clustered"/>' in cx
    assert cx.count("<c:ser>") == 3
    assert len(re.findall(r'<c:cat>.*?<c:ptCount val="9"/>', cx, re.S)) == 3
    for colour in CAP_STYLE["ladder"]:
        assert colour[1:] in cx
    nav = [e for e in _all_elements(slide) if e["kind"] == "text" and e.get("block_id") == "nav"]
    assert [e["text"] for e in nav] == CAP_BINDINGS["blocks"]["nav"]["items"]
