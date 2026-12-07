# Troubleshooting

## 1. PowerPoint shows "We found a problem with some content... attempt to repair"
- Run `python tools/pptx_package_guard.py deck.pptx` first. Common triggers caught automatically by v2:
  - Missing `[Content_Types].xml` Override or Default entry
  - Duplicate `cNvPr@id` within a slide
  - Broken internal relationship target
- If you wrote custom XML post-processing, ensure it uses `lxml` (never stdlib `xml.etree.ElementTree`, which strips `mc:Ignorable` namespaces) and inserts `a:rPr` children in strict ECMA-376 XSD order (`_ooxml.rpr_insert_index`).

## 2. `render_pptx.py` fails with COM error `-2147221164` ("Class not registered")
- Microsoft PowerPoint desktop is not installed or not registered for COM on the current machine (common on Linux/macOS or headless Windows servers).
- Options:
  - Install LibreOffice (`soffice`) for smoke-test PNG rendering (`smoke_only: true` — useful for quick inspection, does not satisfy the production visual gate).
  - Pass `--allow-render-skip` to `ppt_gate.py` during CI/development, then run `render_pptx.py` + `visual_diff.py` on a Windows workstation with PowerPoint before final client sign-off.

## 3. Chinese fonts fall back to SimSun (宋体) on another machine
- Ensure `fonts.json` specifies both `latin` and `ea` slots and run `scene_to_pptx.py --fonts fonts.json` (or `pptx_fonts.py --theme fonts.json`).
- If an external exporter produced a PPTX missing `a:ea` slots on specific shapes or tables, patch it with:
  ```bash
  python tools/pptx_fonts.py deck.pptx --map fix.json -o deck_fixed.pptx
  ```
- For guaranteed cross-OS display (macOS/Linux/iPad), either use widely available fonts or embed font subsets via `render_pptx.py --embed-fonts` on Windows (subject to font license `fsType`).

## 4. `deck_lint.py` warns `heavy_weight_degrades_to_bold`
- DrawingML only has a boolean bold flag (`b="1"`, equivalent to CSS `700`). CSS `font-weight: 800/900` visually thins unless mapped to an installed Heavy/Black typeface.
- Set `weights.heavy_face` in `fonts.json` (e.g. `"Source Han Sans SC Heavy"` or `"Microsoft YaHei UI"`) if installed on target viewing machines.

## 5. `export_manifest.py verify` fails after quick manual tweaks
- This is intentional tamper protection. Either update the HTML source and re-run `ppt_gate.py`, or explicitly re-bless the edited PPTX with `export_manifest.py write` after running `pptx_package_guard.py` and `pptx_text_coverage.py`.
