# Scene Contract (`html_to_scene.py` → `scene.json`)

HTML is the single authoring source. `tools/html_to_scene.py` loads each slide at a fixed `1280×720` viewport (`device_scale_factor=1.5` → `1920×1080`), waits for `document.fonts.ready`, classifies every visible element, and writes `scene.json`.

## 1. HTML Opt-In Attributes

| Attribute | Values | Behavior |
|---|---|---|
| `data-ppt-slide` | Slide index or container marker | Optional root element (defaults to `document.body`). |
| `data-ppt` | `card`, `native`, `banner`, `divider`, `chart`, `diagram`, `bake`, `ignore` | Overrides automatic native-vs-bake classification. |
| `data-ppt-role` | `eyebrow`, `title`, `subtitle`, `kpi`, `label`, `body`, `banner`, `footer` | Drives lint minimum font size, theme slot (`+mj-*` vs `+mn-*`), and `wrap="none"` eligibility. |
| `data-ppt-name` | Semantic slug (e.g. `card-track-a`) | Emitted as `<p:cNvPr name="s01/card-track-a"/>` for stable font maps and coverage diagnostics. |

## 2. Native-vs-Bake Classifier

| Element / CSS Characteristic | Classification | Result in Track B2 |
|---|---|---|
| Text node (leaf block) | **Native** | `p:sp` textbox using browser `innerText` (bakes CSS `text-transform`) |
| `data-ppt="card"` with only solid/linear-gradient fill, border, radius, opacity | **Native** | Single-text card → text inside card `txBody`; multi-text card → `p:grpSp` |
| `data-ppt="card"` with `backdrop-filter`, `filter`, blurred `box-shadow`, `mask`, `mix-blend-mode`, `radial-gradient`, or `url()` background | **Hybrid (Bake panel + Native text)** | Glass/blurred panel stays visible in `bg_XX.jpg`; child text stays native `p:sp` |
| `<table>` | **Native** | Native DrawingML `<a:tbl>` with column widths, row heights, fills, and typography |
| `data-ppt="chart"` with `<script type="application/json">` payload | **Native** | Native `python-pptx` chart (`column`, `bar`, `line`, `pie`); HTML preview hidden during bake |
| Inline `<svg>` or `data-ppt="diagram"` | **Diagram lane** | Cropped transparent PNG (or editable SVG lane per `docs/svg-contract.md`) |
| `data-ppt="bake"` or decorative background layers | **Bake** | Remains in deduplicated `backgrounds/bg_<sha12>.jpg` |
| `data-ppt="ignore"` or `display: none` / `visibility: hidden` | **Ignore** | Omitted from `scene.json` and coverage expectations |

## 3. Chart Payload Format

Inside any `<div data-ppt="chart">`, embed a JSON `<script type="application/json">` block:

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

Include a matching HTML/SVG visual inside the same container so Track A and `ref_XX.png` match the emitted native chart.

## 4. `scene.json` Top-Level Schema

```json
{
  "schema_version": "2.0.0",
  "viewport": {"width": 1280, "height": 720, "scale": 1.5},
  "unique_backgrounds": 2,
  "slides": [
    {
      "page": 1,
      "source_html": "slide_01_kpi.html",
      "source_sha256": "...",
      "ref_image": "ref/ref_01.png",
      "background": {"path": "backgrounds/bg_....jpg", "sha256": "...", "size_kb": 57.5, "width": 1920, "height": 1080, "format": "jpeg"},
      "elements": []
    }
  ]
}
```
