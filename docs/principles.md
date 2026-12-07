# Architectural Decision Records & Design Principles

These principles preserve the empirical engineering and aesthetic decisions established during A/B slide production benchmarks, anonymized for general reuse.

## P1 — HTML Is the Aesthetic Baseline (Track Default Policy)

- **Context**: In side-by-side human visual evaluation of an HTML-rendered raster slide (Track A) versus a hand-simplified native vector export (Track B1), reviewers consistently preferred Track A on first glance. Analysis showed the preference did not come from rasterization itself, but from rich atmospheric styling (ambient gradients, subtle textures, translucent layering, glow) that naive vector rewrites dropped.
- **Decision**: Keep HTML as the aesthetic baseline and Track A (`html_raster`) as the default delivery mode whenever downstream slide editing is not requested. Enable native editable delivery (Track B2) strictly on request, and only when the atmosphere layer is faithfully preserved and deterministic quality + visual gates pass.
- **Machine-Readable Rule**:
  `default_track=html_raster; native_track=on_request; native_track_requires=atmosphere_baked && gate_pass`
- **Consequences**: Tooling serves visual quality rather than dictating a degraded aesthetic floor.

## P2 — Never Degrade Design Assets to Fit an Exporter

- **Context**: Converting rich HTML designs into simplified flat-color vector shapes strips visual hierarchy and craft ("absorbing a tool by discarding what made the original slides look good").
- **Decision**: Use the hybrid B2 model for editable decks: automatically bake non-native atmospheric/optical layers (ambient radial gradients, dot grids, photography, `backdrop-filter` blur, blurred shadows) into a deduplicated background image (`p:bg`), while emitting all foreground cards, text, tables, and charts as native DrawingML objects.
- **Machine-Readable Rule**:
  `live_text_hybrid=atmosphere_baked_bg+native_cards_text_tables_charts; forbid_flat_rewrite=true`
- **Consequences**: Native editable slides retain the atmospheric depth of the HTML design while achieving `native_char_ratio = 1.0`.

## P3 — Single Source of Truth via `scene.json` IR (v2)

- **Context**: v1 required authoring HTML first, manually hiding elements to capture a background PNG, and then hand-writing a parallel SVG coordinate layout — creating dual-source maintenance drift and limiting testing to simple KPI cards.
- **Decision**: Extract geometry, computed styles, rendered `innerText`, and baked backgrounds programmatically from Playwright into an explicit `scene.json` IR, then emit either Track A or Track B2 from that single IR. Reserve SVG strictly for vector diagrams/icons (`docs/svg-contract.md`).
- **Consequences**: Eliminates manual coordinate translation, supports multi-line reflow, native tables, native charts, and glassmorphism panels automatically, and gives every quality gate a deterministic ground-truth contract.
