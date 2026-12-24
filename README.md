<h1 align="center">MemoPPT</h1>

<p align="center">
  给 Hermes 和 Coding Agent 用的本地 PPT 自学习、自主编排与可编辑编译引擎：<br>
  <strong>先学建模板库 → 意图识别与自动选型 → 定制 HTML 精作与原生 PPTX 编译 → 终稿四通道反哺</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-5.3.0-0F172A?style=flat-square" alt="Version 5.3.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests"><img src="https://img.shields.io/badge/tests-1017%20cases-0F766E?style=flat-square" alt="1017 test cases"></a>
</p>

<p align="center">
  <a href="#完整闭环从学版式到越用越懂你">完整闭环</a> ·
  <a href="#效果展示跨风格复现与旗舰混排">效果展示</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#技术培训与科普课件模式">培训课件</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#它不适合什么">边界与局限</a> ·
  <a href="#文档">文档</a>
</p>

<p align="center">
  <img src="docs/assets/v50_hero_reference_to_pptx.png" alt="公开静态信息图《算力的精度》经 MemoPPT 学习版式后换主题复现为《KV Cache》可编辑 PPTX" width="100%">
</p>

<p align="center">
  <sub>左：公开静态信息图《算力的精度》（PNG 死图，无法编辑）。右：MemoPPT 学走其 18 块结构后换新主题《KV Cache》，经桌面版 PowerPoint 导出——全页 652 个字均为原生可编辑文本框（作者实测，图中数据为演示样例）。</sub>
</p>

---

让 AI 做 PPT 常见三种尴尬：**一是出成改不了字的整张死图，二是每次开新对话都忘掉上次调好的排法、退回千篇一律的四张圆角卡片，三是学了一堆旧稿却分不清模板类别和组件搭配、用不上也管不住。**

MemoPPT 走了一条**不微调模型、不内置任何模型 API、零原文/原图入库**的本地确定性路径：你现有的 Agent（Hermes / Codex / Antigravity 等）负责理解需求、看图和写内容，MemoPPT 在本机负责**学版式、建模板库、自动选型规划、编译原生 PPTX、门禁验收与终稿反哺**，所有个人设计资产都留在你自己的电脑里。

---

## 完整闭环：从学版式到越用越懂你

```text
① 先学建模板库（零原文/原图）
   参考截图 / 旧 PPTX ──→ learn / learn-image / learn-blocks / learn-style
   统一只读目录 ───────→ memoppt catalog [--html 图鉴.html]
                         自动提炼「模板类别 + 空间骨架 + 组件搭配 + 槽位预算」+ 16 套冷启动内置配方
        │
② 意图识别 → 按需反问 → 自主选型规划
   宿主先判「题材 / 受众 / 目标」（齐全直接开干，模糊最多集中反问一轮，不问用户怎么排版）
   prepare → plan ─────→ memoppt recommend ──→ design_plan.json (memoppt.design-plan/1)
                         整稿锁风格 DNA 与母版安全区 · 六维评分 · 节奏防重 · 培训对照同骨架锁定
        │
③ 旗舰精作与硬核门禁（--engine html 主路径）
   按 design_plan.json 保留结构主次（preserve），在自由区（flexible）编写定制 HTML + 无字 SVG + 原生图表/表格 + 无字商业配图
   html_fact_inject → html_to_scene → design-plan-lint → deck_lint --fact-lock → scene_to_pptx → ppt_gate
        │
④ 终稿四通道反哺（经用户明确确认）
   严格分离 suggested(推荐) → selected(选用) → realized(实测核验) → accepted(用户保留)
   memoppt feedback ───→ 整页 / 模块 / 原型 / 组合四通道归因（未核验跑偏页不计票，按独立交付组去重）
```

| 核心支柱 | 解决什么问题 | 关键命令 / 机制 |
| --- | --- | --- |
| **① 本地自学习与统一模板库** | 学完不再是黑盒 ID，随时看清攒了哪些模板类别、骨架与组件搭配 | `learn` / `learn-image` / `learn-blocks` / `learn-style` / **`catalog [--html]`** |
| **② 自主编排与整稿规划** | 根据真实页纲自动锁风格、选模板、控节奏，Agent 自主改到门禁通过 | `prepare` → `plan` → **`recommend`**（输出 `memoppt.design-plan/1`） |
| **③ 可编辑 PPTX 旗舰编译与门禁** | 网页级视觉表现 + PowerPoint 原生可编辑文字/表格/图表 + 不编造数字 | `--engine html` + **`design-plan-lint`** + `deck_lint --fact-lock` + `ppt_gate` |
| **④ 培训课件 + 外部知识库/图库** | 讲清复杂原理与排查判断；直接复用现有知识库与可信本地图库 | `prepare --training` + `rehearsal.html` + `facts.json` + `resolve` 联系表 |

---

## 效果展示：跨风格复现与旗舰混排

### 旗舰主路径：`--engine html` 混排 + 外部无字商业配图

单靠固定块图谱加占位框，哪怕质检全绿也容易停在“素颜线框稿”上限。v5.3 确立 **`--engine html`（定制 HTML + 纯几何无字 `<svg data-ppt="diagram">` + 原生 `<div data-ppt="chart">` + 外部无字商业配图）** 为正式高视觉交付首选路径，而 `block_compiler`（`apply-archetype`）与 `--engine adaptive` 专注承担学版式压测、零生图快稿与保底职责：

<p align="center">
  <img src="docs/assets/v53_html_engine_compare_redacted.png" alt="MemoPPT 路线纠偏前后对比：左为同色脱敏参考骨架，中为旧蓝图线框版，右为 HTML+SVG 主引擎配外部无字商业图成品" width="100%">
</p>

<p align="center">
  <sub>左：原参考页（同色系脱敏，不暴露原文、Logo 与人物）。中：旧蓝图线框路径。右：<code>--engine html</code> 混排主路径 + 外部无字商业配图（<code>deck_lint = 0</code>、<code>rasterized_diagram_chars = 0</code>、100% 原生可编辑文字，本机由 WPS COM 导出实拍）。</sub>
</p>

### 5 类异构版式与多风格跨主题复现

除了首屏的 18 块高密信息图，下图展示同一套块图谱体系在 **4 类真实汇报版式** 与 **3 种截然不同风格** 上的换主题复现（左侧原稿已按区域底色做线框脱敏，右侧成品文字均为原生可编辑文本框；均为作者实测，对应蓝图与门禁回执未随仓库分发）：

<p align="center">
  <img src="docs/assets/v50_four_layouts_redacted.png" alt="4 类真实业务版式经同色骨架脱敏后由 MemoPPT 换主题复现" width="100%">
</p>

- **① 五层泳道矩阵**：左侧五枚深蓝脊柱、四栏驱动、左右扩散箭头、五栏赛道与底部四指标（22 块，479 字可改）。
- **② 无框竖线 + 斜向演进曲线**：高留白底色、无卡片竖线指标、斜向虚线曲线与悬浮里程碑卡（13 块，319 字可改）。
- **③ 顶部导览条 + 六联工位卡 + 分组箭头链**：顶部箭头导航、虚线框工位卡、双分组嵌套箭头流程与总结带（24 块，265 字可改）。
- **④ 全出血大会页 + 角色矩阵**：深色透视舞台底图、叠字大数指标、标签条与底部 2×4 专题矩阵（14 块，321 字可改；不捏造真人头像）。

<p align="center">
  <img src="docs/assets/v50_three_styles_triptych.png" alt="同一套块图谱编译器在三种完全不同风格上的输出" width="100%">
</p>

---

## 核心能力

### 1. 本地自学习引擎与统一模板库（`catalog`）

MemoPPT 把版式几何、组件搭配、配色、面板语法与改稿偏好提炼成结构化规则存在本机 SQLite（**个人规则库只保存结构与样式，不保存原稿正文、原图和本地文件路径**）。

#### 两条输入路径，统一入库

| 输入来源 | 命令 | 本机做什么 | 边界说明 |
| --- | --- | --- | --- |
| **参考截图**（PNG / JPG / WebP） | `inspect-image` → `learn-image` | Pillow + NumPy 测画幅、色板、12×8 空间墨迹网格与品牌色；多模态宿主整理不含原文原图的 `memoppt.blueprint/2`（2–24 块、7 类原语 + `group` + 受限无字 `free_svg`），经 3 组试填、`deck_lint`、`topology_lint(strict=True)` 与 `visual_critic` 后确认入库 | 无内置 VLM，看图整理蓝图依赖宿主 Agent；竖版长图仅允许 `--scope style` 抽配色 |
| **旧 PPTX 文件** | `inspect` / `learn`<br>`inspect-blocks` / `learn-blocks`<br>`learn-style` | 简单页直接学整页或拆局部模块（`metrics`/`figure`/`comparison`/`takeaway`）；复杂多面板旧稿本机做 OOXML 几何聚类抽 `memoppt.blueprint/2`；也可单独提取配色、字号阶梯与 5 种面板语言（含无卡片 `flat` / 细线 `divider`） | 复杂旧稿由聚类门槛自动筛选；已有缺项旧原型可用 `complete-blueprint` 补齐复核 |

#### 统一模板库目录与离线线框图鉴（`memoppt catalog`）

不再把所有学到的页都堆成黑盒 ID。`tools/layout_signature.py` 与 `tools/template_catalog.py` 在**不新建平行数据库、纯只读（`?mode=ro`）**的前提下，把现有 5 类资产与 **16 套内置冷启动配方**统一整理为可读目录（`memoppt.catalog/1`）：

- **自动提炼结构语义**：按体裁（`genre`）× 页面类别（`template_category`）× 空间骨架树（`stack / split / grid / overlay` + 重复块折叠 `repeat`）× 组件搭配清单（`component_pairing`）× `slot_solver` 动态槽位预算自动归类，连无显式分组的纯文本框页也能识别出矩阵与列表结构。
- **严格区分来源与验证级别**：`origin`（`learned` 个人已学 vs `builtin` 内置基础）、`classification_basis`（推断 vs 显式）与验证级别（`visual_verified` / `transfer_verified` / `blueprint_trial_passed` / `builtin`）各自独立标注；视觉风格单独分区，不污染“未分类”。
- **一键生成离线 SVG 骨架图鉴**：`memoppt catalog --html catalog.html` 导出零外部依赖的单文件 HTML，按类别、来源、组件和教学角色交互筛选，纯 SVG 线框展示每张模板的骨架、组件搭配与独立交付组采用统计。

```bash
# 查看个人已学模板与内置基础配方（支持按体裁、类别、组件、教学角色过滤）
memoppt catalog --library "$MEMOPPT_HOME/layouts.sqlite" --html catalog.html
memoppt catalog --intent chart --component chart
memoppt catalog --training-role contrast --no-local-store
```

---

### 2. 自主选型编排与四通道反馈闭环（`recommend` → `design-plan-lint` → `feedback`）

在页纲与数据确定之后（`plan` 之后、写 HTML 之前），新增 `memoppt recommend`（`tools/design_planner.py`），让 Agent 真正按实际内容自主搭配整套 PPT：

- **整稿风格锁（`deck_style`）**：公司母版 `--base-pptx` 与 `prepare.json` 的真实安全区最高优先；在此约束下自动锁定 1 套主 `pptx_style_dna`（次选 `image_styles` 或项目主题），全稿统一调色板与字阶。
- **硬过滤 + 六维透明评分**：严禁无图硬塞图位或把原生图表/表格降级成文字盒；综合意图结构（35%）、容量适配（25%）、组件与教学角色契合度（15%）、来源风格兼容（10%）、拉普拉斯平滑历史采用分（10%）与验证级别（5%）打分，并尊重 `memoppt.prefs/1` 的 `ban` / `demote` 规则。
- **整稿节奏防重 + 培训一致性覆盖**：常规汇报自动对连续重复的模板或骨架降权，并附带 Top-2 `alternatives` 供溢出/过密时自愈切换；培训控制变量连续对照页自动激活 `visual_consistency_override`，主动保持同骨架、同比例。
- **给 `--engine html` 的自由度契约（`memoppt.design-plan/1`）**：逐页输出 `preserve`（必须守住的数据主次与组件关系）、`flexible`（可自由精作的留白、无字 SVG 与排版微调）、动态 `capacity_brief` 与可选 `recipe_command`。
- **构建时实测核验（`design-plan-lint`）**：`build --engine html` 检测到 `design_plan.json` 时自动运行 `tools/design_plan_lint.py`，从 `scene.json` 核对原生图表、原生表格、已验证原图与页对齐——**承诺内容义务缺失默认硬阻断正式交付**（纯版式建议保持告警，显式 `--allow-plan-deviation` 豁免也不恢复投票资格），并把 `suggested / selected / realized` 写入 `slot_map.json`（**`accepted` 绝不在构建时提前写入**）。
- **统一交付状态、2×2 拼图巡检与显式收口（`doctor` / `status --project` / `finalize`）**：
  - `memoppt doctor [--project <项目>]`：纯标准库起步，即使 PIL / NumPy 等依赖被 `PYTHONPATH` 污染损坏也能启动并诊断原因，明确区分「可编译 / 可冒烟渲染 / 可微软 PowerPoint 正式验收」，默认对本机路径脱敏。
  - `build` 自动基于当前批次渲染图生成 1280×720 **2×2 四宫格巡检拼图**（`contact_XX.png`）与 `review_index.json`（页码与低 SSIM 高风险标记位于画面外标题栏，零遮挡），路径见 `metrics.artifacts.contact_sheets`。
  - `memoppt status --project <项目>` 与 `memoppt finalize [--accept-draft]` 追踪构建前源快照（HTML / `facts.json` / `tokens.css` / `assets/` / `slot_map.json`），任何源改动立刻令旧交付与旧审图失效；`--accept-draft` 仅在无微软 PowerPoint 时显式接收草稿（保持退出码 `3`/`4` 与 `visual_verified = false`），绝不豁免事实、包体、溯源或源变更错误。
- **四阶段证据分离与防偏反哺（`feedback`）**：用户确认终稿后，`feedback` 显式回报 `layout_feedback`、`module_feedback`、`archetype_feedback`、`pairing_feedback` 四通道状态；仅当页面通过 `realized.verified == True` 且经用户确认终稿核对后才计入采用统计，按**独立交付组（`delivery_group_id`）去重**（同组同搭配最多计 1 票），防止把 Agent 自己的习惯误当成用户偏好。

> **写入确认契约**：`learn` / `import-patterns` / `feedback` 需 `--confirmed --sha256 <源文件或终稿摘要>`；`learn-image` / `learn-blocks` / `learn-style` / `refine` 与 `insights --apply` 需先预览再带 `--confirmed --sha256 <proposal_sha256>`；停用与 `--restore` 需 `--confirmed`。`catalog` / `recommend` / `recipe` / `design-plan-lint` 均不修改个人库，`--no-local-store` / `--store none` 严格零 SQLite 触碰。

---

### 3. 可编辑 PPTX 编译器与质量门禁

```text
定制 HTML + 无字 <svg data-ppt="diagram"> + 原生 <div data-ppt="chart"> + 外部无字商业配图
  → html_fact_inject（严格 data-fact 事实锁定 + 素材绑定 + 原生图表预览）
  → html_to_scene（Playwright Chromium 1280×720 实测 DOM 几何与计算样式 → scene.json）
  → design-plan-lint · deck_lint --fact-lock · visual_critic
  → scene_to_pptx（DrawingML 原生文本框 / 形状 / 表格 / 图表 / 图片）
  → ppt_gate（package_guard · text_coverage · render · visual_diff · manifest）
```

| HTML 元素 | 编译进 PPTX 后的真实形态 |
| --- | --- |
| 文本、标题、卡片文字 | 原生文本框或形状 `txBody`（多段文字卡片自动组合为 `p:grpSp`） |
| 卡片、边框、外阴影 | 原生形状 + `a:outerShdw`（`backdrop-filter` 玻璃卡拆成可移动面板图 + 原生文字） |
| `<table>` | 原生可编辑 `a:tbl` |
| 图表 JSON（柱/条/折线/饼/面积/环形/分组/堆叠/柱线组合） | 原生 OOXML 图表（数值写入 `c:numCache`）；咨询图表自动处理单位、图例与轴清洗 |
| `<img>` 与无字 `<svg data-ppt="diagram">` | `<img>` 为可替换 `p:pic`；无字引导线、图标与装饰以透明 PNG 分层嵌入 |

- **可编辑准确口径**：默认 Track B2 要求纳入统计的原生文字覆盖率 `native_char_ratio = 1.0`，文字、表格与原生图表数值均可直接在 PowerPoint 中双击编辑；推荐 SVG 严格无字（`rasterized_diagram_chars = 0`）。
- **外部无字商业生图通道**：内置 [tools/image_provider.py](tools/image_provider.py)、[tools/media_jobs.py](tools/media_jobs.py) 与 [tools/visual_media.py](tools/visual_media.py)，支持 OpenAI 兼容 HTTP 生图协议与脚本适配器（凭据仅读环境变量，禁止对真实实证/显微图启用生图）。
- **核心门禁与全链路离线拦截**：所有 Playwright 渲染入口统一接入 `tools/browser_policy.py` 全程拦截外网 HTTP/HTTPS/WebSocket 与 UNC 请求，确保离线可复现；`deck_lint` 拦重叠与越界；`fact_lock` 拦白名单外编造数字与伪造区间端点；`visual_diff` 用 8×8 分块亮度近似 SSIM（默认 `0.88`）比对 Chromium 截图与 PowerPoint 导出图（只衡量转换保真度，不代表审美评分）。

---

### 4. 外部知识库与可信找图

- **不重复造知识库**：MemoPPT **没有内置知识库，也不包含 WeKnora API 客户端**。公司文档与数据口径留在你现有的 **WeKnora** 或 Hermes 文档库中，由宿主检索整理成带来源的 `facts.json` 传入；标准 `plan` 遇到缺证时返回退出码 `6` 并生成逐页检索清单 `retrieval_queries.json`。
- **克制且可审计的找图**：支持授权本地图库（`resolve --db`）或外部素材清单（`resolve --supplied`）。只有可信实体唯一命中且素材 ID 一致时才自动绑定；多候选时自动拼出 `#0..#N` 中文编号联系表供人工选图（`#0` 全部拒绝），门禁拦截未登记图片和冒充真实实证的生成图。

<p align="center">
  <img src="samples/v35_showcase/v35_contact_sheet_demo.png" alt="多候选图片自动生成的中文编号选图联系表" width="76%">
</p>

> 实现边界提示：`v2` 块图谱默认图片槽位名形如 `p01_hero`，而常规 `build` 的素材映射按 `page_id` 建立；多图片块端到端仍需按槽位显式注入（见 `tests/test_v50_e2e_integration.py`）。

---

## 技术培训与科普课件模式

要做技术培训、一线带教、故障排查或硬核科普时，在原体裁的 `prepare` 上加 `--training`（详见 [培训课件怎么讲](docs/training.md)）。它把**“问题链驱动的讲解法”**与模板库打通：

- **开场抛异常，收尾换条件考核**：封面直接给反常现场让学员先猜，不插入管理汇报式目录/章节页；收尾页给新情境独立判断题，标准答案仅存于 `closing.answer` 与讲师备注，严禁泄漏到学员可见页面。
- **6 种教学角色联动模板选型**：`observe`（观察异常）/ `mechanism`（拆解机理与类比边界）/ `contrast`（固定其余条件、只改单变量，自动触发同骨架一致性覆盖）/ `evidence`（原图与口径优先、证据页禁生图）/ `boundary`（反例与适用边界）/ `action`（回到现场的工序动作与代价）。
- **自带零依赖讲师预演（`rehearsal.html`）**：`plan` 自动输出可键盘翻页、先答题再展开追问与答案的讲师预演页；正式交付可分别导出带隐藏讲师备注的讲师版与无答案学员版。

```bash
# 本地零依赖试跑 8 页《两条产线良率都升了，全厂为何下降？》培训闭环（prepare → plan → recommend）
python tools/agent_harness.py prepare --project lesson-demo --genre technical --training --no-local-store --pages 8-8 --facts samples/training/facts.json
python tools/agent_harness.py plan --project lesson-demo --outline samples/training/outline.json --facts samples/training/facts.json
python tools/agent_harness.py recommend --project lesson-demo --payload lesson-demo/payload.json --no-local-store
# 打开 lesson-demo/rehearsal.html 体验讲师预演，查看 lesson-demo/design_plan.json 核对逐页选型与组件搭配
```

---

## 快速开始

需要 **Python 3.10+** 与 **Playwright Chromium**。

```bash
git clone https://github.com/LameGz/MemoPPT.git && cd MemoPPT
python -m pip install ".[extract]"
python -m playwright install chromium
memoppt doctor   # 首次环境体检：检查 Python 依赖、Chromium、中文字体与本机渲染器能力
```

### 体验方式 1：按泳道查能力、逛内置模板库 & 导出离线 SVG 图鉴（无需旧稿、无需 PowerPoint）

```bash
memoppt capabilities --workflow create          # 仅加载制稿泳道命令（也可查 learn / feedback）
memoppt catalog --no-local-store --html catalog.html
```

### 体验方式 2：跑通旧稿整页学习、跨稿模块组合与离线 HTML 交付演练

```bash
python samples/v42_demo/run.py --out demo    # --out 必须是尚不存在的目录
```

Windows 装好桌面版 PowerPoint 与 `pywin32`（`pip install ".[extract,render,dev]"`）后加 `--native`，会继续走完真机 COM 构建（退出码 `0`）、模拟改字号、`feedback → refine` 另存新版并在下个项目验证生效。

### 体验方式 3：从参考图 / 复杂旧 PPTX 学版式并查看目录

```bash
# A) 从参考截图学习（两阶段确认：先预览拿到 proposal_sha256，再确认入库）
IMG=docs/assets/transfer_01_source.png
memoppt inspect-image "$IMG" --grid-out grid.png
# 宿主观察 grid.png 后写出 blueprint.json（memoppt.blueprint/2）
memoppt learn-image "$IMG" --genre technical --blueprint blueprint.json --scope archetype
memoppt learn-image "$IMG" --genre technical --blueprint blueprint.json --scope archetype --confirmed --sha256 "$PROPOSAL"

# B) 从复杂旧 PPTX 抽取多面板块图谱与风格 DNA
PPT=samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx
memoppt inspect-blocks "$PPT" --pages 1,2,3
memoppt learn-blocks "$PPT" --page 1 --genre technical
memoppt learn-blocks "$PPT" --page 1 --genre technical --confirmed --sha256 "$PROPOSAL"
memoppt learn-style "$PPT" --genre technical

# C) 随时查库并导出可视化线框图鉴
memoppt catalog --html my_catalog.html
```

### 平台支持与退出码

| 能力 | Linux / macOS | Windows + 桌面 PowerPoint + `pywin32` |
| --- | :---: | :---: |
| 模板库目录、离线图鉴、选型规划、培训预演与 HTML 预览 | ✓ | ✓ |
| 生成原生可编辑 PPTX 文件 | ✓（无真机视觉验收） | ✓ |
| 正式视觉验收（构建门禁退出码 `0`） | ✗ | ✓ |
| 测试集（仓库共收集 `1017` 项用例） | 待实测（无 COM 硬依赖，但字体候选不含 macOS 路径） | 本机已验证核心闭环、离线拦截、拼图与状态机专项 `89/89` + 终轮复验 `55/55` 全绿（完整全量需 `.[extract,render,dev]`；仅装 WPS 时 COM 渲染按规范返回 `passed_smoke` / 退出码 `3`） |

| 退出码 | 准确含义 |
| :---: | --- |
| `0` | 正式构建全部门禁通过且 Windows Microsoft PowerPoint COM 视觉验收通过（`visual_verified = true`）；普通独立子命令成功也返回 `0` |
| `1` / `2` | 校验/门禁失败（含 `build` 缺少必需图片槽位、`design-plan-lint` 存在组件偏差） / 参数或运行错误 |
| `3` | LibreOffice 或 WPS COM 冒烟降级通过（`smoke_only = true`，`visual_verified = false`） |
| `4` | 显式 `--allow-render-skip` 且未渲染（非视觉门禁通过，未做视觉比对） |
| `5` | `resolve` 缺少必需素材 |
| `6` | `plan` / `approve-plan` 默认模式下证据不足（未传 `--allow-gaps`） |

---

## 它不适合什么

- **想要开箱即用的在线一键生成**：选 Gamma、Claude Design 等在线工具更省事；喜欢 Markdown 源码即幻灯片，选 Marp / Slidev 更轻。MemoPPT 面向“要在 PowerPoint 里继续改、数字要能查来源、团队有自己固定风格和模板沉淀”的本地 Agent 流程。
- **没有多模态宿主却想全自动“发图学版式”**：本机不调模型 API，截图转 `blueprint/2` 与定制 HTML 编写依赖你现有的宿主 Agent；弱模型写 HTML 易跑偏时，可切到保底路径 `--engine adaptive`。
- **要求连线和插图在 PPTX 里原生拉拽**：文字、表格、形状和原生图表可直接改，但无字引导线、图标和主视觉是透明 PNG 分层，修改连线走向需回 HTML 重新编译。
- **指望 `fact_lock` 查语义和单位**：它只核对“数字是否在当页白名单里”，不校验数字放没放错槽位、单位对不对或图片里的数字。
- **在 Linux / macOS 或仅装 WPS 的环境追求退出码 `0` 真机视觉验收**：离线 HTML、模板库、选型规划与 PPTX 都能跑通，但退出码 `0` 的真机 COM 比对目前仅授予 Windows 桌面 Microsoft PowerPoint。

---

## 折叠参考与历史演进

<details>
<summary><strong>Hermes 技能安装话术与完整闭环 CLI 工作流</strong></summary>

把仓库交给 Hermes，发送：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md 和 docs/portable-learning.md，安装依赖和 playwright chromium。Windows 上需要 PowerPoint 真机验收时，同步安装 pywin32。
2. 用 status 和 catalog 核对当前用户的个人模板库。每次我发送 PPT 或参考图都先帮我办事，再逐份问要不要学，只在我明确同意后写入，不收原文和原图。
3. 新稿先识别题材、受众和目标（信息齐就直接开工，模糊最多反问一轮），走 prepare → plan → recommend 生成 design_plan.json，按旗舰 --engine html 精作并自动修到门禁通过。图库、知识库、终稿反馈、跨稿 insights 和长期记忆分别征求我的意见。
```

其他 Coding Agent 直接阅读 [`SKILL.md`](SKILL.md) 即可；所有结构化动作与契约 Schema 见 `memoppt capabilities`。

```bash
# 1) 配置绝对路径个人库
export MEMOPPT_HOME="$PWD/memoppt_home"

# 2) 旧稿审阅与确认学习，随后查看模板库
memoppt inspect reference.pptx --pages 2,4 --designs
FILE_SHA="<填上一步 inspect 输出的 metrics.sha256>"
memoppt learn reference.pptx --pages 2 --scope modules --genre executive_report --sha256 "$FILE_SHA" --confirmed
memoppt catalog --html work/catalog.html

# 3) 标准闭环：策划 → 自主选型 → 审批 → 找图 → 旗舰构建（自动跑 design-plan-lint）
memoppt prepare --project work/q3 --genre executive_report --facts facts.json
memoppt plan --project work/q3 --outline work/q3/outline.json --facts facts.json
memoppt recommend --project work/q3 --payload work/q3/payload.json
memoppt draft --project work/q3 --payload work/q3/payload.json --facts facts.json -o work/q3/draft.pptx --allow-render-skip
memoppt approve-plan --project work/q3 --outline work/q3/outline.json --facts facts.json --by user
memoppt resolve --project work/q3 --payload work/q3/payload.json
memoppt build --engine html --project work/q3 --html-dir work/q3/html --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.pptx --allow-render-skip

# 4) 独立运行 HTML 契约核验或离线预览
memoppt design-plan-lint --plan work/q3/design_plan.json --scene work/q3/gate_work/scene.json
memoppt preview --project work/q3 --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.html

# 5) 终稿四通道复盘与跨稿偏好聚合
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
<summary><strong>可下载样例与历史版本演进（v3.5 / v4.0 / v4.2 / v4.3 / v4.5 / v5.0–v5.2）</strong></summary>

- **v5.1–v5.2 槽位求解与旧原型补齐**：新增 `slot_solver.py`（`slot-brief`）、咨询级字阶与原生分组/堆叠/柱线组合图表、`complete-blueprint` 自动补齐旧蓝图缺项与无状态 Hermes 插件协议（详见 [旧原型补齐](docs/blueprint-completion.md) 与 [Hermes 插件协议](docs/HERMES_PLUGIN_CONTRACT.md)）。
- **v4.5 风格 DNA 与 Editorial 2.0**：同一份数据套用 3 套旧稿风格 DNA 的真机输出（![v45_style_dna](docs/assets/v45_style_dna_triptych.png)）与 v1 Editorial 原型成品（![v45_editorial](docs/assets/v45_editorial_result.png)，历史实测 SSIM `0.9286`，`boxed_count = 4`）。
- **v4.3 手工混合画图示例**：[`kv_cache_transfer_native.pptx`](samples/v43_transfer_demo/kv_cache_transfer_native.pptx)（Agent 参照原图手写 HTML+SVG，实拆 54 个对象：27 文本框、21 形状、6 图片；历史实测显式放宽 `--min-global-ssim 0.85` 测得 `0.8780`，原始 `gate.json` 未随仓库分发）。
- **v4.2 跨稿模块组合（可一键复现）**：运行 `samples/v42_demo/run.py --out demo --native` 生成的第二页（![composed](samples/v42_demo/composed.png)）。
- **v4.0 先审论点再做设计**：[`samples/v40_plan_demo/run_v40_plan_demo.py`](samples/v40_plan_demo/run_v40_plan_demo.py)（7 页，策划稿 SSIM 均值 `0.9855`、正式成品 `0.9820`：[draft.png](samples/v40_plan_demo/draft.png) · [final.png](samples/v40_plan_demo/final.png)）。
- **v3.5 多体裁成品与母版**：[`html_primary_3slides_b2.pptx`](samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)（3 页，SSIM `0.8968 / 0.9046 / 0.9116`，`native_char_ratio = 1.0`）、3 套企业母版（[gallery](samples/v35_showcase/v35_templates_gallery.png)）、6 种体裁压测（[`genres_6_track_b2.pptx`](samples/genres_suite/genres_6_track_b2.pptx)）与工程图示（[`complex_showcase_b2.pptx`](samples/showcase_svg/complex_showcase_b2.pptx)）。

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
| [`SKILL.md`](SKILL.md) | 宿主 Agent 的三泳道（`create` / `learn` / `feedback`）精简操作入口 |
| [参考截图与蓝图速查](docs/blueprint-authoring.md) | `inspect-image` / `learn-image` / `learn-blocks` 与 `memoppt.blueprint/2` 字段约束 |
| [培训课件怎么讲](docs/training.md) | `--training` 案例开场、6 种教学角色、讲师预演与学员考核题 |
| [逐元素学习与换填](docs/element-learning.md) | 单页对象树、学习范围、整页换填与反馈记录 |
| [跨稿组合与通用接口](docs/portable-learning.md) | 多来源模块组合、版本精修、图片交接、离线 HTML 与 JSON 协议 |
| [旧原型补齐与复核](docs/blueprint-completion.md) | `complete-blueprint` 补齐遗漏组件与人工复核边界 |
| [Hermes 插件协议](docs/HERMES_PLUGIN_CONTRACT.md) | 无状态宿主契约（`--no-local-store` / `memoppt.prefs/1` / `assets/2`） |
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
