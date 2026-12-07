---
name: agent-to-ppt-kit
description: Use when an agent must convert HTML slide designs into presentation-grade PPTX files (raster or editable native DrawingML) with deterministic lint, package, text-coverage, font, visual-diff, and tamper-manifest gates.
version: 2.0.0
license: MIT
---

# Agent-to-PPT Kit v2

Production-grade dual-track HTML-to-PPTX pipeline with a single HTML source of truth, explicit `scene.json` intermediate representation, native DrawingML emission, and deterministic quality gates.

## 1. Track Decision

| Track | When to use | Output |
|---|---|---|
| **Track A (`--track a`, default)** | Aesthetics-first delivery; no downstream slide editing required | Full-bleed 16:9 PNG raster slides from Playwright reference renders |
| **Track B2 (`--track b2`, on request)** | Recipient requires an editable `.pptx` | Baked JPEG 4:4:4 atmosphere background (`p:bg`) + native DrawingML cards, grouped text, tables, and charts |

Machine-readable policy (see [docs/principles.md](docs/principles.md)):
`default_track=html_raster; native_track=on_request; native_track_requires=atmosphere_baked && gate_pass`

## 2. Single-Command Pipeline

```bash
python tools/ppt_gate.py <html_dir> \
  --work-dir work/ \
  -o out/deck.pptx \
  --track b2 \
  --fonts samples/fonts.json
```

Fixed gate sequence (never reorder):
1. `html_to_scene.py` — Playwright (1280×720 @1.5× → 1920×1080) extracts DOM geometry, computed styles, rendered `innerText`, `ref_XX.png`, and deduplicated dithered JPEG Q88 4:4:4 baked backgrounds → `scene.json`.
2. `deck_lint.py` — Pre-export check on `scene.json`: overlapping text boxes, per-role minimum font sizes, banned `text-align: justify`, off-canvas elements, font allowlist, and optional `--forbid-terms`.
3. `scene_to_pptx.py` — Emits Track A or Track B2 `.pptx` with clean 16:9 `screen16x9` canvas, theme fonts, non-draggable `p:bg` backgrounds, card grouping, `wrap="square"` paragraphs, native tables, and native charts.
4. `pptx_package_guard.py` — Read-only stdlib audit: ZIP CRC, duplicate entries, XML/`.rels`, `[Content_Types].xml`, duplicate `cNvPr@id`, canvas ratio (`1e-4` tol), media budget, text overflow heuristics, `fonts_used[]`, and per-slide dependency-closure visual fingerprints.
5. `pptx_text_coverage.py` — Multiset unit-consumption coverage gate against `scene.json` (or `--src-json` / `--src-svg` / `--src-html`). Enforces character-weighted `native_char_ratio` (default `1.0` for B2) and rejects blank/unverified slides.
6. `render_pptx.py` — Ground-truth Windows PowerPoint COM render (`--embed-fonts` optional). LibreOffice fallback is marked `smoke_only: true` and cannot pass the production visual gate. Pass `--allow-render-skip` only on headless CI without desktop PowerPoint.
7. `visual_diff.py` — Deterministic global + per-text-bbox SSIM against `ref_XX.png` plus side-by-side error heatmaps.
8. `export_manifest.py` — Writes/verifies SHA-256 tamper manifest across HTML sources, `scene.json`, backgrounds, `fonts.json`, and PPTX slide fingerprints.

## 3. Five Hard Rules

1. **HTML is the single source of truth** — Never hand-rewrite slides in SVG to approximate HTML; extract via `html_to_scene.py` and keep SVG only for diagrams/icons ([docs/svg-contract.md](docs/svg-contract.md)).
2. **Never degrade visual assets to fit a tool** — Ambient gradients, dot grids, photography, and `backdrop-filter` glass panels stay in the baked background; foreground cards, text, tables, and charts stay native ([docs/principles.md](docs/principles.md)).
3. **Read-only guards use stdlib; XML writers must use `lxml`** — Python's `ElementTree` drops namespace declarations referenced only in `mc:Ignorable`, triggering PowerPoint repair dialogs.
4. **No silent passes** — All tools share exit codes (`0` passed, `1` failed, `2` error) and the uniform JSON schema `{tool, version, status, problems, warnings, metrics}`.
5. **Never edit exported PPTX by hand without updating the manifest** — Run `export_manifest.py verify` before delivery.

## 4. Tool & Documentation Map

- Core tools: `tools/ppt_gate.py`, `tools/html_to_scene.py`, `tools/scene_to_pptx.py`, `tools/deck_lint.py`, `tools/pptx_package_guard.py`, `tools/pptx_text_coverage.py`, `tools/pptx_fonts.py` (with `tools/fix_ea_fonts.py` compat shim), `tools/render_pptx.py`, `tools/visual_diff.py`, `tools/export_manifest.py`
- Specifications: [docs/architecture.md](docs/architecture.md), [docs/principles.md](docs/principles.md), [docs/scene-contract.md](docs/scene-contract.md), [docs/drawingml-rules.md](docs/drawingml-rules.md), [docs/svg-contract.md](docs/svg-contract.md), [docs/case-study-ab.md](docs/case-study-ab.md), [docs/troubleshooting.md](docs/troubleshooting.md)
- Samples & Tests: `samples/` (3-slide MIT-safe deck covering KPI cards, multi-line text + native table, and glassmorphism + native chart), `tests/test_kit_v2.py` (`pytest -v`).
