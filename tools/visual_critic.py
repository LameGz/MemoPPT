#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic Visual Density, Box-Harmony & Composition Critic (v3.6 P1).

Evaluates rendered HTML slides (1280x720) using Playwright DOM geometry + pixel
ink distribution to catch aesthetic regressions that geometric overflow/overlap
linters miss:
  1. Box inner void (`box_inner_void` / `box_floating_center`): bordered or
     filled containers whose internal content occupies <55% height with >=90px
     dead space, or small text floating centered inside a stretched box.
  2. Dead canvas emptiness (`dead_canvas_void`): 8x6 content-zone visual energy
     grid detects barren slides with excessive dead regions.
  3. Detached labels (`detached_label`): horizontal flex row where a badge/tag
     is pushed >280px away from its own heading.
  4. Sibling gap skew (`dead_sibling_gap`): vertical list/stack gaps >=60px
     created by `space-between` over sparse content.
  5. Visual anchor presence (`missing_visual_anchor`), font-size sprawl,
     widow/orphan heading wraps, and box-itis border counts.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_policy import install_offline_policy  # noqa: E402
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)

_DOM_CRITIC_JS = r"""
() => {
  const VW = 1280, VH = 720;
  function isVisible(el) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.05) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  }
  function hasBgOrBorder(cs) {
    const bg = cs.backgroundColor || '';
    const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([0-9.]+))?\)/);
    const hasBg = m && (m[4] === undefined ? true : parseFloat(m[4]) > 0.08);
    const bw = Math.max(
      parseFloat(cs.borderTopWidth) || 0,
      parseFloat(cs.borderRightWidth) || 0,
      parseFloat(cs.borderBottomWidth) || 0,
      parseFloat(cs.borderLeftWidth) || 0
    );
    const hasBorder = bw >= 0.75 && cs.borderTopStyle !== 'none';
    const hasGrad = (cs.backgroundImage || '').includes('gradient');
    return { hasBg: Boolean(hasBg || hasGrad), hasBorder, bw };
  }
  function textChars(el) {
    return (el.innerText || '').replace(/\s+/g, '').length;
  }

  // Detect cover / section slides (lighter density expectations)
  const bodyTxt = (document.body.innerText || '').replace(/\s+/g, '');
  const isCoverOrSection = Boolean(
    document.querySelector('.cover-wrap, .section-wrap, [data-slide-kind="cover"], [data-slide-kind="section"]')
  );

  // 1. Inspect bordered / filled containers for inner-box voids & floating-center syndrome
  const boxVoids = [];
  const borderedBoxes = [];
  const allEls = Array.from(document.querySelectorAll('div, section, article, aside'));
  for (const el of allEls) {
    if (!isVisible(el)) continue;
    const ppt = el.getAttribute('data-ppt') || '';
    if (ppt === 'bake' || ppt === 'chart' || ppt === 'diagram' || ppt === 'notes') continue;
    if (el.closest('[data-ppt="chart"], [data-ppt="diagram"], svg')) continue;
    const r = el.getBoundingClientRect();
    // Skip full-slide wrappers and tiny pills
    if (r.width >= VW * 0.92 && r.height >= VH * 0.85) continue;
    if (r.width < 130 || r.height < 95) continue;
    // Skip pure image wrappers
    const imgs = el.querySelectorAll('img, svg, table');
    if (imgs.length > 0 && textChars(el) < 12) continue;

    const cs = getComputedStyle(el);
    const styleInfo = hasBgOrBorder(cs);
    if (!styleInfo.hasBorder && !styleInfo.hasBg) continue;
    // Ignore containers that only wrap multiple sub-cards (layout shells)
    if (el.querySelectorAll('[data-ppt="card"]').length >= 2) continue;

    if (styleInfo.hasBorder && r.width < VW * 0.88) {
      borderedBoxes.push({ w: Math.round(r.width), h: Math.round(r.height), id: el.getAttribute('data-ppt-name') || el.className });
    }

    // Measure actual visible child content vertical union inside this container
    const padT = parseFloat(cs.paddingTop) || 0;
    const padB = parseFloat(cs.paddingBottom) || 0;
    const innerTop = r.top + padT;
    const innerBottom = r.bottom - padB;
    const innerH = Math.max(1, innerBottom - innerTop);

    let minT = Infinity, maxB = -Infinity;
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      if (!(node.nodeValue || '').trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const nr = range.getBoundingClientRect();
      if (nr.width > 0.5 && nr.height > 0.5) {
        minT = Math.min(minT, nr.top);
        maxB = Math.max(maxB, nr.bottom);
      }
    }
    for (const vis of el.querySelectorAll('img, svg, table, .meter-track, .bar-fill')) {
      if (!isVisible(vis)) continue;
      const vr = vis.getBoundingClientRect();
      minT = Math.min(minT, vr.top);
      maxB = Math.max(maxB, vr.bottom);
    }
    if (!Number.isFinite(minT) || !Number.isFinite(maxB)) continue;
    const contentH = Math.max(1, maxB - minT);
    const fillRatio = contentH / innerH;
    const topVoid = Math.max(0, minT - innerTop);
    const botVoid = Math.max(0, innerBottom - maxB);
    const totalVoid = Math.max(0, innerH - contentH);

    // Flag serious inner-box void or small content floating centered inside a stretched tall box
    if (innerH >= 150 && fillRatio < 0.55 && totalVoid >= 95) {
      boxVoids.push({
        element: el.getAttribute('data-ppt-name') || el.className || 'box',
        box_h: Math.round(r.height),
        content_h: Math.round(contentH),
        inner_fill: Math.round(fillRatio * 1000) / 1000,
        top_void_px: Math.round(topVoid),
        bottom_void_px: Math.round(botVoid),
        floating_center: topVoid >= 42 && botVoid >= 42,
      });
    } else if (innerH >= 150 && fillRatio < 0.68 && topVoid >= 48 && botVoid >= 48) {
      boxVoids.push({
        element: el.getAttribute('data-ppt-name') || el.className || 'box',
        box_h: Math.round(r.height),
        content_h: Math.round(contentH),
        inner_fill: Math.round(fillRatio * 1000) / 1000,
        top_void_px: Math.round(topVoid),
        bottom_void_px: Math.round(botVoid),
        floating_center: true,
      });
    }
  }

  // Compiler frames and their content are often absolute-positioned siblings.
  const parts = new Map();
  for (const el of document.querySelectorAll('[data-ppt-block-id]')) {
    if (!isVisible(el) || el.closest('[data-ppt-texture]')) continue;
    const id = el.dataset.pptBlockId;
    if (!parts.has(id)) parts.set(id, []);
    parts.get(id).push(el);
  }
  const content = [];
  for (const [id, elements] of parts) {
    for (const el of elements) {
      if (el.dataset.pptBlockPart === 'frame') continue;
      if (el.matches('img, table, svg, [data-ppt="chart"], [data-ppt-block-part="icon"]')) {
        content.push({id, rect: el.getBoundingClientRect()});
      } else if (textChars(el)) {
        // Use actual line bounds even when the text box has a fixed height.
        const range = document.createRange();
        range.selectNodeContents(el);
        for (const rect of range.getClientRects()) {
          if (rect.width && rect.height) content.push({id, rect});
        }
      }
    }
  }
  let blockFramesChecked = 0;
  for (const [id, elements] of parts) {
    for (const frame of elements.filter(el => el.dataset.pptBlockPart === 'frame')) {
      const r = frame.getBoundingClientRect();
      if ((r.width >= VW*.92 && r.height >= VH*.85) || r.width < 130 || r.height < 110) continue;
      const cs = getComputedStyle(frame);
      const top = r.top + (parseFloat(cs.paddingTop) || 0);
      const bottom = r.bottom - (parseFloat(cs.paddingBottom) || 0);
      const innerH = bottom - top;
      let minT = Infinity, maxB = -Infinity;
      for (const {id: owner, rect: c} of content) {
        if (owner !== id && (c.left < r.left || c.right > r.right || c.top < r.top || c.bottom > r.bottom)) continue;
        if (c.bottom <= top || c.top >= bottom || c.right <= r.left || c.left >= r.right) continue;
        minT = Math.min(minT, Math.max(top, c.top));
        maxB = Math.max(maxB, Math.min(bottom, c.bottom));
      }
      if (!Number.isFinite(minT)) continue;
      blockFramesChecked++;
      const contentH = maxB - minT;
      const fillRatio = contentH / innerH;
      if (innerH >= 155 && fillRatio < .38 && innerH - contentH >= 110) {
        boxVoids.push({
          element: id, block_id: id, box_h: Math.round(r.height),
          content_h: Math.round(contentH), inner_fill: Math.round(fillRatio*1000)/1000,
          top_void_px: Math.round(minT-top), bottom_void_px: Math.round(bottom-maxB),
          floating_center: false,
        });
      }
    }
  }

  // 2. Detached heading/tag pairs (flex row space-between pushing a small label > 280px from its heading)
  const detachedLabels = [];
  for (const el of allEls) {
    if (!isVisible(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.display !== 'flex' || cs.flexDirection === 'column') continue;
    if (el.tagName.toLowerCase() === 'footer' || el.classList.contains('slide-footer')) continue;
    const kids = Array.from(el.children).filter(isVisible);
    if (kids.length !== 2) continue;
    const r0 = kids[0].getBoundingClientRect();
    const r1 = kids[1].getBoundingClientRect();
    const fs0 = parseFloat(getComputedStyle(kids[0]).fontSize) || 14;
    const fs1 = parseFloat(getComputedStyle(kids[1]).fontSize) || 14;
    const hGap = r1.left - r0.right;
    if (Math.abs(r0.top - r1.top) < 18 && hGap > 280 && Math.min(fs0, fs1) <= 14 && Math.max(fs0, fs1) >= 16) {
      detachedLabels.push({
        container: el.className || 'flex-row',
        gap_px: Math.round(hGap),
        left_text: (kids[0].innerText || '').trim().slice(0, 24),
        right_text: (kids[1].innerText || '').trim().slice(0, 24),
      });
    }
  }

  // 3. Dead vertical gaps between consecutive siblings inside vertical stacks/lists
  const deadGaps = [];
  for (const el of allEls) {
    if (!isVisible(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.display !== 'flex' || cs.flexDirection !== 'column') continue;
    if (el.tagName.toLowerCase() === 'body' || el.classList.contains('main-stage')) continue;
    const kids = Array.from(el.children).filter(isVisible);
    if (kids.length < 3) continue;
    const gaps = [];
    for (let i = 1; i < kids.length; i++) {
      gaps.push(kids[i].getBoundingClientRect().top - kids[i - 1].getBoundingClientRect().bottom);
    }
    const maxGap = Math.max(...gaps);
    if (maxGap >= 58) {
      deadGaps.push({
        container: el.className || 'vstack',
        max_gap_px: Math.round(maxGap),
        child_count: kids.length,
      });
    }
  }

  // 4. Visual anchor coverage (img, svg, table, chart, diagram)
  const contentArea = (VW - 96) * (VH - 150);
  let visualArea = 0;
  for (const v of document.querySelectorAll('img, svg, table, [data-ppt="chart"], [data-ppt="diagram"]')) {
    if (!isVisible(v)) continue;
    if (v.matches('[data-ppt-block-part="frame"], [data-ppt-texture]')) continue;
    if (v.closest('svg') && v.tagName.toLowerCase() !== 'svg') continue;
    if (v.closest('[data-ppt="chart"]') && v.getAttribute('data-ppt') !== 'chart') continue;
    const vr = v.getBoundingClientRect();
    // Skip tiny icons (< 48px)
    if (vr.width < 48 || vr.height < 48) continue;
    visualArea += vr.width * vr.height;
  }
  const visualRatio = Math.min(1.0, visualArea / Math.max(1, contentArea));

  // 5. Font-size variety & orphan heading wrap
  const fontSizes = new Set();
  const orphanHeadings = [];
  for (const el of document.querySelectorAll('h1, h2, h3, p, div, span, td, th, li')) {
    if (!isVisible(el) || el.children.length > 0) continue;
    const txt = (el.innerText || '').trim();
    if (!txt) continue;
    const fs = Math.round(parseFloat(getComputedStyle(el).fontSize) || 0);
    if (fs > 0) fontSizes.add(fs);
    if ((el.tagName === 'H1' || el.classList.contains('cover-title')) && txt.length >= 8) {
      const range = document.createRange();
      range.selectNodeContents(el);
      const rects = Array.from(range.getClientRects()).filter(rr => rr.width > 2 && rr.height > 2);
      if (rects.length >= 2) {
        const lastW = rects[rects.length - 1].width;
        const firstW = rects[0].width;
        if (lastW < fs * 2.4 && firstW > fs * 6) {
          orphanHeadings.push({ text: txt.slice(0, 36), last_line_px: Math.round(lastW) });
        }
      }
    }
  }

  // Use role containers so inline emphasis doesn't double-count a paragraph.
  const titles = [], headings = [], bodies = [];
  const titleSelector = 'h1, .cover-title, .slide-title, [data-ppt-role="title"], [data-ppt-role="display"]';
  for (const el of document.querySelectorAll(titleSelector + ', [data-ppt-block-part="text"], p')) {
    if (!isVisible(el) || !textChars(el) || el.closest('[data-ppt="notes"], [data-ppt="chart"], svg')) continue;
    const cs = getComputedStyle(el);
    const size = parseFloat(cs.fontSize), weight = parseFloat(cs.fontWeight);
    if (!(size > 0)) continue;
    if (el.matches(titleSelector)) titles.push(size);
    else if (el.dataset.pptBlockPart === 'text' && weight >= 600) headings.push(size);
    else if (el.tagName === 'P' && weight < 600) bodies.push(size);
  }
  function median(values) {
    values.sort((a, b) => a - b);
    const mid = Math.floor(values.length / 2);
    return values.length % 2 ? values[mid] : (values[mid-1] + values[mid]) / 2;
  }
  const bodySize = bodies.length ? median(bodies) : null;
  let redundantAxes = 0, missingFormats = 0;
  for (const script of document.querySelectorAll('[data-ppt="chart"] script[type="application/json"]')) {
    let spec;
    try { spec = JSON.parse(script.textContent); }
    catch { continue; } // html_to_scene reports malformed chart JSON.
    if (spec?.data_labels !== true) continue;
    if (spec.categories?.length * spec.series?.length >= 12 &&
        spec.value_axis !== false && spec.gridlines !== false) redundantAxes++;
    if (!spec.number_format && /[%％]|占比|比例/.test(bodyTxt)) missingFormats++;
  }

  // 6. Table / Chart vs Card / Banner collision check (catches table overflowing into bottom takeaway bar!)
  const blockOverlaps = [];
  const tablesAndCharts = Array.from(document.querySelectorAll('table, [data-ppt="chart"]')).filter(isVisible);
  const cardsAndBanners = Array.from(document.querySelectorAll('[data-ppt="card"], footer')).filter(isVisible);
  for (const tc of tablesAndCharts) {
    const rt = tc.getBoundingClientRect();
    for (const cb of cardsAndBanners) {
      if (tc.contains(cb) || cb.contains(tc)) continue;
      const rc = cb.getBoundingClientRect();
      const ox = Math.min(rt.right, rc.right) - Math.max(rt.left, rc.left);
      const oy = Math.min(rt.bottom, rc.bottom) - Math.max(rt.top, rc.top);
      if (ox > 12 && oy > 4) {
        blockOverlaps.push({
          a: tc.getAttribute('data-ppt-name') || tc.tagName.toLowerCase(),
          b: cb.getAttribute('data-ppt-name') || cb.className || cb.tagName.toLowerCase(),
          overlap_px: Math.round(oy),
        });
      }
    }
  }

  // 7. Canvas overflow sanity check
  const overflowPx = Math.max(0, document.body.scrollHeight - VH, document.body.scrollWidth - VW);

  return {
    is_cover_or_section: isCoverOrSection,
    total_chars: bodyTxt.length,
    overflow_px: Math.round(overflowPx),
    box_voids: boxVoids,
    block_frames_checked: blockFramesChecked,
    bordered_box_count: borderedBoxes.length,
    detached_labels: detachedLabels,
    dead_gaps: deadGaps,
    block_overlaps: blockOverlaps,
    visual_anchor_ratio: Math.round(visualRatio * 1000) / 1000,
    distinct_font_sizes: fontSizes.size,
    title_count: titles.length,
    heading_count: headings.length,
    body_count: bodies.length,
    title_to_body_ratio: bodySize && titles.length ? Math.max(...titles) / bodySize : null,
    heading_to_body_ratio: bodySize && headings.length ? median(headings) / bodySize : null,
    dense_charts_with_redundant_axis: redundantAxes,
    charts_missing_unit_format: missingFormats,
    orphan_headings: orphanHeadings,
  };
}
"""


def _compute_canvas_ink_grid(png_bytes: bytes) -> dict[str, Any]:
    """Divide content area [x:48..1232, y:96..668] into 8x6 grid and measure active visual cells.
    Uses BOTH color delta from background AND local edge energy so giant flat empty boxes still register as dead."""
    with Image.open(io.BytesIO(png_bytes)) as im:
        arr = np.asarray(im.convert("RGB"), dtype=np.int16)
    h, w, _ = arr.shape
    # Sample corners to estimate dominant slide canvas background
    corners = np.vstack([
        arr[10:25, 10:25].reshape(-1, 3),
        arr[10:25, w - 25 : w - 10].reshape(-1, 3),
        arr[h - 25 : h - 10, 10:25].reshape(-1, 3),
        arr[h - 25 : h - 10, w - 25 : w - 10].reshape(-1, 3),
    ])
    bg = np.median(corners, axis=0)

    # Crop interior content band (excluding outer margins & footer)
    crop = arr[int(h * 0.14) : int(h * 0.92), int(w * 0.04) : int(w * 0.96)]
    ch, cw, _ = crop.shape
    gray = crop.mean(axis=2)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    edge_mag = gx + gy
    bg_diff = np.abs(crop - bg).max(axis=2)

    cols, rows = 8, 6
    cell_h = ch // rows
    cell_w = cw // cols
    active_cells = 0
    dead_cells = 0
    for r in range(rows):
        for c in range(cols):
            sub_edge = edge_mag[r * cell_h : (r + 1) * cell_h, c * cell_w : (c + 1) * cell_w]
            sub_diff = bg_diff[r * cell_h : (r + 1) * cell_h, c * cell_w : (c + 1) * cell_w]
            # Active if cell has crisp text/graphic edges (>=0.8% edge pixels) OR strong visual fill (>=35% distinct from bg)
            edge_frac = float((sub_edge > 14.0).mean())
            fill_frac = float((sub_diff > 22.0).mean())
            if edge_frac >= 0.008 or fill_frac >= 0.40:
                active_cells += 1
            else:
                dead_cells += 1
    total = cols * rows
    return {
        "grid": f"{cols}x{rows}",
        "active_cells": active_cells,
        "dead_cells": dead_cells,
        "active_ratio": round(active_cells / total, 3),
        "dead_ratio": round(dead_cells / total, 3),
    }


def critique_html_dir(
    html_input: str | Path | list[Path],
    *,
    strict: bool = False,
    max_dead_ratio: float = 0.35,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    # Trial pages live in separate directories. Keep their relative assets intact
    # and run all of them in a single Chromium session.
    inp = None if isinstance(html_input, list) else Path(html_input)
    if inp is None:
        files = list(html_input)
    elif inp.is_file():
        files = [inp]
    elif inp.is_dir():
        files = sorted(p for p in inp.glob("*.html") if p.is_file())
    else:
        return make_report("visual_critic", "error", problems=[f"HTML input not found: {inp}"])

    if not files:
        return make_report("visual_critic", "failed", problems=[f"no .html files found in {inp}"])

    problems: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    slide_reports: list[dict[str, Any]] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720}, service_workers="block")
        offline = install_offline_policy(page.context)
        try:
            for idx, hf in enumerate(files, 1):
                start = len(offline.blocked_urls)
                page.goto(hf.resolve().as_uri(), wait_until="networkidle")
                page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                dom = page.evaluate(_DOM_CRITIC_JS)
                png_bytes = page.screenshot(type="png")
                grid = _compute_canvas_ink_grid(png_bytes)

                s_probs: list[dict[str, Any]] = []
                s_warns = offline.warnings(page=idx, since=start)
                is_light_page = bool(dom["is_cover_or_section"])

                if dom["overflow_px"] > 4:
                    s_probs.append({"code": "canvas_overflow", "page": idx, "file": hf.name, "overflow_px": dom["overflow_px"]})

                for bv in dom["box_voids"]:
                    s_probs.append({
                        "code": "box_floating_center" if bv["floating_center"] else "box_inner_void",
                        "page": idx,
                        "file": hf.name,
                        **bv,
                    })

                for dl in dom["detached_labels"]:
                    s_probs.append({"code": "detached_label", "page": idx, "file": hf.name, **dl})

                for dg in dom["dead_gaps"]:
                    s_probs.append({"code": "dead_sibling_gap", "page": idx, "file": hf.name, **dg})

                for bo in dom.get("block_overlaps", []):
                    s_probs.append({"code": "table_or_chart_overlap", "page": idx, "file": hf.name, **bo})

                if not is_light_page and grid["dead_ratio"] > max_dead_ratio:
                    s_probs.append({
                        "code": "dead_canvas_void",
                        "page": idx,
                        "file": hf.name,
                        "dead_ratio": grid["dead_ratio"],
                        "max_dead_ratio": max_dead_ratio,
                    })

                if not is_light_page and dom["visual_anchor_ratio"] < 0.14:
                    target_list = s_probs if strict else s_warns
                    target_list.append({
                        "code": "missing_visual_anchor",
                        "page": idx,
                        "file": hf.name,
                        "visual_anchor_ratio": dom["visual_anchor_ratio"],
                    })

                if dom["bordered_box_count"] > 6:
                    s_warns.append({
                        "code": "box_itis_overload",
                        "page": idx,
                        "file": hf.name,
                        "bordered_box_count": dom["bordered_box_count"],
                    })

                title_ratio = dom["title_to_body_ratio"]
                heading_ratio = dom["heading_to_body_ratio"]
                if dom["body_count"] >= 2 and (
                    (title_ratio is not None and title_ratio < 1.8)
                    or (dom["heading_count"] >= 2 and heading_ratio is not None and heading_ratio < 1.18)
                ):
                    s_warns.append({
                        "code": "flat_type_hierarchy", "page": idx, "file": hf.name,
                        "title_to_body_ratio": title_ratio, "heading_to_body_ratio": heading_ratio,
                    })
                for metric, code in (
                    ("dense_charts_with_redundant_axis", "chart_redundant_y_axis"),
                    ("charts_missing_unit_format", "chart_missing_unit_format"),
                ):
                    if dom[metric]:
                        s_warns.append({"code": code, "page": idx, "file": hf.name, "count": dom[metric]})

                for oh in dom["orphan_headings"]:
                    s_warns.append({"code": "orphan_heading_wrap", "page": idx, "file": hf.name, **oh})

                if not is_light_page and dom["total_chars"] < 45:
                    s_warns.append({"code": "cjk_density_low", "page": idx, "file": hf.name, "total_chars": dom["total_chars"]})

                problems.extend(s_probs)
                warnings.extend(s_warns)
                slide_reports.append({
                    "page": idx,
                    "file": hf.name,
                    "status": "passed" if not s_probs else "failed",
                    "ink_grid": grid,
                    "dom": {
                        "total_chars": dom["total_chars"],
                        "bordered_box_count": dom["bordered_box_count"],
                        "visual_anchor_ratio": dom["visual_anchor_ratio"],
                        "distinct_font_sizes": dom["distinct_font_sizes"],
                        "title_count": dom["title_count"],
                        "heading_count": dom["heading_count"],
                        "body_count": dom["body_count"],
                        "title_to_body_ratio": title_ratio,
                        "heading_to_body_ratio": heading_ratio,
                        "dense_charts_with_redundant_axis": dom["dense_charts_with_redundant_axis"],
                        "charts_missing_unit_format": dom["charts_missing_unit_format"],
                        "box_voids": len(dom["box_voids"]),
                        "block_frames_checked": dom["block_frames_checked"],
                        "detached_labels": len(dom["detached_labels"]),
                        "dead_gaps": len(dom["dead_gaps"]),
                    },
                    "problems": s_probs,
                    "warnings": s_warns,
                })
        finally:
            browser.close()

    status = "passed" if not problems else "failed"
    return make_report(
        "visual_critic",
        status,
        problems=problems,
        warnings=warnings,
        metrics={
            "slides_audited": len(files),
            "blocked_requests": len(offline.blocked_urls),
            "slides_passed": sum(1 for s in slide_reports if s["status"] == "passed"),
            "slides_failed": sum(1 for s in slide_reports if s["status"] == "failed"),
            "avg_active_ratio": round(sum(s["ink_grid"]["active_ratio"] for s in slide_reports) / max(1, len(slide_reports)), 3),
        },
        slides=slide_reports,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("html_input", help="HTML file or directory of slide HTML files")
    ap.add_argument("-o", "--output", help="Optional JSON report path")
    ap.add_argument("--strict", action="store_true", help="Treat missing_visual_anchor as a hard failure")
    ap.add_argument("--max-dead-ratio", type=float, default=0.35, help="Max dead grid cell ratio (default 0.35)")
    args = ap.parse_args()

    try:
        report = critique_html_dir(args.html_input, strict=args.strict, max_dead_ratio=args.max_dead_ratio)
    except Exception as exc:
        report = make_report("visual_critic", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.output:
        write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()
