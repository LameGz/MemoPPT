---
name: agent-to-ppt-kit
description: Use when a Hermes agent must learn from reference PPTX decks, discover and reuse grounded local images or PDF figures, and compile HTML slide designs into editable native DrawingML PPTX decks with honest, deterministic quality gates.
version: 3.0.0
license: MIT
---

# Agent-to-PPT Kit v3 (Hermes-Native)

Single-source HTML-to-PPTX pipeline (`HTML → scene.json → PPTX`) with two Hermes-native upstream loops (**reference PPT dissection & falsifiable judgment memory**, and **local-first existing image / PDF figure discovery with provenance enforcement**) plus honest, deterministic quality gates.

## 1. Upstream Hermes Workflows (Run Before Authoring HTML)

### 1A. Learn from Reference PPTX & Recall Rulings
```bash
# 1. Dissect any external reference .pptx into objective OOXML facts (never guess fonts from pixels)
python tools/ref_ingest.py reference.pptx --pages 1,2,5 -o work/ref_profile.json

# 2. Record a validated falsifiable ruling after verifying it on a new slide
python tools/judgment_store.py record \
  --store memory/judgments.jsonl \
  --genre executive_report --page-type split_image_text \
  --rule "左图右文 42:54，左侧无边框裁切横图，右侧标题<=18字" \
  --relations-json '[{"region":[0.05,0.16,0.42,0.74],"must_preserve":"无边框满裁切横图","failure_signal":"加白框或缩成缩略图"}]'

# 3. Recall Top-3 rulings before drafting a new deck (precedence: current_request > judgment > genre > baseline)
python tools/judgment_store.py recall --store memory/judgments.jsonl --genre executive_report --page-type split_image_text --top 3

# 4. Sync concise digest into Hermes MEMORY.md or preview 10-ruling distillation
python tools/judgment_store.py sync-memory --store memory/judgments.jsonl --memory-md MEMORY.md
python tools/judgment_store.py distill-preview --store memory/judgments.jsonl --threshold 10
```

### 1B. Discover & Reuse Existing Images / PDF Figures First
```bash
# 1. Search local assets (and optionally PDF captions) with hard entity anchors BEFORE pixel ranking
python tools/asset_find.py search --roots assets/ --query "H100 封装截面" --require "H100" --aspect 4:3 --pdf report.pdf

# 2. Extract real figures from a source PDF (index -> 200 DPI gridded preview -> 300 DPI lossless crop)
python tools/pdf_figure.py index report.pdf
python tools/pdf_figure.py preview report.pdf --page 3 -o work/p3_grid.png
python tools/pdf_figure.py crop report.pdf --page 3 --bbox 0.1,0.15,0.9,0.55 -o work/fig3.png --trim-white --manifest work/assets.json

# 3. Search offline MIT SVG icons with Chinese/English aliases (replaces hand-drawn ugly SVG)
python tools/asset_find.py icon-search --query "风控 安全" --include-svg

# 4. Enforce provenance ledger (blocks AI-generated real-world entities!)
python tools/asset_find.py verify work/assets.json
```

## 2. Track Decision & Single-Command Gate

| Track | When to use | Output |
|---|---|---|
| **Track B2 (`--track b2`, default for editable delivery)** | Recipient needs an editable `.pptx` | Clean atmosphere `p:bg` (JPEG 4:4:4 Q92 @2.0×) + native `p:pic` images, movable cards (zero ghost panels), grouped text, native tables, strict charts, optional speaker notes |
| **Track A (`--track a`, presentation-only)** | Aesthetics-first slide deck where no PowerPoint editing is required | Full-bleed 16:9 PNG raster slides from Playwright reference renders |

```bash
python tools/ppt_gate.py <html_dir> \
  --work-dir work/ \
  -o out/deck.pptx \
  --track b2 \
  --fonts samples/fonts.json \
  --assets work/assets.json \
  --base-pptx corp_template.pptx \
  --fact-lock fact_lock.json
```

Optional Phase 2 flags on `ppt_gate.py` / `scene_to_pptx.py` / `deck_lint.py`:
- `--base-pptx corp.pptx [--layout-name Blank | --layout-idx N] [--override-master-bg]` — Inherit corporate slide master, Logo, footer, and theme `schemeClr` bindings instead of creating a blank deck.
- **Manual-edit overwrite lock** — Refuses to overwrite an existing `.pptx` whose SHA-256 differs from `audit/manifest.json` unless `--force-overwrite` is explicitly passed.
- `--fact-lock fact_lock.json` — Numeric whitelist guard across native text, tables, and chart values.
- `--de-ai [--max-cards 4]` — Genre-scoped De-AI text hygiene (bans `!`, clichés, trailing ellipsis, rhetorical headings, and card overload).
- `--layout-contract layout_contract.json` — Declarative positive spatial geometry contract (`align_top`, `align_left`, `equal_width`, `equal_gap_x`, `inside`, `avoid`).

Fixed gate sequence (never reorder):
1. `html_to_scene.py` — Playwright (1280×720 default `--scale 2.0` → 2560×1440, `--jpeg-quality 92`) extracts DOM geometry, native `<img>` assets, standard `box-shadow` → `a:outerShdw`, localized movable glass-panel PNGs (hidden from `p:bg` so dragging leaves zero ghost), strict charts, diagram SVG text disclosures, optional `<aside data-ppt="notes">`, and deduplicated dithered JPEG backgrounds → `scene.json`.
2. `asset_provenance` — Runs automatically when `--assets` or `assets.json` is present; blocks fabricated `generated` real-world entities and checks SHA-256 + resolution floor.
3. `deck_lint.py` — Pre-export check on `scene.json`: text/Bento overlaps, per-role min font size, unresolved/low-res `<img>`, banned `text-align: justify`, off-canvas elements, allowlist, `--forbid-terms`.
4. `scene_to_pptx.py` — Emits Track A or B2 `.pptx` (native `p:pic` with `srcRect` cover crop, `a:outerShdw`, movable grouped glass panels, strict 6-type charts, speaker notes, `a:ea` theme slots).
5. `pptx_package_guard.py` — Read-only stdlib audit: ZIP CRC, duplicate entries, XML/`.rels`, `[Content_Types].xml`, duplicate `cNvPr@id`, canvas ratio, media budget, overflow heuristics, slide fingerprints.
6. `pptx_text_coverage.py` — Multiset text coverage + **native chart numeric value verification** + speaker notes check + honest `rasterized_diagram_chars` / `effective_editable_char_ratio` disclosure.
7. `render_pptx.py` & `visual_diff.py` — PowerPoint COM ground-truth SSIM (exit `0`), LibreOffice smoke SSIM (`passed_smoke`, exit `3`, `visual_verified=false`), or explicit `--allow-render-skip` (`passed_unverified`, exit `4`, `visual_verified=false`).
8. `export_manifest.py` — Portable relative-path SHA-256 tamper manifest.

## 3. Six Hard Rules

1. **HTML is the single source of truth** — Author in HTML; never hand-rewrite slides in SVG to approximate HTML ([docs/svg-contract.md](docs/svg-contract.md)).
2. **Real photos stay native `p:pic`; cards leave zero ghost panels** — Only slide-level ambient gradients/dot-grids stay in `p:bg`. `<img>` emits native replaceable `p:pic`; outer `box-shadow` maps to `a:outerShdw`; `backdrop-filter` cards emit a localized panel PNG grouped with their text in `p:grpSp`.
3. **Find existing real images before generating; never fabricate real-world entities** — Always run `asset_find.py` / `pdf_figure.py` first. Missing real-world photos return `missing_asset` and must be requested from the user.
4. **Never guess fonts or layouts from screenshots alone** — Run `ref_ingest.py` on external `.pptx` files and store falsifiable rulings via `judgment_store.py`.
5. **No silent downgrades & no fake green lights** — Unknown chart types or invalid chart JSON fail immediately; chart numeric values are audited; exit codes strictly distinguish `0` (`passed` COM verified), `3` (`passed_smoke` LibreOffice), `4` (`passed_unverified` skipped), `1` (`failed`), and `2` (`error`).
6. **Read-only guards use stdlib; XML writers use `lxml`** — Preserves `mc:Ignorable` namespaces and ECMA-376 XSD element order.

## 4. Tool & Documentation Map

- Upstream Hermes tools: `tools/ref_ingest.py`, `tools/judgment_store.py`, `tools/asset_find.py`, `tools/pdf_figure.py`
- Core compile & gate tools: `tools/ppt_gate.py`, `tools/html_to_scene.py`, `tools/scene_to_pptx.py`, `tools/deck_lint.py`, `tools/pptx_package_guard.py`, `tools/pptx_text_coverage.py`, `tools/pptx_fonts.py` (`tools/fix_ea_fonts.py` shim), `tools/render_pptx.py`, `tools/visual_diff.py`, `tools/export_manifest.py`
- Specifications: [docs/architecture.md](docs/architecture.md), [docs/principles.md](docs/principles.md), [docs/scene-contract.md](docs/scene-contract.md), [docs/drawingml-rules.md](docs/drawingml-rules.md), [docs/svg-contract.md](docs/svg-contract.md), [docs/troubleshooting.md](docs/troubleshooting.md)
- Tests: `tests/test_kit_v2.py`, `tests/test_kit_v3.py` (`pytest -v`).
