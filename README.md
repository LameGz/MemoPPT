<h1 align="center">MemoPPT</h1>

<p align="center">
  把 Agent 写的 HTML+SVG 编译成可编辑 PPTX 的本地工具链，<br>
  附带确定性质量门禁、数字白名单，以及一个基于交付反馈的本地设计规则库。
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-5.0.0-0F172A?style=flat-square" alt="Version 5.0.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests"><img src="https://img.shields.io/badge/tests-549%20cases-0F766E?style=flat-square" alt="549 test cases"></a>
</p>

<p align="center">
  <a href="#平台与验证边界">平台边界</a> ·
  <a href="#一条命令复现">一条命令复现</a> ·
  <a href="#编译管线">编译管线</a> ·
  <a href="#确定性门禁">门禁</a> ·
  <a href="#本地设计规则库">规则库</a> ·
  <a href="#示例">示例</a> ·
  <a href="#评测与已知局限">评测与局限</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#文档">文档</a>
</p>

---

MemoPPT 给 Hermes 和其他 Coding Agent 使用。宿主 Agent 负责理解需求、写页面、和用户确认；MemoPPT 在本机做下面这些事，自身不调用任何模型 API：

```text
HTML + SVG（宿主 Agent 编写，数字只写 data-fact 占位符）
  → Chromium（Playwright）渲染，读取 DOM 几何与样式
  → scene.json（中间表示）
  → DrawingML PPTX（原生文本框 / 形状 / 表格 / 图表 / 图片）
  → 门禁：deck_lint · fact_lock · package_guard · text_coverage · render · visual_diff · manifest
```

另外有一个**基于交付反馈的本地设计规则库**：不训练模型，靠 OOXML 解析、双轮试填与人工确认积累。你同意学习的版式和模块、确认过的字号调整，会以结构化规则存在本机 SQLite 里，下一份稿件可以召回。

## 平台与验证边界

| 能力 | Linux / macOS | Windows + 桌面版 PowerPoint + `pywin32` |
| --- | :---: | :---: |
| 离线 HTML 预览（`preview`） | ✓ | ✓ |
| PPTX 对象树解析、学习、跨稿组合（`inspect` / `learn` / `compose`） | ✓ | ✓ |
| `pytest` 单元测试套件（549 项用例，需 Playwright Chromium 与 PyMuPDF） | 待实测（无 Windows COM 硬依赖，但 `library_db.py` 字体候选不含 macOS 路径） | ✓（Windows 实测通过） |
| 生成 PPTX 文件 | ✓（未经视觉验收，见下） | ✓ |
| 正式视觉验收（构建门禁退出码 `0`） | ✗ | ✓ |

退出码按构建门禁与工作流阶段区分，不会把未验证的渲染结果报成通过：

| 退出码 | 适用阶段 | 含义 |
| :---: | --- | --- |
| `0` | 构建门禁 / 其他命令 | 构建门禁返回 `0` 表示全部门禁通过且 PowerPoint COM 视觉比对通过（`visual_verified = true`）；其他独立子命令（如 `inspect` / `prepare` / `insights`）成功也返回 `0` |
| `1` / `2` | 全部命令 | 门禁或校验失败 / 参数、状态或运行错误 |
| `3` | 构建门禁 | 仅 LibreOffice 可用或主渲染器失败降级：非视觉门禁通过，视觉比对按冒烟标准（SSIM 下限 `min(用户阈值, 0.70)`）执行，`visual_verified = false` |
| `4` | 构建门禁 | 显式 `--allow-render-skip` 且无可用渲染器（或渲染失败跳过）：非视觉门禁通过，未做视觉比对 |
| `5` | `resolve` / `build` | 缺少必需素材（未解析或未绑定必需图片槽位） |
| `6` | `plan` / `approve-plan` | 大纲阶段证据不足：`plan` 会写出逐页检索清单 `retrieval_queries.json`，`approve-plan` 遇到缺证也返回 `6`（不重写检索清单） |

## 一条命令复现

Linux、macOS、Windows 都能跑，不需要 PowerPoint：

```bash
git clone https://github.com/LameGz/MemoPPT.git && cd MemoPPT
python -m pip install ".[extract]"
python -m playwright install chromium
python samples/v42_demo/run.py --out demo    # --out 必须是一个尚不存在的目录
```

[`run.py`](samples/v42_demo/run.py) 会：

1. 用真实的入库检查扫描仓库自带的 9 份样稿（36 页），统计整页和局部模块各有多少页能通过试填；
2. 在隔离的 `demo/demo-library` 里，从 3 份来源学习整页与模块（其中一份硬件架构稿整页被判为 `complex_media` 拒绝，但右下角指标栏作为模块入库）；
3. 把两份不同来源的“指标栏”和“图注”规则组合进同一页，填入新数据和新图片，输出离线 `demo/MemoPPT.html` 和 `results.json`；
4. 断言个人库 `layouts.sqlite` 中未发现预设的四段样稿文本及源文件路径。

Windows 上装好 PowerPoint 和 `pywin32` 后加 `--native`，会继续走完 `build`（要求退出码 `0`）、模拟定稿把图注从 13 磅改为 15 磅、`feedback` 记录、`refine` 确认另存新版，并验证下一个项目召回的是 15 磅版本。

---

## 它做什么，不做什么

- **做**：HTML→PPTX 编译；出包前的确定性检查；在你明确同意后，把版式、局部模块、风格 DNA、可组合多面板块图谱（`memoppt.blueprint/2`）和定稿反馈记成本地规则；支持从参考截图或复杂旧 PPTX 提取多面板拓扑，在新主题上编译出全原生可编辑 PPTX。
- **不训练、不微调任何模型。** “学习”指的是解析 OOXML、在 Chromium 里用模拟文案试填、经你确认后写入 SQLite。
- **不存原文和原图。** 个人库只存坐标、字号、间距、颜色等结构信息和来源文件摘要。
- **不内置知识库。** 业务资料留在你现有的知识库（如 WeKnora 或 Hermes 自带文档库），整理成 `facts.json` 传入。
- **依赖宿主模型的能力。** 主路径让模型直接写高密度 HTML+SVG，指令遵循差的模型容易跑偏；这种情况可切换自带的保底模式 `--engine adaptive`。
- **不替代设计师。** 目标场景是日常汇报、商业计划书、技术分享、复盘这类需要“逻辑清楚、风格统一、交付后还能改”的稿件。

### 和其他工具的关系

MemoPPT 没有自己的界面和模型，需要一个宿主 Agent，选型时可以按终点来看：

- **Gamma、Claude Design 等在线服务**：生成和编辑都在服务端完成，开箱即用。MemoPPT 只在本机运行，需要自己准备 Agent 和 Python 环境，产物是本地 PPTX 文件。
- **Marp、Slidev**：以 Markdown 为源，适合源码即幻灯片、放进 Git 管理的技术演讲。MemoPPT 以 HTML+SVG 为源，面向交付后还要在 PowerPoint 里继续改的场景。

如果你的终点是一份要在 PowerPoint 里继续修改、数字需要追溯来源的文件，MemoPPT 的取舍可能合适；否则上面的工具通常更省事。

---

## 工作方式

<p align="center">
  <img src="docs/assets/architecture.png" alt="MemoPPT v4.4 整体架构：个人规则库、可控调度闭环与 HTML+SVG 确定性编译管线" width="100%">
</p>

> 新版个人规则库（`learn` / `refine` / `learn-image` / `feedback` / `insights --apply` / `restore`）写入前均需显式确认（`--confirmed` + 摘要核对）；旧归档入口 `mark-final` 属于独立的可选归档路径（不带 `--confirmed` 与摘要参数），详见 [`SKILL.md`](SKILL.md)。

入口是 `python tools/agent_harness.py` 或安装后的 `memoppt`（`memoppt capabilities` 输出结构化调用支持的动作及参数 Schema，未覆盖旧 `mark-final`，`restore` 的确认条件以 CLI 校验为准），旧入口 `tools/hermes_ppt.py` 继续兼容。

1. **先审论点，再做设计。** 标准流程先写“每页一个结论”的 `outline.json`，脚本检查页数预算、章节结构和证据绑定；证据不足返回退出码 `6`。接着出一份原生可编辑的线框 `draft.pptx`，审阅人改过可用 `plan-sync` 生成修改补丁（默认只写补丁，加 `--apply` 才回写 `outline.json`）；确认后写入 `plan_lock.json`，正式构建会核对页序、主张和事实编号（默认允许相似度 ≥ `0.75` 且在预算内的 HTML 主张改写、额外事实编号仅告警；传 `--strict-claim` 要求严格一致）。快速单可以直接 `prepare → resolve → build`。
2. **学习需要逐份授权。** 收到附件先完成用户交代的事，再逐份询问是否学习、学哪几页、学整页还是局部。未答复或范围含糊时不写库。
3. **素材登记、身份与完整性校验。** 唯一实体匹配自动绑定；多个候选时拼出 `#0..#N` 编号联系表让你选（`#0` 全部拒绝）。门禁会阻断未登记图片和声明为生成的真实实体图，未知许可仅告警；图片语义与真实使用授权由宿主与用户确认。选图反馈只调整排序，不会提升实体信任等级。
4. **页面级数字白名单。** 页面写占位符，脚本注入并在门禁阶段校验（含图表值、图示可提取文字与默认开启的演讲者备注，边界见[门禁](#确定性门禁)）。
5. **定稿复盘。** 对照交付稿和终稿，按模块记录保留、调整、替换；可复用的调整经确认后另存新版本，旧版本保留。

---

## 编译管线

HTML 先在 Chromium 里按 1280×720 渲染，`html_to_scene.py` 读取每个元素的实际位置和计算样式，写成 `scene.json`；`scene_to_pptx.py` 再把它编译成 DrawingML。默认的 Track B2 是混合可编辑模式：

| HTML 里的内容 | PPTX 里的结果 |
| --- | --- |
| 文字、卡片内文字 | 原生文本框或形状 `txBody`；多段文字卡片输出为 `p:grpSp` 组合 |
| 卡片、边框、`box-shadow` | 原生形状，阴影映射为 `a:outerShdw` |
| `<table>` | 原生 `a:tbl` |
| 图表 JSON（柱 / 条 / 折线 / 饼 / 面积 / 环形） | 原生图表，数值写入 `c:numCache` 并由覆盖率门禁核对 |
| `<img>` | `p:pic`，发生裁切时写入 `srcRect` 非破坏裁切，可直接替换 |
| `data-ppt="diagram"` 的 SVG（连线、图标、装饰） | 在透明画布上单独截取，以 PNG 嵌入 |
| 背景渐变与纹理 | JPEG 写入 `p:bg`（使用公司母版时默认保留母版原背景），不占前景对象 |
| `backdrop-filter` 玻璃卡 | 局部 PNG 面板与原生文字组合 |

关于“可编辑”的准确说法：**原生文字覆盖率 100%（`native_char_ratio = 1.0`），主视觉、引导线与部分复杂图示以 PNG 图片嵌入。** `native_char_ratio` 是 HTML 可见文字在 PPTX 原生文本中的字符匹配比例；写在 SVG 图示里的文字不计入这个比例，而是单独记为 `rasterized_diagram_chars` 并报告 `effective_editable_char_ratio`。所以[混合画图法](docs/hybrid-diagram-recipes.md)要求 SVG 只画无字的线和形，文字一律写在 HTML 里。代价是改连线走向需要回到 HTML 重新编译。

---

## 确定性门禁

`tools/ppt_gate.py` 按固定顺序执行，任何一步失败都不会替换目标文件，结果汇总到 `audit/gate.json`：

| 顺序 | 门禁 | 检查内容 |
| :---: | --- | --- |
| 1 | `html_to_scene` | 读取 DOM 几何与样式；图表 JSON 或图片解析失败会记错并在后续阻止编译（仍继续执行来源校验与 `deck_lint` 以便一次暴露问题） |
| 2 | `asset_provenance` | 校验素材登记、身份及完整性（阻断未登记图片和声明为生成的真实实体图，未知许可仅告警；真实使用授权由宿主确认） |
| 3 | `deck_lint` | 文本框重叠（超过较小框面积 8%）、卡片重叠、越界、禁用两端对齐；可选数字白名单、禁用词、布局契约（独立运行 `deck_lint.py` 时还可显式传入字体白名单，`ppt_gate.py` 默认未传）。按角色的最小字号只告警 |
| 4 | `scene_to_pptx` | 编译；手工改过的 PPTX 默认拒绝覆盖 |
| 5 | `package_guard` | ZIP、XML、rels、Content_Types、重复 ID、媒体体积 |
| 6 | `text_coverage` | 文字多重集匹配、图表数值、演讲者备注 |
| 7 | `render_pptx` | PowerPoint COM → LibreOffice 冒烟 → 显式跳过 |
| 8 | `visual_diff` | 转换保真度比对（见下） |
| 9 | `export_manifest` | SHA-256 清单 |

### SSIM 测的是什么

**HTML 参考图 vs PPTX 渲染图的转换保真度（8×8 分块近似 SSIM，默认门禁 `0.88`）。**

- 比较对象是同一页的 Chromium 截图和 PowerPoint 导出图。它回答“编译有没有走样”，不衡量与任何外部参考截图的相似度，也不评价设计好坏。
- 算法在亮度通道上按 8×8 不重叠分块计算、再取平均，没有用高斯滑窗，数值不能和论文里的标准 SSIM 直接对比。
- 阈值可用 `ppt_gate.py --min-global-ssim` 调整。另有逐文本框 SSIM，低于 `0.72` 只告警不阻断；例如下文多体裁样例的整页值约 `0.90`，逐文本框最低值约 `0.32`–`0.40`（`0.3260 / 0.3192 / 0.4030`）。

### `fact_lock` 能拦什么、不能拦什么

流程：`facts.json` 定义事实 → 页面写 `<span data-fact="F12"></span>` → `html_fact_inject.py` 注入数值，并按页面生成 `fact_lock.json`（`numbers_by_source`）→ `deck_lint` 从文本框、表格单元格、图表数值、图示可提取文字与默认开启的演讲者备注中提取数字，与**本页**允许的数字集合比对。它是一个**页面级数字白名单**。

能拦住的：

- 页面上出现、但本页事实里没有的数字；
- 伪造的区间端点，如事实只有 `0.4-2um` 时页面写成 `0.4-9um` 或 `999um`；合法区间 `0.4-2um`、`10%-20%` 不误报（v4.3.1 修复）；
- 负号和百分号会参与比较，`-12` 和 `12`、`12` 和 `12%` 是不同的数。

已知边界：

- 只检查“这个数在不在本页白名单”，不检查数字和槽位的语义绑定。把 `48` 写进本该写 `14` 的位置不会被发现。
- 单位不参与比较，`48 GB` 和 `48 TB` 解析出同一个 `48`；紧贴数字的 ASCII 单位也只识别预设子集，例如 `3kg`、`999USD`、`8K` 当前不会提取出数字 token；正号不保留（`+12` 归一化为 `12`，`+2025` 会被跳过）。
- 默认跳过 `2000`–`2099` 的四位年份（无负号、无百分号、无千分位时）。版本号（`v1.2`）、`GPT-4` 式型号和“第 3 页”式页码也会先剔除。
- `deck_lint` 默认豁免 `footer` 角色；构建流程自动生成的 `fact_lock.json` 还额外豁免 `eyebrow` 和 `label`。
- 手写的旧格式锁文件如果没有 `numbers_by_source`，会退化为整份稿件共用一个白名单。
- 图片里的数字不在检查范围内。

---

## 本地设计规则库

个人库路径按 `--library`、`MEMOPPT_HOME/layouts.sqlite`、`HERMES_HOME/memoppt/layouts.sqlite` 的顺序选择；都没配置时不写入，只完成本次制稿。

积累方式全部是确定性的：

| 步骤 | 命令 | 做什么 |
| --- | --- | --- |
| 解析 | `inspect --designs` | 只读。读 PPTX 对象树：组合坐标、段落、逐段字形、样式继承来源，识别指标组、图注与来源、并列说明、结论条，并给出文件摘要 |
| 确认 + 试填 | `learn --confirmed --sha256 <摘要>` | 不带 `--confirmed` 直接拒绝执行。用户本轮明确同意、摘要一致后，整页或模块先用极短、极长两组模拟文案在 Chromium 里试填，通过才写库；未通过的按页报告原因（如 `complex_media`）。`--scope layouts / modules / both` 限定范围 |
| 召回 | `prepare` / `fill` / `compose` | 新稿按体裁和材料容量召回，整页换填或把多份来源的模块组合进同一页 |
| 反馈 | `feedback` | 对照交付稿和终稿，按模块记录保留 / 调整 / 替换 |
| 精修 | `refine` | 预览可复用的字号或间距变化，确认后另存新版本，原版保留 |
| 风格抽取 | `learn-style` / `styles` | 两阶段确认：先只读预览从旧 PPTX（含复杂被拒页）抽取的无原文 `memoppt.style-dna/1`（配色、字号阶梯、母版装饰与 5 种面板语言，含无卡片 `flat` / 细线 `divider`），经 `--confirmed --sha256` 后存入隔离的 `pptx_style_dna` 表；新稿可用 `compose --style-id` 透传 |
| 块图谱 | `inspect-blocks` / `learn-blocks` | 针对复杂多面板旧 PPTX：先用 `inspect-blocks` 只读抽取无原文/无原图的 `memoppt.blueprint/2`（实测对象聚类与有向箭头）；`learn-blocks` 跑完 3 组跨主题试填与 `topology_lint(strict=True)` 后经 `--confirmed --sha256` 以 `origin="ooxml_measured"` 存入隔离表，不污染 `personal_layouts` |
| 配方包 | `recipe` | 只读：把已确认的发图原型（v1 / v2 Block-Graph）与/或旧稿风格 DNA 编译成 `memoppt.design-recipe/1`（实测色板、1280×720 像素空间预算、按学到的密度动态参数化的防呆规则与自检阈值，可选 `--with-scaffold`） |
| 聚合 | `insights` | 只读汇总跨稿稳定偏好：同一份交付改多少次都只算 1 票；至少 3 份有效修改交付支持同一目标值簇、占全部已修改交付 ≥ 80%（未改动交付不计入分母）且无反向调整时才建议精修；`--apply` 时须核对 `proposal_sha256` 并确认 |

停用的版式和规则可以 `--restore --confirmed` 恢复。复盘后可运行独立脚本 `python tools/judgment_store.py sync-memory --store <账本路径>` 生成一条不超过 300 字的偏好指针，交给宿主自己的记忆工具保存。

---

## 示例

### A. 跨稿局部模块组合（可一键复现）

上面的 [`samples/v42_demo/run.py`](samples/v42_demo/run.py) 加 `--native` 时生成的第二页，Windows PowerPoint COM 渲染。顶部三列指标的排法来自一份硬件架构样稿（整页过于复杂被拒，只学走了指标栏），左下图注的排法来自脚本构造的另一份参考稿；指标里的 `36 / 9 / 21` 是本次运行对随包样稿的统计结果。脚本断言两组模块来自两个不同的源文件摘要。

![PowerPoint 渲染：顶部指标栏规则与左下图注规则分别来自两份不同参考稿](samples/v42_demo/composed.png)

不加 `--native` 时生成的是同一内容的离线 HTML。

### B. 复杂信息图重构与跨主题手工编排（v4.3 混合画图法示例）

这个案例展示编译器和门禁能承载多复杂的页面，**它不是 `apply-archetype` 生成的，也不是从 PNG 自动学出来的。** 制作方式：Agent 参照原图的版式和配色手写 HTML+SVG，中心 3D 主视觉是另外生成的无字图片，所有文字写在 HTML 里，再经 MemoPPT 编译、门禁和 PowerPoint COM 渲染。

| 参照的原图（外部 `831×613` PNG，无对象树，生图文字有错字） | 换主题后的 PowerPoint 渲染 |
| :---: | :---: |
| ![外部参考信息图《算力的精度》](docs/assets/transfer_01_source.png) | ![《大模型推理的 KV Cache 显存墙》PowerPoint 渲染](docs/assets/transfer_03_output.png) |

可下载：[`kv_cache_transfer_native.pptx`](samples/v43_transfer_demo/kv_cache_transfer_native.pptx)

- 作者历史实测记录：`renderer = powerpoint_com`，`visual_verified = true`，转换保真度 SSIM `0.8780`，当时显式传了 `--min-global-ssim 0.85`（**低于默认门禁 `0.88`，按默认设置这一页不会通过**）。注意仓库目前只随包提供了 `kv_cache_transfer_native.pptx`，未附带该次运行的 `gate.json` / `visual_diff.json`，因此上述 SSIM 与 COM 验收读数暂不可直接从仓库产物独立复核。
- 原生文字覆盖率 100%（`native_char_ratio = 1.0`）。实际拆包核对为 54 个对象：27 个文本框、21 个形状、6 张图片。6 张图片分别是 3D 主视觉、全画布引导线层、右上角趋势柱、Prefill/Decode 图标行、天平图标和底部箭头条带，其中趋势柱是 SVG 截图，不是原生图表。
- 左侧 H100 显存条（8K：18 GB，128K：124 GB）和右侧三框（8K / 32K / 128K：14 / 48 / 192 GB）均为独立示意值，未提供统一计算条件，不来自同一张基准表。用于正式分享时请换成你自己的实测或引用。

### C. v5.0 可组合多面板块图谱（`memoppt.blueprint/2`）与三套异构风格泛化实测

v4.4 / v4.5 的发图学版式把复杂参考图压缩进 4 个固定宽屏原型；**v5.0 正式升级为统一无原文/无原图的可组合多面板块图谱 `memoppt.blueprint/2`**（参考截图与复杂旧 PPTX 共享同一份结构 IR，向下完全兼容 v4.4/v4.5）：

1. **任意多面板组合，不再被 4 套模板压扁**：由 7 类正交原语（`text` / `stat` / `chart` / `flow` / `table` / `media` 含本体叠标 / `icon`）+ `group` 组合器 + 白名单无字 `free_svg` + 正交外框（`none` / `hairline` / `tint` / `solid` / `bubble` 四向尾标 / `chevron`）+ 标题饰件（`text` / `pill` / `tab` / `rule`）+ 底纹（`dot` / `grid` / `circuit`）+ 合法跨边叠放（`overlay_of` + `straddle`）+ 有向连线（`relations`）自由拼装。
2. **双门禁验证（`deck_lint` + `topology_lint`）**：`learn-image` 与 `learn-blocks` 在写入前，除了跑短文案 / 长压测 / 跨领域 3 组 Chromium 试填与 `deck_lint`，还会运行 `topology_lint(strict=True)` 量化核对必选块覆盖、类型、有向连接与风格向量偏差（`structural_score`），避免“学着学着退回四张卡片”。
3. **复杂旧稿同步打通**：`inspect-blocks` / `learn-blocks` 可直接从复杂多面板旧 PPTX 聚类提取 `memoppt.blueprint/2`（例如 `kv_cache_transfer_native.pptx` 抽出 24 块、`html_primary_3slides_b2.pptx` 3 页分别抽出 8 / 13 / 16 块），经 3 组试填与确认后以 `origin="ooxml_measured"` 隔离入库。

下图展示参照静态信息图《算力的精度》提取 18 块 `memoppt.blueprint/2` 块图谱后，换新主题《大模型推理 KV Cache》经 `block_compiler.py` 编译、配透明无字 3D 主视觉并由 **Windows 桌面 PowerPoint COM 实机导出**的对照（退出码 `0`、`visual_verified = true`、整页 SSIM `0.9348`、**652 字 100% 原生可编辑**、`native_char_ratio = 1.0`、`rasterized_diagram_chars = 0`、`topology_score = 1.0`；图中数值为演示样例）：

![参考静态信息图 vs MemoPPT v5.0 真机 PowerPoint 导出（18 块 · 652 字全可编辑）](docs/assets/v50_reference_vs_transfer.png)

为验证 `memoppt.blueprint/2` 并非针对信息图过拟合，下图展示同一编译器在 **3 套完全不同视觉风格** 上的真机 PowerPoint COM 实测结果（三页均退出码 `0`、`visual_verified = true`、`native_char_ratio = 1.0`、`topology_score = 1.0`、0 条拓扑告警）：

- **① 18 块高密信息图**：电路底纹 + 对话气泡 + 透明 3D 主图叠标 + 趋势柱图公式浮窗 + 双栏 VS 流程 + 底部三卡与箭头带（`SSIM = 0.9348`，652 字）；
- **② 稀疏咨询复盘页（无主图）**：暖白无纹理底 + 原生可编辑表格 + 渐变趋势柱图 + 无框要点与结论条（`SSIM = 0.9608`，351 字）；
- **③ 深色技术路线板**：深蓝网格底纹 + 四指标 KPI 缎带 + 四步横向路线流程 + 双矢量图标卡（`SSIM = 0.9589`，263 字）。

![MemoPPT v5.0 三套异构风格真机 PowerPoint COM 泛化实测](docs/assets/v50_three_styles_triptych.png)

> 仍需如实说明边界：`memoppt.blueprint/2` 依赖宿主的多模态视觉能力从网格参考图整理区块坐标与类型（MemoPPT 本身不调用 VLM API）；对复杂旧 PPTX 则是本机确定性 OOXML 几何聚类，不依赖模型。v4.5 的 `learn-style` 风格 DNA 与 `recipe` 设计配方包继续保留并协同工作。

<details>
<summary>历史演进对照：v4.5 Editorial 2.0 单页原型与旧稿风格 DNA 实测</summary>

下图为 v4.5 `apply-archetype --profile editorial`（`memoppt.blueprint/1`）编译的 KV Cache 成品（`SSIM = 0.9286`，`boxed_count = 4`）以及同一份业务数据套用 3 种旧稿风格 DNA 的真机渲染：

![v4.5 Editorial 2.0 自动编译的 KV Cache 成品（PowerPoint 实机渲染）](docs/assets/v45_editorial_result.png)

![同一份业务数据套用 3 种风格 DNA（PowerPoint 实机渲染）](docs/assets/v45_style_dna_triptych.png)

</details>

### D. 先审论点再做设计：同一页的策划稿与成品

[`run_v40_plan_demo.py`](samples/v40_plan_demo/run_v40_plan_demo.py) 默认生成线框策划稿后停止；为该随包样例显式传入 `--by waived` 时会继续走完 `approve-plan → resolve → build`，7 页，PowerPoint COM 渲染：

| 策划稿（审结论、证据与配图占位） | 成品（确认后同一页的正式设计） |
| :---: | :---: |
| ![线框策划稿](samples/v40_plan_demo/draft.png)<br>7 页转换保真度 SSIM 平均 `0.9855` | ![正式设计](samples/v40_plan_demo/final.png)<br>7 页转换保真度 SSIM 平均 `0.9820` |

### E. 多体裁成品

同一条 HTML+SVG → PPTX 管线输出，PowerPoint COM 渲染，可下载 [`html_primary_3slides_b2.pptx`](samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)（3 页，599.0 KB，`native_char_ratio = 1.0`，`rasterized_diagram_chars = 0`）：

| 经营复盘（KPI 缎带 + 原生明细表 + 决议栏） |
| --- |
| ![经营复盘](samples/v35_showcase/html_primary/slide_01_powerpoint.png)<br>转换保真度 SSIM `0.8968` |

| 科技 BP（HTML 节点 + 无字 SVG 连线 + 模拟硬件示意图） |
| --- |
| ![科技 BP 混合架构图](samples/v35_showcase/html_primary/slide_02_powerpoint.png)<br>转换保真度 SSIM `0.9046`（右下角硬件卡由脚本用 HTML+SVG 渲染为模拟硬件示意图） |

| 咨询战略与执行（原生柱状图 + 结论锚点 + 清单） |
| --- |
| ![咨询战略与执行页](samples/v35_showcase/html_primary/slide_03_powerpoint.png)<br>转换保真度 SSIM `0.9116` |

多张候选图拿不准时生成的编号选图联系表：

![中文选图联系表示例](samples/v35_showcase/v35_contact_sheet_demo.png)

<details>
<summary>更多样例：3 套企业母版、6 种体裁压测、脚本计算坐标的工程图</summary>

- **3 套企业 `.pptx` 母版**（[`corp_slate_light.pptx`](samples/v35_showcase/templates/corp_slate_light.pptx) / [`corp_midnight_dark.pptx`](samples/v35_showcase/templates/corp_midnight_dark.pptx) / [`corp_warm_consulting.pptx`](samples/v35_showcase/templates/corp_warm_consulting.pptx)）：
  ![3 套企业母版示范](samples/v35_showcase/v35_templates_gallery.png)
- **6 种体裁压测**（科研 / BP / 汇报 / 宣传 / 商业 / 技术 · [`genres_6_track_b2.pptx`](samples/genres_suite/genres_6_track_b2.pptx)）：
  ![6 种体裁压测](samples/genres_suite/genres_6_gallery.png)
- **工程图示**（坐标由脚本从数据计算，不让模型手写 · [`complex_showcase_b2.pptx`](samples/showcase_svg/complex_showcase_b2.pptx)）：

| 芯片拓扑与吞吐图 | 竞争象限气泡与六维雷达图 |
| :---: | :---: |
| ![SoC 架构图](samples/showcase_svg/build_b2/ref/ref_01.png) | ![象限与雷达图](samples/showcase_svg/build_b2/ref/ref_02.png) |

</details>

---

## 评测与已知局限

### 1. 仓库内的脱敏对比报告（v4.3.1）

> [docs/evaluations/self-learning-v4.3.1/README.md](docs/evaluations/self-learning-v4.3.1/README.md) · [PDF](docs/evaluations/self-learning-v4.3.1/report.pdf) · [摘要图](docs/evaluations/self-learning-v4.3.1/summary.png)

同一份书市简报，A 版直接设计，B 版先学一份旧稿再复用指定版式，随后在新项目里检查确认过的字号能否沿用。结论有好有坏：

- 指定的 8 页版式全部复用；拆到模块时只提取出 1 组可独立调用的左右对照栏。
- A 版的原生图表随数据更新；B 版只改右侧数字时，左侧图片里的旧值不会跟着变。
- 只预览不确认时，新稿栏标题仍是 19 磅；测试脚本模拟确认后变为 22 磅，正文保持 16 磅。

单组样本，文案与数字均为合成样例，未测试自动选版和照片识别。

![直接设计、学习版式后复用与跨项目字号反馈的对比结果](docs/evaluations/self-learning-v4.3.1/summary.png)

### 2. 30 份外部 PPTX 抽样（内部历史测量，语料与逐页回执未随仓库分发）

语料来自 12 个公开 GitHub 仓库（如 Apache POI、Microsoft MarkItDown、Docling、Pandoc）的 30 份 PPTX，共 770 页，抽样 317 页、4,859 个原生对象。以下为内部历史测量汇总，原始语料与逐页回执不在本仓库内：

| 指标 | v4.2.1 | v4.3 |
| --- | ---: | ---: |
| 解析崩溃 | 0 | 0 |
| 因 4:3 等画幅被拒的页数 | 98 | 0（改为等比适配，并标记 `requires_visual_review`） |
| 整页通过双轮试填 | 36 | 50 |
| 局部模块通过 | 12 | 16（16 / 16 试填通过） |
| 合并去重后可安全复用 | 46（14.5%） | 62（19.6%） |

约 80% 的页面被主动拒绝，主要是复杂几何、媒体和装饰较多的页。这是**有意的精确率优先取舍，同时也是当前的已知局限**：MemoPPT 宁可不学，也不把复杂页硬套成会溢出或错位的模板。

### 3. 5 轮闭环模拟（内部历史测量，脚本模拟反馈，非真实用户 A/B 测试）

每轮完整走 `prepare → compose → build → 脚本模拟改字号 / 删模块 / 选图 → feedback → refine`（原始 5 轮逐轮日志未随仓库分发）：

- 字号绝对误差第 1 轮 `10.0 pt`，第 2 轮起 `0.0 pt`；模拟的手工修改从 5 处降到 0 处，模块原样采用率从 0% 到 100% 并保持到第 5 轮。
- 统一分层上下文（`e:<entity>` > `q:<query>` > `g:<genre>` > `*`）后，被反复选中的图片在第 2 轮跨项目排到第 1 位（v4.2.1 停在第 2 位）；显式拒绝不会被低层正分翻转。

这验证的是“反馈被正确记录并在下一轮生效”这条数据通路，不能说明真实用户的修改模式会同样收敛。

### 4. 转换保真度与门禁回归

- 上文 D、E 两组样例（含随包指标 JSON）与 v4.4 的 12 页原型（内部历史测量）均为 PowerPoint COM 渲染，SSIM 口径同上。
- `0.75×` 小画幅公司母版字号反推逻辑有单元测试覆盖（`tests/test_v421_audit_fixes.py`），反推误差 `0.0 pt`。
- 6 项抗污染回归：伪造区间数字、拖拽图片改间距、拆分 run、删除装饰线、选图信任提升等场景均由 `pytest` 用例覆盖。
- Windows 默认 GBK 终端（未设 `PYTHONUTF8`）实测 `pytest` 全量 `437 passed`；Linux / macOS 全量结果待实测验证。

<details>
<summary>评测汇总图（内部历史测量汇总）</summary>

![外部 PPTX 抽样覆盖率与 5 轮模拟反馈](docs/assets/eval_learning.png)

![HTML→PPTX 转换保真度、原生文字覆盖率与门禁检查](docs/assets/eval_making.png)

</details>

### 已知局限

- **外稿整页模板换填复用率不高**：外部真实稿件只有约 19.6% 的页能通过严格整页/局部模块换填，复杂页会被原 `learn` 拒绝（但现在可通过 `learn-style` 抽取风格 DNA，或通过 v5.0 `learn-blocks` 抽取可组合 `memoppt.blueprint/2` 块图谱）。
- **发图学版式依赖宿主识图整理块图谱**：虽然 v5.0 的 `memoppt.blueprint/2` 已取消 4 套固定原型限制、支持最多 24 个异构区块自由组合并用 `topology_lint` 量化校验拓扑保真，但参考截图的区块坐标与角色标注仍依赖多模态宿主完成，且不会与参考原图做像素相似度打分（`reference_fidelity = false`）。
- **图片部分不可原生编辑**：SVG 图示、引导线和主视觉是 PNG，改它们要回到 HTML 重新编译；图片里的数字不会随数据更新。
- **`fact_lock` 不懂语义**：不校验数字放没放对位置、单位对不对，见[上文边界](#fact_lock-能拦什么不能拦什么)。
- **SSIM 只测转换**：它是分块近似值，用来发现编译走样，不能当作设计质量或参考还原度的指标。
- **正式验收绑定 Windows + 桌面版 PowerPoint**：Linux / macOS 上构建门禁只能拿到退出码 `3`（LibreOffice 冒烟）或 `4`（显式跳过渲染），且无可用渲染器又未加 `--allow-render-skip` 时会失败。
- **依赖宿主模型**：HTML 页面的质量取决于宿主模型；弱模型建议用 `--engine adaptive`。

---

## 本地文件结构

```text
workspace/
├── facts.json                # 从现有知识库整理出的事实清单（页面数字的唯一来源）
├── entities.json             # 产品 / 型号白名单（防止贴错型号或竞品图）
├── work/<project>/
│   ├── outline.json          # 结论大纲（可由 plan-sync 生成补丁，加 --apply 回写）
│   ├── plan_lock.json        # 审阅人确认后的大纲锁
│   └── draft.pptx            # 线框策划稿
└── lib/
    ├── layouts.sqlite        # 个人规则库：整页版式、局部模块规则、交付反馈，以及隔离的 image_* 表（不含原文与原图）
    ├── library.sqlite        # 可选：图片与历史稿归档索引（分层反馈排序）
    ├── templates/            # 另行授权保留的 HTML 参数化模板
    ├── style_profiles/       # 从参考 PPTX / PDF 测量的配色与排版档案
    ├── judgments.jsonl       # 偏好记录（设计规则与篇章规则分开管理）
    └── events.jsonl          # 确认、选图、批准大纲、定稿复盘流水（部分归档索引与反馈事件可重放）
```

---

## 快速开始

需要 Python 3.10+ 和 Playwright Chromium。

<details open>
<summary><strong>Linux / macOS：离线路径</strong></summary>

```bash
python -m pip install ".[extract,render,dev]"
python -m playwright install chromium
python -m pytest -q                                  # 437 项用例（Windows 实测全通过，Linux/macOS 待实测）
python samples/v42_demo/run.py --out demo            # 自包含演练：离线 HTML + 结果 JSON

# 1) 配置本机个人库路径（必须为绝对路径，或在命令中显式传 --library）
export MEMOPPT_HOME="$PWD/memoppt_home"

# 2) 审阅外部参考稿（只读），用户明确同意后再带摘要学习指定模块
memoppt inspect reference.pptx --pages 2,4 --designs
FILE_SHA="<填上一步 inspect 输出的 source_sha256>"
memoppt learn reference.pptx --pages 2 --scope modules --genre executive_report --sha256 "$FILE_SHA" --confirmed

# 3A) 路径 A：手写大纲与 HTML 后编译 PPTX（需先由宿主/作者在 work/q3 下写好 outline.json、payload.json 与 html/*.html）
memoppt prepare --project work/q3 --genre executive_report --facts facts.json
memoppt plan --project work/q3 --outline work/q3/outline.json --facts facts.json
memoppt draft --project work/q3 --payload work/q3/payload.json --facts facts.json -o work/q3/draft.pptx --allow-render-skip
memoppt approve-plan --project work/q3 --outline work/q3/outline.json --facts facts.json --by user
memoppt resolve --project work/q3 --payload work/q3/payload.json
memoppt build --engine html --project work/q3 --html-dir work/q3/html --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.pptx --allow-render-skip
# 注：无 PowerPoint COM 时成功会返回退出码 3（LibreOffice 冒烟）或 4（跳过渲染）；不加 --allow-render-skip 且无可用渲染器时会失败。

# 3B) 路径 B：离线 HTML 交付（需先通过 fill 或 compose 逐页生成带回执的页面，再用 preview 汇总；完整端到端脚本见 samples/v42_demo/run.py）
memoppt preview --project work/q3 --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.html
```

</details>

<details>
<summary><strong>Hermes：作为技能安装</strong></summary>

把仓库交给 Hermes，发送：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md 和 docs/portable-learning.md，安装 requirements.txt 依赖和 playwright chromium。Windows 上需要使用 PowerPoint 做真机验收时，同步安装 pywin32。
2. 用 status 核对当前用户的版式库。每次我发送 PPT 都先帮我办事，再逐份问要不要学。只在我明确同意后学习指定页，不收原文和原图。
3. 新稿先查个人版式库，用当次材料做策划稿。确认后再换填出稿。图库、知识库、终稿反馈、跨稿 insights 和长期记忆分别征求我的意见。
```

其他 Coding Agent 让它读 [`SKILL.md`](SKILL.md) 即可，结构化调用支持的动作与参数 Schema 见 `memoppt capabilities`。

</details>

<details>
<summary><strong>Windows + 桌面版 PowerPoint：正式验收（PowerShell）</strong></summary>

```powershell
python -m pip install ".[extract,render,dev]"        # render 包含 pywin32 与 PyMuPDF
python -m playwright install chromium
python samples/v42_demo/run.py --out demo_native --native   # 要求退出码 0

# 配置绝对路径个人库（供 feedback / insights 使用）
$env:MEMOPPT_HOME = (Resolve-Path ".").Path + "\memoppt_home"

# 正式构建（前提：已准备好 work/q3/html、payload.resolved.json 与 facts.json）
memoppt build --engine html --project work/q3 --html-dir work/q3/html --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.pptx

# 定稿复盘（带 --confirmed 会写入个人库；仅对带可验证 fill/compose 来源回执的页面记录变更，否则记录数可能为 0）
$FINAL_SHA = "<填终稿 out/q3_final.pptx 的 SHA-256>"
memoppt feedback --generated out/q3.pptx --final out/q3_final.pptx --slot-map work/q3/slot_map.json --sha256 "$FINAL_SHA" --confirmed

# 跨稿偏好聚合（只读预览；确认后再加 --apply "<提案ID>" --sha256 "<摘要>" --confirmed 写入）
memoppt insights --genre executive_report
```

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
| [`CHANGELOG.md`](CHANGELOG.md) | 版本记录 |

## 友情链接与致谢

- **友情链接**：[LINUX DO](https://linux.do/) — 新的理想型社区，真诚、友善、团结、专业。
- **架构灵感**：[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（策略与执行分离、通过中间视觉语言编译原生 PPTX 的工程思路），以及 [LINUX DO 社区 PPT Agent 实战分享](https://linux.do/t/topic/1782304/34)（策划与设计分治、卡片式排版实践）。
- **部分校验参考**：[forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](THIRD_PARTY.md)。
- 本项目基于 [MIT License](LICENSE) 开源。
