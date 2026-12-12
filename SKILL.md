---
name: memoppt
description: MemoPPT — Use when a Hermes agent must learn from reference PPTX/PDF decks, discover and reuse grounded local images or PDF figures, grow a reusable HTML+SVG template library, and compile slide designs into editable native DrawingML PPTX decks with honest, deterministic quality gates.
version: 4.0.1
license: MIT
metadata:
  hermes:
    tags: [presentations, powerpoint]
---

# MemoPPT v4.0.1 (Hermes-Scheduled Self-Learning HTML+SVG Architecture)

Single-source HTML-to-PPTX pipeline (`HTML+SVG → scene.json → PPTX`) with unified canonical taxonomy (`taxonomy.json`), WAL SQLite library (`library.sqlite` + `events.jsonl`) housing both trusted local photos and a **self-growing reusable HTML+SVG template store (`template_store.py`)**, falsifiable ruling ledger (`judgments.jsonl` with `retire`), visual density/harmony critic (`visual_critic.py`), boss-diff learning (`deck_diff.py`), and a Hermes-scheduled planning and delivery workflow (`hermes_ppt.py`). External factual knowledge stays in Hermes's own knowledge base and enters cleanly via `facts.json`.

## 标准单 · 大纲与策划稿

按 `prepare → plan → draft → approve-plan → resolve → build → mark-final` 执行。
`plan` 返回 6 表示 `needs_evidence`。按 retrieval_queries.json 检索 WeKnora，人工核对来源，更新事实和缺口后重跑。
输出策划稿后停下等待用户确认。收到确认才运行 `approve-plan --by user`。明确放弃审批时使用 `--by waived`。
HTML 每页填写与锁一致的 ppt-page-id。用户改过策划稿时先预览 plan-sync，再按审阅结果应用并重新确认。
完整参数见 [大纲与策划稿](docs/outline-and-draft.md)。

## 快速单 · 跳过策划阶段

快速单使用独立项目目录，按 `prepare → resolve → build → mark-final` 执行。构建结果记录 `no_plan_lock`。已执行 `plan` 的项目如果返回 `plan_approval_required`，继续标准单的审批步骤。

## 0. Recommended Hermes Batch Flow (`tools/hermes_ppt.py`)

**Primary engine (`--engine html`)**: LLM authors bespoke visual-first HTML+SVG slides using the auto-generated `tokens.css`, `<span data-fact="F12" data-fact-mode="split"></span>`, `<img data-asset-slot="p03">`, and hybrid editable diagrams (`<div>` nodes + text-free `<svg>` connectors — see [docs/hybrid-diagram-recipes.md](docs/hybrid-diagram-recipes.md)), gated by `html_fact_inject.py` + `visual_critic.py` + `ppt_gate.py`.
When adapting a recalled template, copy its `reuse_meta_tag` into the page head. Omit the template ID for a new layout. Set `<meta name="ppt-intent" content="…"/>` on every page.

For build exit codes 3 and 4, report “未经 PowerPoint 真机渲染验证”.

**Fallback engine (`--engine adaptive`)**: Deterministic `SlidePayload` template FSM for weak models or rapid drafts.

```bash
# 1. Prepare once per deck (emits tokens.css, recalls user's self-built HTML templates FIRST, genre-filtered exemplars, Top-3 rulings, facts from Hermes KB)
python tools/hermes_ppt.py prepare --project proj/ --genre executive_report --db library.sqlite --judgments judgments.jsonl --facts facts.json --base-pptx corp.pptx

# 2. Resolve media slots in batch (trusted-source hard entity filter + CJK-bigram FTS5 + bounded feedback ranking -> auto-bind ONLY for single verified entity hit, else slot-cropped #0..#6 contact sheet; exits 5 on missing_asset)
python tools/hermes_ppt.py resolve --project proj/ --payload proj/payload.json --db library.sqlite

# 3A. Build (PRIMARY --engine html: logs pick/#0 feedback when --db passed, injects data-fact & verified assets, emits slot_map.json -> visual_critic -> 8-stage ppt_gate)
python tools/hermes_ppt.py build --engine html --project proj/ --html-dir proj/html --payload proj/payload.resolved.json --selections proj/selections.json --db library.sqlite --events events.jsonl -o out/deck.pptx --facts facts.json --base-pptx corp.pptx --allow-render-skip

# 3B. Build (FALLBACK --engine adaptive: deterministic SlidePayload FSM for fast drafts / weak models)
python tools/hermes_ppt.py build --engine adaptive --project proj/ --payload proj/payload.resolved.json --selections proj/selections.json --db library.sqlite --events events.jsonl -o out/deck.pptx --facts facts.json --allow-render-skip

# 4. Post-delivery self-learning loop (diff generated vs boss-finalized PPTX, block trust-laundering of generated photos, demote boss-replaced photos, update template retention, auto-save boss-retained HTML slides into template_store with --save-templates, emit proposed_rulings for human confirmation)
python tools/hermes_ppt.py mark-final --generated out/deck.pptx --final out/boss_final.pptx --genre executive_report --db library.sqlite --events events.jsonl --slot-map proj/slot_map.json --save-templates --entities entities.json
```

### 0B. Self-Built Template Library & Asset Library Maintenance (`template_store.py`, `library_db.py`)
```bash
# Manage self-built reusable HTML+SVG templates (validated by visual_critic, ranked by Laplace-smoothed boss retention)
python tools/template_store.py save --db library.sqlite --events events.jsonl proj/html/01_exec.html --critic-html proj/render_work/html/01_exec.html --genre executive_report --intent evidence_media
python tools/template_store.py recall --db library.sqlite --genre executive_report --top 4
python tools/template_store.py retire --db library.sqlite --events events.jsonl --id tpl_executiv_evidence_xxxxxxxx --reason "superseded"

# Scan local photo folders (skips OneDrive cloud placeholders, non-destructive dHash+camera+time+HSV burst fold)
python tools/library_db.py ingest-assets --db library.sqlite --root photos/ --entities entities.json

# Ingest historical/reference PPTX (Theme DNA + foreground pptx_context media [skips baked full-canvas backgrounds] + optional curated exemplars)
python tools/library_db.py ingest-pptx --db library.sqlite ref.pptx --genre executive_report --curate-pages 2,4 --entities entities.json

# User-certify entity bindings (writes to append-only events.jsonl + library.sqlite)
python tools/library_db.py confirm-entity --db library.sqlite --events events.jsonl --entity ent:tf-3721 --shas <sha1>,<sha2>

# Ingest out-of-band VLM soft tags (preserves human slide descriptions, appends bigrams; never passes hard entity filter)
python tools/library_db.py tag-batch --db library.sqlite vlm_tags.json

# Cascade-delete a confidential/retired deck (removes deck, pages, orphaned pptx_context entities/assets/extracted_media)
python tools/library_db.py forget-deck --db library.sqlite --events events.jsonl --deck-sha <deck_sha256>

# Replay events.jsonl decisions (entity_confirmed, asset_picked/rejected, template_*, deck_deleted) onto library.sqlite
python tools/library_db.py rebuild --db library.sqlite --events events.jsonl
```
- `entities.json` schema: `{"entities": [{"id": "ent:tf-3721", "names": ["TF-3721"], "not": ["TF-37210"]}], "path_rules": [{"glob": "产品图/TF-3721/**", "entity": "ent:tf-3721"}]}`
- `selections.json` schema: `{"p02": 2, "p05": 0}` (`#1..#N` binds the corresponding contact-sheet tile; `#0` rejects all candidates cleanly).

## 1. Upstream Hermes Workflows (Run Before Authoring HTML)

### 1A. Learn from Reference PPTX / PDF & Recall Rulings
```bash
# 1. Dissect any external reference .pptx OR .pdf slide deck into objective facts (never guess fonts from pixels)
python tools/ref_ingest.py reference.pptx --pages 1,2,5 -o work/ref_profile.json
python tools/ref_ingest.py keynote.pdf -o work/pdf_profile.json --overview-out work/overview.png --render-pages-dir work/pages/

# 2. Record a validated falsifiable ruling after verifying it on a new slide
python tools/judgment_store.py record \
  --store memory/judgments.jsonl \
  --genre executive_report --page-type split_image_text \
  --rule "左图右文 42:54，左侧无边框裁切横图，右侧标题<=18字" \
  --relations-json '[{"region":[0.05,0.16,0.42,0.74],"must_preserve":"无边框满裁切横图","failure_signal":"加白框或缩成缩略图"}]'

# 3. Recall Top-3 rulings before drafting a new deck (precedence: current_request > judgment > genre > baseline)
python tools/judgment_store.py recall --store memory/judgments.jsonl --genre executive_report --page-type split_image_text --top 3

# 4. Retire/supersede an outdated ruling cleanly (keeps JSONL audit history)
python tools/judgment_store.py retire --store memory/judgments.jsonl --id J001 --superseded-by J005 --reason "老板改用新规范"

# 5. Preview a compact <=300-character memory entry or preview 10-ruling distillation
python tools/judgment_store.py sync-memory --store memory/judgments.jsonl
python tools/judgment_store.py distill-preview --store memory/judgments.jsonl --threshold 10
```

### 1B. Discover & Reuse Existing Images / PDF Figures First
```bash
# 1. Search local assets (and optionally PDF captions) with hard entity anchors BEFORE pixel ranking
python tools/asset_find.py search --roots assets/ --query "H100 封装截面" --require "H100" --aspect 4:3 --pdf report.pdf

# 2. Extract real figures from a source PDF (index -> 200 DPI gridded preview -> 300 DPI lossless crop)
python tools/pdf_figure.py index report.pdf
python tools/pdf_figure.py preview report.pdf --page 3 -o work/p3_grid.png
python tools/pdf_figure.py crop report.pdf --page 3 --bbox 0.1,0.15,0.9,0.55 -o work/fig3.png --trim-white --manifest work/assets.json

# 3. Search offline MIT SVG icons with Chinese/English aliases (replaces hand-drawn ugly SVG)
python tools/asset_find.py icon-search --query "风控 安全" --include-svg

# 4. Enforce provenance ledger (blocks AI-generated real-world entities!)
python tools/asset_find.py verify work/assets.json
```

## 2. Track Decision & Single-Command Gate

| Track | When to use | Output |
|---|---|---|
| **Track B2 (`--track b2`, default for editable delivery)** | Recipient needs an editable `.pptx` | Clean atmosphere `p:bg` (JPEG 4:4:4 Q92 @2.0×) + native `p:pic` images, movable cards (zero ghost panels), grouped text, native tables, strict charts, optional speaker notes |
| **Track A (`--track a`, presentation-only)** | Aesthetics-first slide deck where no PowerPoint editing is required | Full-bleed 16:9 PNG raster slides from Playwright reference renders |

```bash
python tools/ppt_gate.py <html_dir> \
  --work-dir work/ \
  -o out/deck.pptx \
  --track b2 \
  --fonts samples/fonts.json \
  --assets work/assets.json \
  --base-pptx corp_template.pptx \
  --fact-lock fact_lock.json
```

Optional Phase 2 flags on `ppt_gate.py` / `scene_to_pptx.py` / `deck_lint.py`:
- `--base-pptx corp.pptx [--layout-name Blank | --layout-idx N] [--override-master-bg]` — Inherit corporate slide master, Logo, footer, and theme `schemeClr` bindings instead of creating a blank deck.
- **Manual-edit overwrite lock** — Both `draft` and `build` protect existing files with missing or mismatched export hashes. Save to a new path unless the user explicitly authorizes `--force-overwrite`.
- `--fact-lock fact_lock.json` — Numeric whitelist guard across native text, tables, and chart values.
- `--de-ai [--max-cards 4]` — Genre-scoped De-AI text hygiene (bans `!`, clichés, trailing ellipsis, rhetorical headings, and card overload).
- `--layout-contract layout_contract.json` — Declarative positive spatial geometry contract (`align_top`, `align_left`, `equal_width`, `equal_gap_x`, `inside`, `avoid`).

Fixed gate sequence (never reorder):
1. `html_to_scene.py` — Playwright (1280×720 default `--scale 2.0` → 2560×1440, `--jpeg-quality 92`) extracts DOM geometry, native `<img>` assets, standard `box-shadow` → `a:outerShdw`, localized movable glass-panel PNGs (hidden from `p:bg` so dragging leaves zero ghost), strict charts, diagram SVG text disclosures, optional `<aside data-ppt="notes">`, and deduplicated dithered JPEG backgrounds → `scene.json`.
2. `asset_provenance` — Runs automatically when `--assets` or `assets.json` is present; blocks fabricated `generated` real-world entities and checks SHA-256 + resolution floor.
3. `deck_lint.py` — Pre-export check on `scene.json`: text/Bento overlaps, per-role min font size, unresolved/low-res `<img>`, banned `text-align: justify`, off-canvas elements, allowlist, `--forbid-terms`.
4. `scene_to_pptx.py` — Emits Track A or B2 `.pptx` (native `p:pic` with `srcRect` cover crop, `a:outerShdw`, movable grouped glass panels, strict 6-type charts, speaker notes, `a:ea` theme slots).
5. `pptx_package_guard.py` — Read-only stdlib audit: ZIP CRC, duplicate entries, XML/`.rels`, `[Content_Types].xml`, duplicate `cNvPr@id`, canvas ratio, media budget, overflow heuristics, slide fingerprints.
6. `pptx_text_coverage.py` — Multiset text coverage + **native chart numeric value verification** + speaker notes check + honest `rasterized_diagram_chars` / `effective_editable_char_ratio` disclosure.
7. `render_pptx.py` & `visual_diff.py` — PowerPoint COM ground-truth SSIM (exit `0`), LibreOffice smoke SSIM (`passed_smoke`, exit `3`, `visual_verified=false`), or explicit `--allow-render-skip` (`passed_unverified`, exit `4`, `visual_verified=false`).
8. `export_manifest.py` — Portable relative-path SHA-256 tamper manifest.

## 3. Six Hard Rules

1. **HTML is the single source of truth** — Author in HTML; never hand-rewrite slides in SVG to approximate HTML ([docs/svg-contract.md](docs/svg-contract.md)).
2. **Real photos stay native `p:pic`; cards leave zero ghost panels** — Only slide-level ambient gradients/dot-grids stay in `p:bg`. `<img>` emits native replaceable `p:pic`; outer `box-shadow` maps to `a:outerShdw`; `backdrop-filter` cards emit a localized panel PNG grouped with their text in `p:grpSp`.
3. **Find existing real images before generating; never fabricate real-world entities** — Always run `asset_find.py` / `pdf_figure.py` first. Missing real-world photos return `missing_asset` and must be requested from the user.
4. **Never guess fonts or layouts from screenshots alone** — Run `ref_ingest.py` on external `.pptx` files and store falsifiable rulings via `judgment_store.py`.
5. **No silent downgrades & no fake green lights** — Unknown chart types or invalid chart JSON fail immediately; chart numeric values are audited; exit codes strictly distinguish `0` (`passed` COM verified), `3` (`passed_smoke` LibreOffice), `4` (`passed_unverified` skipped), `1` (`failed`), and `2` (`error`).
6. **Read-only guards use stdlib; XML writers use `lxml`** — Preserves `mc:Ignorable` namespaces and ECMA-376 XSD element order.

## 4. Tool & Documentation Map

- MemoPPT v3.7 self-learning, visual-first HTML & library tools: `tools/hermes_ppt.py`, `tools/template_store.py`, `tools/html_fact_inject.py`, `tools/visual_critic.py`, `tools/adaptive_render.py` (fallback), `tools/library_db.py`, `tools/deck_diff.py`, `tools/_taxonomy.py` (`taxonomy.json`)
- Upstream Hermes tools: `tools/ref_ingest.py`, `tools/judgment_store.py`, `tools/asset_find.py`, `tools/pdf_figure.py`
- Core compile & gate tools: `tools/ppt_gate.py`, `tools/html_to_scene.py`, `tools/scene_to_pptx.py`, `tools/deck_lint.py`, `tools/pptx_package_guard.py`, `tools/pptx_text_coverage.py`, `tools/pptx_fonts.py` (`tools/fix_ea_fonts.py` shim), `tools/render_pptx.py`, `tools/visual_diff.py`, `tools/export_manifest.py`
- Specifications: [docs/hybrid-diagram-recipes.md](docs/hybrid-diagram-recipes.md), [docs/hermes-adaptive-architecture.md](docs/hermes-adaptive-architecture.md), [docs/architecture.md](docs/architecture.md), [docs/principles.md](docs/principles.md), [docs/scene-contract.md](docs/scene-contract.md), [docs/drawingml-rules.md](docs/drawingml-rules.md), [docs/svg-contract.md](docs/svg-contract.md), [docs/troubleshooting.md](docs/troubleshooting.md)
- Tests: `tests/test_kit_v2.py`, `tests/test_kit_v3.py`, `tests/test_hermes_v35.py` (`pytest -v`).

## Style profiles

Learn with `python tools/style_profile.py learn reference.pptx --name Quarterly --lib lib`.
Use `list --lib lib` and `show --id STYLE_ID --lib lib` to inspect evidence. Select a profile with
`hermes_ppt.py prepare --db lib/library.sqlite --style STYLE_ID`. Review proposed style updates after
finalization. Only after confirmation run `style_profile.py apply-update --lib lib --id STYLE_ID --updates changes.json`
with a JSON field map such as `{"type_scale_px.body": 18}`. Use `retire --lib lib --id STYLE_ID` to retire a profile.

## 定稿之后

逐项审阅 `mark-final` 的 `next_actions`、`proposed_rulings`、`proposed_outline_rulings`、`proposed_style_updates` 和 `memory_entry_suggestion`。判例和风格更新经用户确认后才写入项目账本。
运行 `judgment_store.py sync-memory --store <账本路径>` 获取最新的 `memory_entry` 和
`replace_hint`。用 Hermes 自带的 `memory` 工具在 memory 目标中新增该条目，已有对应前缀时
用当前条目文本定位并更新。由 Hermes 管理其用户目录下的记忆文件。
