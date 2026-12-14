<p align="center">
  <img src="docs/assets/banner.png" alt="MemoPPT v4.0：跑在 Hermes 上、先定大纲出策划稿且长了记性的自学习 PPT 助手" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-4.3.0-0F172A?style=flat-square" alt="Version 4.3.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests"><img src="https://img.shields.io/badge/tests-pytest-0F766E?style=flat-square" alt="pytest"></a>
</p>

<p align="center">
  <b>MemoPPT 让 Hermes 和其他 Coding Agent 用上你自己的设计库。</b><br>
  先问你是否愿意学。可以留一整页，也可以只留指标栏、图注或结论的排法。<br>
  下次用新数据和新图片组合成一页，交付可离线打开的 HTML 或可编辑 PPTX。
</p>

<p align="center">
  <a href="#为什么做它">为什么做它</a> ·
  <a href="#它是怎么工作的">工作方式</a> ·
  <a href="#量化评测">量化评测</a> ·
  <a href="#实测效果">实测效果</a> ·
  <a href="#攒下来的东西长什么样">本地家底</a> ·
  <a href="#跑起来">跑起来</a> ·
  <a href="#文档">文档</a>
</p>

<br>

## 4.3 · 外部 4:3/多段真稿召回、跨项目真图记忆与只读跨稿偏好聚合

- **外部真实 PPTX 盲测（30 份 / 12 仓库 / 317 页，0 崩溃）**：新增 4:3 / 16:10 画幅安全 `contain` 适配、单文本框多段落指标/对比卡片与显式图注 `above`/`right` 方向识别。整页可换填从 `36 → 50`（+38.9%，原 36 页零回退），局部模块从 `12 → 16`（100% 两轮试填通过率，同时拦截 1 页误判编号目录），整体覆盖率由 `14.5%` 提升至 `19.6%`。
- **跨项目真图排名记忆**：统一 `e:<entity>` / `g:<genre>` / `q:<query>` / `*` 分层有界反馈，同实体偏好跨项目直接生效（5 轮自学习实测第 2 轮即 `#2 → #1`），显式实体拒绝不可被低层正分翻转，且绝不越权提升实体信任。
- **跨稿只读偏好聚合（`memoppt insights`）与对称恢复**：在多份独立交付（按 `delivery_group_id` 去重，1 稿 = 1 票）后自动汇总稳定偏好、低采用停用建议和脱敏大纲规则；只读预览绝不写库，必须经人工显式 `--confirmed --sha256` 才生效，停用的版式与规则支持 `--restore --confirmed` 随时恢复。

## 4.2 · 喜欢甲稿的指标栏，也喜欢乙稿的图注

你发来一份硬件架构汇报。整页有产品图、架构图和多组文字，直接套用很难。但右下角三列指标很有用。每列都是标签在上、解释在下，数字用 21 磅，单位缩到 9.75 磅。你可以说“只学第 2 页右下角那组数字”。

下一份汇报，Agent 能把这组指标移到页顶，再从另一份稿里借来图片、图注和来源的排法。图片由本次材料或获准使用的图库提供。定稿只把图注从 13 磅改为 15 磅，复盘就只记录这一处调整。确认以后也想这样用，才另存新版。原版仍可选。

[三页演示](samples/v42_demo/run.py)用九份仓库样稿做对照。36 页里有 9 页能整页换填，21 页能提取至少一个通过两轮试填的模块，其中 12 页只能复用局部。两项统计有重叠。这是随包样稿的结果，未评估任意外部稿件的识别率。

![PowerPoint 实测第二页，顶端指标来自左侧硬件架构稿，图注来自另一份参考稿](samples/v42_demo/composed.png)

| 想完成的事 | 从哪里开始 |
| --- | --- |
| 在 Hermes 或其他支持技能的宿主里用 | 安装完整目录，读取 [SKILL.md](SKILL.md) |
| 查看字号、组合关系、图注与 SVG | [逐元素审阅与整页换填](docs/element-learning.md) |
| 让 Coding Agent 组合不同来源，接入已有图库 | [通用命令、JSON 协议和示例](docs/portable-learning.md) |
| 不装 PowerPoint 先走通一次 | 安装依赖和 Chromium 后运行 `python samples/v42_demo/run.py --out demo42` |

本版覆盖指标组、图与说明、并列说明和结论条四种结构。通用 Skill 依赖宿主唤起，偶尔可能漏问。没有明确同意就不入库。

### 整页复用仍可独立使用

发来一份 PPT 让 Hermes 做摘要，它会在办完正事后问你要不要学版式。答一句“只学第 4 页”，MemoPPT 会拆开组合，逐个记录标题、数值、单位和图下小字的位置与样式。比如同一个框里的 `6.4` 是 21 磅，`ms` 是 9.75 磅。下次做同类汇报时用新事实填入，再检查文字能否放得下。

[逐元素学习与换填](docs/element-learning.md)介绍了怎样检查源稿、确认学习范围、复用模板和记录定稿反馈。首批自动换填支持简单封面、单图图文和指标页。复杂图示可单独审阅。个人版式库不收旧文案和图片，查图库、收图和查知识库分别选择。通用 Skill 依赖模型唤起，偶尔可能漏问。没有明确同意就不学习。

## 为什么做它

市面上的 AI PPT 工具大多有两个毛病：

1. **一上来就闷头画全套精美页面**：论点还没对齐、数据还没补全，就先耗半天做排版，老板看一眼说“逻辑不对，第三章重写”，整套设计全作废。
2. **做完就忘，每次从零开始**：记不住老板上次删了什么页、改了什么字号，套不上公司母版，还容易顺手编数字、贴错产品图，或者把整页压成图片根本没法二次修改。

**MemoPPT** 最初为 Hermes 设计。宿主负责听懂需求、向你确认、检索获准使用的资料。程序把测量结果和定稿反馈保存在本机。换一个 Coding Agent，只要你指定同一份个人库，它就能继续用。图库、知识库、整稿归档都可以单独关闭。

## 先把边界说清楚

- **它不取代专业设计师。** 它解决的是日常汇报、商业计划书、项目复盘从零到“逻辑扎实、能直接交稿、打开就能改”的问题。
- **它吃模型。** 主路径让模型直接写高密度 HTML+SVG 页面，指令遵循差的模型容易跑偏；模型较弱或只要快速草稿时，可以切自带的保底模式（`--engine adaptive`）。
- **不内置重型知识库。** 业务文档和研报继续留在你现有的知识库（例如 **WeKnora** 或 Hermes 自己的文档库）。缺论据时工具会给出逐页检索清单，核对后落成一份 `facts.json` 传进来即可。
- **验收结果区分环境。** [自动化测试](tests)覆盖解析、学习、复用和导出。正式验收需要 Windows、桌面版 PowerPoint 和 `pywin32`。仅使用 LibreOffice 时，退出码为 `3`。明确允许跳过渲染且未找到渲染器时，退出码为 `4`，表示尚未验证视觉效果。

## 它是怎么工作的

<p align="center">
  <img src="docs/assets/architecture.png" alt="MemoPPT v4.0 整体架构：先定大纲出策划稿，再走 Hermes 自学习闭环与混合画图法" width="100%">
</p>

通用入口是 `python tools/agent_harness.py` 或安装后的 `memoppt`。原有的 `tools/hermes_ppt.py` 命令也能继续用。

1. **先写大纲、出可改策划稿，拍板后再画图（v4.0）**
   标准单先按“每页一个明确结论”写 `outline.json`，脚本自动检查页数预算、章内结构和证据绑定；资料缺口直接返回退出码 `6` 并写出 `retrieval_queries.json`，交给 WeKnora 等知识库补齐。接着先出一份黑白线框、带“策划稿 · 未设计”水印和配图占位的原生可编辑 `draft.pptx`。审阅人直接改策划稿后还能用 `plan-sync` 回写大纲；明确确认写入 `plan_lock.json` 后，正式设计阶段才会开工，并逐页核对页序、主张和事实编号不跑偏。
2. **学别人的好 PPT，攒自己的模板库**
   指定公司母版时优先遵循母版。确认学习后，`learn` 把通过两轮试填的页面或模块存进个人版式库。新项目用 `prepare` 找回候选，`fill` 换整页，`compose` 组合局部。定稿获准复盘后，`feedback` 按实际使用的版本记录结果。PDF 可用 `style_profile.py` 提取风格参考。
3. **复用你已有的图，绝不瞎编产品图**
   经你授权，扫描指定目录里的实拍照片、历史 PPT 里的真图和 PDF 报告原图。能确定唯一对应产品时自动绑定；有多张候选或拿不准时，拼出一张带 `#0..#6` 编号的中文联系表让你挑（选 `#0` 表示都不要，不会硬凑，更不会偷偷 AI 生假图）。你选中的图以后排更前，老板手工换掉的旧图会自动降权。
4. **资料留在原知识库，上页数字锁死源头**
   Hermes 从本次材料或获准使用的知识库整理出 `facts.json`（每条事实给编号、数值和出处）。页面里只写占位编号，出稿时由脚本把数字填进去并逐字核对——源材料里没有的数字上不了页。
5. **网页画图转原生 PPT，脚本替你兜底**
   不用整页压死图，也不堆满屏雷同的 AI 圆角框。文字卡片用 HTML 写（编译出来全是 PowerPoint 原生可编辑文字），流程箭线和拓扑连线用无字 SVG，表格和柱状图走原生 DrawingML。出包前脚本会顺序检查空框、压字、越界、表格碰撞、中文字体槽、逐字覆盖率和真机渲染相似度（SSIM），不达标直接打回。

### 重新生成和复盘

- 标准单运行 `plan` 后，先审阅策划稿，再用 `approve-plan` 确认。明确豁免审阅时使用 `--by waived`。快速单从新项目直接执行 `prepare → resolve → build`。
- 用 `01_封面.html`、`02_现状.html` 这样的文件名确定顺序。每页数字按本页事实核对，图片编号须与来源文件内容一致。
- `draft` 和 `build` 会保护手动修改过的文件。优先另存新文件。确实要替换原文件时，显式传入 `--force-overwrite`。构建检查失败时，上一份成品、页面映射和图片清单保留。
- 另外授权完整归档后，`mark-final` 输出可审阅的风格、判例和记忆建议。选图反馈在构建成功后入库，同一项目同一页重复提交相同候选和选择只计一次。

## 量化评测

为避免“只拿自家样稿自夸”，我们对 MemoPPT v4.3.0 做了两套独立实测：一套检验**学得咋样**（30 份外部开源真实 PPTX 盲测 + 5 轮端到端反馈收敛），另一套检验**自己做咋样**（桌面版 PowerPoint COM 真机还原度、原生可编辑度与硬门禁抗污染）。全部脚本均在 Windows 11 默认 GBK 终端（未设置 `PYTHONUTF8`）下跑通。

### 1. 学得咋样：拆外部真稿盲测 & 5 轮自学习收敛

<p align="center">
  <img src="docs/assets/eval_learning.png" alt="MemoPPT v4.3 量化评测①：30 份外部真实 PPTX 盲测召回与 5 轮端到端自学习收敛实测" width="100%">
</p>

- **30 份真实外部 PPTX 盲测**（来自 Apache POI、Microsoft MarkItDown、Docling、Unstructured、Slidewell、Folio、Pandoc 等 **12 个公开 GitHub 仓库**，共 770 页、抽样 **317 页 / 4,859 个原生对象**）：
  - **零崩溃**：`317 / 317` 页 100% 稳定解析；4:3 / 16:10 `contain` 适配将 `unsupported_aspect_ratio` 拒识从 **98 页清零**。
  - **召回净提升且零误报**：整页双轮试填通过 **`36 → 50` 页**（+38.9%，原 36 页零回退，适配页自动标记 `requires_visual_review=True`）；局部模块通过 **`12 → 16` 页**（`metrics` `1 → 3`，`figure` 唯一规则 `1 → 3`，并主动拦截 1 页原先误判为比较栏的编号目录，**16 / 16 两轮试填精确率 100%**）；合并覆盖由 **`14.5% → 19.6%`**（随包 9 份样稿 36 页覆盖率为 **58.3%**）。
- **5 轮端到端自学习收敛**（每轮真实走完 `prepare → compose → resolve → build → 模拟老板改字号/删模块/选真图 → feedback → refine`）：
  - **1 轮即收敛**：老板字号绝对误差从 Round 1 的 **`10.0 pt` 降至 Round 2 的 `0.0 pt`**，手工改稿从 **`5 次 → 0 次`**（−100%），模块原样采用率从 **`0% → 100%`** 并连续保持至 Round 5。
  - **跨项目真图记忆打通**：统一分层实体上下文（`e:<entity>` > `q:<query>` > `g:<genre>` > `*`）后，老板偏爱真图于 **Round 2 跨项目跃升至 Rank `#1`**（v4.2.1 曾因项目前缀隔离停滞 `#2`）。
  - **跨稿聚合防漂移**：`memoppt insights` 严格按 `delivery_group_id` 去重（同稿改 20 次只计 1 票），只读预览零写库，经人工 `proposal_sha256` + `--confirmed` 确认后才生效。

| 评测维度 | v4.2.1 基线 | v4.3.0 实测 | 净变化 |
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

- **真机渲染而非 HTML 冒充**：验收底图全部由本机桌面版 Microsoft PowerPoint COM 真实导出并计算 SSIM。v4.0 7 页全流程实测中，线框策划稿平均 SSIM **`0.9855`**、正式成品平均 SSIM **`0.9820`**；高密度多体裁成品单页 SSIM 全部 **`> 0.89`**（`0.8968` ~ `0.9116`，显著高于 `0.85` 门禁红线）。
- **100% 原生可编辑 & 跨母版零误差**：文字、卡片、原生明细表和柱状图全部编译为 PowerPoint 原生 DrawingML，**原生可编辑文字占比 `100%`**（零整页压图）；迁移至 **0.75× 小画幅公司母版** 导出后，实测字号还原误差 **`0.0 pt`**。
- **确定性脚本兜底（6 / 6 项抗污染实测全过）**：未入库数字 `999` 在 HTML 预览与 PPTX 双路径 **100% 阻断**；拖拽图片尺寸不污染 `caption_gap`、拆分字形不污染 `unit_pt`、删除装饰线不误判模块替换、选图反馈永不洗白实体信任且低层正分不可翻转显式拒绝。全量 **278 / 278** 项 `pytest` 测试在 Windows 默认 GBK 环境下全部通过。

> 说明：30 份外稿中 4:3 适配页均已通过 Chromium 双轮试填并自动标记 `requires_visual_review=True`，尚未做 PowerPoint 桌面端逐页真机截图抽检；正式交付以本机 PowerPoint 真机渲染（退出码 `0`）为准。

## 实测效果

### 1. 先审论点再做设计：同一页的策划稿 vs 正式成品

下面两张图来自仓库自带的 [本机 PowerPoint 双阶段演示](samples/v40_plan_demo/run_v40_plan_demo.py)（虚构业务数据，7 页完整走完 `prepare → plan → draft → approve-plan → resolve → build`，全部经本机桌面版 PowerPoint COM 真机渲染）：

| 策划稿（线框审结论、证据与配图占位） | 成品（拍板后同一页的原生可编辑设计） |
| :---: | :---: |
| ![线框策划稿](samples/v40_plan_demo/draft.png)<br>PowerPoint 真机渲染 · 7 页平均 SSIM `0.9855` | ![正式设计](samples/v40_plan_demo/final.png)<br>PowerPoint 真机渲染 · 7 页平均 SSIM `0.9820` |

### 2. 多体裁原生成品（1:1 PowerPoint 真机渲染）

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

多张候选图拿不准时，会自动拼出编号中文选图联系表（选 `#1..#N` 直接绑定，选 `#0` 全部拒绝）：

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

## 攒下来的东西长什么样

个人版式库按 `--library`、`MEMOPPT_HOME/layouts.sqlite`、`HERMES_HOME/memoppt/layouts.sqlite` 的顺序选择。未配置时不积累。可以单独备份，以下列出项目文件和可选的旧版归档库。

```text
workspace/
├── facts.json                # 从现有知识库 / WeKnora 整理出的事实清单（数字唯一来源）
├── entities.json             # 产品/型号白名单（防止贴错型号或竞品图）
├── work/<project>/
│   ├── outline.json          # 本次 PPT 的结论大纲（可由 plan-sync 从改过的策划稿回写）
│   ├── plan_lock.json        # 审阅人明确拍板后的大纲锁（防正式画图阶段跑题漏数）
│   └── draft.pptx            # 给审阅人看逻辑和证据的线框策划稿
└── lib/
    ├── library.sqlite        # 可选的图片和历史稿归档索引
    ├── templates/            # 另行授权保留的 HTML 模板，可能含原文
    ├── style_profiles/       # 从外部好 PPT / PDF 实测学来的配色与排版档案
    ├── judgments.jsonl       # 偏好本（设计规则与 deck_outline 篇章规则分轨管理，旧规则可退役）
    └── events.jsonl          # 确认实体、选图、批准大纲、定稿复盘流水，删库可一键重放恢复
```

> 复盘完成后，`sync-memory` 会生成一条不超过 300 字的偏好指针，交由 Hermes 自身的记忆工具保存或更新，不污染长对话上下文。

## 跑起来

用技能目录安装时，保留包含 `SKILL.md`、`tools`、`taxonomy.json` 和资源目录的完整源码包。单独使用 Python 命令行时，可从仓库根目录运行 `python -m pip install ".[extract]"`，然后用 `memoppt prepare --project work/demo --genre executive_report` 检查安装。制作幻灯片还需要 Playwright 及其 Chromium 浏览器。

使用 Python 3.10+ 和 Playwright Chromium。需要真机渲染时，在 Windows 上安装桌面版 PowerPoint，并在运行 MemoPPT 的同一个 Python 环境执行 `python -m pip install pywin32`。

<details open>
<summary><strong>方式一：直接让你的 Hermes 帮你装（推荐）</strong></summary>

把仓库（或安装压缩包）交给 Hermes，直接发下面这段话：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md 和 docs/outline-and-draft.md，安装 requirements.txt 依赖和 playwright chromium。Windows 上需要使用 PowerPoint 做真机验收时，同步安装 pywin32。
2. 用 status 核对当前用户的版式库。每次我发送 PPT 都先帮我办事，再逐份问要不要学。只在我明确同意后学习指定页，不收原文和原图。
3. 新稿先查个人版式库，用当次材料做策划稿。确认后再换填出稿。图库、知识库、终稿反馈和长期记忆分别征求我的意见。
```

</details>

<details>
<summary><strong>方式二：手动命令行跑通一轮</strong></summary>

```bash
# 1. 安装依赖
python -m pip install -r requirements.txt
python -m playwright install chromium
# 如需 Windows 桌面版 PowerPoint 验收，另执行下面一行
# python -m pip install pywin32

# 2. 以下演示已授权完整归档和图片采集的用法。只学版式请按 docs/element-learning.md 操作
python tools/library_db.py ingest-assets --db lib/library.sqlite --root photos/ --entities entities.json
python tools/library_db.py ingest-pptx --db lib/library.sqlite history.pptx --genre executive_report --entities entities.json

# 3. 准备项目（调出高留存模板、风格档案、篇章规则与母版色板）
python tools/hermes_ppt.py prepare \
  --project work/q3 --genre executive_report --pages 6-12 \
  --db lib/library.sqlite --judgments lib/judgments.jsonl \
  --facts facts.json --base-pptx corp_template.pptx

# 4. 校验大纲并生成可改线框策划稿（若缺证据会返回退出码 6 并输出 retrieval_queries.json）
python tools/hermes_ppt.py plan --project work/q3 --outline work/q3/outline.json --facts facts.json
python tools/hermes_ppt.py draft --project work/q3 --payload work/q3/payload.json --facts facts.json -o work/q3/draft.pptx

# （可选）若审阅人直接改了 draft.pptx，先预览差异，确认后再 --apply 回写大纲
# python tools/hermes_ppt.py plan-sync --project work/q3 --draft work/q3/draft.pptx --edited work/q3/draft_edited.pptx --outline work/q3/outline.json

# 5. 审阅人拍板后写确认锁，再找图并正式出稿
python tools/hermes_ppt.py approve-plan --project work/q3 --outline work/q3/outline.json --facts facts.json --by user
python tools/hermes_ppt.py resolve --project work/q3 --payload work/q3/payload.json --db lib/library.sqlite
python tools/hermes_ppt.py build --engine html \
  --project work/q3 --html-dir work/q3/html \
  --payload work/q3/payload.resolved.json --selections work/q3/selections.json \
  --db lib/library.sqlite --events lib/events.jsonl \
  --facts facts.json --base-pptx corp_template.pptx \
  -o out/q3.pptx --allow-render-skip
# 提示：本机未装 PowerPoint 且使用 --allow-render-skip 时，退出码 4 表示未经 PowerPoint 真机渲染验证。

# 6. 仅在明确允许归档原稿、图片和 HTML 时执行
python tools/hermes_ppt.py mark-final \
  --generated out/q3.pptx --final out/q3_final.pptx \
  --genre executive_report --db lib/library.sqlite --events lib/events.jsonl \
  --slot-map work/q3/slot_map.json --entities entities.json --save-templates
```

可以单独运行回归测试。以下双阶段演练需要 Windows 桌面版 PowerPoint 和 `pywin32`。

```bash
# 运行 v4.0 双阶段演练（默认只出策划稿；加 --by waived 对随附虚构数据跑完策划稿+成品）
python samples/v40_plan_demo/run_v40_plan_demo.py --by waived

# 运行 3 页多体裁成品演练 & 全量回归测试
python samples/v35_showcase/run_v35_html_primary_demo.py
pytest -q
```

</details>

## 文档

日常直接让 Hermes 读 `SKILL.md` 即可；想细看流程、画图配方或排障，按需翻阅：

| 文档 | 内容 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Hermes 的收件、制稿与定稿入口 |
| [逐元素学习与换填](docs/element-learning.md) | 查看单页结构，选择学习范围，换入新材料，记录反馈 |
| [跨稿组合与通用接口](docs/portable-learning.md) | 多来源设计、版本、图片交接、离线交付和 JSON 调用 |
| [HTML 编排与归档](docs/authoring-reference.md) | HTML 构建、图表、素材与可选旧归档命令 |
| [`docs/outline-and-draft.md`](docs/outline-and-draft.md) | v4.0 大纲校验、WeKnora 补证据、线框策划稿、确认锁与 `plan-sync` 回写指南 |
| [`docs/hybrid-diagram-recipes.md`](docs/hybrid-diagram-recipes.md) | HTML 文字 + 无字 SVG 连线的混合画图法与排版避坑 |
| [`docs/hermes-adaptive-architecture.md`](docs/hermes-adaptive-architecture.md) | 架构演进与各模块分工说明 |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/principles.md`](docs/principles.md) | 底层编译链路、质量闸门与退出码契约 |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | 字体回退、渲染环境、重叠拦截等常见问题排查 |
| [`CHANGELOG.md`](CHANGELOG.md) | 版本更新记录 |

## 友情链接与致谢

- **友情链接**：[LINUX DO](https://linux.do/) — 新的理想型社区，真诚、友善、团结、专业。
- **架构灵感**：感谢 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（策略与执行分离、中间视觉语言编译原生 PPTX 的工程思路）以及 [LINUX DO 社区 PPT Agent 实战分享](https://linux.do/t/topic/1782304/34)（策划设计分治与卡片式排版实践）。
- **部分校验参考**：[forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](THIRD_PARTY.md)。
- 本项目基于 [MIT License](LICENSE) 开源。
