# DrawingML Packaging & Editability Rules

These rules govern `tools/scene_to_pptx.py` and are verified by `tools/pptx_package_guard.py` and `tools/deck_lint.py`.

## 1. Canvas & Units

- Canvas is standard 16:9 widescreen: `12192000 × 6858000` EMU (`13.333 × 7.5 in`, `960 × 540 pt`, `p:sldSz@type="screen16x9"`).
- CSS pixel to PowerPoint point scale on a `1280×720` viewport is exact: `1 px = 0.75 pt = 9525 EMU`.
- Small text issues belong to pre-export lint (`deck_lint.py` minimum pt per role), not arbitrary font scaling in the exporter.

## 2. Text Boxes & Reflow

- **Default wrapping**: `wrap="square"` with insets matching CSS padding and width set to `measured_width × 1.06 + 2pt` slack to absorb Chromium-to-PowerPoint font metric differences.
- **No-wrap exception**: `wrap="none"` + `<a:spAutoFit/>` is emitted **only** when `role ∈ {label, kpi}` **and** `line_count == 1` **and** `len(text) <= 24`.
- **Forbidden**: Never emit `<a:normAutofit/>` (silently shrinks font sizes). Ban `text-align: justify` in HTML (Chromium and PowerPoint justify differently).
- **Alignment**: Center-aligned text uses `algn="ctr"` with the slack-adjusted box centered on the original measured midpoint; right-aligned text anchors to the right edge.
- **Typography mapping**:
  - `letter-spacing` → `rPr@spc = round(px × 0.75 × 100)`
  - `line-height` → `a:lnSpc/a:spcPts` for multi-line paragraphs
  - `text-transform` → baked into text content via browser `innerText`

## 3. Cards, Grouping, and Backgrounds

- **Single-text native card**: Text is placed directly inside the card shape's own `<p:txBody>` with insets equal to the measured padding. Moving or resizing the card moves and reflows its text naturally.
- **Multi-text native card**: The card background rectangle and its child text boxes are wrapped in a `<p:grpSp>` so users can drag the card as a single unit.
- **Semantic shape naming**: Every emitted object receives a stable name `sXX/<element-id>` (e.g. `s01/card-track-b2/kpi-2`), referenced by `pptx_fonts.py` and guard reports.
- **Non-draggable backgrounds**: Baked atmosphere images are stored in `<p:bg><p:bgPr><a:blipFill>` rather than `<p:pic>`, preventing accidental clicks/drags and deduplicating identical backgrounds across slides via shared image parts.

## 4. Font Weight & Cross-Platform Portability

- Configure `fonts.json` with `major` (`+mj-lt/+mj-ea/+mj-cs`), `minor` (`+mn-lt/+mn-ea/+mn-cs`), and optional `weights.heavy_face` / `weights.light_face`:
  - `100–300`: `light_face` if configured, else regular
  - `400–500`: regular
  - `600–700`: `b="1"`
  - `800–900`: `heavy_face` if configured (e.g., `Source Han Sans SC Heavy`), else `b="1"` plus a `deck_lint.py` warning
- Theme `theme1.xml` is populated from `fonts.json` (including `script="Hans"`), so changing deck fonts requires editing the theme once.
- For machines lacking the target font, run `render_pptx.py --embed-fonts out_embedded.pptx` on Windows PowerPoint COM (verify the font's OS/2 `fsType` embedding license before distributing).

## 5. Baked Background Compression & Budget

- Capture at `1920×1080` (`1280×720` @ `1.5×`).
- Apply deterministic `±1 LSB` RGB dither noise before JPEG encoding to prevent visible banding on dark gradients.
- Encode as **JPEG quality 88, `subsampling=0` (4:4:4)** — typically 50–350 KB per unique atmosphere instead of 1.5–2.0 MB PNGs.
- Deduplicate backgrounds by SHA-256 so slides sharing an atmosphere reuse one image part.
- Guard budgets: warn on any media part `> 600 KB`, fail if total deck media exceeds `--max-media-mb` (default `25 MB`).

When runs_by_line is present, emit each line as one paragraph and each styled span as a separate DrawingML run. Table cell margins belong to a:tcPr. Asymmetric card borders use the common line style plus grouped accent-edge rectangles.
