<h1 align="center">MemoPPT</h1>

<p align="center">
  给 Hermes 和 Coding Agent 用的本地 PPT 自学习与编译工具：<br>
  看一眼你的参考图或旧 PPTX 就学走版式，换新主题出稿，文字、表格和形状都能在 PowerPoint 里直接改。
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-5.3.0-0F172A?style=flat-square" alt="Version 5.3.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests"><img src="https://img.shields.io/badge/tests-919%20cases-0F766E?style=flat-square" alt="919 test cases"></a>
</p>

<p align="center">
  <a href="#效果展示5-类异构版式跨主题复现">效果展示</a> ·
  <a href="#支柱-1本地自学习引擎不微调模型">自学习引擎</a> ·
  <a href="#支柱-2可编辑-pptx-编译器与门禁">可编辑出图</a> ·
  <a href="#支柱-3用你已有的知识库与图库">知识库与找图</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#它不适合什么">边界与局限</a> ·
  <a href="#文档">文档</a>
</p>

<p align="center">
  <img src="docs/assets/v50_hero_reference_to_pptx.png" alt="公开静态信息图《算力的精度》经 MemoPPT v5.0 学习版式后换主题复现为《KV Cache》可编辑 PPTX" width="100%">
</p>

<p align="center">
  <sub>左：公开静态信息图《算力的精度》（PNG 死图，无法编辑）。右：MemoPPT v5.0 学走其 18 块结构后换新主题《KV Cache》，经桌面版 PowerPoint 导出——全页 652 个字均为原生可编辑文本框（作者实测，图中数据为演示样例）。</sub>
</p>

---

让 AI 做 PPT 常见两种尴尬：要么出成改不了字的整张图片，要么每次开新对话都忘掉上次调好的排法，退回千篇一律的四张圆角卡片。

MemoPPT 换了一条不训练模型、也不调用任何模型 API 的路：你现有的 Agent 负责理解需求、看图和写内容，MemoPPT 在本机负责**学版式、试填压测、编译原生 PPTX 与出包门禁**，所有个人规则留在你自己的电脑里。

| 三大核心能力 | 解决什么问题 | 关键机制 |
| --- | --- | --- |
| **[① 本地自学习引擎](#支柱-1本地自学习引擎不微调模型)** | 摆脱“每次从零开盲盒”和“AI 卡片味” | 参考图 / 复杂旧 PPTX → 可组合块图谱 `memoppt.blueprint/2` + 风格 DNA；3 组试填 + 拓扑校验 + 人工确认入库 |
| **[② 可编辑 PPTX 编译器](#支柱-2可编辑-pptx-编译器与门禁)** | 既要网页级排版，又要交付后能在 PowerPoint 里改字 | HTML+SVG → Chromium 实测几何 → DrawingML；附带防重叠、数字白名单与转换保真度门禁 |
| **[③ 外部知识库与可信找图](#支柱-3用你已有的知识库与图库)** | 不重复建库、不瞎编数字、不乱贴竞品图 | 直接对接你现有的 WeKnora / Hermes 文档库（`facts.json`）；本地图库支持 `#0..#N` 联系表人工选图 |

---

### 培训课件

要做技术培训、内部带教或科普时，用 `prepare --genre technical --training`。原有体裁继续负责选版式，培训模式负责案例、追问、对照、讲师备注和独立练习。[试跑八页良率样课](docs/training.md)可以看到同一组数据怎样逐步揭示，讲师怎样从学员的误判引出下一页。

## 效果展示：5 类异构版式跨主题复现

除了首屏的 18 块高密信息图，下图展示同一套引擎在 **4 类截然不同的真实汇报版式** 上的换主题复现（左侧原稿已按区域底色做线框脱敏、不暴露原文与品牌，右侧为换全新主题后由桌面 PowerPoint 导出的成品，文字均为原生可编辑文本框；均为作者实测，对应蓝图与门禁回执未随仓库分发）：

<p align="center">
  <img src="docs/assets/v50_four_layouts_redacted.png" alt="4 类真实业务版式经同色骨架脱敏后由 MemoPPT v5.0 换主题复现" width="100%">
</p>

- **① 五层泳道矩阵**：左侧五枚深蓝脊柱、四栏驱动、左右扩散箭头、五栏赛道、五连实心箭头与底部四指标（22 块，479 字可改）。
- **② 无框竖线 + 斜向演进曲线**：高留白底色、无卡片竖线指标、斜向虚线曲线与青色节点、悬浮里程碑卡（13 块，319 字可改）。
- **③ 顶部导览条 + 六联工位卡 + 分组箭头链**：顶部箭头导航、虚线框工位卡、双分组嵌套箭头流程与总结带（24 块，265 字可改）。
- **④ 全出血大会页 + 角色矩阵**：深色透视舞台底图、叠字大数指标、标签条与底部 2×4 专题矩阵（14 块，321 字可改；不捏造真人头像）。

---

## 支柱 1：本地自学习引擎（不微调模型）

MemoPPT 的“学习”不是微调权重，而是把版式几何、配色、面板语法与改稿偏好提取成结构化规则存在本机 SQLite 里（**个人规则库只保存结构与样式，不保存原稿正文和原图**；注意显式导出的审阅清单、网格参考图和项目工作文件另行存放）。

### 两条输入路径，统一落到可组合块图谱

| 输入来源 | 命令 | 本机做什么 | 必须清楚的边界 |
| --- | --- | --- | --- |
| **参考截图**（PNG / JPG / WebP） | `inspect-image` → `learn-image` | 本机用 Pillow + NumPy 测画幅、4 阶配色、留白与坐标网格；由多模态宿主整理不含原文原图的 `memoppt.blueprint/2`（支持 2–24 块、7 类内容原语 + `group` + 受限无字 `free_svg`、最多 32 条有向关系，并继续兼容 v1 四类固定原型） | 无内置 VLM，看图整理蓝图依赖宿主 Agent；竖版长图仅允许 `--scope style` 抽配色 |
| **旧 PPTX 文件** | `inspect` / `learn`<br>`inspect-blocks` / `learn-blocks`<br>`learn-style` | 简单页直接学整页或拆局部模块；复杂多面板旧稿本机直接做 OOXML 几何聚类抽 `memoppt.blueprint/2`（实测可从随包复杂页抽出 8 / 13 / 16 / 24 块）；也可单独抽配色、字号阶梯与无卡片风格 DNA（`flat` / `divider` 等 5 种面板语言） | OOXML 聚类会按质量门槛主动拒收或合并；上述 4 页随包样例的关系抽取为 0 条，仅验证分块能力 |
| **你的终稿修改** | `feedback` → `refine` / `insights` | 对照交付稿与终稿记录保留 / 调整 / 替换；至少 3 份独立交付改得一致（占修改稿 ≥ 80% 且无反向调整）才建议存新版规则 | 仅对带可验证来源回执的页面记录变更；每次写入均需人工确认 |

### 怎么防止“学着学着退回 AI 卡片”

1. **先压测，再入库**：整页/模块走短长双轮试填；`blueprint/2` 走极短、极长、跨行业 3 组 Chromium 真实试填。
2. **双门禁把关**：v2 试填同时运行排版门禁 `deck_lint` 与拓扑门禁 `topology_lint(strict=True)`（`structural_score = 0.50×必选块召回 + 0.30×类型召回 + 0.20×必选关系召回`，位置反转阻断、风格偏差告警；常规 `build` 不自动跑拓扑门禁）。
3. **跨风格不写死**：下图为同一套 `block_compiler` 在高密信息图、无主图咨询表格页（原生表格 + SVG 趋势柱）、深色网格技术路线板（四指标 + 四步流程 + SVG 栅格化双图标卡）三种截然不同风格上的作者实测输出：

<p align="center">
  <img src="docs/assets/v50_three_styles_triptych.png" alt="同一套块图谱编译器在三种完全不同风格上的输出" width="100%">
</p>

### v5.3.0 更新：主路径纠偏回 HTML+SVG 混排 + 外部无字商业生图

用真实行业报告实测完 v5.1 / v5.2 后发现，单靠固定 `block_compiler` 块图谱加本地几何占位框，哪怕质检全绿也容易卡在“素颜线框稿”上限；**v5.3.0** 将交付主路径正式纠偏并补齐三块能力：

- **确立 `--engine html` 为旗舰首选路径**：`SKILL.md` 与 `README.md` 明确高视觉要求交付默认由宿主 Agent 编写 `1280×720` 定制 HTML + 纯几何无字 `<svg data-ppt="diagram">` + 原生 `<div data-ppt="chart">` + 外部无字商业配图，再走 `html_fact_inject → html_to_scene → deck_lint --fact-lock → scene_to_pptx`；同时写死三条硬纪律（禁止嵌套 `data-ppt="card"`、禁止 PIL 几何块冒充插图/地图、原生图表严禁混轴失真）。`block_compiler`（`apply-archetype`）退回学版式试填压测与零生图保底引擎。
- **接通外部无字商业生图通道**：新增 `tools/image_provider.py`、`tools/media_jobs.py` 与 `tools/visual_media.py`，支持任意 OpenAI 兼容 HTTP 生图协议与脚本适配器（凭据仅从环境变量读取、禁止重定向透传密钥、拦截原图裁剪与文字渗漏）。
- **契约容错与真机口径严谨化**：`block_graph.py` 新增 `normalize_host_blueprint` 与全量报错收集 `collect_validation_errors`；修复 `slot_solver` / `block_compiler` 多处边界异常；`render_pptx.py` 严格区分 WPS Presentation COM 与 Microsoft PowerPoint COM（WPS 标记 `smoke_only: true`，不冒充微软真机验收）。

<p align="center">
  <img src="docs/assets/v53_html_engine_compare_redacted.png" alt="MemoPPT v5.3 路线纠偏前后对比：左为同色脱敏参考骨架，中为旧蓝图线框版，右为 HTML+SVG 主引擎配外部无字商业图成品" width="100%">
</p>

<p align="center">
  <sub>左：原参考页（已做同色系脱敏，不暴露原文、Logo 与人物）。中：旧蓝图线框路径。右：v5.3 <code>--engine html</code> 混排主路径 + 外部无字商业配图（<code>deck_lint = 0</code>、<code>rasterized_diagram_chars = 0</code>、100% 原生可编辑，本机由 WPS COM 导出实拍）。</sub>
</p>

### v5.2.0 更新：旧原型自动补齐与无状态宿主接口

已有参考图、旧版块图谱和试填数据时，用 `memoppt complete-blueprint` 生成可回退的副本。它会核对事实、补齐能确认的结构，并把缺少的历史序列、比较基准和待复核的表格列出来。支持复用同一份内容的人工底栏和流程断点。详见[旧原型补齐与复核](docs/blueprint-completion.md)与[Hermes 插件协议](docs/HERMES_PLUGIN_CONTRACT.md)。

### v5.1.0 更新：修掉“素颜灰框”与假验收

5.0 上生产学完一批四大咨询报告后，暴露出块图谱词汇太素、品牌色丢失、多系列图表绕过原生入口、质检器跳过 SVG 框等问题；**v5.1.0** 集中补齐了这四块：

- **参数化槽位求解器与写作前字数单**：新增 `slot_solver.py` 与 `memoppt slot-brief` 命令，正式激活 `b["slots"]`——按外框几何自动求解逐块美观字号、兄弟 `align_group` 锁字号、表格按盒高与非等宽列比撑满、浅底条自动同行横排及每格 `[min, target, max]` 字数/行数预算；`pptx_to_block_graph` 同步回收 OOXML 实测列宽、行高与字号（零原文泄漏），`apply-archetype` 返回 `budget_audit` 双向差额诊断。
- **咨询级字阶与结构原语**：新增 `style.type_scale`（接通重字标题与紧字距通道，并同步透传 `design_recipe`）、无描边外阴影白卡 `elevated`、`ruled` 支持“规线上标题+下方浅底要点面板”与同行粗体引导语要点 `inline_lead`、横向括注 `bracket`、左侧强调条 `accent_left`、原生虚线框 `dashed`（`a:prstDash`）、窄导航 `nav_rail` / `nav_strip`、多行来源脚注 `footer`；修掉 `r_stat` 忽略 `accent_role`、无框 `stat` 巨砖与跨渲染器中文换行段距偏差。
- **块图谱原生多系列图表精修**：新增 `column_grouped` / `bar_grouped` / `line_series`（直通 `<div data-ppt="chart">` 导出 PowerPoint 原生 `<c:barChart>`），默认自动启用咨询图表策略（自动推断 `0"%"` / `0"批"` 等短单位、单系列自动隐藏冗余图例、右侧纵排图例、开标签自动隐去冗余纵轴与深色网格、轻量 8.5pt 数据标签、折线显式 `a:ln` 线色与标记色、全量清洗负数 `axId/crossAx` 为合法无符号整数）；移除柱图 18% 假基线与排名伪柱长。
- **诚实试填与视觉质检**：`visual_critic` 新增按 `data-ppt-block-id` 聚合检测框内死白、字阶扁平告警（`flat_type_hierarchy`）与图表冗余轴告警，并接入 `learn-image`；关闭默认 16 轮暗中截断文案；新增品牌色保留检查。
- **原图空间与品牌色硬核验**：`inspect-image` 增加 12×8 空间墨迹网格、主体栏数与品牌色定位，阻断跨图误配并支持无路径溯源字段 `source_ref`。

### 学习与复用命令示例

```bash
# A) 从参考截图学习（两阶段确认：先预览拿到 metrics.proposal_sha256，再确认入库）
IMG=docs/assets/transfer_01_source.png
memoppt inspect-image "$IMG" --grid-out grid.png
# 宿主观察 grid.png 后写出 blueprint.json（memoppt.blueprint/2 或 blueprint/1）
memoppt learn-image "$IMG" --genre technical --blueprint blueprint.json --scope archetype
memoppt learn-image "$IMG" --genre technical --blueprint blueprint.json --scope archetype --confirmed --sha256 "$PROPOSAL"
memoppt apply-archetype --project work/kv --id "$ARC_ID" --bindings bindings.json --facts facts.json --emit-recipe

# B) 从复杂旧 PPTX 抽取多面板块图谱（注意 inspect-blocks 用复数 --pages，learn-blocks 用单数 --page）
PPT=samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx
memoppt inspect-blocks "$PPT" --pages 1,2,3
memoppt learn-blocks "$PPT" --page 1 --genre technical
memoppt learn-blocks "$PPT" --page 1 --genre technical --confirmed --sha256 "$PROPOSAL"
```

> **写入确认契约**：`learn` / `import-patterns` / `feedback` 需带 `--confirmed --sha256 <源文件或终稿的 metrics.sha256>`；`learn-image` / `learn-blocks` / `learn-style` / `refine` 与 `insights --apply` 需先预览再带 `--confirmed --sha256 <proposal_sha256>`；`layout` / `patterns` / `styles` / `archetypes` 的停用与 `--restore` 需带 `--confirmed`（不要求摘要）。`recipe` 不修改个人库，指定输出参数时会写出配方 JSON 或脚手架 HTML。

---

## 支柱 2：可编辑 PPTX 编译器与门禁

> **路径分工说明**：正式高视觉要求交付默认走 **`--engine html` 混排主引擎**——宿主 Agent 按参考构图手写 `1280×720` HTML + 纯几何无字 `<svg data-ppt="diagram">` + 原生 `<div data-ppt="chart">` + 外部无字商业配图（支持本地图库或 OpenAI 兼容生图通道 `tools/image_provider.py`），再走 `html_fact_inject → html_to_scene → deck_lint → scene_to_pptx`；`block_compiler`（`apply-archetype`）与 `--engine adaptive` 定位为学版式压测、零生图快稿和弱模型保底引擎。

```text
HTML + 无字 SVG + 外部无字商业配图（数字只写 data-fact 占位符，禁止嵌套 data-ppt="card"）
  → html_fact_inject（事实锁定 + 资产绑定 + 自动生成原生图表预览）
  → Chromium（Playwright 1280×720）实测 DOM 坐标与计算样式 → scene.json
  → DrawingML PPTX（原生文本框 / 形状 / 表格 / 图表 / 图片）
  → 门禁：html_to_scene · asset_provenance · deck_lint · package_guard · text_coverage · render · visual_diff · manifest
```

| HTML 里的元素 | 编译进 PPTX 后的真实形态 |
| --- | --- |
| 文本、标题、卡片文字 | 原生文本框或形状 `txBody`（多段文字卡片自动组合为 `p:grpSp`） |
| 卡片、边框、外阴影 | 原生形状 + `a:outerShdw`（`backdrop-filter` 玻璃卡拆成可移动面板图 + 原生文字） |
| `<table>` | 原生可编辑 `a:tbl` |
| 图表 JSON（柱/条/折线/饼/面积/环形） | 原生 OOXML 图表（数值写入 `c:numCache`）；`v2` 的 `column_grouped` / `bar_grouped` / `line_series` 已直通原生图表，旧单系列 `vbar_trend` / `progress` 仍由 SVG 绘制 |
| `<img>` 与无字 `<svg data-ppt="diagram">` | `<img>` 为可替换 `p:pic`；无字引导线、图标与复杂装饰以透明 PNG 分层嵌入 |

**关于“可编辑”的准确口径**：默认 Track B2 要求纳入统计的原生文字覆盖率 `native_char_ratio = 1.0`，文字、表格与原生图表数值均可直接在 PowerPoint 中双击编辑；写在 SVG 里的文字另记 `rasterized_diagram_chars`（推荐 SVG 严格无字）。无字引导线与主视觉为分层 PNG，改连线走向需回到 HTML 重编。

**三道核心门禁**（任何一步失败都不会覆盖已有目标文件）：
- **`deck_lint`**：拦截文本框重叠（超过较小框面积 8%）、卡片重叠、画布越界与禁用两端对齐。
- **`fact_lock`**：提供 `facts.json` 或引用事实时自动启用页面级数字白名单，拦住模型凭空编造的数字与伪造区间端点。
- **`visual_diff`**：把同一页的 Chromium 截图和 PowerPoint 导出图做 8×8 分块亮度近似 SSIM 比对（默认阈值 `0.88`）。**它只衡量“HTML 转 PPTX 有没有走样”，不代表与外部参考图的相似度，也不评价审美。**

---

## 支柱 3：用你已有的知识库与图库

- **不重复造知识库**：MemoPPT **没有内置知识库，也不包含 WeKnora API 客户端**。公司资料、历史方案和数据口径继续留在你现有的 **WeKnora** 或 Hermes 文档库里，由宿主 Agent 检索整理成带来源的 `facts.json` 传入即可；标准策划流程 `plan` 遇到缺证时会返回退出码 `6` 并自动生成逐页检索清单 `retrieval_queries.json`。
- **克制且可审计的找图**：支持连接授权本地图库（`resolve --db`）或接收宿主显式提供的素材清单（`resolve --supplied`）。只有可信实体来源唯一命中且素材 ID 一致时才自动绑定；纯文本检索或多个候选时自动拼出 `#0..#N` 编号联系表供人工挑选（`#0` 全部拒绝），门禁阻断未登记图片和声明为生成的真实产品/人物图。选图反馈只调排序，不提升实体信任等级。

```bash
memoppt resolve --project work/kv --payload payload.json --db lib/library.sqlite
# 或直接使用外部给定的图片清单（memoppt.assets/1）
memoppt resolve --project work/kv --payload payload.json --supplied images.json
```

<p align="center">
  <img src="samples/v35_showcase/v35_contact_sheet_demo.png" alt="多候选图片自动生成的中文编号选图联系表" width="76%">
</p>

> 实现边界提示：`v2` 块图谱默认图片槽位名形如 `p01_hero`，而常规 `build` 的素材映射按 `page_id` 建立；当前多图片块端到端仍需按槽位显式注入（见 `tests/test_v50_e2e_integration.py`），暂不宜承诺多图块全自动走完 `resolve → build`。

---

## 快速开始

需要 Python 3.10+ 和 Playwright Chromium。下面 4 行命令可在无 PowerPoint 环境下跑通随包的**整页学习、跨稿模块组合与隐私隔离演练**（演示 v4.2 规则库与离线 HTML 交付通路，不包含 v5.0 块图谱）：

```bash
git clone https://github.com/LameGz/MemoPPT.git && cd MemoPPT
python -m pip install ".[extract]"
python -m playwright install chromium
python samples/v42_demo/run.py --out demo    # --out 必须是尚不存在的目录
```

Windows 装好桌面版 PowerPoint 与 `pywin32`（`pip install ".[extract,render,dev]"`）后加 `--native`，会继续走完真机 COM 构建（要求退出码 `0`）、模拟改字号、`feedback → refine` 另存新版并在下个项目验证生效。

### 平台支持与退出码

| 能力 | Linux / macOS | Windows + 桌面 PowerPoint + `pywin32` |
| --- | :---: | :---: |
| 离线 HTML 预览、旧稿学习与模块组合 | ✓ | ✓ |
| 生成 PPTX 文件 | ✓（未做真机视觉验收） | ✓ |
| 正式视觉验收（构建门禁退出码 `0`） | ✗ | ✓ |
| 完整测试集（仓库共收集 `919` 项用例） | 待实测（无 COM 硬依赖，但字体候选不含 macOS 路径） | Windows 实测全部 `test_v5*.py` 回归 `418 passed, 1 skipped`（`python -m pytest` 需 `.[extract,render,dev]`） |

| 退出码 | 准确含义 |
| :---: | --- |
| `0` | 正式构建全部门禁通过且 Windows PowerPoint COM 视觉验收通过（`visual_verified = true`）；普通独立子命令成功也返回 `0` |
| `1` / `2` | 校验/门禁失败（含 `build` 缺少必需图片槽位） / 参数或运行错误 |
| `3` | LibreOffice 冒烟降级通过（SSIM 阈值 `min(用户阈值, 0.70)`，`visual_verified = false`） |
| `4` | 显式 `--allow-render-skip` 且未渲染（非视觉门禁通过，未做视觉比对） |
| `5` | `resolve` 缺少必需素材 |
| `6` | `plan` / `approve-plan` 默认模式下证据不足（未传 `--allow-gaps`） |

---

## 它不适合什么

- **想要开箱即用的在线生成**：选 Gamma、Claude Design 等在线工具更省事；喜欢 Markdown 源码即幻灯片，选 Marp / Slidev 更轻。MemoPPT 面向“要在 PowerPoint 里继续改、数字要能查来源、团队有自己固定风格”的本地 Agent 流程。
- **没有多模态宿主却想全自动“发图学版式”**：本机不调模型 API，截图转 `blueprint/2` 依赖你现有的多模态宿主 Agent；弱模型写 HTML 容易跑偏时，可切到内置保底模式 `--engine adaptive`。
- **要求连线和插图在 PPTX 里原生拉拽**：文字、表格、形状和原生图表可直接改，但无字引导线、图标和主视觉是透明 PNG 分层，修改连线走向需回 HTML 重新编译。
- **指望 `fact_lock` 查语义和单位**：它只核对“数字是否在当页白名单里”，不校验数字放没放错槽位、单位对不对或图片里的数字。
- **在 Linux / macOS 上追求真机视觉验收**：离线 HTML 与 PPTX 都能出，但退出码 `0` 的真机 COM 比对目前仅支持 Windows 桌面 PowerPoint。

---

## 折叠参考与历史演进

<details>
<summary><strong>Hermes 技能安装话术与完整 CLI 工作流（含大纲锁、离线 HTML 与 Windows 复盘）</strong></summary>

把仓库交给 Hermes，发送：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md 和 docs/portable-learning.md，安装依赖和 playwright chromium。Windows 上需要 PowerPoint 真机验收时，同步安装 pywin32。
2. 用 status 核对当前用户的版式库。每次我发送 PPT 都先帮我办事，再逐份问要不要学。只在我明确同意后学习指定页，不收原文和原图。
3. 新稿先查个人版式库，用当次材料做策划稿。确认后再换填出稿。图库、知识库、终稿反馈、跨稿 insights 和长期记忆分别征求我的意见。
```

其他 Coding Agent 让它读 [`SKILL.md`](SKILL.md) 即可，结构化调用动作与参数 Schema 见 `memoppt capabilities`。

```bash
# 1) 配置绝对路径个人库
export MEMOPPT_HOME="$PWD/memoppt_home"

# 2) 旧稿逐元素审阅（只读，输出 metrics.sha256）与确认学习
memoppt inspect reference.pptx --pages 2,4 --designs
FILE_SHA="<填上一步 inspect 输出的 metrics.sha256>"
memoppt learn reference.pptx --pages 2 --scope modules --genre executive_report --sha256 "$FILE_SHA" --confirmed

# 3) 标准策划与构建（plan 成功后会自动生成 work/q3/payload.json；Linux/macOS 需加 --allow-render-skip）
memoppt prepare --project work/q3 --genre executive_report --facts facts.json
memoppt plan --project work/q3 --outline work/q3/outline.json --facts facts.json
memoppt draft --project work/q3 --payload work/q3/payload.json --facts facts.json -o work/q3/draft.pptx --allow-render-skip
memoppt approve-plan --project work/q3 --outline work/q3/outline.json --facts facts.json --by user
memoppt resolve --project work/q3 --payload work/q3/payload.json
memoppt build --engine html --project work/q3 --html-dir work/q3/html --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.pptx --allow-render-skip

# 4) 离线 HTML 预览（需先通过 fill / compose 生成带回执的页面）
memoppt preview --project work/q3 --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.html

# 5) 终稿复盘与跨稿聚合（Windows / 任一平台）
memoppt feedback --generated out/q3.pptx --final out/q3_final.pptx --slot-map work/q3/slot_map.json --sha256 "$FINAL_SHA" --confirmed
memoppt insights --genre executive_report
```

</details>

<details>
<summary><strong>fact_lock 数字白名单与 SSIM 口径的精确边界</strong></summary>

- **`fact_lock` 能拦住**：本页事实白名单外的新增数字；伪造区间端点（如事实只有 `0.4-2um` 而页面写成 `0.4-9um`）；负号与百分号差异（`-12` 与 `12`、`12` 与 `12%`）。
- **`fact_lock` 已知边界**：不校验单位与语义槽位（`48 GB` 与 `48 TB` 同解析为 `48`）；紧贴数字的 ASCII 单位仅识别预设子集（如 `3kg`、`999USD`、`8K` 当前不提取）；正号不保留；默认跳过 `2000–2099` 四位年份、版本号（`v1.2`）、`GPT-4` 型号与“第 3 页”页码；自动生成的锁文件默认豁免 `footer` / `eyebrow` / `label`；无 `numbers_by_source` 的旧锁文件退化为整稿共用白名单；不检查图片内数字。
- **SSIM 口径**：在亮度通道按 8×8 不重叠分块求均值（非高斯滑窗），不能与论文标准 SSIM 直接横向比较。默认整页阈值 `0.88`（可用 `ppt_gate.py --min-global-ssim` 调整），逐文本框低于 `0.72` 只告警不阻断。

</details>

<details>
<summary><strong>可下载样例与历史版本演进（v3.5 / v4.0 / v4.2 / v4.3 / v4.5）</strong></summary>

- **v4.2 跨稿模块组合（可一键复现）**：运行 `samples/v42_demo/run.py --out demo --native` 生成的第二页（![composed](samples/v42_demo/composed.png)）。
- **v4.0 先审论点再做设计**：[`samples/v40_plan_demo/run_v40_plan_demo.py`](samples/v40_plan_demo/run_v40_plan_demo.py)（7 页，策划稿 SSIM 均值 `0.9855`、正式成品 `0.9820`：[draft.png](samples/v40_plan_demo/draft.png) · [final.png](samples/v40_plan_demo/final.png)）。
- **v3.5 多体裁成品与母版**：可下载 [`html_primary_3slides_b2.pptx`](samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)（3 页，SSIM `0.8968 / 0.9046 / 0.9116`，`native_char_ratio = 1.0`）、3 套企业母版（[gallery](samples/v35_showcase/v35_templates_gallery.png)）、6 种体裁压测（[`genres_6_track_b2.pptx`](samples/genres_suite/genres_6_track_b2.pptx)）与工程图示（[`complex_showcase_b2.pptx`](samples/showcase_svg/complex_showcase_b2.pptx)）。
- **v4.5 风格 DNA 与 Editorial 2.0**：同一份数据套用 3 套旧稿风格 DNA 的真机输出（![v45_style_dna](docs/assets/v45_style_dna_triptych.png)）与 v1 Editorial 原型成品（![v45_editorial](docs/assets/v45_editorial_result.png)，历史实测 SSIM `0.9286`，`boxed_count = 4`）。
- **v4.3 手工混合画图示例**：[`kv_cache_transfer_native.pptx`](samples/v43_transfer_demo/kv_cache_transfer_native.pptx)（Agent 参照原图手写 HTML+SVG，非自动学出；实拆 54 个对象：27 文本框、21 形状、6 图片；作者历史实测显式放宽 `--min-global-ssim 0.85` 测得 `0.8780`，低于默认 `0.88`，原始 `gate.json` 未随仓库分发；页内两组显存数值为独立示意值）。

</details>

<details>
<summary><strong>历史评测报告与外部抽样记录（v4.3.1 / 30 份外部 PPTX / 5 轮模拟）</strong></summary>

- **仓库内脱敏对比报告（v4.3.1）**：[README](docs/evaluations/self-learning-v4.3.1/README.md) · [PDF](docs/evaluations/self-learning-v4.3.1/report.pdf) · [摘要图](docs/evaluations/self-learning-v4.3.1/summary.png)（单组合成书市简报样例，验证 8 页版式复用与确认后 19pt→22pt 跨项目沿用）。
- **30 份公开外部 PPTX 历史抽测（内部测量，语料与逐页回执未随仓库分发）**：12 个 GitHub 仓库共抽样 317 页 / 4,859 个原生对象，0 崩溃；整页双轮试填通过 50 页（15.8%），局部模块通过 16 页，合并去重覆盖 62 页（19.6%），反映严格精确率优先取舍（不代表 v5.0 块图谱覆盖率）。
- **5 轮闭环脚本模拟（内部测量，非真实用户 A/B）**：验证 `feedback → refine` 与分层图库排序数据通路在模拟反馈下可收敛。

</details>

---

## 文档

| 文档 | 内容 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 宿主 Agent 的收件、授权、学习、制稿、复盘入口 |
| [逐元素学习与换填](docs/element-learning.md) | 单页对象树、学习范围、整页换填与反馈记录 |
| [跨稿组合与通用接口](docs/portable-learning.md) | 多来源模块组合、版本精修、图片交接、离线 HTML 与 JSON 协议 |
| [HTML 编排与归档](docs/authoring-reference.md) | HTML+SVG 写法、原生图表、素材绑定与可选归档命令 |
| [大纲与策划稿](docs/outline-and-draft.md) | 大纲校验、补证据、线框策划稿、确认锁与 `plan-sync` |
| [混合画图法](docs/hybrid-diagram-recipes.md) | HTML 文字 + 无字 SVG 连线的写法与排版避坑 |
| [`docs/scene-contract.md`](docs/scene-contract.md) | `scene.json` 中间表示约定 |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/principles.md`](docs/principles.md) | 编译链路、质量门禁与退出码约定 |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | 字体回退、渲染环境、重叠拦截等排查 |
| [`CHANGELOG.md`](CHANGELOG.md) | 完整版本变更记录 |

## 友情链接与致谢

- **友情链接**：[LINUX DO](https://linux.do/) — 新的理想型社区，真诚、友善、团结、专业。
- **架构灵感**：[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（策略与执行分离、通过中间视觉语言编译原生 PPTX 的工程思路），以及 [LINUX DO 社区 PPT Agent 实战分享](https://linux.do/t/topic/1782304/34)（策划与设计分治、卡片式排版实践）。
- **部分校验参考**：[forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](THIRD_PARTY.md)。
- 本项目基于 [MIT License](LICENSE) 开源。
