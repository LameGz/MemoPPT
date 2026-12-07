# Changelog

## 2.0.1

### Portability, Compliance & Legacy HTML Fixes
- **M1 (Portable Manifests & Zero Path Leaks)**: `export_manifest.py` now stores POSIX paths relative to the manifest directory (`path_mode: "relative_to_manifest"`) and resolves them cleanly on any machine; all `audit/*.json` reports emit relative/basename paths with zero absolute drive or username leaks.
- **M2 (Self-Contained Out-of-the-Box Tests)**: Refactored `tests/test_kit_v2.py` so all core guardrail and adversarial tests synthesize fixtures in `tmp_path` (zero failures in slim/install-only packages) and added cross-machine relocation & unannotated legacy HTML regression tests (20 tests total).
- **Unannotated Legacy HTML & Crisp Dot-Grid Baking**: `html_to_scene.py` now automatically detects styled cards and gradient banners even on legacy HTML without `data-ppt` attributes, and defaults to integer `2.0×` capture (`2560×1440`, JPEG Q92 4:4:4) so 1px CSS dot grids stay sharp without fractional subpixel blur.
- **Bento Card Spacing Lint**: `deck_lint.py` now fails on overlapping Bento cards and warns on `< 16px` card gaps.

## 2.0.0

### Architecture & Pipeline
- **DOM-first single source of truth**: Replaced manual HTML-to-SVG rewriting with `html_to_scene.py` (Playwright) → `scene.json` IR → `scene_to_pptx.py` (`python-pptx` + `lxml`), eliminating dual-source layout drift.
- **Closed-loop self-contained toolset**: Added `deck_lint.py`, `render_pptx.py` (PowerPoint COM + LibreOffice smoke fallback), `visual_diff.py` (deterministic global + per-bbox SSIM + heatmaps), `export_manifest.py`, and unified orchestrator `ppt_gate.py`.
- **True editability & compactness**:
  - Baked atmosphere backgrounds stored in non-draggable `p:bg/p:bgPr/a:blipFill`, dithered (±1 LSB) and encoded as JPEG Q88 4:4:4, deduplicated by SHA-256 (3-slide sample deck is ~128 KB vs ~1.7 MB per slide in v1).
  - Single-text cards put text inside the card's own `txBody`; multi-text cards emit `p:grpSp` groups with semantic shape names.
  - Default `wrap="square"` with `+6% + 2pt` width slack; `wrap="none"` + `spAutoFit` restricted to single-line `label`/`kpi` ≤ 24 chars.
  - Native `<a:tbl>` tables and native `python-pptx` charts supported end-to-end.

### P0 Guardrail Fixes
- **`pptx_text_coverage.py`**:
  - Fixed substring-collision false PASS by switching from flat-string `str.count()` to multiset unit-consumption matching.
  - Fixed blank/raster-only slides silently passing with exit 0; added `--track a|b2`, `--min-native-ratio`, `--allow-blank`, and character-weighted `native_char_ratio`.
  - Extended extraction to native tables, `mc:AlternateContent`, and chart XML parts (`ppt/charts/chart*.xml`).
  - Fixed `--src-html` leaking `<title>`/`display:none`, fixed mixed-directory crashes in `--src-svg`, and switched default filename sorting to the last numeric group.
- **`pptx_package_guard.py`**:
  - Eliminated unhandled `KeyError` on broken relationships and `ZeroDivisionError` on `cy=0`; auto-creates `--report` parent directories.
  - Added `[Content_Types].xml` validation (handling dotfile `_rels/.rels`), duplicate `cNvPr@id` detection, duplicate ZIP entry checks, media size budget, and `fonts_used[]` inventory.
  - Replaced weak `min(sizes)` 25% tiny-box check with inherited-size `max(sizes)` + overflow heuristics covering tables and `mc:AlternateContent`.
- **`pptx_fonts.py`** (superseding `fix_ea_fonts.py`, which remains as a compatibility wrapper):
  - Fixed OOXML XSD child ordering (`<a:ea>` now inserted before `<a:rtl>` using full `CT_TextCharacterProperties` order).
  - Added `<a:tbl>` table cell support, automatic `<a:rPr>` creation on bare `<a:r>` runs, theme-level `--theme` updates, strict `1..N` page bounds validation (blocking `page=0` negative indexing), safe `-o` default output, and `try/finally` temp cleanup.

### Distribution & Hygiene
- Sanitized all internal paths, personal names, and client names for MIT distribution.
- Replaced unlicensed stock-photo sample with an original, MIT-safe 3-slide CSS-generated sample deck (`samples/`) and a 16-case adversarial `pytest` suite (`tests/`).

## 1.0.0
- Initial dual-track concept (HTML Track A + hand-written SVG Track B2) with 3 prototype guard scripts and single-slide A/B benchmark.
