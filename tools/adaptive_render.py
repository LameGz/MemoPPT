#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adaptive HTML template renderer & monotonic reflow FSM for Hermes (v3.5 M1).

Separates what the model decides (SlidePayload business semantics + fact IDs)
from deterministic layout geometry (Theme Tokens x 4 Parameterized Archetypes):
  - 4 Archetypes: narrative (cover/section/summary), metrics (kpi_row/compare/sequence),
    evidence_media (split_left/split_right), native_data (table/chart + insight).
  - Resolves `{"fact": "F12"}` against facts.json (zero number hallucination) and
    auto-emits fact_lock.json for downstream deck_lint.
  - Derives Theme Tokens + corporate Logo/footer safe-area margins automatically
    when `--base-pptx` is supplied.
  - Monotonic forward-only Reflow FSM (max 4 states, no backtracking, zero
    `overflow:hidden` text clipping, 92% fill target) using real Playwright DOM
    measurements; emits deterministic split points on severe overflow.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    KIT_VERSION,
    make_report,
    write_json,
)
from _taxonomy import intent_to_archetype, normalize_genre, normalize_intent  # noqa: E402
from ref_ingest import dissect_pptx  # noqa: E402

BUILTIN_THEMES: dict[str, dict[str, Any]] = {
    "executive_light": {
        "id": "executive_light",
        "bg": "#F8FAFC",
        "surface": "#FFFFFF",
        "surface_alt": "#EFF6FF",
        "border": "#CBD5E1",
        "accent": "#1D4ED8",
        "accent_soft": "#DBEAFE",
        "text": "#0F172A",
        "muted": "#475569",
        "font_major": "Microsoft YaHei",
        "font_minor": "Microsoft YaHei",
        "radius_px": 12,
    },
    "executive_dark": {
        "id": "executive_dark",
        "bg": "#0B1220",
        "surface": "#132036",
        "surface_alt": "#1A2C4A",
        "border": "#2A3F5F",
        "accent": "#4DA3FF",
        "accent_soft": "#1E3A5F",
        "text": "#F1F5F9",
        "muted": "#94A3B8",
        "font_major": "Microsoft YaHei",
        "font_minor": "Microsoft YaHei",
        "radius_px": 12,
    },
}

# Semantic-equivalent reflow alternates per variant (e.g. process_steps never becomes asymmetric bento!)
SEMANTIC_ALT_VARIANTS: dict[str, str | None] = {
    "kpi_row": "bento_grid",
    "process_steps": "snake_2row",
    "two_col_compare": None,
    "split_left": "split_compact",
    "split_right": "split_compact",
    "table_insight": None,
    "chart_insight": None,
    "cover": None,
    "section": None,
    "summary": "summary_2col",
}

# 85%-capacity character budgets communicated to Hermes BEFORE drafting
BUDGET_BY_ARCHETYPE: dict[str, dict[str, Any]] = {
    "narrative": {"claim_max_chars": 26, "subtitle_max_chars": 48, "head_max_chars": 16, "body_max_chars": 44, "max_items": 4},
    "metrics": {"claim_max_chars": 26, "head_max_chars": 12, "body_max_chars": 38, "max_items": 5},
    "evidence_media": {"claim_max_chars": 24, "head_max_chars": 12, "body_max_chars": 36, "max_items": 3, "media_aspect": "4:3"},
    "native_data": {"claim_max_chars": 26, "head_max_chars": 12, "body_max_chars": 34, "max_items": 3},
}


def compute_budget(intent: str, item_count: int = 3) -> dict[str, Any]:
    canon = normalize_intent(intent, strict=True)
    arch, var = intent_to_archetype(canon)
    base = dict(BUDGET_BY_ARCHETYPE[arch])
    if item_count >= 4 and arch == "metrics":
        base["body_max_chars"] = max(24, int(base["body_max_chars"] * 0.8))
    return {"intent": canon, "archetype": arch, "default_variant": var, "budget": base}


def _safe_css_font(name: str, fallback: str = "Microsoft YaHei") -> str:
    cleaned = re.sub(r'["\'<>\\;{}\r\n]', "", str(name or "")).strip()
    return cleaned or fallback


def _safe_css_color(val: str, fallback: str) -> str:
    s = str(val or "").strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", s):
        return s
    return fallback


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")


def derive_theme_and_safe_area(
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Derive Theme Tokens + 4-sided CSS safe-area margins (in 1280x720 px) from built-in or corporate --base-pptx."""
    safe = {"top": 44, "right": 52, "bottom": 44, "left": 52}
    if not base_pptx:
        if theme_id not in BUILTIN_THEMES:
            raise ValueError(f"unknown theme_id={theme_id!r}; available: {sorted(BUILTIN_THEMES)}")
        return dict(BUILTIN_THEMES[theme_id]), safe

    rep = dissect_pptx(base_pptx)
    if rep["status"] != "passed":
        raise ValueError(f"cannot inspect --base-pptx: {rep['problems']}")
    prof = rep["profile"]
    thm = prof.get("declared_identity", {}).get("theme", {})
    cs = thm.get("color_scheme") or {}
    fs = thm.get("font_scheme") or {}
    clr_map = thm.get("clr_map") or {}

    # Priority: Hans (Simplified Chinese) > ea > latin (fixes Office templates where ea is blank)
    maj_f = fs.get("major") or {}
    min_f = fs.get("minor") or {}
    maj = _safe_css_font(maj_f.get("Hans") or maj_f.get("ea") or maj_f.get("latin") or "Microsoft YaHei")
    mn = _safe_css_font(min_f.get("Hans") or min_f.get("ea") or min_f.get("latin") or maj)

    # Resolve master clrMap so dark templates (bg1="dk1", tx1="lt1") get light text on dark bg!
    bg1_key = clr_map.get("bg1", "lt1")
    bg2_key = clr_map.get("bg2", "lt2")
    tx1_key = clr_map.get("tx1", "dk1")
    tx2_key = clr_map.get("tx2", "dk2")
    is_dark = bg1_key in ("dk1", "dk2")
    base_theme = BUILTIN_THEMES["executive_dark" if is_dark else "executive_light"]

    theme = dict(base_theme)
    theme.update({
        "id": f"template:{Path(base_pptx).stem}",
        "bg": _safe_css_color(cs.get(bg1_key), base_theme["bg"]),
        "surface": _safe_css_color(cs.get(bg2_key), base_theme["surface"]),
        "surface_alt": _safe_css_color(cs.get(bg2_key), base_theme["surface_alt"]),
        "accent": _safe_css_color(cs.get(clr_map.get("accent1", "accent1")), base_theme["accent"]),
        "text": _safe_css_color(cs.get(tx1_key), base_theme["text"]),
        "muted": _safe_css_color(cs.get(tx2_key), base_theme["muted"]),
        "font_major": maj,
        "font_minor": mn,
    })

    # Compute 4-sided safe area from master/layout decorative chrome (logos, header/footer bars, side rails)
    for ch in prof.get("declared_identity", {}).get("master_chrome_shapes", []):
        bb = ch.get("bbox")
        if not bb:
            continue
        x, y, w, h = bb
        x_px, y_px, w_px, h_px = x * 1280.0, y * 720.0, w * 1280.0, h * 720.0
        # Top chrome band (e.g. corporate logo / header bar)
        if y_px + h_px <= 200 and h_px < 180:
            safe["top"] = min(210, max(safe["top"], int(round(y_px + h_px + 14))))
        # Bottom chrome band (e.g. corporate footer bar)
        elif y_px >= 520 and h_px < 180:
            safe["bottom"] = min(200, max(safe["bottom"], int(round(720 - y_px + 14))))
        # Left vertical sidebar / accent rail
        elif x_px + w_px <= 260 and w_px < 220 and h_px >= 200:
            safe["left"] = min(260, max(safe["left"], int(round(x_px + w_px + 16))))
        # Right vertical sidebar / accent rail
        elif x_px >= 1020 and w_px < 220 and h_px >= 200:
            safe["right"] = min(260, max(safe["right"], int(round(1280 - x_px + 16))))

    return theme, safe


def _resolve_fact_value(val: Any, facts: dict[str, Any], used_fact_numbers: set[str], errors: list[str], ctx: str) -> str:
    """Resolve `{"fact": "F12"}` into canonical display text and record into fact_lock whitelist."""
    if isinstance(val, dict) and "fact" in val:
        fid = str(val["fact"])
        if fid not in facts:
            errors.append(f"{ctx}: unknown fact reference {fid!r}")
            return f"[MISSING:{fid}]"
        rec = facts[fid]
        if isinstance(rec, dict):
            disp_raw = rec.get("display")
            val_raw = rec.get("value")
            unit = str(rec.get("unit") or "")
            if disp_raw is not None and str(disp_raw) != "":
                text = str(disp_raw)
            elif val_raw is not None and str(val_raw) != "":
                disp = str(val_raw)
                text = f"{disp}{unit}" if (unit and not disp.endswith(unit)) else disp
            else:
                text = ""
            if val_raw is not None and str(val_raw).strip() != "":
                used_fact_numbers.add(str(val_raw).strip())
        else:
            text = "" if rec is None else str(rec)
        if text:
            used_fact_numbers.add(text)
        return text
    return "" if val is None else str(val)


def _esc(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def _render_slide_html(
    slide: dict[str, Any],
    page_num: int,
    total_pages: int,
    theme: dict[str, Any],
    safe: dict[str, int],
    density: str,
    variant: str,
    facts: dict[str, Any],
    used_fact_numbers: set[str],
    errors: list[str],
    facts_supplied: bool = False,
    transparent_bg: bool = False,
) -> str:
    pid = str(slide.get("page_id") or f"p{page_num:02d}")
    intent = normalize_intent(str(slide.get("intent") or "metrics"), strict=True)
    arch, _ = intent_to_archetype(intent)

    claim = _resolve_fact_value(slide.get("claim") or slide.get("title") or "", facts, used_fact_numbers, errors, f"{pid}.claim")
    subtitle = _resolve_fact_value(slide.get("subtitle") or "", facts, used_fact_numbers, errors, f"{pid}.subtitle")
    source_note = str(slide.get("source_note") or "")
    notes = str(slide.get("notes") or "")

    # Density typography scale (strictly respects deck_lint.py minimum readable pt floors!)
    compact = density == "compact"
    title_px = 28 if compact else 34
    sub_px = 19 if compact else 20
    head_px = 16 if compact else 18
    body_px = 14 if compact else 16
    kpi_px = 38 if compact else 44
    gap_px = 16 if compact else 22
    pad_px = 16 if compact else 22

    bg_css = "transparent" if transparent_bg else theme["bg"]

    items_raw = slide.get("items") or []
    items: list[dict[str, Any]] = []
    for idx, it in enumerate(items_raw):
        if isinstance(it, str):
            items.append({"head": "", "metric": "", "body": it, "emphasis": False})
        elif isinstance(it, dict):
            items.append({
                "head": _resolve_fact_value(it.get("head") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].head"),
                "metric": _resolve_fact_value(it.get("metric") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].metric"),
                "body": _resolve_fact_value(it.get("body") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].body"),
                "emphasis": bool(it.get("emphasis")),
            })

    # Build main body HTML by archetype + variant (NEVER overflow:hidden on text slots!)
    body_html = ""
    if arch == "narrative":
        if variant == "cover":
            body_html = f"""
            <div class="cover-wrap">
              <div class="eyebrow" data-ppt-role="eyebrow">{_esc(slide.get('eyebrow') or 'PRESENTATION')}</div>
              <h1 class="cover-title" data-ppt-role="title">{_esc(claim)}</h1>
              {f'<h2 class="cover-sub" data-ppt-role="subtitle">{_esc(subtitle)}</h2>' if subtitle else ''}
            </div>"""
        elif variant == "section":
            body_html = f"""
            <div class="section-wrap">
              <div class="eyebrow" data-ppt-role="eyebrow">{_esc(slide.get('eyebrow') or f'SECTION {page_num:02d}')}</div>
              <h1 class="section-title" data-ppt-role="title">{_esc(claim)}</h1>
              {f'<p class="section-sub" data-ppt-role="subtitle">{_esc(subtitle)}</p>' if subtitle else ''}
            </div>"""
        else:
            cols = 2 if (variant == "summary_2col" or len(items) >= 4) else 1
            cards_html = []
            for i, it in enumerate(items, 1):
                cls = "card emphasis" if it["emphasis"] else "card"
                head_html = f'<div class="card-head">{_esc(it["head"])}</div>' if it["head"] else ""
                cards_html.append(
                    f'<div class="{cls}" data-ppt="card" data-ppt-name="sum-{i}">'
                    f'{head_html}<div class="card-body">{_esc(it["body"])}</div></div>'
                )
            body_html = f'<div class="grid cols-{cols}">{"".join(cards_html)}</div>'

    elif arch == "metrics":
        n = max(1, len(items))
        if variant == "two_col_compare":
            cols = 2
        elif variant in ("bento_grid", "snake_2row") and n >= 4:
            cols = 3 if n >= 5 else 2
        else:
            cols = min(n, 4)
        cards_html = []
        for i, it in enumerate(items, 1):
            cls = "card emphasis" if it["emphasis"] else "card"
            step_html = f'<div class="card-step" data-ppt-role="label">0{i}</div>' if intent == "sequence" else ""
            head_html = f'<div class="card-head">{_esc(it["head"])}</div>' if it["head"] else ""
            kpi_html = f'<div class="card-kpi" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
            b_html = f'<div class="card-body">{_esc(it["body"])}</div>' if it["body"] else ""
            cards_html.append(f'<div class="{cls}" data-ppt="card" data-ppt-name="m-{i}">{step_html}{head_html}{kpi_html}{b_html}</div>')
        body_html = f'<div class="grid cols-{cols}">{"".join(cards_html)}</div>'

    elif arch == "evidence_media":
        media = slide.get("media") or {}
        img_src = media.get("resolved_path") or media.get("src") or ""
        asset_id = media.get("asset_id") or ""
        try:
            ratio = float(media.get("ratio", 0.44))
        except (TypeError, ValueError):
            errors.append(f"{pid}.media.ratio must be numeric, got {media.get('ratio')!r}")
            ratio = 0.44
        media_pct = int(round(max(0.35, min(0.58, ratio)) * 100))
        right_side = (variant == "split_right")
        cards_html = []
        for i, it in enumerate(items, 1):
            cls = "card emphasis" if it["emphasis"] else "card"
            head_html = f'<div class="card-head">{_esc(it["head"])}</div>' if it["head"] else ""
            kpi_html = f'<div class="card-kpi-sm" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
            b_html = f'<div class="card-body">{_esc(it["body"])}</div>' if it["body"] else ""
            cards_html.append(f'<div class="{cls}" data-ppt="card" data-ppt-name="ev-{i}">{head_html}{kpi_html}{b_html}</div>')
        if img_src:
            aid_attr = f' data-asset-id="{_esc(asset_id)}"' if asset_id else ""
            media_block = f'<div class="media-slot"><img src="{_esc(img_src)}"{aid_attr} alt="{_esc(media.get("subject") or "")}" /></div>'
        else:
            media_block = f'<div class="card media-placeholder" data-ppt="card" data-ppt-name="media-ph"><div class="card-body">待补充实拍图：{_esc(media.get("subject") or "素材")}</div></div>'
        text_block = f'<div class="stack">{"".join(cards_html)}</div>'
        if right_side:
            grid_tpl = f"{100 - media_pct}% {media_pct}%"
            body_html = f'<div class="split" style="grid-template-columns: {grid_tpl};">{text_block}{media_block}</div>'
        else:
            grid_tpl = f"{media_pct}% {100 - media_pct}%"
            body_html = f'<div class="split" style="grid-template-columns: {grid_tpl};">{media_block}{text_block}</div>'

    elif arch == "native_data":
        vis = slide.get("visual") or {}
        vis_html = ""
        if intent == "table" or vis.get("type") == "table":
            tbl = vis.get("table") or slide.get("table") or {}
            headers = tbl.get("headers") or []
            rows = tbl.get("rows") or []
            th_html = "".join(f"<th>{_esc(h)}</th>" for h in headers)
            tr_html = []
            for r in rows:
                tds = []
                for c_idx, cell in enumerate(r):
                    cv = _resolve_fact_value(cell, facts, used_fact_numbers, errors, f"{pid}.table[{c_idx}]")
                    tds.append(f"<td>{_esc(cv)}</td>")
                tr_html.append(f"<tr>{''.join(tds)}</tr>")
            vis_html = f'<table class="data-table" data-ppt-name="tbl-1"><thead><tr>{th_html}</tr></thead><tbody>{"".join(tr_html)}</tbody></table>'
        else:
            ch = vis.get("chart") or slide.get("chart") or {}
            resolved_series = []
            for s_idx, ser in enumerate(ch.get("series") or []):
                vals = []
                for v in ser.get("values") or []:
                    if isinstance(v, dict) and "fact" in v:
                        fid = str(v["fact"])
                        _resolve_fact_value(v, facts, used_fact_numbers, errors, f"{pid}.chart.s{s_idx}")
                        if fid in facts:
                            rec = facts[fid]
                            raw_num = rec.get("value") if isinstance(rec, dict) else rec
                            try:
                                num_str = str(raw_num).strip().replace(",", "").rstrip("%％")
                                vals.append(float(num_str))
                            except (TypeError, ValueError):
                                errors.append(f"{pid}.chart.s{s_idx}: fact {fid!r} has non-numeric value {raw_num!r}")
                    else:
                        if facts_supplied:
                            errors.append(
                                f"{pid}.chart.s{s_idx}: literal chart value {v!r} is forbidden when --facts is active; use {{\"fact\": \"Fxx\"}}"
                            )
                        vals.append(v)
                resolved_series.append({"name": ser.get("name", f"S{s_idx+1}"), "values": vals, "color": ser.get("color") or theme["accent"]})
            payload_obj = {
                "type": ch.get("type") or "column",
                "title": ch.get("title") or "",
                "categories": ch.get("categories") or [],
                "series": resolved_series,
            }
            vis_html = (
                f'<div class="chart-slot" data-ppt="chart" data-ppt-name="chart-1">'
                f'<script type="application/json">{_safe_json_for_script(payload_obj)}</script>'
                f'<div class="chart-preview">{_esc(payload_obj["title"] or "Native Chart")}</div>'
                f'</div>'
            )
        side_cards = []
        for i, it in enumerate(items, 1):
            head_html = f'<div class="card-head">{_esc(it["head"])}</div>' if it["head"] else ""
            b_html = f'<div class="card-body">{_esc(it["body"])}</div>' if it["body"] else ""
            side_cards.append(f'<div class="card" data-ppt="card" data-ppt-name="ins-{i}">{head_html}{b_html}</div>')
        if side_cards:
            body_html = f'<div class="split" style="grid-template-columns: 62% 38%;">{vis_html}<div class="stack">{"".join(side_cards)}</div></div>'
        else:
            body_html = vis_html

    header_html = ""
    if variant not in ("cover", "section"):
        header_html = (
            f'<header class="slide-header">'
            f'<h1 class="slide-title" data-ppt-role="title">{_esc(claim)}</h1>'
            f'{f"<p class=slide-sub data-ppt-role=subtitle>{_esc(subtitle)}</p>" if subtitle else ""}'
            f'</header>'
        )

    footer_html = (
        f'<footer class="slide-footer">'
        f'<span class="source-note" data-ppt-role="footer">{_esc(source_note)}</span>'
        f'<span class="page-num" data-ppt-role="footer">{page_num:02d} / {total_pages:02d}</span>'
        f'</footer>'
    )
    media_h = max(240, min(420, 720 - safe["top"] - safe["bottom"] - (195 if compact else 180)))
    chart_h = max(240, min(390, 720 - safe["top"] - safe["bottom"] - 200))
    notes_html = f'<aside data-ppt="notes" style="display:none;">{_esc(notes)}</aside>' if notes else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; position: relative;
    background: {bg_css}; color: {theme['text']};
    font-family: "{theme['font_minor']}", "Microsoft YaHei", sans-serif;
    padding: {safe['top']}px {safe['right']}px {safe['bottom']}px {safe['left']}px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .slide-header {{ margin-bottom: {gap_px}px; }}
  .slide-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: {title_px}px; font-weight: 700; line-height: 1.22; color: {theme['text']}; }}
  .slide-sub {{ font-size: {sub_px}px; color: {theme['muted']}; margin-top: 6px; line-height: 1.35; }}
  .main-stage {{ flex: 1; display: flex; flex-direction: column; justify-content: center; min-height: 0; }}
  .cover-wrap, .section-wrap {{ display: flex; flex-direction: column; gap: 16px; justify-content: center; height: 100%; }}
  .eyebrow {{ font-size: 13px; font-weight: 700; letter-spacing: 2px; color: {theme['accent']}; text-transform: uppercase; }}
  .cover-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: 46px; font-weight: 700; line-height: 1.18; }}
  .cover-sub, .section-sub {{ font-size: 20px; color: {theme['muted']}; line-height: 1.4; max-width: 920px; }}
  .section-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: 40px; font-weight: 700; }}
  .grid {{ display: grid; gap: {gap_px}px; align-items: stretch; }}
  .cols-1 {{ grid-template-columns: 1fr; }}
  .cols-2 {{ grid-template-columns: repeat(2, 1fr); }}
  .cols-3 {{ grid-template-columns: repeat(3, 1fr); }}
  .cols-4 {{ grid-template-columns: repeat(4, 1fr); }}
  .split {{ display: grid; gap: {gap_px}px; align-items: stretch; }}
  .stack {{ display: flex; flex-direction: column; gap: {max(12, gap_px - 6)}px; justify-content: center; }}
  .card {{
    background: {theme['surface']}; border: 1px solid {theme['border']};
    border-radius: {theme['radius_px']}px; padding: {pad_px}px;
    display: flex; flex-direction: column; gap: 8px;
  }}
  .card.emphasis {{ background: {theme['surface_alt']}; border: 2px solid {theme['accent']}; }}
  .card-step {{ font-size: 13px; font-weight: 700; color: {theme['accent']}; letter-spacing: 1px; }}
  .card-head {{ font-size: {head_px}px; font-weight: 700; color: {theme['text']}; line-height: 1.3; }}
  .card-kpi {{ font-size: {kpi_px}px; font-weight: 700; color: {theme['accent']}; line-height: 1.12; }}
  .card-kpi-sm {{ font-size: {max(38, kpi_px - 6)}px; font-weight: 700; color: {theme['accent']}; line-height: 1.15; }}
  .card-body {{ font-size: {body_px}px; color: {theme['muted']}; line-height: 1.45; }}
  .media-slot {{ width: 100%; height: {media_h}px; border-radius: {theme['radius_px']}px; }}
  .media-slot img {{ width: 100%; height: {media_h}px; object-fit: cover; border-radius: {theme['radius_px']}px; display: block; }}
  .data-table {{ width: 100%; border-collapse: collapse; font-size: {body_px}px; }}
  .data-table th {{ background: {theme['accent']}; color: #FFFFFF; padding: 10px 12px; text-align: left; font-weight: 700; }}
  .data-table td {{ background: {theme['surface']}; color: {theme['text']}; padding: 10px 12px; border-bottom: 1px solid {theme['border']}; }}
  .chart-slot {{ width: 100%; height: {chart_h}px; background: {theme['surface']}; border: 1px solid {theme['border']}; border-radius: {theme['radius_px']}px; display: flex; align-items: center; justify-content: center; }}
  .chart-preview {{ font-size: 16px; color: {theme['muted']}; }}
  .slide-footer {{ display: flex; justify-content: space-between; align-items: center; margin-top: 14px; font-size: 12px; color: {theme['muted']}; }}
</style>
</head>
<body data-ppt-slide="{page_num}">
  {header_html}
  <main class="main-stage">{body_html}</main>
  {footer_html}
  {notes_html}
</body>
</html>
"""


_MEASURE_OVERFLOW_JS = r"""
(safeBottom) => {
  const maxY = 720 - safeBottom + 4;
  let overflowPx = 0;
  const stage = document.querySelector('.main-stage');
  const header = document.querySelector('.slide-header');
  const footer = document.querySelector('.slide-footer');
  if (stage) {
    overflowPx = Math.max(overflowPx, stage.scrollHeight - stage.clientHeight);
  }
  overflowPx = Math.max(overflowPx, document.body.scrollHeight - 720);
  if (footer) {
    const fr = footer.getBoundingClientRect();
    overflowPx = Math.max(overflowPx, fr.bottom - 720);
  }
  const cards = Array.from(document.querySelectorAll('.card'));
  let minCardTop = 720;
  let maxCardBottom = 0;
  for (const c of cards) {
    const r = c.getBoundingClientRect();
    minCardTop = Math.min(minCardTop, r.top);
    maxCardBottom = Math.max(maxCardBottom, r.bottom);
    if (c.scrollHeight > c.clientHeight + 2) {
      overflowPx = Math.max(overflowPx, c.scrollHeight - c.clientHeight);
    }
  }
  if (header && cards.length > 0) {
    const hr = header.getBoundingClientRect();
    if (minCardTop < hr.bottom + 4) {
      overflowPx = Math.max(overflowPx, (hr.bottom + 4) - minCardTop);
    }
  }
  if (footer && maxCardBottom > footer.getBoundingClientRect().top - 6) {
    overflowPx = Math.max(overflowPx, maxCardBottom - (footer.getBoundingClientRect().top - 6));
  }
  let fillRatio = 0.0;
  if (stage && stage.clientHeight > 0 && cards.length > 0) {
    const contentH = Math.max(0, maxCardBottom - minCardTop);
    fillRatio = Math.round((contentH / stage.clientHeight) * 1000) / 1000;
  }
  return {
    overflow_px: Math.round(overflowPx * 100) / 100,
    fill_ratio: fillRatio,
    max_y: Math.round(maxY * 100) / 100,
    body_scroll_h: document.body.scrollHeight,
  };
}
"""


def _normalize_facts_map(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        if "facts" in raw:
            return _normalize_facts_map(raw["facts"])
        return dict(raw)
    if isinstance(raw, list):
        out: dict[str, Any] = {}
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                out[str(item["id"])] = item
        return out
    return {}


def render_adaptive_deck(
    payload_path: str | Path,
    out_dir: str | Path,
    facts_path: str | Path | None = None,
    theme_id: str = "executive_light",
    base_pptx: str | Path | None = None,
    allow_overflow: bool = False,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    payload_abs = Path(payload_path).resolve()
    payload_root = payload_abs.parent
    p_doc = json.loads(payload_abs.read_text(encoding="utf-8"))
    genre = normalize_genre(str(p_doc.get("genre") or "executive_report"), strict=True)
    slides = p_doc.get("slides") or []
    if not slides:
        return make_report("adaptive_render", "failed", problems=["payload contains zero slides"])

    facts: dict[str, Any] = {}
    facts_supplied = False
    if facts_path and Path(facts_path).is_file():
        facts_supplied = True
        facts = _normalize_facts_map(json.loads(Path(facts_path).read_text(encoding="utf-8")))
    elif isinstance(p_doc.get("facts"), (dict, list)):
        facts_supplied = True
        facts = _normalize_facts_map(p_doc["facts"])

    eff_theme_id = str(p_doc.get("theme") or theme_id)
    theme, safe = derive_theme_and_safe_area(eff_theme_id, base_pptx=base_pptx)
    transparent_bg = base_pptx is not None

    out = Path(out_dir)
    html_dir = out / "html"
    html_dir.mkdir(parents=True, exist_ok=True)

    errors: list[str] = []
    warnings: list[dict[str, Any]] = []
    used_fact_numbers: set[str] = set()
    reflow_log: list[dict[str, Any]] = []
    needs_split_slides: list[dict[str, Any]] = []
    escape_hatch_count = 0

    # Rhythm guard: auto-rotate semantic variant if >2 consecutive slides use identical archetype
    prev_arch = ""
    streak = 0

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        try:
            total = len(slides)
            for idx, sl in enumerate(slides, 1):
                pid = str(sl.get("page_id") or f"p{idx:02d}")
                out_file = html_dir / f"{idx:02d}_{pid}.html"

                # L4 Escape Hatch: raw custom HTML (strictly max 1 per deck, confined to payload directory)
                if sl.get("raw_html_file"):
                    escape_hatch_count += 1
                    if escape_hatch_count > 1:
                        errors.append(f"{pid}: escape_hatch quota exceeded (max 1 raw_html_file per deck)")
                        continue
                    raw_ref = Path(str(sl["raw_html_file"]))
                    src_html = (raw_ref if raw_ref.is_absolute() else (payload_root / raw_ref)).resolve()
                    try:
                        src_html.relative_to(payload_root)
                    except ValueError:
                        errors.append(f"{pid}: raw_html_file {sl['raw_html_file']!r} escapes payload directory")
                        continue
                    if not src_html.is_file():
                        errors.append(f"{pid}: raw_html_file not found: {src_html}")
                        continue
                    out_file.write_text(src_html.read_text(encoding="utf-8"), encoding="utf-8")
                    reflow_log.append({"page": idx, "page_id": pid, "mode": "escape_hatch", "attempts": 1})
                    continue

                canon_intent = normalize_intent(str(sl.get("intent") or "metrics"), strict=True)
                arch, default_var = intent_to_archetype(canon_intent)
                req_var = (sl.get("hints") or {}).get("variant") or default_var

                streak = (streak + 1) if arch == prev_arch else 1
                prev_arch = arch
                if streak > 2:
                    alt_rhythm = SEMANTIC_ALT_VARIANTS.get(req_var)
                    if alt_rhythm and not (sl.get("hints") or {}).get("variant"):
                        req_var = alt_rhythm
                    warnings.append({"code": "rhythm_repetition", "page": idx, "page_id": pid, "archetype": arch, "streak": streak})

                # Monotonic forward-only FSM states (max 4 attempts, NO backtracking!)
                alt_var = SEMANTIC_ALT_VARIANTS.get(req_var)
                states: list[tuple[str, str]] = [("normal", req_var)]
                if alt_var:
                    states.append(("normal", alt_var))
                states.append(("compact", req_var))
                if alt_var:
                    states.append(("compact", alt_var))

                chosen_state = states[0]
                final_overflow = 0.0
                final_fill = 0.0
                attempts = 0
                for density, var in states[:4]:
                    attempts += 1
                    slide_errors: list[str] = []
                    rendered = _render_slide_html(
                        sl, idx, total, theme, safe, density, var, facts, used_fact_numbers, slide_errors,
                        facts_supplied=facts_supplied,
                        transparent_bg=transparent_bg,
                    )
                    if slide_errors:
                        errors.extend(slide_errors)
                        out_file.write_text(rendered, encoding="utf-8")
                        chosen_state = (density, var)
                        break
                    out_file.write_text(rendered, encoding="utf-8")
                    page.goto(out_file.resolve().as_uri(), wait_until="networkidle")
                    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                    meas = page.evaluate(_MEASURE_OVERFLOW_JS, safe["bottom"])
                    final_overflow = float(meas["overflow_px"])
                    final_fill = float(meas.get("fill_ratio") or 0.0)
                    chosen_state = (density, var)
                    # Fit if zero overflow AND (either <=92% fill or already in compact state with zero overflow)
                    if final_overflow <= 2.0 and (final_fill <= 0.92 or density == "compact"):
                        break

                entry = {
                    "page": idx,
                    "page_id": pid,
                    "intent": canon_intent,
                    "archetype": arch,
                    "final_density": chosen_state[0],
                    "final_variant": chosen_state[1],
                    "attempts": attempts,
                    "overflow_px": final_overflow,
                    "fill_ratio": final_fill,
                }
                if final_overflow > 2.0:
                    n_items = len(sl.get("items") or [])
                    split_at = n_items // 2 if n_items >= 2 else None
                    entry["needs_split"] = split_at is not None
                    entry["split_index"] = split_at
                    entry["needs_human"] = split_at is None
                    needs_split_slides.append(entry)
                    warnings.append({
                        "code": "slide_overflow_needs_split" if split_at else "slide_overflow_needs_human",
                        "page": idx,
                        "page_id": pid,
                        "overflow_px": final_overflow,
                        "split_index": split_at,
                    })
                reflow_log.append(entry)
        finally:
            browser.close()

    # Always emit fact_lock.json whenever --facts was supplied OR facts were referenced (never silent bypass!)
    fact_lock_path = out / "fact_lock.json"
    emit_fact_lock = facts_supplied or bool(used_fact_numbers)
    if emit_fact_lock:
        write_json(
            fact_lock_path,
            {
                "allowed_numbers": sorted(used_fact_numbers),
                "ignore_roles": ["footer", "eyebrow", "label"],
                "ignore_years": True,
            },
        )

    if errors:
        status = "failed"
    elif needs_split_slides and not allow_overflow:
        status = "needs_split"
        for ns in needs_split_slides:
            errors.append(
                f"{ns['page_id']}: overflow {ns['overflow_px']}px after {ns['attempts']} attempts "
                f"(split_index={ns.get('split_index')}, needs_human={ns.get('needs_human')})"
            )
    else:
        status = "passed"
    return make_report(
        "adaptive_render",
        status,
        problems=errors,
        warnings=warnings,
        metrics={
            "genre": genre,
            "theme": theme["id"],
            "slides_rendered": len(slides),
            "html_dir": str(html_dir),
            "fact_lock": str(fact_lock_path) if emit_fact_lock else None,
            "safe_area_px": safe,
            "needs_split_count": len(needs_split_slides),
            "escape_hatch_used": escape_hatch_count,
        },
        reflow=reflow_log,
        needs_split=needs_split_slides,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("budget", help="Query 85%-capacity character budget for an intent")
    p_b.add_argument("--intent", required=True)
    p_b.add_argument("--items", type=int, default=3)

    p_r = sub.add_parser("render", help="Render SlidePayload JSON into adaptive HTML slides with monotonic reflow")
    p_r.add_argument("payload", help="Path to payload.json")
    p_r.add_argument("-o", "--out-dir", required=True)
    p_r.add_argument("--facts", help="Optional facts.json for fact reference resolution")
    p_r.add_argument("--theme", default="executive_light")
    p_r.add_argument("--base-pptx", help="Optional corporate template .pptx (derives theme + safe area)")
    p_r.add_argument("--allow-overflow", action="store_true", help="Allow needs_split overflow slides (draft only)")

    args = ap.parse_args()
    try:
        if args.cmd == "budget":
            report = make_report("adaptive_render", "passed", metrics=compute_budget(args.intent, args.items))
        else:
            report = render_adaptive_deck(
                args.payload,
                args.out_dir,
                facts_path=args.facts,
                theme_id=args.theme,
                base_pptx=args.base_pptx,
                allow_overflow=args.allow_overflow,
            )
    except Exception as exc:
        report = make_report("adaptive_render", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
