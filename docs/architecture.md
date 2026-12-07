# Architecture Deep Dive: Five Layers & Eight-Stage Pipeline

This document details the engineering rationale, data structures, and algorithms behind `agent-to-ppt-kit` v2.

## 1. Layer Breakdown

### Layer 1 — Decision & Governance Layer
- **Policy-as-Code ADRs (`docs/principles.md`)**: Aesthetic trade-offs are never left to ad-hoc agent improvisation. Track selection obeys `default_track=html_raster; native_track=on_request; native_track_requires=atmosphere_baked && gate_pass`.
- **First-Pass Trial Gate**: Before generating a 20–30 slide deck, the agent builds and runs the full 8-stage pipeline on the single most complex representative slide (typically dense cards + tables or glassmorphism + chart), locks `fonts.json` and typography floors, and only then scales out.
- **Detail-by-Job Specification**: Evidence/data slides enforce chart integrity, table readability, and claim-evidence hierarchy; title/divider slides enforce typography contrast and atmosphere depth.

### Layer 2 — Perception & Extraction Layer (`tools/html_to_scene.py`)
- **Browser-Truth Measurement**:
  - Viewport fixed at `1280×720`, `device_scale_factor=1.5` (`1920×1080` capture).
  - Waits for `document.fonts.ready` before measuring or screenshotting.
  - Reads rendered `innerText` rather than raw DOM text so CSS `text-transform` (e.g. uppercase eyebrows) and visibility rules match what a human sees.
  - Uses `Range.getClientRects()` clustered by Y-band (`±4px` tolerance) to measure true wrapped line count and rendered text width.
- **Native-vs-Bake Classification**:
  - Clean solid/linear-gradient/rounded/bordered cards, text nodes, `<table>`, and `data-ppt="chart"` → **Native**.
  - `backdrop-filter`, `filter`, blurred `box-shadow`, `mask`, `mix-blend-mode`, `radial-gradient`, `conic-gradient`, `url()` imagery → **Baked** into background.
  - Glassmorphism cards automatically split: panel stays visible in the baked background while text is hidden (`data-ppt-hide="text-only"`) and emitted natively on top.
- **Anti-Banding Dither + Content-Addressed Deduplication**:
  - Dark UI gradients suffer visible 8-bit banding under standard JPEG compression. `html_to_scene.py` applies deterministic `±1 LSB` RGB dither (`np.random.default_rng(42)`) before encoding JPEG quality 88 with `subsampling=0` (4:4:4 chroma).
  - Backgrounds are hashed by SHA-256 (`backgrounds/bg_<sha12>.jpg`), so slides sharing an atmosphere reuse one file and one PPTX media part.

### Layer 3 — Emission & OOXML Synthesis Layer (`tools/scene_to_pptx.py`, `tools/pptx_fonts.py`)
- **Non-Draggable Backgrounds**: Baked JPEGs are placed in `p:cSld/p:bg/p:bgPr/a:blipFill` rather than `p:pic`, preventing accidental background drags and deduplicating media parts across slides.
- **True Editability Rules**:
  - Single-text native cards store text in the card's own `p:txBody` with CSS padding insets.
  - Multi-text native cards wrap card background + child textboxes in a `p:grpSp` with exact `xfrm` (`off`/`ext`/`chOff`/`chExt`) and unique `cNvPr@id`.
  - Default `wrap="square"` with `+6% + 2pt` width slack absorbs Chromium-to-PowerPoint metric variance; `wrap="none"` + `a:spAutoFit` is restricted to single-line `label`/`kpi` ≤ 24 chars; `a:normAutofit` is forbidden.
- **lxml + Strict ECMA-376 XSD Ordering**:
  - Read-only tools remain pure stdlib; all XML-writing tools use `lxml` because `xml.etree.ElementTree` strips namespace declarations referenced only in `mc:Ignorable` attributes (triggering PowerPoint repair dialogs).
  - Font slot writes use `RPR_CHILD_ORDER` (`ln`, fills, effects, `highlight`, `uLn*`, `uFill*`, `latin`, `ea`, `cs`, `sym`, `hlinkClick`, `hlinkMouseOver`, `rtl`, `extLst`) to guarantee XSD-valid element sequence.

### Layer 4 — Deterministic Audit & Guardrail Layer (5 Hard Gates)
1. **Pre-Export Lint (`deck_lint.py`)**: Pairwise text-box overlap detection (`overlap_area / min_area > 0.08`), per-role minimum pt floor, banned `text-align: justify`, off-canvas detection, heavy-weight degradation warning, font allowlist, and configurable forbidden terms.
2. **Package Guard (`pptx_package_guard.py`)**: Single-pass XML/`.rels` parse, ZIP CRC + duplicate member check, URL-decoded/fragment-stripped OPC relationship check, `[Content_Types].xml` validation (with dotfile `_rels/.rels` handling), per-slide duplicate `cNvPr@id` detection, `1e-4` canvas ratio tolerance (absorbing 305-EMU exporter quirks), media size budget, inherited-`sz` overflow heuristics across shapes/groups/tables/`mc:AlternateContent`, and per-slide dependency-closure SHA-256 visual fingerprints.
3. **Multiset Unit-Consumption Coverage (`pptx_text_coverage.py`)**:
   - **Why flat `str.count()` fails**: Deleting hero KPI textboxes (`"100%"`, `"千年"`, `"百万年"`) passes silently if those strings also appear as substrings inside the slide title.
   - **v2 Two-Phase Algorithm**:
     - *Phase 1*: Exact unit-to-unit consumption against discrete PPTX paragraphs, table cells, and chart XML text (`ppt/charts/chart*.xml` `<a:t>` + deduplicated `<c:strCache>`).
     - *Phase 2*: Remaining expectations sorted longest-first consume non-overlapping slices from remaining PPTX buffers (`\x00` sentinel prevents re-matching consumed text).
   - Computes character-weighted `native_char_ratio`, fails completely blank slides (`0 text && 0 images`) unless explicitly allowed via `--allow-blank`, and warns on unconsumed PPTX text (leftover placeholders).
4. **Ground-Truth Rendering & Visual Diff (`render_pptx.py`, `visual_diff.py`)**:
   - PowerPoint COM is the sole production visual oracle; LibreOffice fallback is explicitly flagged `smoke_only: true` and rejected by `visual_diff.py` for production sign-off.
   - Computes global 8×8 windowed luminance SSIM plus per-text-bbox SSIM from `scene.json` coordinates, outputting a 3-panel `ref | rnd | 4× heatmap` PNG.
5. **Tamper-Evident Manifest (`export_manifest.py`)**:
   - Records SHA-256 of HTML sources, `scene.json`, backgrounds, `fonts.json`, PPTX archive, and per-slide dependency-closure visual fingerprints; `verify` rejects stale exports or out-of-band manual PPTX edits.

### Layer 5 — Orchestration & Adversarial Verification Layer
- `tools/ppt_gate.py` enforces the fixed 8-stage execution sequence and consolidates per-stage logs into `audit/gate.json`.
- `tests/make_fixtures.py` and `tests/test_kit_v2.py` synthesize 16 adversarial/corrupt PPTX edge cases in CI to guarantee zero guardrail regressions.
