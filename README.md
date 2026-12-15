<p align="center">
  <img src="docs/assets/banner.png" alt="MemoPPT：跑在 Hermes 与 Coding Agent 上的自学习原生 PPT 套件" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-4.4.0-0F172A?style=flat-square" alt="Version 4.4.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests"><img src="https://img.shields.io/badge/tests-377%2B%20pytest-0F766E?style=flat-square" alt="pytest"></a>
</p>

<p align="center">
  <b>MemoPPT 让 Hermes 和其他 Coding Agent 攒出你自己的 PPT 设计资产库。</b><br>
  通用 PPT 工具每次都从零开始画；MemoPPT 先征求你同意，把好稿拆成整页模板、局部模块规则、风格色阶与真图偏好沉淀在本机。<br>
  下次换一个完全不同的主题，直接复用这套设计基因，交付离线 HTML 或 100% 原生可编辑 PPTX。
</p>

<p align="center">
  <a href="#跨主题学习与迁移实录">跨主题迁移</a> ·
  <a href="#为什么做它">为什么做它</a> ·
  <a href="#量化评测">量化评测</a> ·
  <a href="#它是怎么工作的">工作方式</a> ·
  <a href="#实测效果">实测效果</a> ·
  <a href="#攒下来的东西长什么样">本地家底</a> ·
  <a href="#跑起来">跑起来</a> ·
  <a href="#文档">文档</a>
</p>

<br>

## 跨主题学习与迁移实录

很多人问：直接交给 Claude Design 或通用 AI PPT 工具不也能出图吗？能，但一次性出完就忘，别人发来的好稿和你自己反复改满意的终稿，**没有一页能沉淀成你自己的可复用资产**。

下面用一组完整实测展示 MemoPPT 怎么把一份外部参考稿“拆成量化资产”，再迁移到一个**完全不同的硬核主题**上，跑出 **100% 原生可编辑的 PowerPoint 成品**：

### 图 1 · 原图（外部参考信息图：《算力的精度》）

> 这是一张常见的静态 AI 一图流参考图（`831×613` PNG）：视觉语法很强（居中 3D 分层硬件焦点 + 四周辐射阐释 + 折线引导箭线 + 双色条 + 趋势柱图 + 三框指标 + 底部三卡与天平结论带），但它没有原生对象树，放大还能看到生图错字，打开根本改不了字、换不了数。

<p align="center">
  <img src="docs/assets/transfer_01_source.png" alt="图 1：外部参考信息图原图《算力的精度》" width="92%">
</p>

### 图 2 · 自学习引擎如何量化提取「真实可复用信息」

> MemoPPT 不靠往提示词里写“请模仿这张图”，而是先将视觉语法落成原生 PPTX 对象树，再由确定性自学习引擎量出 **4 组可验证、可复用的设计基因**（零原文泄露）：

<p align="center">
  <img src="docs/assets/transfer_02_learning.png" alt="图 2：MemoPPT 自学习引擎量化拆解原理与实测数值" width="100%">
</p>

- **色彩与阶梯令牌（`style_profile`）**：画布 `#F4F8FB`（`35.6%`）、品牌深蓝 `#143A78`（`11.1%`）、白底卡片 `#FFFFFF`（`10.4%`），以及中心 4 阶递进色带 `#16489A → #18B7BE → #F58220 → #E24A3B`。
- **6 区空间骨架与因果流（`1280×720`）**：顶栏 `13%` / 中心无字 3D 主视觉 `27%` / 左栏 `22%` / 右栏 `23%` / 底栏 `15%`，配 `5` 条折线引导箭线。
- **局部规则自动入库 + 双轮试填（`design_patterns`）**：解析 `54` 个原生对象与 `41` 条关系（0 崩溃）；整页门禁诚实返回 `SKIP: complex_media`（拒绝硬套复杂页），同时自动抽取右侧三框指标规则 **`pat_d4784e35…`**（`count=3, value_pt=15.75, label_pt=8.25, gap=2.3, gutter=2.57`），经极长/极短文案**两轮试填 `2/2 PASS`** 后入库。
- **跨主题迁移契约**：锁死色阶、6 区坐标、折线拓扑、“无字 3D 主视觉 + 100% 原生文字”分工与 `facts.json` 数字白名单；仅替换新主题文案、新数据与新无字中心主视觉。

### 图 3 · 同风格迁移至新主题（《大模型推理的 KV Cache 显存墙》）

> 沿用图 2 沉淀的设计基因，只换成全新主题、全新 `facts.json` 与全新无字 3D 显存堆叠主视觉，全程走 MemoPPT 管线并由本机桌面版 **Microsoft PowerPoint COM 真机渲染**（可直接下载打开修改：[`kv_cache_transfer_native.pptx`](samples/v43_transfer_demo/kv_cache_transfer_native.pptx)）：

<p align="center">
  <img src="docs/assets/transfer_03_output.png" alt="图 3：跨主题同风格真机出图《大模型推理的 KV Cache 显存墙》（PowerPoint COM 渲染）" width="100%">
</p>

- **真机实测通过**：`renderer = powerpoint_com`、`visual_verified = true`、全局 **SSIM = `0.8780`**；首轮标题折行压到副标题时被 `deck_lint` 即时拦停，调整后 `fact_lock` + `asset_provenance` + `deck_lint` 一次性全绿。
- **100% 原生可编辑**：`native_char_ratio = 1.0`（全页 54 个对象、0 个 AI 错字、字/框/标签全可拖改）。
- **跨主题规则指纹验证**：将图 3 导出的 `.pptx` 反喂 `inspect_source`，右侧三框指标（`14 / 48 / 192 GB`）抽出的模块指纹仍是 **`pat_d4784e35…`**——与图 1 重构稿**逐位一致**，证明学到的几何规则已经真正跨主题复现。

---

## 为什么做它

市面上的通用 AI PPT 工具大多有两个毛病：

1. **一上来就闷头画全套精美页面**：论点还没对齐、数据还没补全，就先耗半天做排版，老板看一眼说“逻辑不对，第三章重写”，整套设计全作废。
2. **做完就忘，资产留不下来**：记不住老板上次删了什么页、改了什么字号，套不上公司母版，别人发来的好 PPT 也拆不进自己的素材库；还容易顺手编数字、贴错产品图，或者把整页压成图片根本没法二次修改。

**MemoPPT** 最初为 **Hermes** 设计，也通过标准 JSON 接口支持任意 Coding Agent。宿主负责听懂需求、向你确认、检索获准使用的资料；MemoPPT 在本机测量、保存、试填、编译和复盘。换一个 Coding Agent，只要指定同一份个人库，积累下来的版式、局部规则与真图记忆就能接着用。

### 先把边界说清楚

- **它不取代专业设计师。** 它解决的是日常汇报、商业计划书、技术科普与复盘从零到“逻辑扎实、风格一致、能直接交稿、打开就能改”的问题。
- **发图学版式正式闭环（v4.4）**：现在直接发送参考 PNG/JPG 截图即可走 `memoppt inspect-image`（本地像素测色 + `0..1` 坐标网格）→ 宿主识图填受限蓝图 `memoppt.blueprint/1` → `memoppt learn-image`（自动跑短文案/长压测/跨领域 3 组 Chromium 试填并生成确认摘要，两阶段 `--confirmed --sha256` 写入隔离的 `image_archetypes`/`image_styles` 表，竖版长图仅允许学配色）→ `memoppt apply-archetype` 换新主题与无字主视觉一键编译原生 PPTX（4 种原型 × 3 场景共 12 页 PowerPoint COM 真机平均 SSIM **`0.9744`**）。
- **纯截图依然不搞黑盒猜坐标。** `inspect-image` / `learn-image` 只收受限结构化蓝图与本地像素实测色板，永远不存原图/原文，也不污染 OOXML 实测的 `personal_layouts`。
- **它吃模型。** 主路径让模型直接写高密度 HTML+SVG 页面，指令遵循差的模型容易跑偏；模型较弱或只要快速草稿时，可切换自带保底模式（`--engine adaptive`）。
- **不内置重型知识库。** 业务文档和研报继续留在你现有的知识库（例如 **WeKnora** 或 Hermes 自己的文档库）。缺论据时返回退出码 `6` 并输出逐页检索清单，补齐后落成 `facts.json` 传进来即可。
- **验收结果区分环境。** 正式验收需要 Windows 桌面版 PowerPoint + `pywin32`（退出码 `0`）；仅使用 LibreOffice 时退出码为 `3`；显式跳过渲染且无渲染器时退出码为 `4`（表示未经真机视觉验证）。

---

## 量化评测

> [**自学习对比测评（脱敏版）**](docs/evaluations/self-learning-v4.3.1/) · [查看 PDF](docs/evaluations/self-learning-v4.3.1/report.pdf) · [一图看结果](docs/evaluations/self-learning-v4.3.1/summary.png)
>
> 同一份书市简报，直接设计和复用旧稿有什么区别？实测 8 页版式迁移、修改图表数据，以及确认过的字号能否沿用到下一份稿。

为避免“只拿自家样稿自夸”，我们对 MemoPPT v4.3 做了两套独立实测：一套检验**学得咋样**（30 份外部开源真实 PPTX 盲测 + 5 轮端到端反馈收敛），另一套检验**自己做咋样**（桌面版 PowerPoint COM 真机还原度、原生可编辑度与硬门禁抗污染）。全部测试均在 Windows 11 默认 GBK 终端（未设置 `PYTHONUTF8`）下跑通。

### 1. 学得咋样：外部 30 份真稿盲测 & 5 轮自学习收敛

<p align="center">
  <img src="docs/assets/eval_learning.png" alt="MemoPPT v4.3 量化评测①：30 份外部真实 PPTX 盲测召回与 5 轮端到端自学习收敛实测" width="100%">
</p>

- **30 份真实外部 PPTX 盲测**（来自 Apache POI、Microsoft MarkItDown、Docling、Unstructured、Slidewell、Folio、Pandoc 等 **12 个公开 GitHub 仓库**，共 770 页、抽样 **317 页 / 4,859 个原生对象**）：
  - **零崩溃**：`317 / 317` 页 100% 稳定解析；4:3 / 16:10 安全 `contain` 适配将 `unsupported_aspect_ratio` 拒识从 **98 页清零**（适配页自动标记 `requires_visual_review=True`）。
  - **召回净提升且零误报**：整页双轮试填通过 **`36 → 50` 页**（+38.9%，原 36 页零回退）；局部模块通过 **`12 → 16` 页**（`metrics` `1 → 3`，`figure` 唯一规则 `1 → 3`，并主动拦截 1 页原先误判为比较栏的编号目录，**16 / 16 两轮试填精确率 100%**）；合并覆盖由 **`14.5% → 19.6%`**（随包 9 份样稿 36 页覆盖率为 **58.3%**）。
- **5 轮端到端自学习收敛**（每轮真实走完 `prepare → compose → resolve → build → 模拟老板改字号/删模块/选真图 → feedback → refine`）：
  - **1 轮即收敛**：老板字号绝对误差从 Round 1 的 **`10.0 pt` 降至 Round 2 的 `0.0 pt`**，手工改稿从 **`5 次 → 0 次`**（−100%），模块原样采用率从 **`0% → 100%`** 并连续保持至 Round 5。
  - **跨项目真图记忆打通**：统一分层实体上下文（`e:<entity>` > `q:<query>` > `g:<genre>` > `*`）后，老板偏爱真图于 **Round 2 跨项目跃升至 Rank `#1`**（v4.2.1 曾因项目前缀隔离停滞 `#2`），且显式实体拒绝不可被低层正分翻转。
  - **跨稿聚合防漂移**：`memoppt insights` 严格按 `delivery_group_id` 去重（同稿改 20 次只计 1 票），只读预览零写库，经人工 `proposal_sha256` + `--confirmed` 确认才生效；停用版式与规则支持 `--restore --confirmed` 对称恢复。

| 评测维度 | v4.2.1 基线 | v4.3 实测 | 净变化 |
| --- | ---: | ---: | ---: |
| 外部 30 份 PPTX 解析崩溃（4,859 对象） | 0 | **0** | 100% 稳定 |
| 4:3 画幅拒识页数（`unsupported_aspect_ratio`） | 98 页 | **0 页** | **−100% 归零** |
| 外稿整页 / 局部 / 合并去重覆盖（317 页） | 36 / 12 / 46 | **50 / 16 / 62** | **+38.9% / +33.3% / +34.8%** |
| 5 轮字号误差 & 手工改稿（Round 1 → Round 2） | `10.0pt / 5次` → `0pt / 0次` | **`10.0pt / 5次` → `0pt / 0次`** | 第 2 轮零误差收敛 |
| 老板偏爱真图跨项目排名（Round 2） | `#2`（停滞） | **`#1`** | **跨项目召回打通** |

### 2. 自己做咋样：PowerPoint 真机还原度、原生可编辑度与硬门禁

<p align="center">
  <img src="docs/assets/eval_making.png" alt="MemoPPT v4.3 量化评测②：PowerPoint 真机渲染 SSIM 还原度、原生可编辑度与 6 项硬门禁实测" width="100%">
</p>

- **真机渲染而非 HTML 冒充**：验收底图全部由本机桌面版 Microsoft PowerPoint COM 真实导出并计算 SSIM。v4.0 7 页全流程中，线框策划稿平均 SSIM **`0.9855`**、正式成品平均 SSIM **`0.9820`**；高密度多体裁成品单页 SSIM 全部 **`> 0.89`**（`0.8968` ~ `0.9116`，远高于 `0.85` 门禁红线）。
- **100% 原生可编辑 & 跨母版零误差**：文字、卡片、明细表和柱状图全部编译为 PowerPoint 原生 DrawingML，**原生可编辑文字占比 `100%`**（零整页压图）；迁移至 **0.75× 小画幅公司母版** 导出后，字号还原误差 **`0.0 pt`**。
- **确定性脚本兜底（6 / 6 项抗污染全过 + v4.3.1 区间数字修复）**：未入库数字（含 `0.4-9um` / `999um` 等伪造区间端点）在 HTML 预览与 PPTX 双路径 **100% 阻断**，合法区间数字（如 `0.4-2um`、`10%-20%`）不再误报；拖拽图片不污染 `caption_gap`、拆 `run` 不污染 `unit_pt`、删装饰线不误判模块替换、选图永不洗白实体信任。全量回归在 Windows 默认 GBK 下全部通过。

---

## 它是怎么工作的

<p align="center">
  <img src="docs/assets/architecture.png" alt="MemoPPT 整体架构：先定大纲出策划稿，再走 Hermes 自学习闭环与混合画图法" width="100%">
</p>

通用入口是 `python tools/agent_harness.py` 或安装后的 `memoppt`（运行 `memoppt capabilities` 查看完整 JSON Schema），原有 `tools/hermes_ppt.py` 入口继续兼容。

1. **先写大纲、出可改策划稿，拍板后再画图**
   标准单先按“每页一个明确结论”写 `outline.json`，脚本自动检查页数预算、章内结构和证据绑定；资料缺口返回退出码 `6` 并写出 `retrieval_queries.json` 交给知识库补齐。接着先出一份原生可编辑线框 `draft.pptx`，改完支持 `plan-sync` 回写；确认写入 `plan_lock.json` 后正式设计阶段才开工，逐页核对页序、主张与事实编号不跑偏。快速单可直接走 `prepare → resolve → build`。
2. **拆别人和自己的好 PPT，攒整页与局部积木**
   每次收到附件先办正事，再逐份询问授权；未同意绝不入库。确认后 `learn` 支持 `--scope layouts / modules / both`，整页与局部模块均通过两轮模拟文案试填才入库（不存原文与原图）。新稿用 `prepare` 召回，简单页用 `fill` 整页换填，复杂页用 `compose` 把不同来源的指标、图注、并列说明和结论条拼进同一页。
3. **复用你已有的真图，绝不瞎编产品图**
   经授权扫描本地实拍、历史 PPT 和 PDF 原图。唯一实体匹配自动绑定；多候选时拼出 `#0..#6` 中文联系表让你挑（`#0` 全部拒绝）。选中的图下次跨项目自动升权，老板定稿换掉的旧图自动降权，且绝不越权提升实体信任。
4. **资料留在原知识库，上页数字锁死源头**
   从本次材料或现有知识库整理出 `facts.json`，页面只写 `data-fact` 占位符，由脚本硬注入并逐页校验白名单（支持纯数值、百分比与 `0.4-2um` 等工程区间），源材料里没有的数字上不了页。
5. **网页画图转原生 PPT，定稿反馈与跨稿洞察闭环**
   文字卡片用 HTML、无字连线用 SVG、表与柱图走原生 DrawingML，出包前顺序过空框、压字、越界、字槽、逐字覆盖率与真机 SSIM 闸门。定稿后用 `feedback` 按模块归因、`refine` 两阶段确认另存新版，多份独立终稿积累后用只读 `insights` 汇总跨稿稳定偏好（1 稿 = 1 票），经显式确认才生效。

---

## 实测效果

### 1. 跨稿局部组合：甲稿的指标栏 + 乙稿的图注

[三页演示](samples/v42_demo/run.py)从两份不同参考稿中分别提取顶部三列指标与图文图注规则，用新数据与新图片组合成一页并经 PowerPoint 真机渲染：

![PowerPoint 实测第二页，顶端指标来自左侧硬件架构稿，图注来自另一份参考稿](samples/v42_demo/composed.png)

### 2. 先审论点再做设计：同一页的策划稿 vs 正式成品

来自仓库自带的 [本机 PowerPoint 双阶段演示](samples/v40_plan_demo/run_v40_plan_demo.py)（7 页完整走完 `prepare → plan → draft → approve-plan → resolve → build`，本机 PowerPoint COM 真机渲染）：

| 策划稿（线框审结论、证据与配图占位） | 成品（拍板后同一页的原生可编辑设计） |
| :---: | :---: |
| ![线框策划稿](samples/v40_plan_demo/draft.png)<br>PowerPoint 真机渲染 · 7 页平均 SSIM `0.9855` | ![正式设计](samples/v40_plan_demo/final.png)<br>PowerPoint 真机渲染 · 7 页平均 SSIM `0.9820` |

### 3. 多体裁原生成品（1:1 PowerPoint 真机渲染）

下面三页是同一条 `HTML+SVG → 原生 PPTX` 管线跑出的 1:1 真机截图，可直接下载打开修改（[`html_primary_3slides_b2.pptx`](samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)，3 页 599.0 KB，原生可编辑文字占比 100%）：

| 高管经营复盘（KPI 缎带 + 原生明细表 + 决议栏） |
| --- |
| ![高管经营复盘 1:1 样片](samples/v35_showcase/html_primary/slide_01_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM `0.8968` |

| 硬核科技 BP（HTML 可编辑节点 + 无字 SVG 箭线 + 实拍图） |
| --- |
| ![科技 BP 混合架构图 1:1 样片](samples/v35_showcase/html_primary/slide_02_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM `0.9046` |

| 咨询战略与执行页（原生柱状图 + 锚点结论 + 开放式清单） |
| --- |
| ![咨询战略与执行页 1:1 样片](samples/v35_showcase/html_primary/slide_03_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM `0.9116` |

多张候选图拿不准时，自动拼出编号中文选图联系表（选 `#1..#N` 直接绑定，选 `#0` 全部拒绝）：

![中文选图联系表示例](samples/v35_showcase/v35_contact_sheet_demo.png)

<details>
<summary>展开查看更多样片（3 套企业母版保底模式、6 大体裁压测、脚本计算复杂工程 SVG）</summary>

- **3 套企业 `.pptx` 母版示范**（[`corp_slate_light.pptx`](samples/v35_showcase/templates/corp_slate_light.pptx) / [`corp_midnight_dark.pptx`](samples/v35_showcase/templates/corp_midnight_dark.pptx) / [`corp_warm_consulting.pptx`](samples/v35_showcase/templates/corp_warm_consulting.pptx)）：
  ![3 套企业母版示范](samples/v35_showcase/v35_templates_gallery.png)
- **6 大体裁压测套**（科研 / BP / 汇报 / 宣传 / 商业 / 技术 · [`genres_6_track_b2.pptx`](samples/genres_suite/genres_6_track_b2.pptx)）：
  ![6 大体裁压测](samples/genres_suite/genres_6_gallery.png)
- **复杂工程图示**（脚本从数据算坐标，不让模型手敲 · [`complex_showcase_b2.pptx`](samples/showcase_svg/complex_showcase_b2.pptx)）：

| 芯片拓扑与吞吐图 | 竞争象限气泡与六维雷达图 |
| :---: | :---: |
| ![SoC 架构图](samples/showcase_svg/build_b2/ref/ref_01.png) | ![象限与雷达图](samples/showcase_svg/build_b2/ref/ref_02.png) |

</details>

---

## 攒下来的东西长什么样

个人版式库按 `--library`、`MEMOPPT_HOME/layouts.sqlite`、`HERMES_HOME/memoppt/layouts.sqlite` 的顺序选择，未配置时不自动写入；图库、知识库与完整归档均可按需开关。

```text
workspace/
├── facts.json                # 从现有知识库 / WeKnora 整理出的事实清单（数字唯一来源）
├── entities.json             # 产品/型号白名单（防止贴错型号或竞品图）
├── work/<project>/
│   ├── outline.json          # 本次 PPT 的结论大纲（可由 plan-sync 从改过的策划稿回写）
│   ├── plan_lock.json        # 审阅人明确拍板后的大纲锁（防正式画图阶段跑题漏数）
│   └── draft.pptx            # 给审阅人看逻辑和证据的线框策划稿
└── lib/
    ├── layouts.sqlite        # 个人版式库（整页模板 + 局部模块规则 + 交付反馈上下文，不含原文与原图）
    ├── library.sqlite        # 可选的图片与历史稿归档索引（分层实体反馈排名）
    ├── templates/            # 另行授权保留的 HTML 参数化模板
    ├── style_profiles/       # 从外部好 PPT / PDF 实测学来的配色与排版档案
    ├── judgments.jsonl       # 偏好本（设计规则与 deck_outline 篇章规则分轨管理）
    └── events.jsonl          # 确认实体、选图、批准大纲、定稿复盘流水，删库可重放恢复
```

> 复盘完成后，`sync-memory` 会生成一条不超过 300 字的偏好指针，交由 Hermes 自身的记忆工具保存或更新，不污染长对话上下文。

---

## 跑起来

需要 Python 3.10+ 与 Playwright Chromium。使用 Windows 桌面版 PowerPoint 做真机验收时，在同一个 Python 环境执行 `python -m pip install pywin32`。

<details open>
<summary><strong>方式一：直接让你的 Hermes 帮你装（推荐）</strong></summary>

把仓库（或安装压缩包）交给 Hermes，直接发下面这段话：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md 和 docs/portable-learning.md，安装 requirements.txt 依赖和 playwright chromium。Windows 上需要使用 PowerPoint 做真机验收时，同步安装 pywin32。
2. 用 status 核对当前用户的版式库。每次我发送 PPT 都先帮我办事，再逐份问要不要学。只在我明确同意后学习指定页，不收原文和原图。
3. 新稿先查个人版式库，用当次材料做策划稿。确认后再换填出稿。图库、知识库、终稿反馈、跨稿 insights 和长期记忆分别征求我的意见。
```

</details>

<details>
<summary><strong>方式二：手动命令行跑通一轮</strong></summary>

```bash
# 1. 安装依赖（不装 PowerPoint 也可先跑离线 HTML 演示）
python -m pip install ".[extract]"
python -m playwright install chromium
# 如需 Windows 桌面版 PowerPoint 真机验收：
# python -m pip install pywin32

# 2. 不装 PowerPoint 先体验跨稿组合三页演练
python samples/v42_demo/run.py --out demo43

# 3. 审阅外部参考稿并只学习指定模块（确认后再传 --confirmed）
memoppt inspect reference.pptx --pages 2,4 --designs
memoppt learn reference.pptx --pages 2 --scope modules --genre executive_report --sha256 <摘要> --confirmed

# 4. 制作新稿：准备 -> 大纲与策划稿 -> 确认锁 -> 选图 -> 构建
memoppt prepare --project work/q3 --genre executive_report --facts facts.json
memoppt plan --project work/q3 --outline work/q3/outline.json --facts facts.json
memoppt draft --project work/q3 --payload work/q3/payload.json --facts facts.json -o work/q3/draft.pptx
memoppt approve-plan --project work/q3 --outline work/q3/outline.json --facts facts.json --by user
memoppt build --engine html --project work/q3 --html-dir work/q3/html --payload work/q3/payload.resolved.json --facts facts.json -o out/q3.pptx

# 5. 定稿复盘与跨稿偏好聚合（只读预览；确认后带 --apply --sha256 --confirmed 生效）
memoppt feedback --generated out/q3.pptx --final out/q3_final.pptx --slot-map work/q3/slot_map.json --sha256 <终稿摘要> --confirmed
memoppt insights --genre executive_report
```

</details>

---

## 文档

日常直接让 Hermes 读 [`SKILL.md`](SKILL.md) 即可；按需翻阅详细文档：

| 文档 | 内容 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Hermes 与 Coding Agent 的收件、学习、制稿、复盘与 `insights` 入口 |
| [逐元素学习与换填](docs/element-learning.md) | 拆单页对象树、选择学习范围、整页换填与反馈记录 |
| [跨稿组合与通用接口](docs/portable-learning.md) | 多来源模块组合、版本精修、图片交接、离线 HTML 与 JSON 协议 |
| [HTML 编排与归档](docs/authoring-reference.md) | HTML+SVG 构建、原生图表、素材绑定与可选归档命令 |
| [`docs/outline-and-draft.md`](docs/outline-and-draft.md) | 大纲校验、知识库补证据、线框策划稿、确认锁与 `plan-sync` 回写 |
| [`docs/hybrid-diagram-recipes.md`](docs/hybrid-diagram-recipes.md) | HTML 文字 + 无字 SVG 连线的混合画图法与排版避坑 |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/principles.md`](docs/principles.md) | 底层编译链路、质量闸门与退出码契约 |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | 字体回退、渲染环境、重叠拦截等排查指南 |
| [`CHANGELOG.md`](CHANGELOG.md) | 版本更新记录（含 v4.3.0 / v4.3.1） |

## 友情链接与致谢

- **友情链接**：[LINUX DO](https://linux.do/) — 新的理想型社区，真诚、友善、团结、专业。
- **架构灵感**：感谢 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（策略与执行分离、中间视觉语言编译原生 PPTX 的工程思路）以及 [LINUX DO 社区 PPT Agent 实战分享](https://linux.do/t/topic/1782304/34)（策划设计分治与卡片式排版实践）。
- **部分校验参考**：[forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](THIRD_PARTY.md)。
- 本项目基于 [MIT License](LICENSE) 开源。
