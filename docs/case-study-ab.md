# Empirical Case Study: Track A vs B1 vs B2 & Engineering Notes

## 1. Summary of A/B/B2 Benchmark Outcomes

Three delivery strategies were evaluated head-to-head on identical slide content and verified via real Microsoft PowerPoint COM rendering:

| Strategy | Description | Visual Fidelity | Native Editability | Verdict |
|---|---|---|---|---|
| **Track A (Raster)** | HTML rendered at high DPI and placed as full-bleed slide image | Highest (pixel-identical to browser) | `0.0` (uneditable) | **Default** when editing is not required (Principle P1). |
| **Track B1 (Flat SVG Rewrite)** | Hand-written simplified SVG with flat solid background | Low (atmospheric depth, textures, and lighting lost) | `1.0` | **Rejected** — degrades visual craft to fit exporter (Principle P2). |
| **Track B2 (Hybrid)** | Atmosphere baked into background + native foreground cards, text, tables, charts | High (eliminates intuitive gap vs Track A) | `1.0` | **Standard editable track**; automated via DOM-first `scene.json` in v2. |

## 2. Key v1 → v2 Lessons Learned

1. **Pre-export overlap linting catches layout bugs early**: In the original HTML benchmark, a bottom conclusion banner overlapped the left footer label (`bottom: 0; height: 60px` over `bottom: 20px`), causing visible text bleed-through in Track A. `tools/deck_lint.py` now catches pairwise text bounding-box overlaps before PPTX emission.
2. **Character-weighted coverage beats page-weighted ratios**: A rasterized slide containing a single native page-number box previously scored `editable_text_ratio = 1.0`. v2 computes `native_char_ratio` by matched native characters over total authored source characters.
3. **Multiset unit consumption prevents substring false passes**: Flat `str.count()` allowed deleting hero KPI words (`"100%"`, `"千年"`, `"百万年"`) without failing whenever those substrings appeared inside the slide headline. v2 consumes discrete PPTX units and non-overlapping spans.
4. **Dithered JPEG 4:4:4 + deduplication solves deck bloat**: Switching opaque baked backgrounds from uncompressed 2560×1440 PNG (`~1.72 MB/slide`) to dithered 1920×1080 JPEG Q88 `subsampling=0` deduplicated by SHA-256 reduced the 3-slide v2 sample deck to **128 KB total** (`~50 KB` per unique atmosphere).

## 3. Verified Platform & OOXML Quirks

- **305-EMU width quirk**: Some SVG-to-PPTX exporters emit `sldSz@cx = 12191695` instead of `12192000` (~0.003 mm difference). `pptx_package_guard.py` uses a `1e-4` relative aspect-ratio tolerance rather than `1e-5` to avoid false rejections.
- **`ElementTree` corrupts `mc:Ignorable` on write**: Python's stdlib `xml.etree.ElementTree` strips XML namespace declarations only referenced inside attribute values such as `mc:Ignorable="p14"`, causing PowerPoint repair prompts. Therefore, read-only guards stay stdlib, while all XML-modifying tools (`pptx_fonts.py`, `scene_to_pptx.py`) use `lxml`.
- **Host virtualenv `PYTHONPATH` hijacking**: When invoking an external Python interpreter as a subprocess from inside another virtualenv, strip `PYTHONPATH` and `PYTHONHOME` from the child environment so incompatible native wheels (such as mismatched Pillow/lxml builds) are not imported across runtimes.
- **Dotfile `[Content_Types].xml` check**: `_rels/.rels` has basename `.rels`; `posixpath.splitext('.rels')` returns `('.rels', '')` in Python. `_ooxml.py` handles dotfile extensions explicitly so valid packages are never falsely flagged.
