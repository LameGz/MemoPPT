#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Playwright DOM-first HTML slide extractor -> scene.json + native images + baked JPEG backgrounds.

Single-source-of-truth extractor for agent-to-ppt-kit v3:
  1. Loads each HTML slide at fixed 1280x720 viewport (default scale=2.0 -> 2560x1440).
  2. Waits for document.fonts.ready and captures full reference render `ref_XX.png`.
  3. Classifies DOM elements:
     - Native <img> -> `kind: "image"` (emitted as editable/replaceable p:pic, never baked)
     - Native text, cards (standard box-shadow -> DrawingML a:outerShdw), tables, strict charts
     - Glassmorphism/backdrop-filter cards -> localized movable panel PNG (grouped with native
       text in p:grpSp, completely hidden from p:bg so dragging leaves zero ghost panel!)
     - Diagrams/SVG -> clipped PNG with explicit `diagram_texts` disclosure
     - Optional speaker notes (`<aside data-ppt="notes">` or `data-ppt-notes`)
  4. Measures exact bounding boxes, computed styles, per-line Range.getClientRects(),
     and rendered innerText (baking CSS text-transform into the IR).
  5. Hides ALL native + glass-card nodes and bakes only slide-level atmosphere into
     dithered JPEG 4:4:4 (default quality=92, subsampling=0), deduplicated by SHA-256.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import shutil
import sys
import urllib.parse
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    KIT_VERSION,
    make_report,
    write_json,
)

VALID_CHART_TYPES = {"column", "bar", "line", "pie", "area", "doughnut"}

# JavaScript injected into each HTML slide to extract scene IR and mark native nodes for baking
_EXTRACT_JS = r"""
() => {
  const SLIDE_W = 1280;
  const SLIDE_H = 720;

  function parseRgba(str) {
    if (!str || str === 'transparent' || str === 'none') return null;
    const m = str.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/);
    if (!m) return null;
    const r = Math.round(parseFloat(m[1]));
    const g = Math.round(parseFloat(m[2]));
    const b = Math.round(parseFloat(m[3]));
    const a = m[4] !== undefined ? parseFloat(m[4]) : 1.0;
    if (a <= 0.001) return null;
    const hex = '#' + [r, g, b].map(v => v.toString(16).padStart(2, '0')).join('').toUpperCase();
    return { hex, alpha: Math.round(a * 1000) / 1000 };
  }

  function parseLinearGradient(bgImg) {
    if (!bgImg || !bgImg.startsWith('linear-gradient(')) return null;
    // Only handle simple single linear-gradient without nested radial/url layers
    if ((bgImg.match(/gradient\(/g) || []).length > 1 || bgImg.includes('url(')) return null;
    const inner = bgImg.slice('linear-gradient('.length, -1).trim();
    // Split top-level commas (outside parentheses)
    const parts = [];
    let depth = 0, cur = '';
    for (const ch of inner) {
      if (ch === '(') depth++;
      else if (ch === ')') depth--;
      if (ch === ',' && depth === 0) { parts.push(cur.trim()); cur = ''; }
      else cur += ch;
    }
    if (cur.trim()) parts.push(cur.trim());
    if (parts.length < 2) return null;

    let angle = 180; // CSS default: to bottom
    let stopStart = 0;
    const first = parts[0];
    if (first.endsWith('deg')) {
      angle = parseFloat(first);
      stopStart = 1;
    } else if (first.startsWith('to ')) {
      const dir = first.slice(3).trim();
      const map = { 'right': 90, 'left': 270, 'bottom': 180, 'top': 0, 'bottom right': 135, 'top right': 45 };
      if (map[dir] !== undefined) angle = map[dir];
      stopStart = 1;
    }

    const stops = [];
    const rawStops = parts.slice(stopStart);
    rawStops.forEach((s, idx) => {
      const cm = s.match(/rgba?\([^)]+\)/);
      if (!cm) return;
      const rgba = parseRgba(cm[0]);
      if (!rgba) {
        // Explicit transparent stop
        const pctM = s.slice(cm.index + cm[0].length).match(/([\d.]+)%/);
        const pos = pctM ? parseFloat(pctM[1]) / 100 : (rawStops.length > 1 ? idx / (rawStops.length - 1) : 0);
        stops.push({ pos: Math.round(pos * 1000) / 1000, hex: '#000000', alpha: 0.0 });
        return;
      }
      const rest = s.slice(cm.index + cm[0].length);
      const pctM = rest.match(/([\d.]+)%/);
      const pos = pctM ? parseFloat(pctM[1]) / 100 : (rawStops.length > 1 ? idx / (rawStops.length - 1) : 0);
      stops.push({ pos: Math.round(pos * 1000) / 1000, hex: rgba.hex, alpha: rgba.alpha });
    });
    if (stops.length < 2) return null;
    // Fill transparent stop color from neighbor so DrawingML gradient interpolates cleanly
    for (let i = 0; i < stops.length; i++) {
      if (stops[i].alpha === 0 && stops[i].hex === '#000000') {
        const nb = i > 0 ? stops[i - 1] : stops[i + 1];
        if (nb) stops[i].hex = nb.hex;
      }
    }
    return { angle, stops };
  }

  function parseBoxShadow(str) {
    if (!str || str === 'none') return null;
    // Split top-level comma (take first non-inset outer shadow)
    const parts = [];
    let depth = 0, cur = '';
    for (const ch of str) {
      if (ch === '(') depth++;
      else if (ch === ')') depth--;
      if (ch === ',' && depth === 0) { parts.push(cur.trim()); cur = ''; }
      else cur += ch;
    }
    if (cur.trim()) parts.push(cur.trim());

    let hasInset = false;
    for (const p of parts) {
      if (/\binset\b/i.test(p)) {
        hasInset = true;
        continue;
      }
      const cm = p.match(/rgba?\([^)]+\)/);
      const rgba = cm ? parseRgba(cm[0]) : { hex: '#000000', alpha: 0.25 };
      if (!rgba) continue;
      const rest = (cm ? p.replace(cm[0], '') : p).trim();
      const nums = rest.match(/-?[\d.]+px/g) || [];
      if (nums.length >= 2) {
        return {
          inset: false,
          offset_x_px: Math.round(parseFloat(nums[0]) * 100) / 100,
          offset_y_px: Math.round(parseFloat(nums[1]) * 100) / 100,
          blur_px: nums[2] ? Math.round(parseFloat(nums[2]) * 100) / 100 : 0,
          spread_px: nums[3] ? Math.round(parseFloat(nums[3]) * 100) / 100 : 0,
          color: rgba.hex,
          alpha: rgba.alpha,
        };
      }
    }
    return hasInset ? { inset: true } : null;
  }

  function hasBakeOnlyVisuals(cs) {
    const bf = cs.backdropFilter || cs.webkitBackdropFilter || 'none';
    if (bf !== 'none') return 'backdrop-filter';
    if (cs.filter && cs.filter !== 'none') return 'filter';
    if (cs.mixBlendMode && cs.mixBlendMode !== 'normal') return 'mix-blend-mode';
    if (cs.maskImage && cs.maskImage !== 'none') return 'mask';
    if (cs.boxShadow && cs.boxShadow !== 'none') {
      const sh = parseBoxShadow(cs.boxShadow);
      // Only inset shadows require panel baking; standard outer shadows map to DrawingML a:outerShdw
      if (sh && sh.inset) return 'inset-box-shadow';
    }
    const bgImg = cs.backgroundImage || 'none';
    if (bgImg !== 'none') {
      if (bgImg.includes('radial-gradient') || bgImg.includes('conic-gradient') || bgImg.includes('url(')) {
        return 'complex-background-image';
      }
      if (!parseLinearGradient(bgImg)) return 'unsupported-background-image';
    }
    return null;
  }

  function isVisible(el) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) <= 0.001) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  }

  function rectObj(r) {
    return {
      x: Math.round(r.left * 100) / 100,
      y: Math.round(r.top * 100) / 100,
      w: Math.round(r.width * 100) / 100,
      h: Math.round(r.height * 100) / 100,
    };
  }

  function measureTextLines(el) {
    // Measure actual visual lines via Range.getClientRects() + rendered innerText
    const raw = (el.innerText || '').trim();
    if (!raw) return { text: '', lines: [], line_count: 0 };
    const rects = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      if (!node.nodeValue || !node.nodeValue.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) {
        if (r.width > 0.5 && r.height > 0.5) rects.push(r);
      }
    }
    // Group client rects by Y band (tolerance 4px) to count visual lines
    rects.sort((a, b) => a.top - b.top);
    const bands = [];
    for (const r of rects) {
      const last = bands[bands.length - 1];
      if (!last || Math.abs(r.top - last.top) > 4) {
        bands.push({ top: r.top, left: r.left, right: r.right, bottom: r.bottom });
      } else {
        last.left = Math.min(last.left, r.left);
        last.right = Math.max(last.right, r.right);
        last.bottom = Math.max(last.bottom, r.bottom);
      }
    }
    const explicitLines = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const lineCount = Math.max(explicitLines.length, bands.length, 1);
    let measuredW = 0;
    for (const b of bands) measuredW = Math.max(measuredW, b.right - b.left);
    return {
      text: raw,
      lines: explicitLines,
      line_count: lineCount,
      measured_text_w: Math.round(measuredW * 100) / 100,
    };
  }

  function styleForText(el) {
    const cs = getComputedStyle(el);
    const color = parseRgba(cs.color) || { hex: '#FFFFFF', alpha: 1.0 };
    const fontSizePx = parseFloat(cs.fontSize) || 16;
    const fontWeight = parseInt(cs.fontWeight, 10) || 400;
    const ls = cs.letterSpacing === 'normal' ? 0 : (parseFloat(cs.letterSpacing) || 0);
    const lh = cs.lineHeight === 'normal' ? Math.round(fontSizePx * 1.25 * 100) / 100 : (parseFloat(cs.lineHeight) || fontSizePx * 1.25);
    const families = (cs.fontFamily || '').split(',').map(s => s.trim().replace(/^["']|["']$/g, '')).filter(Boolean);
    return {
      font_family: families[0] || 'Microsoft YaHei',
      font_stack: families,
      font_size_px: Math.round(fontSizePx * 100) / 100,
      font_weight: fontWeight,
      italic: cs.fontStyle === 'italic',
      color: color.hex,
      alpha: color.alpha,
      align: cs.textAlign || 'left',
      letter_spacing_px: Math.round(ls * 100) / 100,
      line_height_px: Math.round(lh * 100) / 100,
      padding: {
        top: parseFloat(cs.paddingTop) || 0,
        right: parseFloat(cs.paddingRight) || 0,
        bottom: parseFloat(cs.paddingBottom) || 0,
        left: parseFloat(cs.paddingLeft) || 0,
      },
    };
  }

  function boxStyle(el) {
    const cs = getComputedStyle(el);
    const fill = parseRgba(cs.backgroundColor);
    const grad = parseLinearGradient(cs.backgroundImage);
    const bw = parseFloat(cs.borderTopWidth) || 0;
    const bc = bw > 0 ? parseRgba(cs.borderTopColor) : null;
    const br = parseFloat(cs.borderTopLeftRadius) || 0;
    const opacity = parseFloat(cs.opacity);
    const sh = parseBoxShadow(cs.boxShadow);
    return {
      fill,
      gradient: grad,
      border: bc ? { width_px: bw, color: bc.hex, alpha: bc.alpha } : null,
      radius_px: Math.round(br * 100) / 100,
      opacity: Number.isFinite(opacity) ? Math.round(opacity * 1000) / 1000 : 1.0,
      shadow: (sh && !sh.inset) ? sh : null,
    };
  }

  function inferRole(el, fontSizePx, lineCount, rect) {
    const explicit = el.getAttribute('data-ppt-role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'h1') return 'title';
    if (tag === 'h2') return 'subtitle';
    if (rect && rect.top >= 655 && fontSizePx <= 14 && lineCount === 1) return 'footer';
    if (fontSizePx >= 44 && lineCount === 1) return 'kpi';
    if (fontSizePx <= 14 && lineCount === 1) return 'label';
    if (lineCount > 1) return 'body';
    return 'body';
  }

  const elements = [];
  const consumed = new Set();
  let autoId = 0;

  function markConsumed(root) {
    consumed.add(root);
    root.querySelectorAll('*').forEach(c => consumed.add(c));
  }

  function tagForBakeHide(el, mode) {
    // mode: 'all' hides element + descendants; 'text-only' hides only text children while keeping glass bg
    el.setAttribute('data-ppt-hide', mode);
  }

  const root = document.querySelector('[data-ppt-slide]') || document.body;
  let speakerNotes = (root.getAttribute('data-ppt-notes') || '').trim();
  const allEls = Array.from(root.querySelectorAll('*'));

  for (const el of allEls) {
    if (consumed.has(el)) continue;
    const tag = el.tagName.toLowerCase();
    if (['script', 'style', 'link', 'meta', 'title', 'head', 'noscript', 'template'].includes(tag)) continue;

    const directive = (el.getAttribute('data-ppt') || '').toLowerCase();
    if (directive === 'notes') {
      const txt = (el.innerText || el.textContent || '').trim();
      if (txt) speakerNotes = speakerNotes ? (speakerNotes + '\n' + txt) : txt;
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }
    if (directive === 'ignore') {
      markConsumed(el);
      continue;
    }
    if (directive === 'bake') {
      // Entire subtree stays in baked background
      markConsumed(el);
      continue;
    }
    if (!isVisible(el)) continue;

    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);

    // 1. Native Chart slot (strict JSON + schema validation — never silently downgrade)
    if (directive === 'chart') {
      const payloadScript = el.querySelector('script[type="application/json"]');
      let payload = null;
      let parseError = null;
      if (payloadScript) {
        try { payload = JSON.parse(payloadScript.textContent || ''); }
        catch (e) { parseError = `invalid chart JSON in <script>: ${e.message}`; }
      } else if (el.getAttribute('data-chart')) {
        try { payload = JSON.parse(el.getAttribute('data-chart')); }
        catch (e) { parseError = `invalid chart JSON in data-chart: ${e.message}`; }
      } else {
        parseError = 'chart element missing <script type="application/json"> or data-chart attribute';
      }
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `chart-${autoId}`;
      const p = payload || {};
      elements.push({
        id: name,
        kind: 'chart',
        role: 'chart',
        bbox: rectObj(r),
        chart_type: p.type || '',
        title: p.title || '',
        categories: Array.isArray(p.categories) ? p.categories : [],
        series: Array.isArray(p.series) ? p.series : [],
        parse_error: parseError,
        style: {
          text_color: (parseRgba(cs.color) || { hex: '#E8EEF5' }).hex,
          font_family: styleForText(el).font_family,
        },
      });
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }

    // 1b. Native Image (<img> or data-ppt="image" -> editable/replaceable p:pic, NEVER baked into p:bg!)
    if (tag === 'img' || directive === 'image') {
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `image-${autoId}`;
      let rawSrc = el.getAttribute('src') || '';
      let effSrc = el.currentSrc || rawSrc;
      if (!effSrc && cs.backgroundImage && cs.backgroundImage.includes('url(')) {
        const um = cs.backgroundImage.match(/url\(["']?([^"')]+)["']?\)/i);
        if (um) { effSrc = um[1]; rawSrc = um[1]; }
      }
      elements.push({
        id: name,
        kind: 'image',
        role: el.getAttribute('data-ppt-role') || 'image',
        bbox: rectObj(r),
        src: effSrc,
        raw_src: rawSrc,
        asset_id: el.getAttribute('data-asset-id') || null,
        alt: el.getAttribute('alt') || '',
        natural_width: el.naturalWidth || 0,
        natural_height: el.naturalHeight || 0,
        object_fit: cs.objectFit || (tag !== 'img' ? (cs.backgroundSize === 'contain' ? 'contain' : 'cover') : 'fill'),
        object_position: cs.objectPosition || '50% 50%',
        box_style: boxStyle(el),
      });
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }

    // 2. Native Table
    if (tag === 'table') {
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `table-${autoId}`;
      const rows = [];
      const colWidths = [];
      const rowHeights = [];
      const trs = Array.from(el.querySelectorAll('tr'));
      trs.forEach((tr, rIdx) => {
        const trRect = tr.getBoundingClientRect();
        rowHeights.push(Math.round(trRect.height * 100) / 100);
        const rowCells = [];
        const cells = Array.from(tr.children).filter(c => c.tagName === 'TD' || c.tagName === 'TH');
        cells.forEach((cell, cIdx) => {
          const cr = cell.getBoundingClientRect();
          if (rIdx === 0) colWidths.push(Math.round(cr.width * 100) / 100);
          const ccs = getComputedStyle(cell);
          rowCells.push({
            text: (cell.innerText || '').trim(),
            is_header: cell.tagName === 'TH',
            fill: parseRgba(ccs.backgroundColor),
            border: parseRgba(ccs.borderBottomColor),
            text_style: styleForText(cell),
          });
        });
        if (rowCells.length) rows.push(rowCells);
      });
      elements.push({
        id: name,
        kind: 'table',
        role: 'table',
        bbox: rectObj(r),
        col_widths_px: colWidths,
        row_heights_px: rowHeights,
        rows,
      });
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }

    // 3. Diagram lane (inline SVG or explicit data-ppt="diagram")
    if (directive === 'diagram' || tag === 'svg') {
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `diagram-${autoId}`;
      const diagDomId = `d${autoId}`;
      el.setAttribute('data-ppt-diag-id', diagDomId);
      const diagramTexts = [];
      if (tag === 'svg') {
        el.querySelectorAll('text').forEach(tNode => {
          const txt = (tNode.textContent || '').trim();
          if (txt) diagramTexts.push(txt);
        });
      } else {
        el.querySelectorAll('svg text').forEach(tNode => {
          const txt = (tNode.textContent || '').trim();
          if (txt) diagramTexts.push(txt);
        });
        const htmlTxt = (el.innerText || '').trim();
        if (htmlTxt) {
          htmlTxt.split(/\r?\n/).map(s => s.trim()).filter(Boolean).forEach(ln => {
            if (!diagramTexts.includes(ln)) diagramTexts.push(ln);
          });
        }
      }
      elements.push({
        id: name,
        kind: 'diagram',
        role: 'diagram',
        diag_dom_id: diagDomId,
        bbox: rectObj(r),
        svg_markup: tag === 'svg' ? el.outerHTML : null,
        diagram_texts: diagramTexts,
      });
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }

    // 4. Card container (explicit data-ppt="card" OR unannotated styled card box on legacy HTML)
    const isFullSlideBox = (r.width >= SLIDE_W - 20 && r.height >= SLIDE_H - 20);
    const autoBoxStyle = (!directive && !isFullSlideBox && ['div', 'section', 'article', 'aside', 'header', 'footer'].includes(tag)) ? boxStyle(el) : null;
    const autoBakeReason = autoBoxStyle ? hasBakeOnlyVisuals(cs) : null;
    const hasAutoSurface = Boolean(
      autoBoxStyle && (autoBoxStyle.fill || autoBoxStyle.gradient || autoBoxStyle.border || autoBakeReason)
    );
    const hasInnerTextBlocks = hasAutoSurface && Array.from(el.children).some(
      sub => isVisible(sub) && (sub.innerText || '').trim().length > 0 &&
             ['div', 'p', 'h1', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'section', 'article'].includes(sub.tagName.toLowerCase())
    );

    if (directive === 'card' || (hasAutoSurface && hasInnerTextBlocks)) {
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `card-${autoId}`;
      const bakeReason = hasBakeOnlyVisuals(cs);
      const bStyle = boxStyle(el);

      // Extract direct/leaf text blocks AND decorative non-text shapes (progress bars/accent pills) inside card
      const childTexts = [];
      const childShapes = [];
      const innerNodes = Array.from(el.querySelectorAll('*'));
      const textSeen = new Set();
      for (const ch of innerNodes) {
        if (textSeen.has(ch) || !isVisible(ch)) continue;
        const cTag = ch.tagName.toLowerCase();
        if (['script', 'style', 'table', 'svg', 'img'].includes(cTag)) continue;
        if (ch.closest('svg')) continue;
        if (['chart', 'image', 'diagram', 'notes'].includes((ch.getAttribute('data-ppt') || '').toLowerCase())) continue;
        // Leaf block with text (no child block elements containing text)
        const hasChildTextBlocks = Array.from(ch.children).some(
          sub => isVisible(sub) && (sub.innerText || '').trim().length > 0 &&
                 ['div', 'p', 'h1', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'section', 'article'].includes(sub.tagName.toLowerCase())
        );
        if (hasChildTextBlocks) continue;
        const m = measureTextLines(ch);
        if (!m.text) {
          // Decorative non-text bar/badge inside card (e.g. progress bar, color pill)
          if (ch.querySelector('svg, img, table, [data-ppt="chart"], [data-ppt="diagram"]')) continue;
          const cbs = boxStyle(ch);
          if (cbs.fill || cbs.gradient || cbs.border) {
            const cr = ch.getBoundingClientRect();
            childShapes.push({
              id: ch.getAttribute('data-ppt-name') || `${name}/shape-${childShapes.length + 1}`,
              kind: 'shape',
              role: 'decoration',
              bbox: rectObj(cr),
              box_style: cbs,
            });
            tagForBakeHide(ch, 'all');
            textSeen.add(ch);
          }
          continue;
        }
        const ts = styleForText(ch);
        const cr = ch.getBoundingClientRect();
        const role = inferRole(ch, ts.font_size_px, m.line_count, cr);
        const cname = ch.getAttribute('data-ppt-name') || `${name}/${role}-${childTexts.length + 1}`;
        childTexts.push({
          id: cname,
          kind: 'text',
          role,
          bbox: rectObj(cr),
          text: m.text,
          lines: m.lines,
          line_count: m.line_count,
          measured_text_w: m.measured_text_w,
          text_style: ts,
        });
        tagForBakeHide(ch, 'all');
        textSeen.add(ch);
        ch.querySelectorAll('*').forEach(d => textSeen.add(d));
      }

      // If card has direct text with no child blocks
      if (childTexts.length === 0) {
        const m = measureTextLines(el);
        if (m.text) {
          const ts = styleForText(el);
          const role = inferRole(el, ts.font_size_px, m.line_count, r);
          childTexts.push({
            id: `${name}/text`,
            kind: 'text',
            role,
            bbox: rectObj(r),
            text: m.text,
            lines: m.lines,
            line_count: m.line_count,
            measured_text_w: m.measured_text_w,
            text_style: ts,
          });
        }
      }

      elements.push({
        id: name,
        kind: 'card',
        role: el.getAttribute('data-ppt-role') || 'card',
        bbox: rectObj(r),
        baked_panel: Boolean(bakeReason),
        bake_reason: bakeReason,
        panel_dom_id: bakeReason ? name : null,
        box_style: bStyle,
        children: childTexts,
        child_shapes: childShapes,
      });

      if (bakeReason) {
        // Glassmorphism / blurred card: hide ONLY extracted text/shape children
        // while capturing isolated localized panel PNG; then hide panel before baking slide p:bg
        el.setAttribute('data-ppt-panel-id', name);
        tagForBakeHide(el, 'text-only');
      } else {
        tagForBakeHide(el, 'all');
      }
      // Never swallow nested table/chart/diagram/img/svg icons inside a card!
      const hasEmbeddedSpecial = el.querySelector('table, img, svg, [data-ppt="chart"], [data-ppt="diagram"], [data-ppt="image"]');
      if (!hasEmbeddedSpecial) {
        markConsumed(el);
      } else {
        consumed.add(el);
        textSeen.forEach(n => consumed.add(n));
      }
      continue;
    }

    // 5. Explicit native box/banner/divider shape
    if (directive === 'native' || directive === 'shape' || directive === 'banner' || directive === 'divider') {
      autoId += 1;
      const name = el.getAttribute('data-ppt-name') || `${directive}-${autoId}`;
      const bStyle = boxStyle(el);
      const m = measureTextLines(el);
      if (m.text) {
        const ts = styleForText(el);
        const role = inferRole(el, ts.font_size_px, m.line_count, r);
        elements.push({
          id: name,
          kind: 'card',
          role,
          bbox: rectObj(r),
          baked_panel: false,
          bake_reason: null,
          box_style: bStyle,
          child_shapes: [],
          children: [{
            id: `${name}/text`,
            kind: 'text',
            role,
            bbox: rectObj(r),
            text: m.text,
            lines: m.lines,
            line_count: m.line_count,
            measured_text_w: m.measured_text_w,
            text_style: ts,
          }],
        });
      } else {
        elements.push({
          id: name,
          kind: 'shape',
          role: directive,
          bbox: rectObj(r),
          box_style: bStyle,
        });
      }
      tagForBakeHide(el, 'all');
      markConsumed(el);
      continue;
    }

    // 6. Standalone leaf text block (preserve native or baked surface on unannotated legacy HTML!)
    const hasChildElementWithText = Array.from(el.children).some(
      sub => isVisible(sub) && (sub.innerText || '').trim().length > 0 &&
             !['span', 'strong', 'em', 'b', 'i', 'code', 'br', 'small', 'sup', 'sub'].includes(sub.tagName.toLowerCase())
    );
    if (!hasChildElementWithText) {
      const m = measureTextLines(el);
      if (m.text) {
        autoId += 1;
        const ts = styleForText(el);
        const role = inferRole(el, ts.font_size_px, m.line_count, r);
        const name = el.getAttribute('data-ppt-name') || `${role}-${autoId}`;
        const leafBox = !isFullSlideBox ? boxStyle(el) : null;
        const leafBake = leafBox ? hasBakeOnlyVisuals(cs) : null;
        const hasLeafSurface = Boolean(leafBox && (leafBox.fill || leafBox.gradient || leafBox.border || leafBake));

        if (hasLeafSurface) {
          elements.push({
            id: name,
            kind: 'card',
            role,
            bbox: rectObj(r),
            baked_panel: Boolean(leafBake),
            bake_reason: leafBake,
            panel_dom_id: leafBake ? name : null,
            box_style: leafBox,
            child_shapes: [],
            children: [{
              id: `${name}/text`,
              kind: 'text',
              role,
              bbox: rectObj(r),
              text: m.text,
              lines: m.lines,
              line_count: m.line_count,
              measured_text_w: m.measured_text_w,
              text_style: ts,
            }],
          });
          if (leafBake) {
            el.setAttribute('data-ppt-panel-id', name);
          }
          tagForBakeHide(el, leafBake ? 'text-only' : 'all');
        } else {
          elements.push({
            id: name,
            kind: 'text',
            role,
            bbox: rectObj(r),
            text: m.text,
            lines: m.lines,
            line_count: m.line_count,
            measured_text_w: m.measured_text_w,
            text_style: ts,
          });
          tagForBakeHide(el, 'all');
        }
        markConsumed(el);
      }
    }
  }

  // Detect unannotated CSS background-image: url(...) photos silently falling into p:bg
  const bakedPhotoWarnings = [];
  for (const el of allEls) {
    if (consumed.has(el) || !isVisible(el)) continue;
    const cs = getComputedStyle(el);
    const bgImg = cs.backgroundImage || 'none';
    if (bgImg.includes('url(') && !bgImg.includes('data:image/svg+xml')) {
      const r = el.getBoundingClientRect();
      if (r.width * r.height >= SLIDE_W * SLIDE_H * 0.12) {
        bakedPhotoWarnings.push({ tag: el.tagName.toLowerCase(), bbox: rectObj(r), background_image: bgImg.slice(0, 120) });
      }
    }
  }

  return {
    viewport: { width: SLIDE_W, height: SLIDE_H },
    speaker_notes: speakerNotes,
    baked_photo_warnings: bakedPhotoWarnings,
    elements,
  };
}
"""

_HIDE_NATIVE_FOR_PANELS_CSS = """
[data-ppt-hide="all"] {
  visibility: hidden !important;
}
[data-ppt-hide="text-only"] {
  color: transparent !important;
}
"""

_HIDE_PANELS_FOR_BG_CSS = """
[data-ppt-hide="text-only"] {
  visibility: hidden !important;
}
"""


def _resolve_and_copy_image(
    src: str,
    raw_src: str,
    html_file: Path,
    img_dir: Path,
    img_registry: dict[str, str],
) -> tuple[str | None, str | None, str | None, int, int, str | None]:
    """Copy a referenced <img> (file://, relative path, or data: URI).

    Handles:
      - SVG images: returns rel_path='__SVG_RASTER__' so Playwright rasterizes cleanly
      - WebP & EXIF-rotated photos: applies ImageOps.exif_transpose and transcodes to
        lossless PNG so python-pptx never crashes and crops match Chromium visual orientation
    Returns (rel_path, sha256, original_sha256, width, height, error_msg).
    """
    raw_bytes: bytes | None = None
    ext = ".png"

    target = src or raw_src
    if not target:
        return None, None, None, 0, 0, "<img> has empty src attribute"

    if target.startswith("data:image/"):
        m = re.match(r"^data:image/([a-zA-Z0-9+.-]+);base64,(.+)$", target, re.DOTALL)
        if not m:
            return None, None, None, 0, 0, "unsupported data:image URI encoding (expected base64)"
        fmt = m.group(1).lower().replace("jpeg", "jpg")
        ext = ".svg" if "svg" in fmt else f".{fmt}"
        raw_bytes = base64.b64decode(m.group(2))
    else:
        local_path: Path | None = None
        if target.startswith("file://"):
            parsed = urllib.parse.urlparse(target)
            path_str = urllib.parse.unquote(parsed.path)
            if re.match(r"^/[A-Za-z]:/", path_str):
                path_str = path_str[1:]
            local_path = Path(path_str)
        elif not re.match(r"^https?://", target, re.IGNORECASE):
            local_path = (html_file.parent / urllib.parse.unquote(raw_src or target)).resolve()
        else:
            return None, None, None, 0, 0, f"remote HTTP(S) image URL not allowed for offline reproducibility: {target}"

        if local_path is None or not local_path.is_file():
            return None, None, None, 0, 0, f"referenced image file not found: {target}"
        ext = local_path.suffix.lower() or ".png"
        if ext == ".jpeg":
            ext = ".jpg"
        raw_bytes = local_path.read_bytes()

    orig_sha = hashlib.sha256(raw_bytes).hexdigest()
    if ext == ".svg":
        return "__SVG_RASTER__", orig_sha, orig_sha, 0, 0, None

    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            exif_orient = im.getexif().get(274, 1)
            needs_transcode = (ext == ".webp") or ((im.format or "").upper() == "WEBP") or (exif_orient != 1)
            if needs_transcode:
                fixed = ImageOps.exif_transpose(im)
                buf = io.BytesIO()
                fixed.save(buf, format="PNG")
                raw_bytes = buf.getvalue()
                ext = ".png"
                w, h = fixed.size
            else:
                w, h = im.size
    except Exception as exc:
        return None, orig_sha, orig_sha, 0, 0, f"cannot decode image {target}: {exc}"

    sha = hashlib.sha256(raw_bytes).hexdigest()
    if sha in img_registry:
        rel = img_registry[sha]
    else:
        rel = f"images/img_{sha[:12]}{ext}"
        dst = img_dir.parent / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw_bytes)
        img_registry[sha] = rel
    return rel, sha, orig_sha, w, h, None


def _encode_dithered_jpeg(png_bytes: bytes, quality: int = 88) -> bytes:
    """Apply subtle +/-1 LSB dither to prevent dark-gradient banding and encode JPEG 4:4:4."""
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    arr = np.asarray(img, dtype=np.int16)
    rng = np.random.default_rng(42)  # Deterministic dither for reproducible hashes
    noise = rng.integers(-1, 2, size=arr.shape, dtype=np.int16)
    dithered = np.clip(arr + noise, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(dithered, mode="RGB").save(
        out,
        format="JPEG",
        quality=quality,
        subsampling=0,  # 4:4:4 chroma for crisp dark-UI details
        optimize=True,
    )
    return out.getvalue()


def discover_html_slides(input_path: Path, pattern: str | None = None) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    rx = re.compile(pattern) if pattern else None
    found: list[tuple[int, str, Path]] = []
    for p in sorted(input_path.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".html", ".htm"):
            continue
        if rx is not None:
            m = rx.search(p.name)
            if not m:
                continue
            num = int(m.group("page") if "page" in rx.groupindex else m.group(1))
        else:
            nums = re.findall(r"\d+", p.stem)
            num = int(nums[-1]) if nums else 0
        found.append((num, p.name, p))
    found.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in found]


def extract_deck(
    input_path: str | Path,
    out_dir: str | Path,
    pattern: str | None = None,
    scale: float = 2.0,
    jpeg_quality: int = 92,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    src = Path(input_path)
    out = Path(out_dir)
    bg_dir = out / "backgrounds"
    ref_dir = out / "ref"
    diag_dir = out / "diagrams"
    panel_dir = out / "panels"
    img_dir = out / "images"
    bg_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)
    diag_dir.mkdir(parents=True, exist_ok=True)
    panel_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)

    html_files = discover_html_slides(src, pattern)
    if not html_files:
        raise ValueError(f"no HTML slide files found at {src}")

    slides_ir: list[dict[str, Any]] = []
    bg_registry: dict[str, str] = {}  # sha256 -> relative path
    img_registry: dict[str, str] = {}  # sha256 -> relative path
    extract_problems: list[str] = []
    extract_warnings: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            device_scale_factor=scale,
        )
        page = context.new_page()
        try:
            for idx, html_file in enumerate(html_files, 1):
                page.goto(html_file.resolve().as_uri(), wait_until="networkidle")
                page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")

                # 1. Full visual reference PNG
                ref_rel = f"ref/ref_{idx:02d}.png"
                page.screenshot(path=str(out / ref_rel), type="png")

                # 2. Extract DOM geometry, styles, and rendered innerText
                extracted = page.evaluate(_EXTRACT_JS)
                for bpw in extracted.get("baked_photo_warnings", []):
                    extract_warnings.append({
                        "code": "css_background_image_baked",
                        "page": idx,
                        **bpw,
                        "reason": "CSS background-image:url(...) falls into baked p:bg; use <img> or data-ppt='image' for editable native p:pic",
                    })

                # Prefix element IDs with slide index for global uniqueness
                for el in extracted["elements"]:
                    if not el["id"].startswith(f"s{idx:02d}/"):
                        el["id"] = f"s{idx:02d}/{el['id']}"
                    for ch in el.get("children", []):
                        if not ch["id"].startswith(f"s{idx:02d}/"):
                            ch["id"] = f"s{idx:02d}/{ch['id']}"
                    for cs_el in el.get("child_shapes", []):
                        if not cs_el["id"].startswith(f"s{idx:02d}/"):
                            cs_el["id"] = f"s{idx:02d}/{cs_el['id']}"

                # Validate strict charts & resolve native <img> files + capture diagrams
                for el in extracted["elements"]:
                    if el["kind"] == "chart":
                        if el.get("parse_error"):
                            extract_problems.append(f"slide {idx} {el['id']}: {el['parse_error']}")
                        else:
                            ctype = str(el.get("chart_type") or "").lower()
                            if ctype not in VALID_CHART_TYPES:
                                extract_problems.append(
                                    f"slide {idx} {el['id']}: unsupported chart_type={ctype!r} (valid: {sorted(VALID_CHART_TYPES)})"
                                )
                            if not el.get("categories") or not el.get("series"):
                                extract_problems.append(
                                    f"slide {idx} {el['id']}: chart requires non-empty categories and series"
                                )
                    elif el["kind"] == "image":
                        rel, sha, orig_sha, nw, nh, err = _resolve_and_copy_image(
                            el.get("src", ""),
                            el.get("raw_src", ""),
                            html_file,
                            img_dir,
                            img_registry,
                        )
                        if err:
                            extract_problems.append(f"slide {idx} {el['id']}: {err}")
                        elif rel == "__SVG_RASTER__":
                            bbox = el["bbox"]
                            clip = {
                                "x": max(0, bbox["x"]),
                                "y": max(0, bbox["y"]),
                                "width": max(1, bbox["w"]),
                                "height": max(1, bbox["h"]),
                            }
                            s_rel = f"images/svg_{orig_sha[:12]}.png"
                            page.screenshot(path=str(out / s_rel), clip=clip, type="png", omit_background=True)
                            with Image.open(out / s_rel) as sim:
                                sw, sh = sim.size
                            el["image_path"] = s_rel
                            el["sha256"] = orig_sha
                            el["original_sha256"] = orig_sha
                            el["natural_width"] = sw
                            el["natural_height"] = sh
                            el["is_svg_icon"] = True
                        else:
                            el["image_path"] = rel
                            el["sha256"] = sha
                            el["original_sha256"] = orig_sha
                            el["natural_width"] = nw or el.get("natural_width", 0)
                            el["natural_height"] = nh or el.get("natural_height", 0)
                    elif el["kind"] == "diagram":
                        bbox = el["bbox"]
                        clip = {
                            "x": max(0, bbox["x"]),
                            "y": max(0, bbox["y"]),
                            "width": max(1, min(1280 - max(0, bbox["x"]), bbox["w"])),
                            "height": max(1, min(720 - max(0, bbox["y"]), bbox["h"])),
                        }
                        d_rel = f"diagrams/s{idx:02d}_{re.sub(r'[^a-zA-Z0-9_-]', '_', el['id'])}.png"
                        # Isolate ONLY this diagram on a transparent canvas so overlapping HTML text/cards
                        # in hybrid diagrams NEVER bake as double-ghost text inside the diagram PNG!
                        diag_id = el.get("diag_dom_id")
                        if diag_id:
                            page.evaluate(
                                """(curId) => {
                                    let st = document.getElementById('__ppt_diag_iso');
                                    if (!st) {
                                        st = document.createElement('style');
                                        st.id = '__ppt_diag_iso';
                                        document.head.appendChild(st);
                                    }
                                    st.textContent = `
                                        html, body { background: transparent !important; background-image: none !important; }
                                        body * { visibility: hidden !important; }
                                        [data-ppt-diag-id="${curId}"], [data-ppt-diag-id="${curId}"] * { visibility: visible !important; }
                                    `;
                                }""",
                                diag_id,
                            )
                        page.screenshot(path=str(out / d_rel), clip=clip, type="png", omit_background=True)
                        if diag_id:
                            page.evaluate(
                                "() => { const st = document.getElementById('__ppt_diag_iso'); if (st) st.remove(); }"
                            )
                        el["image_path"] = d_rel

                # 3a. Hide native elements & glass-card text; isolate EACH glass card individually
                #     so overlapping glass cards NEVER bleed into each other's panel PNG!
                page.add_style_tag(content=_HIDE_NATIVE_FOR_PANELS_CSS)
                glass_cards = [el for el in extracted["elements"] if el["kind"] == "card" and el.get("baked_panel")]
                for el in glass_cards:
                    dom_id = el.get("panel_dom_id")
                    if dom_id:
                        page.evaluate(
                            """(curId) => {
                                document.querySelectorAll('[data-ppt-panel-id]').forEach(n => {
                                    n.style.setProperty('visibility', n.getAttribute('data-ppt-panel-id') === curId ? 'visible' : 'hidden', 'important');
                                });
                            }""",
                            dom_id,
                        )
                    bbox = el["bbox"]
                    clip = {
                        "x": max(0, bbox["x"]),
                        "y": max(0, bbox["y"]),
                        "width": max(1, min(1280 - max(0, bbox["x"]), bbox["w"])),
                        "height": max(1, min(720 - max(0, bbox["y"]), bbox["h"])),
                    }
                    p_rel = f"panels/s{idx:02d}_{re.sub(r'[^a-zA-Z0-9_-]', '_', el['id'])}.png"
                    page.screenshot(path=str(out / p_rel), clip=clip, type="png")
                    el["panel_image"] = p_rel
                if glass_cards:
                    page.evaluate(
                        """() => {
                            document.querySelectorAll('[data-ppt-panel-id]').forEach(n => n.style.removeProperty('visibility'));
                        }"""
                    )

                # 3b. Now hide glass-card panels too so p:bg contains ONLY clean slide atmosphere!
                page.add_style_tag(content=_HIDE_PANELS_FOR_BG_CSS)
                bg_png = page.screenshot(type="png")
                bg_jpg = _encode_dithered_jpeg(bg_png, quality=jpeg_quality)
                bg_sha = hashlib.sha256(bg_jpg).hexdigest()

                if bg_sha not in bg_registry:
                    bg_rel = f"backgrounds/bg_{bg_sha[:12]}.jpg"
                    (out / bg_rel).write_bytes(bg_jpg)
                    bg_registry[bg_sha] = bg_rel
                else:
                    bg_rel = bg_registry[bg_sha]

                slide_entry: dict[str, Any] = {
                    "page": idx,
                    "source_html": html_file.name,
                    "source_sha256": hashlib.sha256(html_file.read_bytes()).hexdigest(),
                    "ref_image": ref_rel,
                    "background": {
                        "path": bg_rel,
                        "sha256": bg_sha,
                        "size_kb": round(len(bg_jpg) / 1024.0, 1),
                        "width": int(1280 * scale),
                        "height": int(720 * scale),
                        "format": "jpeg",
                    },
                    "elements": extracted["elements"],
                }
                if extracted.get("speaker_notes"):
                    slide_entry["speaker_notes"] = extracted["speaker_notes"]
                slides_ir.append(slide_entry)
        finally:
            context.close()
            browser.close()

    scene = {
        "schema_version": KIT_VERSION,
        "viewport": {"width": 1280, "height": 720, "scale": scale},
        "unique_backgrounds": len(bg_registry),
        "unique_images": len(img_registry),
        "slides": slides_ir,
    }
    scene_path = write_json(out / "scene.json", scene)
    status = "passed" if not extract_problems else "failed"
    return make_report(
        "html_to_scene",
        status,
        problems=extract_problems,
        warnings=extract_warnings,
        metrics={
            "slides_extracted": len(slides_ir),
            "unique_backgrounds": len(bg_registry),
            "unique_images": len(img_registry),
            "total_elements": sum(len(s["elements"]) for s in slides_ir),
            "scene_path": scene_path.name,
            "avg_bg_kb": round(
                sum(s["background"]["size_kb"] for s in slides_ir) / max(1, len(slides_ir)), 1
            ),
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", help="HTML slide file or directory of HTML slides")
    ap.add_argument("-o", "--out-dir", required=True, help="Output work directory for scene.json + assets")
    ap.add_argument("--pattern", help=r"Optional filename regex with (?P<page>\d+)")
    ap.add_argument("--scale", type=float, default=2.0, help="Capture scale factor (2.0 -> 2560x1440 crisp 1px dot-grid, default 2.0)")
    ap.add_argument("--jpeg-quality", type=int, default=92, help="JPEG quality for baked backgrounds (default 92)")
    ap.add_argument("--report", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        report = extract_deck(
            args.input,
            args.out_dir,
            pattern=args.pattern,
            scale=args.scale,
            jpeg_quality=args.jpeg_quality,
        )
    except Exception as exc:
        report = make_report("html_to_scene", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(EXIT_PASSED if report["status"] == "passed" else EXIT_FAILED)


if __name__ == "__main__":
    main()
