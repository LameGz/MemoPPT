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
from browser_policy import install_offline_policy  # noqa: E402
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
    "wireframe": {"id":"wireframe", "bg":"#FFFFFF", "surface":"#F8FAFC", "surface_alt":"#F8FAFC",
                  "border":"#CBD5E1","accent":"#1E293B","accent_soft":"#F8FAFC","text":"#1E293B",
                  "muted":"#475569","font_major":"Microsoft YaHei","font_minor":"Microsoft YaHei","radius_px":6},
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


def _blend_hex(hex_a: str, hex_b: str, weight_a: float) -> str:
    """Linear RGB blend: weight_a * hex_a + (1 - weight_a) * hex_b."""
    a = hex_a.lstrip("#")
    b = hex_b.lstrip("#")
    if len(a) != 6 or len(b) != 6:
        return hex_a
    ra, ga, ba = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    rb, gb, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    r = int(round(ra * weight_a + rb * (1.0 - weight_a)))
    g = int(round(ga * weight_a + gb * (1.0 - weight_a)))
    bl = int(round(ba * weight_a + bb * (1.0 - weight_a)))
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, bl)):02X}"


def generate_tokens_css(theme: dict[str, Any], safe: dict[str, int]) -> str:
    """Emit CSS custom properties (tokens.css) from derived theme + corporate safe area for LLM HTML authoring."""
    dark = theme if str(theme.get("id", "")).startswith("template:") else BUILTIN_THEMES["executive_dark"]
    return (
        "/* Auto-generated by agent-to-ppt-kit v3.5 — DO NOT hardcode conflicting palette/safe margins */\n"
        ":root {\n"
        f"  --ppt-bg: {theme['bg']};\n"
        f"  --ppt-surface: {theme['surface']};\n"
        f"  --ppt-surface-alt: {theme['surface_alt']};\n"
        f"  --ppt-border: {theme['border']};\n"
        f"  --ppt-accent: {theme['accent']};\n"
        f"  --ppt-accent-2: {theme.get('accent_2', theme['accent'])};\n"
        "  --ppt-fs-title: 32px; --ppt-fs-subtitle: 22px; --ppt-fs-body: 18px; --ppt-fs-label: 14px; --ppt-fs-kpi: 40px;\n"
        f"  --ppt-accent-soft: {theme.get('accent_soft', theme['surface_alt'])};\n"
        f"  --ppt-text: {theme['text']};\n"
        f"  --ppt-muted: {theme['muted']};\n"
        f"  --ppt-font-major: \"{theme['font_major']}\", \"Microsoft YaHei\", sans-serif;\n"
        f"  --ppt-font-minor: \"{theme['font_minor']}\", \"Microsoft YaHei\", sans-serif;\n"
        f"  --ppt-radius: {theme.get('radius_px', 12)}px;\n"
        f"  --ppt-safe-top: {safe['top']}px;\n"
        f"  --ppt-safe-right: {safe['right']}px;\n"
        f"  --ppt-safe-bottom: {safe['bottom']}px;\n"
        f"  --ppt-safe-left: {safe['left']}px;\n"
        "}\n"
        f'[data-slide-tone="dark"] {{ --ppt-bg: {dark["bg"]}; --ppt-text: {dark["text"]}; '
        f'--ppt-surface: {dark["surface"]}; --ppt-muted: {dark["muted"]}; }}\n'
    )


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

    bg_col = _safe_css_color(cs.get(bg1_key), base_theme["bg"])
    surf_col = _safe_css_color(cs.get(bg2_key), base_theme["surface"])
    acc_col = _safe_css_color(cs.get(clr_map.get("accent1", "accent1")), base_theme["accent"])
    txt_col = _safe_css_color(cs.get(tx1_key), base_theme["text"])
    mut_col = _safe_css_color(cs.get(tx2_key), base_theme["muted"])
    border_col = _blend_hex(txt_col, bg_col, 0.16 if not is_dark else 0.20)
    surf_alt_col = _blend_hex(acc_col, surf_col, 0.08 if not is_dark else 0.14)
    acc_soft_col = _blend_hex(acc_col, bg_col, 0.12 if not is_dark else 0.18)

    theme = dict(base_theme)
    theme.update({
        "id": f"template:{Path(base_pptx).stem}",
        "bg": bg_col,
        "surface": surf_col,
        "surface_alt": surf_alt_col,
        "border": border_col,
        "accent": acc_col,
        "accent_2": _safe_css_color(cs.get(clr_map.get("accent2", "accent2")), acc_col),
        "accent_soft": acc_soft_col,
        "text": txt_col,
        "muted": mut_col,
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


def _render_cover_deco_svg(accent: str, border: str) -> str:
    """Pure geometric architectural SVG accent (zero <text>, keeps native_char_ratio=1.0)."""
    return (
        f'<div class="deco-svg" data-ppt="diagram" data-ppt-name="cover-deco">'
        f'<svg viewBox="0 0 360 220" width="340" height="205" xmlns="http://www.w3.org/2000/svg">'
        f'<defs><linearGradient id="cg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{_esc(accent)}" stop-opacity="0.32"/>'
        f'<stop offset="100%" stop-color="{_esc(accent)}" stop-opacity="0.03"/></linearGradient></defs>'
        f'<rect x="10" y="10" width="340" height="200" rx="14" fill="url(#cg)" stroke="{_esc(border)}" stroke-width="1.2"/>'
        f'<circle cx="245" cy="110" r="78" fill="none" stroke="{_esc(accent)}" stroke-opacity="0.28" stroke-width="1.5"/>'
        f'<circle cx="245" cy="110" r="52" fill="none" stroke="{_esc(accent)}" stroke-opacity="0.48" stroke-width="2" stroke-dasharray="6 5"/>'
        f'<circle cx="245" cy="110" r="24" fill="{_esc(accent)}" fill-opacity="0.22" stroke="{_esc(accent)}" stroke-width="2.2"/>'
        f'<line x1="36" y1="54" x2="178" y2="54" stroke="{_esc(accent)}" stroke-width="3" stroke-linecap="round"/>'
        f'<line x1="36" y1="74" x2="144" y2="74" stroke="{_esc(accent)}" stroke-opacity="0.45" stroke-width="2" stroke-linecap="round"/>'
        f'<rect x="36" y="104" width="128" height="10" rx="5" fill="{_esc(accent)}" fill-opacity="0.24"/>'
        f'<rect x="36" y="104" width="96" height="10" rx="5" fill="{_esc(accent)}"/>'
        f'<rect x="36" y="128" width="128" height="10" rx="5" fill="{_esc(accent)}" fill-opacity="0.18"/>'
        f'<rect x="36" y="128" width="72" height="10" rx="5" fill="{_esc(accent)}" fill-opacity="0.72"/>'
        f'<rect x="36" y="152" width="128" height="10" rx="5" fill="{_esc(accent)}" fill-opacity="0.14"/>'
        f'<rect x="36" y="152" width="112" height="10" rx="5" fill="{_esc(accent)}" fill-opacity="0.5"/>'
        f'<circle cx="245" cy="110" r="7" fill="{_esc(accent)}"/>'
        f'<circle cx="297" cy="110" r="5" fill="{_esc(accent)}" fill-opacity="0.8"/>'
        f'<circle cx="193" cy="110" r="5" fill="{_esc(accent)}" fill-opacity="0.8"/>'
        f'</svg></div>'
    )


def _render_sequence_track_svg(n_steps: int, accent: str, border: str) -> str:
    """Connected horizontal milestone pipeline SVG (zero <text>, keeps native_char_ratio=1.0)."""
    n = max(2, min(n_steps, 5))
    w = 1140
    h = 44
    y = 22
    step_w = w / n
    xs = [int(round(step_w * (i + 0.5))) for i in range(n)]
    lines = [
        f'<line x1="{xs[0]}" y1="{y}" x2="{xs[-1]}" y2="{y}" stroke="{_esc(border)}" stroke-width="4" stroke-linecap="round"/>',
        f'<line x1="{xs[0]}" y1="{y}" x2="{xs[-1]}" y2="{y}" stroke="{_esc(accent)}" stroke-opacity="0.55" stroke-width="2.5" stroke-dasharray="10 6"/>',
    ]
    for i in range(n - 1):
        mx = (xs[i] + xs[i + 1]) // 2
        lines.append(
            f'<polygon points="{mx-6},{y-6} {mx+7},{y} {mx-6},{y+6}" fill="{_esc(accent)}" fill-opacity="0.85"/>'
        )
    for i, cx in enumerate(xs):
        fill_op = "1.0" if i == 0 else "0.22"
        lines.append(
            f'<circle cx="{cx}" cy="{y}" r="13" fill="{_esc(accent)}" fill-opacity="{fill_op}" stroke="{_esc(accent)}" stroke-width="2.5"/>'
            f'<circle cx="{cx}" cy="{y}" r="5" fill="{"#FFFFFF" if i == 0 else _esc(accent)}"/>'
        )
    return (
        f'<div class="seq-track" data-ppt="diagram" data-ppt-name="seq-track">'
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">'
        f'{"".join(lines)}</svg></div>'
    )


def _render_table_html(
    tbl: dict[str, Any],
    facts: dict[str, Any],
    used_fact_numbers: set[str],
    errors: list[str],
    ctx: str,
    tbl_name: str = "tbl-1",
) -> str:
    headers = tbl.get("headers") or []
    rows = tbl.get("rows") or []
    th_html = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    tr_html = []
    for r_idx, r in enumerate(rows):
        tds = []
        for c_idx, cell in enumerate(r):
            cv = _resolve_fact_value(cell, facts, used_fact_numbers, errors, f"{ctx}[r{r_idx}c{c_idx}]")
            tds.append(f"<td>{_esc(cv)}</td>")
        cls = ' class="alt-row"' if (r_idx % 2 == 1) else ""
        tr_html.append(f"<tr{cls}>{''.join(tds)}</tr>")
    return f'<table class="data-table" data-ppt-name="{_esc(tbl_name)}"><thead><tr>{th_html}</tr></thead><tbody>{"".join(tr_html)}</tbody></table>'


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
    eyebrow = str(slide.get("eyebrow") or "")
    source_note = str(slide.get("source_note") or "")
    notes = str(slide.get("notes") or "")

    # Optional bottom editorial takeaway / action callout
    raw_tk = slide.get("takeaway")
    tk_label, tk_text = "", ""
    if isinstance(raw_tk, dict):
        tk_label = str(raw_tk.get("label") or "核心结论")
        tk_text = _resolve_fact_value(raw_tk.get("text") or "", facts, used_fact_numbers, errors, f"{pid}.takeaway")
    elif isinstance(raw_tk, str) and raw_tk.strip():
        tk_label = "核心结论"
        tk_text = _resolve_fact_value(raw_tk, facts, used_fact_numbers, errors, f"{pid}.takeaway")

    # Density typography scale (strictly respects deck_lint.py minimum readable pt floors!)
    compact = density == "compact"
    title_px = 28 if compact else 32
    sub_px = 19 if compact else 19
    head_px = 16 if compact else 18
    body_px = 14 if compact else 15
    kpi_px = 38 if compact else 42
    gap_px = 16 if compact else 20
    pad_px = 16 if compact else 20

    bg_css = theme["bg"]
    is_dark_theme = theme["bg"].lstrip("#").lower() in ("0b1120", "0f172a", "090d1a", "111827")
    card_shadow = "none" if is_dark_theme else "0 4px 14px rgba(15, 23, 42, 0.06)"

    items_raw = slide.get("items") or []
    items: list[dict[str, Any]] = []
    for idx, it in enumerate(items_raw):
        if isinstance(it, str):
            items.append({"head": "", "metric": "", "body": it, "emphasis": False, "delta": "", "tag": "", "bullets": [], "bar_pct": None})
        elif isinstance(it, dict):
            raw_buls = it.get("bullets") or []
            buls = [
                _resolve_fact_value(b, facts, used_fact_numbers, errors, f"{pid}.items[{idx}].bullets[{bi}]")
                for bi, b in enumerate(raw_buls)
            ]
            bp_val = it.get("bar_pct")
            bar_pct = None
            if bp_val is not None:
                # Visual progress percentages MUST be fact-bound when --facts is active (zero invented visual ratios!)
                if isinstance(bp_val, dict) and "fact" in bp_val:
                    fid = str(bp_val["fact"])
                    _resolve_fact_value(bp_val, facts, used_fact_numbers, errors, f"{pid}.items[{idx}].bar_pct")
                    if fid in facts:
                        raw_bp = facts[fid].get("value") if isinstance(facts[fid], dict) else facts[fid]
                        try:
                            bar_pct = max(4, min(100, int(round(float(str(raw_bp).replace(",", "").rstrip("%％"))))))
                        except (TypeError, ValueError):
                            bar_pct = None
                elif not facts_supplied:
                    try:
                        bar_pct = max(4, min(100, int(round(float(bp_val)))))
                    except (TypeError, ValueError):
                        bar_pct = None
            items.append({
                "head": _resolve_fact_value(it.get("head") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].head"),
                "metric": _resolve_fact_value(it.get("metric") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].metric"),
                "body": _resolve_fact_value(it.get("body") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].body"),
                "delta": _resolve_fact_value(it.get("delta") or "", facts, used_fact_numbers, errors, f"{pid}.items[{idx}].delta"),
                "tag": str(it.get("tag") or ""),
                "bullets": [b for b in buls if b],
                "bar_pct": bar_pct,
                "emphasis": bool(it.get("emphasis")),
            })

    def _bullets_html(buls: list[str]) -> str:
        if not buls:
            return ""
        joined = "\n".join(f"• {b}" for b in buls)
        return f'<div class="item-bullets">{_esc(joined)}</div>'

    def _bar_html(pct: int | None) -> str:
        if pct is None:
            return ""
        return (
            f'<div class="meter-track"><div class="meter-fill" style="width:{pct}%;"></div></div>'
        )

    # Optional top compact KPI strip (unified hairline-divided editorial ribbon — zero box-itis!)
    kpi_strip_html = ""
    raw_strip = slide.get("kpi_strip") or []
    if raw_strip:
        strip_tiles = []
        for si, sk in enumerate(raw_strip[:4], 1):
            slbl = _esc(sk.get("label") or "")
            smet = _esc(_resolve_fact_value(sk.get("metric") or "", facts, used_fact_numbers, errors, f"{pid}.kpi_strip[{si-1}]"))
            sdel = _esc(_resolve_fact_value(sk.get("delta") or "", facts, used_fact_numbers, errors, f"{pid}.kpi_strip[{si-1}].delta"))
            scls = "kpi-cell emphasis" if sk.get("emphasis") else "kpi-cell"
            del_h = f'<div class="kpi-tile-delta" data-ppt-role="label">{sdel}</div>' if sdel else ""
            strip_tiles.append(
                f'<div class="{scls}">'
                f'<div class="kpi-tile-lbl" data-ppt-role="label">{slbl}</div>'
                f'<div class="kpi-tile-val" data-ppt-role="kpi">{smet}</div>{del_h}</div>'
            )
        kpi_strip_html = f'<div class="kpi-ribbon cols-{len(strip_tiles)}" data-ppt="card" data-ppt-name="kpi-ribbon">{"".join(strip_tiles)}</div>'

    # Optional bottom takeaway banner
    takeaway_html = ""
    if tk_text:
        takeaway_html = (
            f'<div class="takeaway-bar" data-ppt="card" data-ppt-name="takeaway-bar">'
            f'<div class="takeaway-txt" data-ppt-role="banner">{_esc(tk_label)}：{_esc(tk_text)}</div>'
            f'</div>'
        )

    # Build main body HTML by archetype + variant (editorial multi-zone, zero AI box-islands!)
    body_html = ""
    if arch == "narrative":
        if variant == "cover":
            highlights = slide.get("highlights") or []
            meta = str(slide.get("meta") or "")
            hl_rows = []
            for hi, htxt in enumerate(highlights[:3], 1):
                h_res = _resolve_fact_value(htxt, facts, used_fact_numbers, errors, f"{pid}.highlights[{hi-1}]")
                hl_rows.append(f'<div class="cover-hl-row"><div class="cover-hl-num" data-ppt-role="label">0{hi}</div><div class="cover-hl-txt">{_esc(h_res)}</div></div>')
            meta_html = f'<div class="cover-meta" data-ppt-role="label">{_esc(meta)}</div>' if meta else ""
            right_cover = (
                f'<div class="cover-right">'
                f'{_render_cover_deco_svg(theme["accent"], theme["border"])}'
                f'{f"<div class=cover-hl-list>{chr(10).join(hl_rows)}</div>" if hl_rows else ""}'
                f'</div>'
            )
            body_html = f"""
            <div class="cover-grid">
              <div class="cover-wrap">
                <div class="eyebrow" data-ppt-role="eyebrow">{_esc(eyebrow or 'PRESENTATION')}</div>
                <h1 class="cover-title" data-ppt-role="title">{_esc(claim)}</h1>
                {f'<h2 class="cover-sub" data-ppt-role="subtitle">{_esc(subtitle)}</h2>' if subtitle else ''}
                {meta_html}
              </div>
              {right_cover}
            </div>"""
        elif variant == "section":
            agenda = slide.get("agenda") or []
            ag_cols = []
            for ai, ag in enumerate(agenda[:3], 1):
                if isinstance(ag, dict):
                    ah = _esc(ag.get("head") or "")
                    ab = _esc(_resolve_fact_value(ag.get("body") or "", facts, used_fact_numbers, errors, f"{pid}.agenda[{ai-1}]"))
                else:
                    ah, ab = f"模块 0{ai}", _esc(_resolve_fact_value(ag, facts, used_fact_numbers, errors, f"{pid}.agenda[{ai-1}]"))
                ag_cols.append(
                    f'<div class="ag-col"><div class="ag-num" data-ppt-role="label">0{ai}</div>'
                    f'<div class="ag-head">{ah}</div><div class="ag-body">{ab}</div></div>'
                )
            ag_html = f'<div class="ag-strip cols-{len(ag_cols)}">{"".join(ag_cols)}</div>' if ag_cols else ""
            body_html = f"""
            <div class="section-shell">
              <div class="section-wrap">
                <div class="eyebrow" data-ppt-role="eyebrow">{_esc(eyebrow or f'SECTION {page_num:02d}')}</div>
                <h1 class="section-title" data-ppt-role="title">{_esc(claim)}</h1>
                {f'<p class="section-sub" data-ppt-role="subtitle">{_esc(subtitle)}</p>' if subtitle else ''}
              </div>
              {ag_html}
            </div>"""
        else:
            # Summary: Left Verdict Callout (only uses explicit verdict_metric; never hijacks item[0] metric!) + Right Open Rows
            raw_vm = slide.get("verdict_metric")
            vm_txt = _resolve_fact_value(raw_vm, facts, used_fact_numbers, errors, f"{pid}.verdict_metric") if raw_vm else ""
            hero_metric = f'<div class="hero-kpi" data-ppt-role="kpi">{_esc(vm_txt)}</div>' if vm_txt else ""
            hero_tag = f'<div class="eyebrow" data-ppt-role="eyebrow">{_esc(slide.get("verdict_label") or "EXECUTIVE VERDICT")}</div>'
            hero_head = _esc(slide.get("verdict_title") or claim)
            hero_body = _esc(slide.get("verdict_body") or subtitle or "")
            hero_panel = (
                f'<div class="verdict-panel" data-ppt="card" data-ppt-name="verdict-hero">'
                f'{hero_tag}<div class="verdict-head">{hero_head}</div>{hero_metric}'
                f'{f"<div class=verdict-body>{hero_body}</div>" if hero_body else ""}'
                f'</div>'
            )
            rows_html = []
            for i, it in enumerate(items, 1):
                tag_h = f'<div class="ed-tag" data-ppt-role="label">{_esc(it["tag"] or it["delta"])}</div>' if (it["tag"] or it["delta"]) else ""
                metric = f'<div class="card-kpi-sm" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
                b_txt = it["body"]
                if it["bullets"]:
                    b_txt = (b_txt + "\n" if b_txt else "") + "\n".join(f"• {b}" for b in it["bullets"])
                rows_html.append(
                    f'<div class="ed-row">'
                    f'<div class="ed-num" data-ppt-role="label">0{i}</div>'
                    f'<div class="ed-content">'
                    f'<div class="ed-top"><div class="ed-head">{_esc(it["head"])}</div>{tag_h}</div>'
                    f'{metric}<div class="ed-body">{_esc(b_txt)}</div>'
                    f'</div></div>'
                )
            body_html = (
                f'<div class="summary-split">'
                f'{hero_panel}'
                f'<div class="ed-list">{"".join(rows_html)}</div>'
                f'</div>{takeaway_html}'
            )

    elif arch == "metrics":
        n = max(1, len(items))
        lower_tbl = slide.get("lower_table")
        if intent == "sequence":
            # Connected Horizontal SVG Milestone Track + Open Hairline-Separated Phase Columns (NO floating boxes!)
            track_svg = _render_sequence_track_svg(n, theme["accent"], theme["border"])
            cols_html = []
            for i, it in enumerate(items, 1):
                tag_h = f'<div class="seq-tag" data-ppt-role="label">{_esc(it["tag"] or it["delta"])}</div>' if (it["tag"] or it["delta"]) else ""
                kpi_h = f'<div class="card-kpi-sm" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
                b_txt = it["body"]
                if it["bullets"]:
                    b_txt = (b_txt + "\n" if b_txt else "") + "\n".join(f"• {b}" for b in it["bullets"])
                col_cls = "seq-col emphasis" if it["emphasis"] else "seq-col"
                cols_html.append(
                    f'<div class="{col_cls}">'
                    f'<div class="seq-step-row"><div class="card-step" data-ppt-role="label">PHASE 0{i}</div>{tag_h}</div>'
                    f'<div class="seq-head">{_esc(it["head"])}</div>'
                    f'{kpi_h}'
                    f'<div class="seq-body">{_esc(b_txt)}</div>'
                    f'{_bar_html(it["bar_pct"])}'
                    f'</div>'
                )
            body_html = (
                f'<div class="seq-shell zone-grow">'
                f'{track_svg}'
                f'<div class="seq-cols cols-{min(n, 4)}">{"".join(cols_html)}</div>'
                f'</div>{takeaway_html}'
            )
        elif variant == "two_col_compare":
            # Full-height 2-Column Editorial Comparison with Top Role Band + Metrics + Progress Meters + Bullets
            cmp_cols = []
            for i, it in enumerate(items[:2], 1):
                is_emph = it["emphasis"] or (i == 2 and not any(x["emphasis"] for x in items[:2]))
                cls = "cmp-col emphasis" if is_emph else "cmp-col"
                tag_h = f'<div class="cmp-tag" data-ppt-role="label">{_esc(it["tag"] or it["delta"] or ("推荐方案" if is_emph else "现状基线"))}</div>'
                kpi_h = f'<div class="card-kpi" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
                bul_h = _bullets_html(it["bullets"])
                cmp_cols.append(
                    f'<div class="{cls}" data-ppt="card" data-ppt-name="cmp-{i}">'
                    f'{tag_h}'
                    f'<div class="cmp-head">{_esc(it["head"])}</div>'
                    f'{kpi_h}'
                    f'<div class="card-body">{_esc(it["body"])}</div>'
                    f'{_bar_html(it["bar_pct"])}'
                    f'{bul_h}'
                    f'</div>'
                )
            body_html = f'<div class="cmp-grid zone-grow">{"".join(cmp_cols)}</div>{takeaway_html}'
        elif lower_tbl:
            # 3-Tier Executive Dashboard: Unified Top KPI Ribbon (hairline-divided, zero box-itis!) + Lower Table + Takeaway!
            strip_cells = []
            for i, it in enumerate(items[:4], 1):
                cls = "kpi-cell emphasis" if it["emphasis"] else "kpi-cell"
                del_h = f'<div class="kpi-tile-delta" data-ppt-role="label">{_esc(it["delta"] or it["tag"] or it["body"])}</div>' if (it["delta"] or it["tag"] or it["body"]) else ""
                strip_cells.append(
                    f'<div class="{cls}">'
                    f'<div class="kpi-tile-lbl" data-ppt-role="label">{_esc(it["head"])}</div>'
                    f'<div class="kpi-tile-val" data-ppt-role="kpi">{_esc(it["metric"])}</div>'
                    f'{del_h}</div>'
                )
            sec_lbl = str(lower_tbl.get("title") or "")
            sec_h = f'<div class="sec-kicker" data-ppt-role="subtitle">{_esc(sec_lbl)}</div>' if sec_lbl else ""
            tbl_h = _render_table_html(lower_tbl, facts, used_fact_numbers, errors, f"{pid}.lower_table", "tbl-lower")
            body_html = (
                f'<div class="dash-shell zone-grow">'
                f'<div class="kpi-ribbon cols-{len(strip_cells)}" data-ppt="card" data-ppt-name="kpi-ribbon">{"".join(strip_cells)}</div>'
                f'<div class="dash-lower">{sec_h}{tbl_h}</div>'
                f'</div>{takeaway_html}'
            )
        else:
            if variant in ("bento_grid", "snake_2row") and n >= 4:
                cols = 3 if n >= 5 else 2
            else:
                cols = min(n, 4)
            cards_html = []
            for i, it in enumerate(items, 1):
                cls = "card metric-tall emphasis" if it["emphasis"] else "card metric-tall"
                tag_h = f'<div class="card-tag" data-ppt-role="label">{_esc(it["delta"] or it["tag"])}</div>' if (it["delta"] or it["tag"]) else ""
                head_html = f'<div class="card-head">{_esc(it["head"])}</div>' if it["head"] else ""
                kpi_html = f'<div class="card-kpi" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
                b_html = f'<div class="card-body">{_esc(it["body"])}</div>' if it["body"] else ""
                bul_h = _bullets_html(it["bullets"])
                cards_html.append(
                    f'<div class="{cls}" data-ppt="card" data-ppt-name="m-{i}">'
                    f'{head_html}{kpi_html}{tag_h}{b_html}{_bar_html(it["bar_pct"])}{bul_h}</div>'
                )
            body_html = f'<div class="grid cols-{cols} zone-grow">{"".join(cards_html)}</div>{takeaway_html}'

    elif arch == "evidence_media":
        media = slide.get("media") or {}
        img_src = media.get("resolved_path") or media.get("src") or ""
        asset_id = media.get("asset_id") or ""
        try:
            ratio = float(media.get("ratio", 0.50))
        except (TypeError, ValueError):
            errors.append(f"{pid}.media.ratio must be numeric, got {media.get('ratio')!r}")
            ratio = 0.50
        media_pct = int(round(max(0.35, min(0.58, ratio)) * 100))
        right_side = (variant == "split_right")
        # Editorial Analysis Column (single cohesive panel with hairline-divided findings — NO floating island cards!)
        ed_blocks = []
        for i, it in enumerate(items, 1):
            cls = "ev-block emphasis" if it["emphasis"] else "ev-block"
            tag_h = f'<div class="ev-tag" data-ppt-role="label">{_esc(it["delta"] or it["tag"])}</div>' if (it["delta"] or it["tag"]) else ""
            head_html = f'<div class="ev-head">{_esc(it["head"])}</div>' if it["head"] else ""
            kpi_html = f'<div class="card-kpi-sm" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
            b_txt = it["body"]
            if it["bullets"]:
                b_txt = (b_txt + "\n" if b_txt else "") + "\n".join(f"• {b}" for b in it["bullets"])
            b_html = f'<div class="ev-body">{_esc(b_txt)}</div>' if b_txt else ""
            ed_blocks.append(f'<div class="{cls}">{head_html}{kpi_html}{tag_h}{b_html}{_bar_html(it["bar_pct"])}</div>')
        if img_src:
            aid_attr = f' data-asset-id="{_esc(asset_id)}"' if asset_id else ""
            media_block = f'<div class="media-slot"><img src="{_esc(img_src)}"{aid_attr} alt="{_esc(media.get("subject") or "")}" /></div>'
        else:
            media_block = f'<div class="card media-placeholder" data-ppt="card" data-ppt-name="media-ph"><div class="card-body">待补充实拍图：{_esc(media.get("subject") or "素材")}</div></div>'
        text_block = f'<div class="ev-panel" data-ppt="card" data-ppt-name="ev-panel">{"".join(ed_blocks)}</div>'
        if right_side:
            grid_tpl = f"{100 - media_pct}% {media_pct}%"
            body_html = f'<div class="split zone-grow" style="grid-template-columns: {grid_tpl};">{text_block}{media_block}</div>{takeaway_html}'
        else:
            grid_tpl = f"{media_pct}% {100 - media_pct}%"
            body_html = f'<div class="split zone-grow" style="grid-template-columns: {grid_tpl};">{media_block}{text_block}</div>{takeaway_html}'

    elif arch == "native_data":
        vis = slide.get("visual") or {}
        vis_html = ""
        if intent == "table" or vis.get("type") == "table":
            tbl = vis.get("table") or slide.get("table") or {}
            vis_html = _render_table_html(tbl, facts, used_fact_numbers, errors, f"{pid}.table", "tbl-1")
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
            from html_fact_inject import _render_chart_preview_svg
            for option in ("point_colors", "data_labels", "gridlines", "value_axis", "gap_width"):
                if option in ch:
                    payload_obj[option] = ch[option]
            vis_html = (
                f'<div class="chart-slot" data-ppt="chart" data-ppt-name="chart-1">'
                f'<script type="application/json">{_safe_json_for_script(payload_obj)}</script>'
                f'{_render_chart_preview_svg(payload_obj, stretch_plot=True)}</div>'
            )
        # Right Editorial Insights Panel (single cohesive container with hairline dividers — NO stacked box-islands!)
        ins_blocks = []
        for i, it in enumerate(items, 1):
            head_html = f'<div class="ev-head">{_esc(it["head"])}</div>' if it["head"] else ""
            kpi_html = f'<div class="card-kpi-sm" data-ppt-role="kpi">{_esc(it["metric"])}</div>' if it["metric"] else ""
            b_txt = it["body"]
            if it["bullets"]:
                b_txt = (b_txt + "\n" if b_txt else "") + "\n".join(f"• {b}" for b in it["bullets"])
            b_html = f'<div class="ev-body">{_esc(b_txt)}</div>' if b_txt else ""
            ins_blocks.append(f'<div class="ev-block">{head_html}{kpi_html}{b_html}</div>')
        if ins_blocks:
            side_panel = f'<div class="ev-panel" data-ppt="card" data-ppt-name="ins-panel">{"".join(ins_blocks)}</div>'
            body_html = f'{kpi_strip_html}<div class="split zone-grow" style="grid-template-columns: 60% 40%;">{vis_html}{side_panel}</div>{takeaway_html}'
        else:
            body_html = f'{kpi_strip_html}<div class="zone-grow">{vis_html}</div>{takeaway_html}'

    header_html = ""
    if variant not in ("cover", "section"):
        ey_h = f'<div class="hdr-eyebrow" data-ppt-role="eyebrow">{_esc(eyebrow)}</div>' if eyebrow else ""
        sub_h = f'<p class="slide-sub" data-ppt-role="subtitle">{_esc(subtitle)}</p>' if subtitle else ""
        header_html = (
            f'<header class="slide-header">'
            f'{ey_h}'
            f'<h1 class="slide-title" data-ppt-role="title">{_esc(claim)}</h1>'
            f'{sub_h}'
            f'</header>'
        )

    if (slide.get("training_stage") and theme["id"] != "wireframe"
            and arch in ("metrics", "narrative") and not any(slide.get(key) for key in
                 ("media", "media_slots", "visual", "chart", "table", "highlights", "takeaway", "kpi_strip", "lower_table"))):
        from training_plan import lesson_frame
        header_html = ""
        body_html = lesson_frame(slide, claim, subtitle, items, compact)
    if theme["id"] == "wireframe":
        source_note = "策划稿 · 未设计"
        header_html = f'<header class="slide-header"><h1 class="slide-title" data-ppt-role="title">{_esc(claim)}</h1></header>'
        rows_html = []
        if subtitle:
            rows_html.append(f'<p class="slide-sub">{_esc(subtitle)}</p>')
        for item in items:
            text = " · ".join(filter(None, [item["head"], item["body"], item["metric"], *item["bullets"]]))
            tag = f'<span data-ppt-role="label">{_esc(item["tag"])}</span>' if item["tag"] else ""
            rows_html.append(f'<div style="padding:16px;background:#F8FAFC;border:1px solid #CBD5E1;border-radius:6px"><p>{_esc(text)}</p>{tag}</div>')
        if slide.get("media"):
            subject = _esc(slide["media"].get("subject"))
            aspect = _esc(slide["media"].get("aspect", "4:3"))
            rows_html.append(f'<div style="padding:18px;background:#F8FAFC;border:1px dashed #CBD5E1;border-radius:6px">'
                             f'<p>配图占位 · {subject}</p><span data-ppt-role="label">比例 {aspect}</span></div>')
        body_html = '<div style="display:grid;gap:16px;font-size:20px">' + "".join(rows_html) + '</div>'
    footer_html = (
        f'<footer class="slide-footer" data-ppt-role="footer">'
        f'<div class="source-note" data-ppt-role="footer">{_esc(source_note)}</div>'
        f'<div class="page-num" data-ppt-role="footer">{page_num:02d} / {total_pages:02d}</div>'
        f'</footer>'
    )
    tk_reserve = 64 if tk_text else 0
    sub_reserve = 30 if subtitle else 0
    ks_reserve = 104 if kpi_strip_html else 0
    stage_avail = max(260, 720 - safe["top"] - safe["bottom"] - 148 - tk_reserve - sub_reserve - ks_reserve)
    media_h = max(250, min(440, stage_avail))
    chart_h = max(250, min(420, stage_avail))
    notes_html = f'<aside data-ppt="notes" style="display:none;">{_esc(notes)}</aside>' if notes else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" /><meta name="ppt-page-id" content="{_esc(pid)}"/>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; position: relative;
    background: {bg_css}; color: {theme['text']};
    font-family: "{theme['font_minor']}", "Microsoft YaHei", sans-serif;
    padding: {safe['top']}px {safe['right']}px {safe['bottom']}px {safe['left']}px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .slide-header {{
    margin-bottom: {max(12, gap_px - 4)}px;
    padding-bottom: 10px;
    border-bottom: 1.5px solid {theme['border']};
  }}
  .hdr-eyebrow {{ font-size: 12px; font-weight: 700; letter-spacing: 2px; color: {theme['accent']}; text-transform: uppercase; margin-bottom: 4px; }}
  .slide-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: {title_px}px; font-weight: 700; line-height: 1.2; color: {theme['text']}; }}
  .slide-sub {{ font-size: {sub_px}px; color: {theme['muted']}; margin-top: 6px; line-height: 1.32; }}
  .main-stage {{ flex: 1; display: flex; flex-direction: column; justify-content: space-between; gap: {max(14, gap_px - 4)}px; min-height: 0; }}
  .zone-grow {{ flex: 1; min-height: 0; }}

  /* Cover & Section Editorial Layouts */
  .cover-grid {{ flex: 1; display: grid; grid-template-columns: 62% 38%; gap: 32px; align-items: center; }}
  .cover-wrap {{ display: flex; flex-direction: column; gap: 18px; justify-content: center; padding-left: 28px; border-left: 6px solid {theme['accent']}; }}
  .cover-right {{ display: flex; flex-direction: column; gap: 18px; justify-content: center; }}
  .deco-svg {{ width: 100%; display: flex; justify-content: center; }}
  .cover-hl-list {{ display: flex; flex-direction: column; gap: 10px; padding-top: 8px; border-top: 1px solid {theme['border']}; }}
  .cover-hl-row {{ display: flex; align-items: baseline; gap: 12px; }}
  .cover-hl-num {{ font-size: 13px; font-weight: 700; color: {theme['accent']}; min-width: 24px; }}
  .cover-hl-txt {{ font-size: 15px; color: {theme['text']}; line-height: 1.35; }}
  .cover-meta {{ font-size: 13px; color: {theme['muted']}; margin-top: 10px; letter-spacing: 0.5px; }}
  .section-shell {{ flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 36px; }}
  .section-wrap {{ display: flex; flex-direction: column; gap: 14px; padding-left: 28px; border-left: 6px solid {theme['accent']}; }}
  .eyebrow {{ font-size: 13px; font-weight: 700; letter-spacing: 2.2px; color: {theme['accent']}; text-transform: uppercase; }}
  .cover-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: 44px; font-weight: 700; line-height: 1.18; color: {theme['text']}; }}
  .cover-sub, .section-sub {{ font-size: 20px; color: {theme['muted']}; line-height: 1.4; max-width: 900px; }}
  .section-title {{ font-family: "{theme['font_major']}", sans-serif; font-size: 40px; font-weight: 700; color: {theme['text']}; }}
  .ag-strip {{ display: grid; gap: 24px; padding-top: 22px; border-top: 1.5px solid {theme['border']}; }}
  .ag-col {{ display: flex; flex-direction: column; gap: 6px; padding-right: 16px; border-right: 1px solid {theme['border']}; }}
  .ag-col:last-child {{ border-right: none; }}
  .ag-num {{ font-size: 13px; font-weight: 700; color: {theme['accent']}; letter-spacing: 1px; }}
  .ag-head {{ font-size: 17px; font-weight: 700; color: {theme['text']}; }}
  .ag-body {{ font-size: 14px; color: {theme['muted']}; line-height: 1.45; }}

  /* Shared Grids & Editorial Panels (never stretch bordered containers over empty space!) */
  .grid {{ display: grid; gap: {gap_px}px; align-items: start; }}
  .cols-1 {{ grid-template-columns: 1fr; }}
  .cols-2 {{ grid-template-columns: repeat(2, 1fr); }}
  .cols-3 {{ grid-template-columns: repeat(3, 1fr); }}
  .cols-4 {{ grid-template-columns: repeat(4, 1fr); }}
  .split {{ display: grid; gap: {gap_px}px; align-items: start; }}

  /* Cards (used cleanly with top accent + subtle shadow, zero box-itis!) */
  .card {{
    background: {theme['surface']}; border: 1px solid {theme['border']};
    border-top: 3px solid {theme['border']};
    border-radius: {theme['radius_px']}px; padding: {pad_px}px;
    box-shadow: {card_shadow};
    display: flex; flex-direction: column; gap: 8px;
  }}
  .card.metric-tall {{ justify-content: flex-start; }}
  .card.emphasis {{ background: {theme['surface_alt']}; border-color: {theme['accent']}; border-top: 4px solid {theme['accent']}; }}
  .card-step {{ font-size: 13px; font-weight: 700; color: {theme['accent']}; letter-spacing: 1.2px; }}
  .card-head {{ font-size: {head_px}px; font-weight: 700; color: {theme['text']}; line-height: 1.3; }}
  .card-kpi {{ font-size: {kpi_px}px; font-weight: 700; color: {theme['accent']}; line-height: 1.1; }}
  .card-kpi-sm {{ font-size: {max(38, kpi_px - 4)}px; font-weight: 700; color: {theme['accent']}; line-height: 1.12; }}
  .card-tag {{ font-size: 12px; font-weight: 700; color: {theme['accent']}; }}
  .card-body {{ font-size: {body_px}px; color: {theme['muted']}; line-height: 1.45; }}
  .item-bullets {{ font-size: {max(14, body_px - 1)}px; color: {theme['text']}; line-height: 1.55; white-space: pre-line; margin-top: 6px; padding-top: 8px; border-top: 1px solid {theme['border']}; }}
  .meter-track {{ width: 100%; height: 8px; border-radius: 99px; background: {theme['border']}; margin-top: 4px; overflow: hidden; }}
  .meter-fill {{ height: 100%; border-radius: 99px; background: {theme['accent']}; }}

  /* 3-Tier Executive Dashboard (Unified Hairline-Divided KPI Ribbon + Lower Table/Content) */
  .dash-shell {{ display: flex; flex-direction: column; gap: 18px; }}
  .kpi-ribbon {{
    display: grid;
    background: {theme['surface']}; border: 1px solid {theme['border']};
    border-top: 3.5px solid {theme['accent']};
    border-radius: {theme['radius_px']}px; padding: 14px 8px;
    box-shadow: {card_shadow};
  }}
  .kpi-cell {{
    padding: 2px 20px;
    border-right: 1px solid {theme['border']};
    display: flex; flex-direction: column; gap: 4px;
  }}
  .kpi-cell:last-child {{ border-right: none; }}
  .kpi-cell.emphasis .kpi-tile-lbl {{ color: {theme['accent']}; }}
  .kpi-tile-lbl {{ font-size: 13px; color: {theme['muted']}; font-weight: 700; }}
  .kpi-tile-val {{ font-size: 38px; font-weight: 700; color: {theme['accent']}; line-height: 1.1; }}
  .kpi-tile-delta {{ font-size: 12px; color: {theme['text']}; font-weight: 600; }}
  .dash-lower {{ flex: 1; display: flex; flex-direction: column; gap: 10px; }}
  .sec-kicker {{ font-size: 19px; font-weight: 700; color: {theme['text']}; }}

  /* Sequence Pipeline (Connected SVG Track + Open Hairline Columns) */
  .seq-shell {{ display: flex; flex-direction: column; gap: 18px; }}
  .seq-track {{ width: 100%; height: 44px; }}
  .seq-cols {{ flex: 1; display: grid; gap: 22px; align-items: stretch; }}
  .seq-col {{
    display: flex; flex-direction: column; gap: 10px;
    padding: 8px 20px 8px 0;
    border-right: 1px solid {theme['border']};
  }}
  .seq-col:last-child {{ border-right: none; padding-right: 0; }}
  .seq-col.emphasis {{ border-top: 3px solid {theme['accent']}; padding-top: 12px; }}
  .seq-step-row {{ display: flex; justify-content: space-between; align-items: center; }}
  .seq-tag {{ font-size: 12px; font-weight: 700; color: {theme['muted']}; }}
  .seq-head {{ font-size: 19px; font-weight: 700; color: {theme['text']}; line-height: 1.25; }}
  .seq-body {{ font-size: {body_px}px; color: {theme['muted']}; line-height: 1.5; white-space: pre-line; }}

  /* 2-Column Editorial Compare (natural content height, never stretched into empty voids!) */
  .cmp-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 24px; align-items: start; }}
  .cmp-col {{
    background: {theme['surface']}; border: 1px solid {theme['border']};
    border-top: 4px solid {theme['border']};
    border-radius: {theme['radius_px']}px; padding: 22px 24px;
    box-shadow: {card_shadow};
    display: flex; flex-direction: column; gap: 10px;
  }}
  .cmp-col.emphasis {{ background: {theme['surface_alt']}; border-color: {theme['accent']}; border-top: 5px solid {theme['accent']}; }}
  .cmp-tag {{ font-size: 12px; font-weight: 700; color: {theme['accent']}; letter-spacing: 1px; text-transform: uppercase; }}
  .cmp-head {{ font-size: 22px; font-weight: 700; color: {theme['text']}; }}

  /* Summary Asymmetric Split (natural content fit, tag stays next to heading, zero dead gaps!) */
  .summary-split {{ display: grid; grid-template-columns: 34% 66%; gap: 28px; align-items: start; }}
  .verdict-panel {{
    background: {theme['surface_alt']}; border: 2px solid {theme['accent']};
    border-radius: {theme['radius_px']}px; padding: 22px 24px;
    box-shadow: {card_shadow};
    display: flex; flex-direction: column; gap: 12px;
    align-self: start;
  }}
  .verdict-head {{ font-size: 22px; font-weight: 700; color: {theme['text']}; line-height: 1.3; }}
  .hero-kpi {{ font-size: 46px; font-weight: 700; color: {theme['accent']}; line-height: 1.1; }}
  .verdict-body {{ font-size: 15px; color: {theme['muted']}; line-height: 1.5; }}
  .ed-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .ed-row {{
    display: flex; gap: 16px; padding: 12px 0;
    border-bottom: 1px solid {theme['border']};
    align-items: flex-start;
  }}
  .ed-row:first-child {{ padding-top: 2px; }}
  .ed-row:last-child {{ border-bottom: none; }}
  .ed-num {{ font-size: 20px; font-weight: 700; color: {theme['accent']}; min-width: 34px; line-height: 1.25; }}
  .ed-content {{ flex: 1; display: flex; flex-direction: column; gap: 5px; }}
  .ed-top {{ display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; }}
  .ed-head {{ font-size: 18px; font-weight: 700; color: {theme['text']}; }}
  .ed-tag {{ font-size: 12px; font-weight: 700; color: {theme['accent']}; }}
  .ed-body {{ font-size: {body_px}px; color: {theme['muted']}; line-height: 1.48; white-space: pre-line; }}

  /* Evidence Media & Data Insights Cohesive Panel (natural height, no void gaps!) */
  .ev-panel {{
    background: {theme['surface']}; border: 1px solid {theme['border']};
    border-left: 4px solid {theme['accent']};
    border-radius: {theme['radius_px']}px; padding: 18px 20px;
    box-shadow: {card_shadow};
    display: flex; flex-direction: column; gap: 14px;
    align-self: start;
  }}
  .ev-block {{ display: flex; flex-direction: column; gap: 6px; padding-bottom: 12px; border-bottom: 1px solid {theme['border']}; }}
  .ev-block:last-child {{ border-bottom: none; padding-bottom: 0; }}
  .ev-head {{ font-size: {head_px}px; font-weight: 700; color: {theme['text']}; }}
  .ev-tag {{ font-size: 12px; font-weight: 700; color: {theme['accent']}; }}
  .ev-body {{ font-size: {body_px}px; color: {theme['muted']}; line-height: 1.48; white-space: pre-line; }}

  /* Media, Table, Chart, Takeaway */
  .media-slot {{ width: 100%; height: {media_h}px; border-radius: {theme['radius_px']}px; }}
  .media-slot img {{ width: 100%; height: {media_h}px; object-fit: {"contain" if (slide.get("media") or {}).get("fit") == "contain" else "cover"}; border-radius: {theme['radius_px']}px; display: block; }}
  .lesson {{ flex:1; display:flex; flex-direction:column; gap:20px; justify-content:center; padding:16px 28px; }}
  .lesson-label {{ font-size:20px; font-weight:700; color:{theme["accent"]}; }}
  .lesson-prompt,.lesson-claim {{ font-size:43px; font-weight:700; line-height:1.36; }}
  .lesson-sub {{ font-size:26px; line-height:1.5; color:{theme["muted"]}; }}
  .lesson-exhibit:not(:empty) {{ margin:12px 0; border-top:2px solid {theme["text"]}; }}
  .lesson-row {{ display:flex; align-items:center; justify-content:space-between; gap:25px; padding:20px 0;
                 font-size:27px; line-height:1.4; border-bottom:1px solid {theme["border"]}; }}
  .lesson-row strong {{ color:{theme["accent"]}; font-size:35px; font-variant-numeric:tabular-nums; }}
  .lesson-exhibit + .lesson-claim {{ font-size:29px; color:{theme["accent"]}; }}
  .lesson.compact {{ gap:12px; padding:4px 18px; }}
  .lesson.compact .lesson-row {{ padding:12px 0; font-size:22px; }}
  .lesson.compact .lesson-prompt {{ font-size:34px; }}
  .data-table {{ width: 100%; border-collapse: collapse; font-size: {body_px}px; }}
  .data-table th {{ background: {theme['accent']}; color: #FFFFFF; padding: 11px 14px; text-align: left; font-weight: 700; }}
  .data-table td {{ background: {theme['surface']}; color: {theme['text']}; padding: 11px 14px; border-bottom: 1px solid {theme['border']}; }}
  .data-table tr.alt-row td {{ background: {theme['surface_alt']}; }}
  .chart-slot {{ width: 100%; height: {chart_h}px; background: {theme['surface']}; border: 1px solid {theme['border']}; border-radius: {theme['radius_px']}px; padding: 20px 24px; box-shadow: {card_shadow}; display: flex; flex-direction: column; }}
  .takeaway-bar {{
    background: {theme['surface_alt']}; border: 1px solid {theme['accent']};
    border-left: 5px solid {theme['accent']};
    border-radius: 8px; padding: 12px 18px;
  }}
  .takeaway-txt {{ font-size: 15px; font-weight: 700; color: {theme['text']}; line-height: 1.35; }}
  .slide-footer {{ display: flex; justify-content: space-between; align-items: center; margin-top: 12px; font-size: 12px; color: {theme['muted']}; }}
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
    if facts_path is not None:
        if not Path(facts_path).is_file():
            return make_report("adaptive_render", "error", problems=[f"facts file not found: {facts_path}"])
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
    page_numbers: dict[str, list[str]] = {}
    reflow_log: list[dict[str, Any]] = []
    needs_split_slides: list[dict[str, Any]] = []
    escape_hatch_count = 0

    # Rhythm guard: auto-rotate semantic variant if >2 consecutive slides use identical archetype
    prev_arch = ""
    streak = 0

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720}, service_workers="block")
        offline = install_offline_policy(page.context)
        try:
            total = len(slides)
            for idx, sl in enumerate(slides, 1):
                pid = str(sl.get("page_id") or f"p{idx:02d}")
                out_file = html_dir / f"{idx:0{max(2, len(str(total)))}}_{pid}.html"

                page_numbers[out_file.name] = []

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
                start = len(offline.blocked_urls)
                for density, var in states[:4]:
                    attempts += 1
                    slide_errors: list[str] = []
                    used_fact_numbers: set[str] = set()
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

                page_numbers[out_file.name] = sorted(used_fact_numbers)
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
                warnings.extend(offline.warnings(page=idx, since=start))
        finally:
            browser.close()

    # Always emit fact_lock.json whenever --facts was supplied OR facts were referenced (never silent bypass!)
    fact_lock_path = out / "fact_lock.json"
    emit_fact_lock = facts_supplied or any(page_numbers.values())
    if emit_fact_lock:
        write_json(
            fact_lock_path,
            {
                "allowed_numbers": sorted({n for nums in page_numbers.values() for n in nums}),
                "numbers_by_source": page_numbers,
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
            "blocked_requests": len(offline.blocked_urls),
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
