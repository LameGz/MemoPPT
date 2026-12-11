# Hybrid Editable HTML+SVG Slide Recipes (`--engine html`)

> Why `--engine html` is the primary visual engine in `agent-to-ppt-kit`:
> Rigid Python string templates (`adaptive_render.py`) cap visual quality at "dashboard forms" and stretch empty boxes.
> Authoring bespoke **HTML + SVG** per slide using `tokens.css` + `data-fact` + `visual_critic.py` achieves **publication-grade visual richness** while preserving **100% zero-hallucination fact-lock** and **`native_char_ratio = 1.0`** editable PowerPoint output.

## 1. Zero-Hallucination Fact Injection (`data-fact`)

Link the auto-generated `tokens.css` from `hermes_ppt.py prepare`, and NEVER hardcode statistics:

```html
<link rel="stylesheet" href="tokens.css" />

<!-- Default display ("14.8亿元") -->
<span data-fact="F1"></span>

<!-- Split number/unit for crisp typographic hierarchy (big 8.5 + smaller 个月) -->
<div class="hero-num" data-ppt-role="kpi" data-fact="C4" data-fact-mode="split"></div>
<style>
  .hero-num .fact-num  { font-size: 52px; font-weight: 800; color: var(--ppt-accent); }
  .hero-num .fact-unit { font-size: 20px; font-weight: 600; color: var(--ppt-muted); margin-left: 4px; }
</style>
```

Inside native `[data-ppt="chart"]` JSON scripts, ALWAYS pass `{"fact": "Fxx"}` instead of raw numbers:
```json
{
  "type": "column",
  "title": "季度营收走势（亿元）",
  "categories": ["Q1", "Q2", "Q3", "Q4E"],
  "series": [{"name": "营收", "values": [{"fact": "F5"}, {"fact": "F6"}, {"fact": "F7"}, {"fact": "F11"}]}]
}
```

## 2. Hybrid Editable Diagrams (`<div>` Nodes + Text-Free `<svg>` Connectors)

Putting `<text>` inside `<svg>` rasterizes labels into PNGs. Instead, split every architecture/process/roadmap diagram into **two aligned layers**:
- **Back layer (`data-ppt="diagram"`)**: Pure geometric `<svg>` containing arrows, Bezier flow connectors, zone bands, rings, or grid lines — **ZERO `<text>` tags** (`rasterized_diagram_chars = 0`).
- **Front layer (`data-ppt="card"`)**: Positioned HTML `<div>` nodes holding headings, metrics (`data-fact`), and descriptions — emitted as **100% native editable DrawingML shapes & text** (`native_char_ratio = 1.0`).

```html
<div class="diagram-stage" style="position:relative; width:680px; height:430px;">
  <!-- Layer 1: Pure vector arrows & architectural frame (ZERO <text> inside SVG!) -->
  <div data-ppt="diagram" data-ppt-name="arch-connectors" style="position:absolute; inset:0;">
    <svg viewBox="0 0 680 430" width="680" height="430" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#1D4ED8"/>
        </marker>
      </defs>
      <path d="M 210 95 L 270 95" stroke="#1D4ED8" stroke-width="2.5" fill="none" marker-end="url(#arr)"/>
      <path d="M 460 95 L 520 95" stroke="#1D4ED8" stroke-width="2.5" fill="none" marker-end="url(#arr)"/>
    </svg>
  </div>
  <!-- Layer 2: Native editable DrawingML node boxes -->
  <div data-ppt="card" data-ppt-name="node-1" style="position:absolute; left:16px; top:40px; width:190px;">
    <div style="font-size:15px; font-weight:700;">高速双相机采图</div>
    <div style="font-size:13px; color:var(--ppt-muted);">微米级全量成像</div>
  </div>
</div>
```

## 3. Five Visual Hygiene Rules Enforced by `visual_critic.py`

1. **Never stretch a bordered box over empty space** — Every bordered/filled box's inner content must cover `>= 55%` of its inner height (no floating text centered inside a 440px hollow box).
2. **One primary visual anchor per content slide (`>= 25%` canvas)** — Start from a grounded photo (`<img data-asset-slot="p03">`), hybrid editable diagram, native chart, or structured table, then wrap concise editorial text around it.
3. **Group with surface tint and spacing, not endless borders** — Keep distinct bordered boxes `<= 4–6` per slide; use subtle background bands and hairline rules instead of putting every bullet in its own box.
4. **Keep badges/tags close to their headings** — Never use `justify-content: space-between` across a 700px row that detaches a tiny tag `> 280px` from its title.
5. **Inspect at full `1280×720` (1:1)** — Never judge typography, line wraps, or box harmony from a shrunken thumbnail collage.

Supply only the JSON script inside the chart container. Fact injection generates the SVG preview from the resolved series. Configure point_colors, data_labels, gridlines, value_axis and gap_width in that same object. Hand-authored preview nodes cause fact-locked builds to fail.
