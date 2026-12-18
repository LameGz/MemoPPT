# Changelog

## 5.3.0

- **旗舰主路径纠错与明确分工**：在 `SKILL.md` 与 `README.md` 重新确立 **`--engine html`（1280×720 定制 HTML + 纯几何无字 `<svg data-ppt="diagram">` + 原生 `<div data-ppt="chart">` + 外部无字商业配图 + `data-fact` 事实锁）**为高视觉上限交付的首选主路径，并写死三项 HTML-PPT 硬纪律（禁止嵌套 `data-ppt="card"`、禁止用 PIL 几何块充当插图/地图、原生图表严禁混轴失真）；将 `block_compiler` / `apply-archetype` 明确降级为学版式试填压测与零生图保底引擎。
- **接入外部无字商业生图通道与素材防线**：新增 [tools/image_provider.py](tools/image_provider.py)、[tools/media_jobs.py](tools/media_jobs.py) 与 [tools/visual_media.py](tools/visual_media.py)，支持 OpenAI 兼容 HTTP 生图协议与脚本适配器（凭据仅从环境变量读取、禁止重定向透传密钥、拦截原图裁剪/文字渗漏），配套 [tests/test_v52_image_provider_and_media_guards.py](tests/test_v52_image_provider_and_media_guards.py)。
- **小模型蓝图契约容错与编译器 P0 修复**：`block_graph.py` 新增 `normalize_host_blueprint` 与全量报错收集 `collect_validation_errors`；修复 `block_compiler.py` / `slot_solver.py` 语义字号 token、`icons: bool` 异常、`direction: "horizontal"` 高度塌陷与未知 SVG 母题静默告警；修复 `render_pptx.py` 准确识别 WPS Presentation COM 与 Microsoft PowerPoint COM。

## 5.2.0 后续修复

- 新增 [`complete-blueprint`](docs/blueprint-completion.md)，按参考图和已有事实生成补齐副本。可复用同稿人工底栏和断点，自动重算按类别绑定的差值，补齐柱线组合、线尾标注、分栏图例和流程时点。缺少的目标、历史或类别保留在报告中。
- 原图检测到两列差值而蓝图只有一列时，审查仍提示缺失的一列。相同输入重跑不会重复加列或重复生成事实。
- 原生横条图按源数据从上到下排列，网页与 PPTX 共用绘图区。新增按类别绑定差值的写法，例如 `"values": {"来料": {"fact": "D1"}, "终测": {"fact": "D2"}}`。也可以传入带 `category` 的对象列表。类别必须完整、唯一。旧数组按原顺序兼容，调用方仍需确保每个差值与对应类别匹配。
- `deck_lint` 检查差值列的类别和行中心。`pptx_text_coverage --scene` 回读原生类别轴、分类缓存、绘图区和独立文本框。旧错稿需要从蓝图重新生成。堆叠图的窄段标签可移到目标线外侧，仍与内嵌数据关联。
- 折线图与符合条件的单轴百分比组合图共享网页和原生图表刻度。混合单位和双轴组合图沿用原逻辑。
- [Hermes 接口约定](docs/HERMES_PLUGIN_CONTRACT.md) 明确宿主禁用本地库的优先级。修复 `slot-brief --id` 可读本地原型，以及 `insights --events` 解析多行事件时丢失客户或交付标识的问题。
- 导出时核对 COM 应用的实际安装目录。WPS、未识别的 COM 应用和 LibreOffice 只做兼容性检查。独立比较两张图片不会授予微软 PowerPoint 验收状态。

## 5.0.0

- **可组合多面板块图谱（Composable Multi-Panel Block-Graph，`memoppt.blueprint/2`）**：
  - 彻底打破固定 4 套宽屏原型的结构天花板，新增统一无原文/无原图块图谱契约 [tools/block_graph.py](tools/block_graph.py)（`memoppt.blueprint/2`），覆盖 7 类正交内容原语（`text` / `stat` / `chart` / `flow` / `table` / `media` 含本体叠标 / `icon`）、`group` 布局组合器（`stack` / `grid` / `split` / `overlay`）、白名单无字 `free_svg`、正交外框（`none` / `hairline` / `tint` / `solid` / `bubble` 四向尾标 / `chevron`）与标题饰件（`text` / `pill` / `tab` / `rule`）、背景底纹（`dot` / `grid` / `circuit`）、合法跨边叠放（`overlay_of` + `straddle`）、有向连接关系（`relations`）以及按参考图学习的 `style` 风格向量。
  - 新增通用多面板块图谱编译器 [tools/block_compiler.py](tools/block_compiler.py)（`BLOCK_COMPILER_VERSION = "1.0"`）：按每个块的归一化坐标、父子嵌套、跨边叠放与 `z` 层级动态排布，自动守住最小字号与 WCAG `4.5:1` 对比度，所有数字走 `data-fact` 槽位，`native_char_ratio = 1.0`、`rasterized_diagram_chars = 0`，并提供任意图谱通用的 3 组跨主题试填生成器 `synthetic_block_trial_cases`。
- **可量化拓扑保真门禁（`topology_lint`）与动态风格配方**：
  - 升级 [tools/html_to_scene.py](tools/html_to_scene.py) 透传 `data-ppt-block-id` / `data-ppt-block-kind` / `data-ppt-block-part` / `data-ppt-relation`（无属性时零影响）；
  - 新增 [tools/topology_lint.py](tools/topology_lint.py)，对渲染后的 `scene.json` 校验必选块覆盖、类型一致、有向连接、空间顺序与风格向量偏差，输出 `structural_score`；
  - 修复 [tools/design_recipe.py](tools/design_recipe.py) 中 `recipe_lint()` 的 `bbox.w/h` 读取 bug，新增 `build_recipe_from_block_graph()`，按学到的 `style` 向量动态参数化 `boxed_max` 与防呆规则（不再一刀切抹掉高密信息图特征）。
- **复杂旧稿 PPTX → `memoppt.blueprint/2` 自动提取与双阶段学习**：
  - 新增 [tools/pptx_to_block_graph.py](tools/pptx_to_block_graph.py) 及 CLI / Harness 命令 `inspect-blocks` / `learn-blocks`（在 `agent_harness.py` 中注册 `memoppt.blueprint/2` 与两阶段确认 Schema）：可从此前被整页换填拒收的复杂旧稿直接抽取多面板结构（如 `v43` KV Cache 抽 24 块、`v35` HTML Primary 抽 8/13/16 块），经 3 组跨主题试填与 `topology_lint(strict=True)` 后以 `origin="ooxml_measured"` 隔离写入 `image_archetypes`（绝不污染 `personal_layouts`）。
- **三套异构风格真机 PowerPoint COM 泛化实测**：
  - 18 块高密信息图《大模型推理 KV Cache》（`SSIM = 0.9348`，652 字全原生可编辑，`topology_score = 1.0`）、稀疏无主图咨询表格复盘页（`SSIM = 0.9608`，351 字，`topology_score = 1.0`）、深色网格技术路线指标板（`SSIM = 0.9589`，263 字，`topology_score = 1.0`），三套均通过桌面 Microsoft PowerPoint COM 实机验收（退出码 `0`、`visual_verified = true`、`native_char_ratio = 1.0`、`rasterized_diagram_chars = 0`）。

## 4.5.0

- **Editorial 2.0 高质量信息图原型编译器（Workstream A）**：
  - 升级 [tools/archetype_compiler.py](tools/archetype_compiler.py) 至 `COMPILER_VERSION = "2.0"`，新增默认 `editorial` 档（保留 `--profile classic` 回退路径）：移除主图硬灰底衬底改用无字 SVG 柔光底座 + 轨道环，真正由 `regions` 坐标动态驱动区域排布（`solve_zones`），基于 `relations` 生成无字 SVG 折线引导线与锚点，支持 `fact_values` 驱动的真实比例条 / 排序刻度，引入 4 级表面语法（T0 无框 / T1 细线 / T2 浅底 / T3 单一焦点丝带）将全页盒子数压至 ≤5，KV Cache 样例经桌面 PowerPoint COM 实机验收退出码 `0`（SSIM `0.9286`、`native_char_ratio = 1.0`、`boxed_count = 4`、`connector_count = 5`）。
- **旧稿 PPTX 视觉风格 DNA 抽取、隔离存储与无卡片感渲染（Workstream B）**：
  - 升级 [tools/element_inventory.py](tools/element_inventory.py) 增加独立母版装饰通道 `chrome_candidates`（不改变既有节点与编号）；
  - 新增 [tools/style_dna.py](tools/style_dna.py) 与 [tools/style_dna_store.py](tools/style_dna_store.py)（`memoppt.style-dna/1` + 隔离表 `pptx_style_dna` / `pptx_style_origins` / `pptx_style_outcomes`）：支持从复杂旧稿页面（包括此前整页换填被拒的页面；30 份外部样稿 454/454 复杂页均可产出至少部分风格证据）提取不含原文原图的配色、字号阶梯、母版装饰与 5 种面板语言，遵循两阶段预览 + `--confirmed --sha256` 入库契约；
  - 升级 [tools/pattern_render.py](tools/pattern_render.py) 与 [tools/composition.py](tools/composition.py) 支持可选 `style_dna` 透传渲染（含**无卡片 `flat` / 细线 `divider`**、`outlined`、`filled`、`elevated` 及 4 类页眉页脚装饰，`dna_` 命名空间与 `mp_` 反馈对象完全隔离，文字对比度强制 ≥ `4.5:1`）。
- **统一“设计配方包” `memoppt.design-recipe/1` 与 CLI / Harness 集成（Workstream C）**：
  - 新增 [tools/design_recipe.py](tools/design_recipe.py) 与只读命令 `memoppt recipe`，可将已确认的发图原型与/或旧稿 Style DNA 编译为不含原文原图的像素空间预算、色板角色、表面语法、无字 SVG 母题、反 AI 卡片禁令与自检阈值（支持 `--with-scaffold` 与 `recipe_lint`）；
  - 新增 `memoppt learn-style`、`memoppt styles`、`compose --style-id`、`apply-archetype --profile --emit-recipe`，并在 `prepare` 中召回 `personal_pptx_styles` 与 `recipe_command`；保留原有 `learn --scope` 契约完全向后兼容。

## 4.4.1

- **修复 v4.4.0 图像测量与验证字段两处细节问题**：
  - 修复 [tools/image_inspect.py](tools/image_inspect.py) 右边缘采样的切片笔误（`pixels[:, -sx]` → `pixels[:, -sx:]`），与左边缘采样宽度保持对称一致；
  - 修正 [tools/image_learn.py](tools/image_learn.py) 与 [tools/image_store.py](tools/image_store.py) 的验证字段口径：新增 `blueprint_trial_passed` 表达 3 组试填通过，并将 `reference_fidelity` 显式置为 `false`（编译产物未与参考图做像素比对），同时在读写路径兼容迁移旧版 v4.4.0 摘要；
  - 在 `pyproject.toml` 的 `dev` 可选依赖中补齐 `PyMuPDF>=1.24.0`，避免全新环境安装 `.[dev]` 后运行 `pytest` 时在 `tests/test_kit_v3.py` 触发 `ModuleNotFoundError`。
- **全面核验并重写 `README.md` 与随包架构/量化配图**：
  - 结合代码逐行审阅重写 [README.md](README.md)，移除夸大表述，如实披露平台支持范围、默认门禁阈值（`0.88`）、8×8 分块近似 SSIM 口径、数字白名单边界、`learn` / `learn-image` / `insights` 确认契约、KV Cache 样例对象组成与可独立复核范围；
  - 重绘 `docs/assets/architecture.png`、`docs/assets/eval_learning.png` 与 `docs/assets/eval_making.png`，消除与源码及 README 之间的口径矛盾。

## 4.4.0

- **发图学版式（Image-to-Layout Learning）正式闭环（宿主识图 + 本地确定性测量/编译/试填，零内置 VLM API）**：
  - 新增 [tools/image_inspect.py](tools/image_inspect.py) 与 `memoppt inspect-image`：基于 Pillow + NumPy 本地只读测量 PNG/JPG/WebP 的画幅分类（自动拒绝竖版长海报进入整页原型，仅放行 `--scope style`）、主辅色与 4 阶色带、明暗色调、留白密度与候选区域，并可输出带 `0.0..1.0` 归一化坐标网格的参考辅助图。
  - 新增 [tools/archetype_compiler.py](tools/archetype_compiler.py)：定义受限结构化蓝图 `memoppt.blueprint/1`（严格白名单、禁原文/图片/脚本/URL 泄露、WCAG 4.5:1 对比度校验、强制 `hero_visual_slot.asset_policy == "new_text_free_asset"`），内置 4 种高频原型编译器（`central_hero_infographic` / `split_hero_cards` / `kpi_dashboard_grid` / `process_comparison`）与超容量拦截（如 7 项指标填 3 指标原型直接拒绝），4 类 × 3 场景共 12 页经桌面版 PowerPoint COM 真机实测平均 SSIM **`0.9744`**。
  - 新增 [tools/image_store.py](tools/image_store.py) 与 [tools/image_learn.py](tools/image_learn.py)：在个人库中新建隔离表 `image_styles` / `image_archetypes` / `image_verifications` / `image_outcomes`（绝不污染 OOXML 实测的 `personal_layouts`，永久保留 `origin="image_host_inferred"`）；新增两阶段 `memoppt learn-image`（不带 `--confirmed` 跑短文案 / 长压测 / 跨领域热管理 3 组 Chromium 真试填并输出 `proposal_sha256`，带 `--confirmed --sha256` 才入库）、`memoppt archetypes`（查询/停用/对称恢复）与 `memoppt apply-archetype`（换新主题与 `facts.json` 一键生成原生可编辑页面，接入 `prepare` 自动召回与 `memoppt.agent/1` 协议）。

## 4.3.1

- **修复区间数字与带单位数字的 `fact_lock` 白名单误报（`0.4-2um` / `0.4-2μm` / `10%-20%`）**：
  - 修复 `tools/deck_lint.py` 的 `_load_allowed_numbers()` 因 `normalize_chart_number` 字符串回退导致非纯浮点数（区间/带单位）无法走数字拆解分支的问题；
  - 升级 `_NUMBER_TOKEN_RE` 识别紧贴数字的常见物理/工程 ASCII 单位（`um`/`nm`/`mm`/`ms`/`Hz`/`GB`/`kW` 等）与 `%` 后区间连字符，确保合法区间不误报，同时仍严厉拦截伪造区间端点（如 `0.4-9um`、`999um`）；
  - 修复 `tools/portable_preview.py` 的 `_verify_preview_facts()` 直接读取 `numbers_by_source` 原始字符串未归一化的问题，与 `deck_lint.py` 保持一致。

## 4.3.0

- **外部真实 PPTX 召回率升级（Gap 1）**：新增 4:3 与 16:10 源稿安全等比适配（`contain` 缩放并标记 `requires_visual_review=True`），`unsupported_aspect_ratio` 跳过清零；新增单文本框 2–3 段落 `metrics` / `comparison` 识别与数字序号防误报守卫；支持显式图注标记的 `above` / `right` 方向与双向独占绑定（`below` 兼容既有 `pattern_id`）。30 份公开外部 PPTX 盲测（12 仓库 / 317 页）：整页通过 `36 → 50`（+38.9%，原 36 页零回退），局部模块 `12 → 16`（100% 试填精确率，拦截 1 页误判编号目录），合计覆盖 `46 → 62`（14.5% → 19.6%）。
- **统一分层素材反馈上下文（Gap 2）**：`library_db.asset_feedback_context` 统一 `resolve` / `build` / `mark-final` 的单层写入与分层有界召回（`e:<entity>` > `q:<query>` > `g:<genre>` > `*`，显式实体拒绝不可被低层正分翻转，严禁静默截断或提升实体信任）。5 轮自学习量化基准中，老板偏爱真图跨项目排名于第 2 轮即从 `#2 → #1`。
- **只读跨稿偏好聚合器与对称恢复（Gap 3）**：新增 `tools/preference_insights.py` 与 `memoppt insights` 命令（含 `agent_harness` 授权 Schema），严格执行“1 份独立交付（`delivery_group_id`）= 1 票”、零 LLM 调用、零原文泄露与两阶段 `proposal_sha256` 确认，覆盖跨稿参数精修（≥3 独立交付且 ≥80% 同向）、低采用停用（≥5 交付且 ≥4/≥80% 替换、0 采用）与脱敏大纲裁决；为 `patterns` / `layout` 补齐对称 `--restore --confirmed` 恢复能力。
- **审计与稳定度修复**：修复计划锁 `ordered_html_files`、预览数字白名单 `metrics.note`、4 项反馈逆向数学误差、显式 `asset_id` 越权校验、图注侧栏安全高、对齐/装饰归因、`--db`/`--library` 同库隔离及 Windows GBK 编码问题。

## 4.2.0

- 个人库可分别学习整页和局部。识别指标组、图注与来源、并列说明和结论条。复杂页仍可贡献有独立证据的模块。检查页面时可查看测量结果、设计理由和不适合的场景。
- 新增 `compose`，可将不同来源的模块放进同一页。用当前项目的字号层级、配色和安全区试填，沿用原来的事实与审批检查。新增外部素材清单，绑定本次图片的页面、对象和摘要。
- 导出后核对原生对象。终稿按模块区分保留、调整和替换。支持预览具体的字号或间距变化，经额外确认后另存新版，保留原版。
- 新增通用 JSON 调用、脱离宿主的离线 HTML 交付、可移植规则包与[三页演练](samples/v42_demo/run.py)。兼容 4.1 的整页接口和个人库。
- 修复去掉原背景后文字不清、图注和窄图错位、短段落意外居中以及封面按正文密度检查的问题。详见[跨稿复用指南](docs/portable-learning.md)。

## 4.1.0

- 通用 Hermes Skill 增加收件询问、逐份确认、指定页学习和跨项目换填。默认独立管理个人版式、图片和知识库。
- 新增 PPTX 对象树、组合坐标、段落、逐段字形与继承来源审阅。区分内嵌 SVG、PNG 回退和独立源码。记录图注、来源、单位、页脚和歧义。
- 个人版式库只保留允许的结构和样式。两组模拟文案试填后才入库。提供查来源、停用和定稿反馈命令，原有完整归档接口继续可用。
- 补充学习、选页、换填、隔离与定稿测试。详见[逐元素学习与换填](docs/element-learning.md)。

## 4.0.1

- 修复数字占位符在属性写法变化时保留旧值的问题，按页核对数字和批准的事实编号，补齐备用引擎总结页的指标。
- 核对图片编号与原始文件摘要。构建成功后再记录选图反馈，重复提交和重放同一选择只计一次。
- 统一审批页序、导出顺序和模板预览。重建隔离本次页面和模板源码，避免删页残留和旧版模板被覆盖。
- 成品通过检查后才替换目标文件。草稿支持手工修改保护。执行过规划的项目需明确确认或豁免，保留快速单流程。
- 复盘命令返回判例、风格和记忆建议。补充 Windows 真机验收指引，兼容不同版本的 PyMuPDF，修复 wheel 打包和命令入口。

## 4.0.0

- 新增大纲校验、逐页故事线和知识库检索清单。资料不足时返回退出码 6。
- 新增可编辑的线框策划稿、显式确认锁和策划稿回写。正式构建核对页序、主张与事实覆盖。
- 定稿差异可形成篇章级裁决建议，支持单独召回和重放。无确认锁的项目继续使用快速流程。
- 新增真实 PowerPoint 双阶段渲染示例与操作指南。

## 3.7.0

- P1 preserves mixed-size and mixed-weight text runs, asymmetric card borders and chart point formatting. Fact-locked chart containers reject hand-authored previews. The README now shows PowerPoint COM output and measured similarity.
- P2 records explicit or inferred template lineage in the build slot map. Prepare supplies reusable HTML meta tags.
- P3 distinguishes layout revisions from content and styling, merges related templates and credits a retained page once. Identical final files require `mark-final --accepted-as-is` for template credit.
- P4 adds evidence-backed, versioned style profiles, theme precedence in prepare and reviewable style suggestions after finalization.
- P5 returns a single bounded Hermes memory suggestion. `sync-memory` defaults to read-only output. Explicit file export migrates old markers and enforces the character budget.

## 3.6.0

### Visual-First HTML+SVG Primary Engine & Lightweight Hermes Self-Learning Loop
- **Visual-First Primary Engine (`tools/html_fact_inject.py`, `tools/visual_critic.py`, `docs/hybrid-diagram-recipes.md`)**: Promoted bespoke LLM-authored HTML+SVG (`--engine html`) as the primary authoring engine while keeping `adaptive_render.py` as `--engine adaptive` fallback. Added deterministic `<span data-fact="F12" data-fact-mode="split">`, chart JSON `{"fact": "F12"}`, cross-platform `file:///` `<img data-asset-slot="p01">` injection + auto `fact_lock.json`, and Playwright-measured `visual_critic.py` catching hollow stretched cards (`box_inner_void`, `box_floating_center`), detached labels (`detached_label`), dead whitespace gaps (`dead_sibling_gap`, `dead_canvas_void`), and table/chart collisions (`table_or_chart_overlap`).
- **Self-Growing Reusable HTML+SVG Template Library (`tools/template_store.py`)**: Stores boss-approved parameterized HTML+SVG slides (retaining `data-fact` and `data-asset-slot` slots, gated via `visual_critic` against rendered output), ranks active templates by Laplace-smoothed boss retention `(kept+1)/(kept+edited+2)`, recalls them first by canonical `genre` (+ optional `intent`) in `hermes_ppt.py prepare` (while filtering bundled exemplars by genre), and supports `record-outcome` + `retire` + full `events.jsonl` replay.
- **Image Reuse Feedback Loop & Anti-Trust-Laundering (`tools/library_db.py`, `tools/deck_diff.py`, `tools/hermes_ppt.py`)**:
  - Logs contact-sheet picks (`#1..#6`) and rejections (`#0`) from `build --selections` plus boss photo replacements (`image_replaced`, including cross-shape-name Delete+Paste swaps) into `asset_feedback` + `events.jsonl`; applies bounded ranking deltas (`[-24, +12]`) without ever elevating entity trust.
  - Emits `slot_map.json` on `build` and blocks trust-laundering during `mark-final` via `exclude_trust_upgrade_shas` (generated-deck soft photos never get promoted to trusted `pptx_context`, while genuinely boss-added photos still do).
  - Skips full-canvas baked Track B2 `BackgroundAtmosphere` layers during `ingest_pptx_archive` so slide backgrounds never pollute the foreground photo library.
  - Added `judgment_store.py retire`, `deck_diff.py` `retained_pages` & structured `proposed_rulings`, and full `events.jsonl` replay of `asset_picked`/`asset_rejected`/`template_*` in `library_db.py rebuild`.
  - **PDF Slide-Deck Reference Dissector (`tools/ref_ingest.py`)**: Upgraded `ref_ingest.py` to auto-dispatch both `.pptx` and `.pdf` slide decks — separates `vector_native` vs `raster_slide_only` (honestly flagging `Glyphless` OCR overlays), extracts dark/light chapter rhythm, median dark/light backgrounds, brand accent palette, and recurring corner Logo chrome zones at zero LLM tokens, and emits 3-column overview contact sheets (`--overview-out`) + 150 DPI page renders (`--render-pages-dir`).
  - **Hybrid Diagram Isolation Fix (`tools/html_to_scene.py`)**: Isolated each `[data-ppt="diagram"]` SVG on a transparent stage during capture so full-canvas connector/divider SVGs overlapping HTML text never bake double-ghost text into real PowerPoint renders (verified via PowerPoint COM SSIM `0.9008`, `visual_verified=true`, exit `0`).
  - Verified with an end-to-end 2-consecutive-decks self-learning acceptance test + PDF ingest & diagram isolation tests (`51/51` pytest tests passing on default Windows GBK).

## 3.5.0

### Tri-Model Converged Hermes Architecture (M0–M3)
- **M0 · Unified Taxonomy & `ref_ingest` Precision (`taxonomy.json`, `tools/_taxonomy.py`, `tools/ref_ingest.py`, `tools/judgment_store.py`)**: Canonical `genre`/`intent`/`archetype` taxonomy with strict alias normalization (plus legacy v3.0 ruling recall compatibility); fixed inherited layout placeholder bbox, nested `grpSp` composed `chOff/chExt` transforms, grouped `p:pic` emission, multi-master + layout chrome extraction, `<p:clrMap>` parsing, `normAutofit fontScale` effective pt (incl. Strict OOXML `%`), physical `capacity_chars`; shrank `MEMORY.md` sync to a strictly ≤300-char pointer respecting Hermes's 2,200-char cap.
- **M1 · Adaptive Template Engine & Monotonic Reflow FSM (`tools/adaptive_render.py`)**: 4 parameterized archetypes (`narrative`, `metrics`, `evidence_media`, `native_data`), `SlidePayload` fact-reference resolution (`{"fact": "F12"}`, unit-safe chart floats, `value=0` safe, `</script>` escaped, literal chart guard when `--facts` active) with auto-emitted `fact_lock.json`, 85%-capacity budgets, corporate `--base-pptx` 4-sided safe-area + `clrMap` dark-theme + `Hans` font derivation, confined `raw_html_file` escape hatch (max 1/deck), and a monotonic forward-only Playwright overflow FSM (≤4 attempts, 92% fill target, unresolved overflow honestly fails with `status="needs_split"` & `split_index`).
- **M2 · Unified Shared Library (`tools/library_db.py`)**: WAL `library.sqlite` + append-only `events.jsonl` (`rebuild` replayable) with SHA-256 asset PK, NFKC CJK bigram FTS5, `entities.json` trusted-source hard filtering (explicit `path_rules` globs & parent dirs, blocking `IMG_3721.JPG` / filename / VLM pollution), slide-title-only `pptx_context` media ingestion (with `asset_sources` tracking), non-destructive time+camera+HSV-histogram-guarded `dHash` burst folding, Windows cloud-placeholder skip, CJK-font 1:1 indexed `#0`-reject contact sheets, VLM `vlm_description` non-destructive tagging, and true cascade `forget-deck` (wiping orphaned `pptx_context` assets & extracted files).
- **M3 · Boss-Finalized Diff Learner & Hermes 3-Step Batch CLI (`tools/deck_diff.py`, `tools/hermes_ppt.py`)**: Content-aligned slide diffing (`slide_deleted`/`slide_added`/`slide_moved` + full-text shape diff), strict verified-entity-only auto-bind, provenance & live SHA-256 enforcement on `build`, honest exit code `5` for `missing_asset`, and batch `prepare` / `resolve` / `build` / `mark-final` orchestration (only factual metadata written to `events.jsonl` until human confirms insights).

## 3.0.0

### Hermes-Native Upstream Loops
- **Reference PPTX Dissector (`tools/ref_ingest.py`)**: Read-only stdlib OOXML dissector extracting declared theme colors/fonts (including `a:ea`/`Hans`), observed run-level font & size ladders, master/layout placeholder inventory, `slide -> layout -> master` background chains, Z-order visual layers (`srcRect`, `media_sha256`), and honest `raster_slide_only` detection.
- **Falsifiable Judgment Memory (`tools/judgment_store.py`)**: Structured JSONL ledger (`record`, `recall`, `distill-preview`, `sync-memory`) enforcing falsifiable `{region, must_preserve, failure_signal}` relations, precedence (`current_request > judgment > genre_template > baseline`), conflict detection at threshold, and bounded digest sync into Hermes `MEMORY.md`.
- **Local-First Asset Finder & Provenance Gate (`tools/asset_find.py`)**: Zero-daemon incremental local image indexer with hard entity/model anchor filtering (`--require`) before aspect-ratio/pixel ranking, bidirectional Chinese↔English concept aliases, optional unified PDF caption search, honest `missing_asset` reporting (`allow_ai_generation=false` for real-world entities), and `assets.json` provenance verification blocking fabricated AI real-world photos.
- **PDF Figure Extraction (`tools/pdf_figure.py`)**: PyMuPDF EN/ZH figure-caption indexing, 200 DPI normalized coordinate-grid previews, and 300 DPI lossless cropping (`--trim-white`) with automatic `pdf_crop` provenance registration.

### Kernel Editability & Gate Honesty Fixes
- **Native `<img>` → `p:pic`**: `html_to_scene.py` and `scene_to_pptx.py` now emit `<img>` elements as editable, replaceable DrawingML `p:pic` shapes with non-destructive `<a:srcRect>` cover crops (original bytes preserved; never baked into `p:bg`).
- **Zero Ghost Panels**: Standard outer `box-shadow` maps natively to DrawingML `<a:outerShdw>`; `backdrop-filter` / inset cards capture a localized movable panel PNG grouped with their native text inside `p:grpSp` and are completely hidden from `p:bg`.
- **Strict Charts & Numeric Value Auditing**: Expanded supported charts to 6 types (`column`, `bar`, `line`, `pie`, `area`, `doughnut`); invalid JSON or unsupported chart types now fail loudly (no silent fallbacks). `pptx_text_coverage.py` verifies native chart `<c:numCache>` numeric values (catching tampered numbers like `42 -> 24`) and honestly discloses `rasterized_diagram_chars` & `effective_editable_char_ratio`.
- **Speaker Notes Support**: `<aside data-ppt="notes">` / `data-ppt-notes` emit to PowerPoint `notes_slide` and are verified by the coverage gate.
- **Honest Tiered Exit Codes**: Eliminated fake exit `0` on unverified skips and the Linux LibreOffice backwards incentive — `0 = passed` (PowerPoint COM verified), `3 = passed_smoke` (LibreOffice smoke SSIM passed, `visual_verified=false`), `4 = passed_unverified` (render skipped via `--allow-render-skip`), `1 = failed`, `2 = error`.
- **Corporate Template Mount & Overwrite Lock (`tools/scene_to_pptx.py`, `tools/ppt_gate.py`)**: Added `--base-pptx` (inherits slide master Logo/footer/theme, drops sample slides cleanly without dangling rels, preserves master background by default, binds matching theme colors via `<a:schemeClr>`) and manual-edit overwrite protection (refuses to clobber hand-edited `.pptx` unless `--force-overwrite`).
- **Offline MIT SVG Icon Pack (`assets/icons/` + `tools/asset_find.py icon-search`)**: Bundled 24 MIT-safe geometric SVG icons with Chinese↔English concept aliases (extensible to any local icon directory via `--icons-dir`).
- **Upstream Light Contracts (`tools/deck_lint.py`, `tools/ppt_gate.py`)**: Added `--fact-lock` (numeric whitelist across text, tables, and chart values), `--de-ai` (genre-scoped cliché/punctuation/box-overload guard), and `--layout-contract` (positive spatial geometry assertions: `align_top`, `align_left`, `equal_width`, `equal_gap_x`, `inside`, `avoid`).
- **Doc-Code Sync**: Synced `SKILL.md`, `docs/scene-contract.md`, `pyproject.toml`, and CLI defaults (`scale=2.0`, `jpeg_quality=92`, version `3.0.0`).

## 2.0.1

### Portability, Compliance & Legacy HTML Fixes
- **M1 (Portable Manifests & Zero Path Leaks)**: `export_manifest.py` now stores POSIX paths relative to the manifest directory (`path_mode: "relative_to_manifest"`) and resolves them cleanly on any machine; all `audit/*.json` reports emit relative/basename paths with zero absolute drive or username leaks.
- **M2 (Self-Contained Out-of-the-Box Tests)**: Refactored `tests/test_kit_v2.py` so all core guardrail and adversarial tests synthesize fixtures in `tmp_path` (zero failures in slim/install-only packages) and added cross-machine relocation & unannotated legacy HTML regression tests (20 tests total).
- **Unannotated Legacy HTML & Crisp Dot-Grid Baking**: `html_to_scene.py` now automatically detects styled cards and gradient banners even on legacy HTML without `data-ppt` attributes, and defaults to integer `2.0×` capture (`2560×1440`, JPEG Q92 4:4:4) so 1px CSS dot grids stay sharp without fractional subpixel blur.
- **Bento Card Spacing Lint**: `deck_lint.py` now fails on overlapping Bento cards and warns on `< 16px` card gaps.

## 2.0.0

### Architecture & Pipeline
- **DOM-first single source of truth**: Replaced manual HTML-to-SVG rewriting with `html_to_scene.py` (Playwright) → `scene.json` IR → `scene_to_pptx.py` (`python-pptx` + `lxml`), eliminating dual-source layout drift.
- **Closed-loop self-contained toolset**: Added `deck_lint.py`, `render_pptx.py` (PowerPoint COM + LibreOffice smoke fallback), `visual_diff.py` (deterministic global + per-bbox SSIM + heatmaps), `export_manifest.py`, and unified orchestrator `ppt_gate.py`.
- **True editability & compactness**:
  - Baked atmosphere backgrounds stored in non-draggable `p:bg/p:bgPr/a:blipFill`, dithered (±1 LSB) and encoded as JPEG Q88 4:4:4, deduplicated by SHA-256 (3-slide sample deck is ~128 KB vs ~1.7 MB per slide in v1).
  - Single-text cards put text inside the card's own `txBody`; multi-text cards emit `p:grpSp` groups with semantic shape names.
  - Default `wrap="square"` with `+6% + 2pt` width slack; `wrap="none"` + `spAutoFit` restricted to single-line `label`/`kpi` ≤ 24 chars.
  - Native `<a:tbl>` tables and native `python-pptx` charts supported end-to-end.

### P0 Guardrail Fixes
- **`pptx_text_coverage.py`**:
  - Fixed substring-collision false PASS by switching from flat-string `str.count()` to multiset unit-consumption matching.
  - Fixed blank/raster-only slides silently passing with exit 0; added `--track a|b2`, `--min-native-ratio`, `--allow-blank`, and character-weighted `native_char_ratio`.
  - Extended extraction to native tables, `mc:AlternateContent`, and chart XML parts (`ppt/charts/chart*.xml`).
  - Fixed `--src-html` leaking `<title>`/`display:none`, fixed mixed-directory crashes in `--src-svg`, and switched default filename sorting to the last numeric group.
- **`pptx_package_guard.py`**:
  - Eliminated unhandled `KeyError` on broken relationships and `ZeroDivisionError` on `cy=0`; auto-creates `--report` parent directories.
  - Added `[Content_Types].xml` validation (handling dotfile `_rels/.rels`), duplicate `cNvPr@id` detection, duplicate ZIP entry checks, media size budget, and `fonts_used[]` inventory.
  - Replaced weak `min(sizes)` 25% tiny-box check with inherited-size `max(sizes)` + overflow heuristics covering tables and `mc:AlternateContent`.
- **`pptx_fonts.py`** (superseding `fix_ea_fonts.py`, which remains as a compatibility wrapper):
  - Fixed OOXML XSD child ordering (`<a:ea>` now inserted before `<a:rtl>` using full `CT_TextCharacterProperties` order).
  - Added `<a:tbl>` table cell support, automatic `<a:rPr>` creation on bare `<a:r>` runs, theme-level `--theme` updates, strict `1..N` page bounds validation (blocking `page=0` negative indexing), safe `-o` default output, and `try/finally` temp cleanup.

### Distribution & Hygiene
- Sanitized all internal paths, personal names, and client names for MIT distribution.
- Replaced unlicensed stock-photo sample with an original, MIT-safe 3-slide CSS-generated sample deck (`samples/`) and a 16-case adversarial `pytest` suite (`tests/`).

## 1.0.0
- Initial dual-track concept (HTML Track A + hand-written SVG Track B2) with 3 prototype guard scripts and single-slide A/B benchmark.
