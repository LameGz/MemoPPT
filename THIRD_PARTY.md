# Third-Party Notices & Attributions

## 1. PPT Master (`hugohe3/ppt-master`)
- Repository: https://github.com/hugohe3/ppt-master
- Usage: Major architectural inspiration for strategist/executor separation, intermediate visual language compiled deterministically into native editable `.pptx`, and the optional editable SVG diagram lane (`docs/svg-contract.md`). Not bundled in this package; verify upstream license terms if bundling.

## 2. LINUX DO Community (`topic/1782304`)
- Reference: https://linux.do/t/topic/1782304/34
- Usage: Key workflow inspiration for consultant-style intake, sticky-note pyramid outlining, separation of planning storyboard vs visual design, and Bento Grid card-based slide composition.

## 3. ref-to-pptx-skill (MIT License)
- Repository: https://github.com/forguse/ref-to-pptx-skill
- License: MIT
- Usage: The original v1 concepts for package verification (`verify_pptx.py`), authored content verification (`verify_authored_content`), and East Asian font slot preservation (`east_asian_fonts.py`) inspired the v1 guardrails and were substantially rewritten and extended in v2 (`tools/_ooxml.py`, `tools/pptx_package_guard.py`, `tools/pptx_text_coverage.py`, `tools/pptx_fonts.py`).

## 4. Sample Assets
- All sample HTML slides, generated backgrounds, and PPTX artifacts in `samples/` are procedurally generated using pure CSS and Python in this repository and are released under the MIT License. No third-party stock photography is bundled.
