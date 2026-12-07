# SVG Diagram Lane Contract

In v2, HTML + `scene.json` is the primary authoring and layout pipeline. **Do not hand-write full slides in SVG.**

Use SVG strictly for self-contained vector diagrams, icons, custom illustrations, and flowcharts marked with `<svg>` or `data-ppt="diagram"`.

## 1. Two Emission Modes for Diagrams

1. **Default (`html_to_scene.py` → `scene_to_pptx.py`)**: Captures the diagram at `1.5×` scale with transparent background (`omit_background=True`) and embeds it as a crisp positioned image, keeping layout text and labels around it native.
2. **Optional Editable Vector Path (`ppt-master` / `svg_to_pptx.py`)**: When a diagram itself must be decomposed into editable PowerPoint `custGeom` shapes, follow the strict contract below before invoking an external SVG-to-PPTX converter.

## 2. Strict SVG Contract (When Using External SVG-to-PPTX)

- Explicit `width`, `height`, `viewBox`, and `lang="zh-CN"` (or target BCP-47 tag).
- Explicit `font-family` on root `<svg>` or every `<text>` element; avoid shorthand `font:` declarations.
- Unitless numeric `font-size` values (interpreted as px on `viewBox`), `font-weight` ∈ `{normal, bold, 100..900}`.
- Inline presentation attributes preferred over external `<style>` sheets or CSS custom properties (`var(--...)`).
- At most one `<image href="..."/>` if a raster backdrop is included; avoid nested `<foreignObject>`, CSS `filter` blur chains, and unsupported `<mask>`/`<clipPath>` combinations.
- Every text label must remain `<text>` (never convert text to `<path>` outlines unless explicitly required for custom logos), so `pptx_text_coverage.py --src-svg` can verify 100% text preservation.
