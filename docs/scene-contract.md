# Scene Contract (`html_to_scene.py` → `scene.json`)

HTML is the single authoring source. `tools/html_to_scene.py` loads each slide at a fixed `1280×720` viewport (default `scale=2.0` → `2560×1440`, `jpeg_quality=92`), waits for `document.fonts.ready`, classifies every visible element, and writes `scene.json`.

## 1. HTML Opt-In Attributes

| Attribute | Values | Behavior |
|---|---|---|
| `data-ppt-slide` | Slide index or container marker | Optional root element (defaults to `document.body`). |
| `data-ppt-notes` | Speaker notes string | Optional slide-level speaker notes (also supported via `<aside data-ppt="notes">`). |
| `data-ppt` | `card`, `image`, `native`, `banner`, `divider`, `chart`, `diagram`, `notes`, `bake`, `ignore` | Overrides automatic native-vs-bake classification. |
| `data-asset-id` | Provenance ID (matching `assets.json`) | Links an `<img>` element to its provenance record. |
| `data-ppt-role` | `eyebrow`, `title`, `subtitle`, `kpi`, `label`, `body`, `banner`, `footer` | Drives lint minimum font size, theme slot (`+mj-*` vs `+mn-*`), and `wrap="none"` eligibility. |
| `data-ppt-name` | Semantic slug (e.g. `card-track-a`) | Emitted as `<p:cNvPr name="s01/card-track-a"/>` for stable font maps and coverage diagnostics. |

## 2. Native-vs-Bake Classifier (v3 — Zero Ghost Panels)

| Element / CSS Characteristic | Classification | Result in Track B2 |
|---|---|---|
| `<img>` or `data-ppt="image"` | **Native `image`** | Emitted as editable/replaceable `p:pic` (original bytes preserved; `object-fit: cover` mapped to non-destructive `<a:srcRect>`). Never baked into `p:bg`. |
| Text node (leaf block) | **Native `text`** | `p:sp` textbox using browser `innerText` (bakes CSS `text-transform`). |
| `data-ppt="card"` with solid/linear-gradient fill, border, radius, opacity, or standard outer `box-shadow` | **Native `card`** | Standard outer `box-shadow` emits DrawingML `<a:outerShdw>`. Single-text card puts text inside card `txBody`; multi-text card wraps in `p:grpSp`. |
| `data-ppt="card"` with `backdrop-filter`, `filter`, `inset` `box-shadow`, `mask`, `mix-blend-mode`, `radial-gradient`, or `url()` background | **Movable Glass `card`** | Captures a localized panel PNG (`panels/*.png`) and hides the entire card before baking `p:bg`. Grouped with native text inside `p:grpSp` — dragging or deleting leaves **zero ghost panel** in `p:bg`. |
| `<table>` | **Native `table`** | Native DrawingML `<a:tbl>` with column widths, row heights, fills, and typography. |
| `data-ppt="chart"` with `<script type="application/json">` payload | **Strict Native `chart`** | Native `python-pptx` chart (`column`, `bar`, `line`, `pie`, `area`, `doughnut`). Invalid JSON, empty series/categories, or unknown chart types **fail immediately** (no silent fallback). |
| Inline `<svg>` or `data-ppt="diagram"` | **Diagram lane** | Cropped transparent PNG + explicit `diagram_texts[]` list so coverage honestly discloses `rasterized_diagram_chars`. |
| `<aside data-ppt="notes">` or `data-ppt-notes` | **Speaker notes** | Hidden from slide canvas and emitted to PowerPoint `notes_slide` (verified by coverage gate). |
| `data-ppt="bake"` or slide-level ambient background layers | **Bake** | Remains in deduplicated `backgrounds/bg_<sha12>.jpg` (`p:bg`). |
| `data-ppt="ignore"` or `display: none` / `visibility: hidden` | **Ignore** | Omitted from `scene.json` and coverage expectations. |

## 3. Chart Payload Format

Inside any `<div data-ppt="chart">`, embed a valid JSON `<script type="application/json">` block (`type` must be one of `column`, `bar`, `line`, `pie`, `area`, `doughnut`):

```json
{
  "type": "column",
  "title": "Benchmark Comparison",
  "categories": ["Fidelity", "Editability", "Tables/Charts", "Size"],
  "series": [
    {"name": "Track A", "values": [98, 0, 0, 42], "color": "#64748B"},
    {"name": "Track B2", "values": [93, 100, 95, 88], "color": "#4DA3FF"}
  ]
}
```

## 4. `scene.json` Top-Level Schema

```json
{
  "schema_version": "3.0.0",
  "viewport": {"width": 1280, "height": 720, "scale": 2.0},
  "unique_backgrounds": 2,
  "unique_images": 1,
  "slides": [
    {
      "page": 1,
      "source_html": "slide_01.html",
      "source_sha256": "...",
      "ref_image": "ref/ref_01.png",
      "speaker_notes": "Optional presenter talking points.",
      "background": {"path": "backgrounds/bg_....jpg", "sha256": "...", "size_kb": 68.2, "width": 2560, "height": 1440, "format": "jpeg"},
      "elements": []
    }
  ]
}
```

Text elements and table cells may include runs_by_line, one array of styled text runs per visual line. Each run carries text, font_size_px, font_weight, italic, color, alpha and letter_spacing_px. For mixed sizes the block records the maximum font size and min_font_size_px. Baseline-aligned spans belong to the same line.
