# agent-ppt (`agent-to-ppt-kit` v3.6.0)

> **以 Hermes 自学习反馈库为中枢的 PPT Agent 闭环架构：学别人的 PPT 长出自己的模板库 × 可信复用已有图库 × 对接 Hermes 外部知识库 × HTML+SVG 混合架构画图法与 8 道零信任闸门**

[![Version](https://img.shields.io/badge/version-3.6.0-4DA3FF)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-2DD4BF.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](./pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-50%20passed-brightgreen.svg)](./tests/test_hermes_v35.py)

---

## 一、我们区别于其他 PPT Agent 的核心设计

市面大多数 PPT Agent 本质上是**无状态的一次性生成器**：提示词丢进去、吐出一套 PPT 结束。下一次做同类型汇报还是从零摸黑——既记不住老板上次删了什么、改了什么，也没法复用自己攒下的好版式和公司实拍图，还经常在页面里堆满“孤岛方块”和 AI 编造的数字。

**`agent-ppt` 的出发点完全不同：以 Hermes 原生自学习能力为底座，把“做一次 PPT”变成“每做一轮就沉淀模板、优化找图、校准老板口味”的正向复利闭环。**

| 维度 | 常见无状态 PPT Agent | `agent-ppt` v3.6.0（Hermes 自学习闭环方案） |
| --- | --- | --- |
| **学习与模板** | 写死几套固定模板，或每次从空白硬写 | **学习别人的 PPT → 沉淀自己的模板库**：拆解外部优秀 PPT 与企业母版，把老板认可的 HTML+SVG 版式自动沉淀为带占位槽的自建模板库，下轮按留存率优先召回 |
| **图片与素材** | 靠文件名/VLM 瞎猜，甚至用 AI 凭空捏造产品图 | **可信复用已有图库**：本地图库 + 历史 PPTX 随页图 + PDF 原图三路复用；强实体只认可信源；选图与老板换图反哺有界排位且严防信任洗白 |
| **业务知识与数字** | 直接塞长文本进 Prompt，数字常靠模型记忆编造 | **对接 Hermes 外部知识库**：不重复造重型向量库，由 Hermes 从自有知识库抽出结构化 `facts.json`，脚本硬注入 `data-fact` 并全量锁死数字 |
| **画图与可编辑性** | 整页截图不可改，或满屏纯色孤岛卡片、SVG 文字变图片 | **混合架构画图法 + 8 道零信任闸门**：`<div>` 承接原生可编辑文字 + 无字 `<svg>` 画精准连线骨架，`visual_critic` 实测拦截空框/碰表，输出 `native_char_ratio = 1.0` 原生 PPTX |

---

## 二、总体架构图（围绕 Hermes 自学习中枢的四大模块）

```mermaid
flowchart TB
    subgraph S1["① 学习别人的 PPT → 沉淀自建模板库与判例库"]
        EXT["外部优秀 PPT / 企业母版 (.pptx)"] -->|"ref_ingest.py<br/>只读拆解色板/安全区/版式"| DNA["母版 Theme DNA + tokens.css"]
        TPL["自建 HTML+SVG 模板库<br/>template_store.py<br/>保留 data-fact / data-asset-slot 槽位"]
        JUD["可证伪判例反馈库<br/>judgment_store.py (record / retire)<br/>&lt;=300字指针同步 Hermes MEMORY.md"]
    end

    subgraph S2["② 可信复用已有图库"]
        IMG["本地图库 + 历史 PPTX 实拍 + PDF 原图<br/>library_db.py / asset_find.py / pdf_figure.py<br/>可信实体硬过滤 + CJK FTS5 + 跳过烘焙底图"]
        CS["多候选/软命中出中文 #0..#6 联系表<br/>选图与老板换图只调有界排位 [-24,+12]"]
        IMG --> CS
    end

    subgraph S3["③ Hermes 外部知识库（轻量化解耦）"]
        KB["Hermes 自有知识库 / 财报 / 业务文档"] -->|"按需检索输出结构化事实"| FACTS["facts.json<br/>(唯一数字真相源)"]
    end

    subgraph CORE["Hermes 自学习调度中枢 (hermes_ppt.py)"]
        P["1. prepare<br/>优先召回自建模板 + Top-3 判例<br/>下发 tokens.css 与 facts.json"]
        R["2. resolve<br/>唯一可信实体自动绑定<br/>否则走联系表确认"]
        M["4. mark-final<br/>deck_diff.py 对比初稿 vs 老板终稿<br/>防生成图洗白 + 提取保留页与候选判例"]
        P --> R
    end

    subgraph S4["④ PPT Agent 架构画图法与确定性出包 (build --engine html)"]
        DRAW["混合画图法<br/>HTML &lt;div&gt; 节点文字 (原生可编辑)<br/>+ 无字 &lt;svg&gt; 箭线/拓扑骨架<br/>+ 原生 6 类图表 + 实拍 p:pic"]
        INJ["html_fact_inject.py<br/>硬注入 data-fact &amp; data-asset-slot<br/>自动生成 fact_lock.json"]
        VC["visual_critic.py<br/>拦截空框悬浮 / 死空白 / 标签脱节 / 表格碰撞"]
        GATE["ppt_gate.py 8 道零信任闸门<br/>scene → 溯源 → Lint → DrawingML<br/>→ 包体检 → 覆盖率 → 视觉渲染 → 清单"]
        PPTX["交付原生可编辑 Track B2 .pptx<br/>+ slot_map.json"]
        DRAW --> INJ --> VC --> GATE --> PPTX
    end

    DNA --> P
    TPL -->|"按体裁+老板留存率优先召回"| P
    JUD -->|"Top-3 生效/避坑规则"| P
    FACTS -->|"零幻觉事实输入"| P
    FACTS --> INJ
    CS -->|"核验通过的本地快照"| R
    R --> DRAW
    PPTX -->|"老板手工审定终稿"| M

    M -.->|"保留页过 visual_critic 自动入库<br/>更新 kept/edited 留存率"| TPL
    M -.->|"删旧贴新换图自动降权<br/>严堵生成图信任洗白"| IMG
    M -.->|"proposed_rulings 经人工确认写回"| JUD
```

---

## 三、四大支柱架构拆解

### 1. 以 Hermes 自学习为基础：从“学习别人的 PPT”长出自己的模板库

我们没有把模板写死在代码里，而是把**拆解外部好稿 → 沉淀判例 → 积累自建模板**串成一条由 Hermes 调度的成长线：

- **拆解别人的 PPT（[`tools/ref_ingest.py`](./tools/ref_ingest.py)）**：纯 stdlib 只读拆解任何外部优秀 `.pptx` 或公司企业母版，精确提取主题色板、`<p:clrMap>` 深浅色反转、`a:ea` 中文字体槽、继承占位符坐标、嵌套分组与母版 Logo 安全区（**绝不靠截图猜字体和布局**）。
- **沉淀可证伪判例并反哺 Hermes 记忆（[`tools/judgment_store.py`](./tools/judgment_store.py)）**：把“老板为什么点头/为什么打回”写成带坐标与失败信号的可检验规则（拒绝“大气、好看”类空话），支持 `retire` 优雅退役旧规范并保留 JSONL 审计账本；同步进 Hermes `MEMORY.md` 的摘要指针严格控制在 **≤300 字符**，不撑爆 Agent 记忆预算。
- **自动长出自己的 HTML+SVG 模板库（[`tools/template_store.py`](./tools/template_store.py)）**：每次 `mark-final --save-templates` 时，把老板终稿里**原样保留（零删减、零换图、≤1 处微调）的 HTML+SVG 源页**（保留 `data-fact` 与 `data-asset-slot` 占位槽，并用渲染成片过 `visual_critic` 门禁）自动收入 `library.sqlite`；下轮 `prepare` 按 `genre` 与拉普拉斯平滑后的老板留存率 `(kept+1)/(kept+edited+2)` **优先召回你自己的高留存模板**，同时按体裁过滤自带样稿，越用越贴合你的风格。

### 2. 搭建可信可复用的图库（不瞎猜、不污染、不洗白）

做真实业务 PPT 最怕两件事：把竞品/错型号图塞进正式稿，或者用 AI 凭空伪造自家产品实拍图。我们的复用库设计了四道硬防线（[`tools/library_db.py`](./tools/library_db.py) · [`tools/asset_find.py`](./tools/asset_find.py) · [`tools/pdf_figure.py`](./tools/pdf_figure.py)）：

- **三路复用，单一轻库**：WAL 模式 `library.sqlite` + 追加式事件日志 `events.jsonl`（支持全量 `rebuild` 重放），统一纳管**本地实拍图目录**（自动跳过 OneDrive 云占位文件，HSV+dHash 非破坏性连拍折叠）、**历史 PPTX 前景实拍图**（自动跳过 Track B2 全画幅烘焙底图 `BackgroundAtmosphere` 防止底图污染图库）以及 **PDF 报告/论文原图**（200 DPI 网格预览 + 300 DPI 无损裁切入账）。
- **可信实体源硬过滤**：涉及具体产品/实体时，硬过滤只认三类可信来源（`user` 人工确认 / `pptx_context` 随页上下文 / 显式 `path_rule`）；VLM 软标签与文件名启发式永远只作软召回，绝不污染强实体。
- **中文 `#0..#6` 选图联系表 + 有界排位反馈**：多候选或纯软召回一律不替用户瞎猜，自动输出按目标槽位比例裁切、带外置编号条与 `#0 = 全部不合适` 拒选项的中文联系表；联系表选中（`+4`）、`#0` 拒选（`-12`）与老板在 PPT 里**删旧图 + Ctrl+V 贴新图**（[`tools/deck_diff.py`](./tools/deck_diff.py) 跨形状名识别 `image_replaced`）均只微调有界排位分 **`[-24, +12]`**，**永不提升实体信任等级**。
- **防信任洗白闭环（`slot_map.json`）**：`build` 自动记录本稿用到的全部图片 SHA-256；`mark-final` 归档老板终稿时，严禁把系统初稿里的软匹配图升级为可信 `pptx_context`，只对老板手工新贴进去的真图授予信任。

### 3. 轻量化对接 Hermes 外部知识库（不重造轮子，数字零幻觉）

本套件**刻意不内置笨重的本地向量知识库**——你的业务资料、行业研报、内部文档继续留在 Hermes 自己的知识库体系中由 Hermes 统一检索：

- Hermes 从自身知识库提炼出当前汇报所需的最小结构化事实台账 `facts.json`（每条事实带 `F01 / F02` 编号、数值与单位），在 `prepare` 与 `build` 时传入。
- HTML 页面中所有数字一律通过 `<span data-fact="F12" data-fact-mode="split"></span>` 与图表 JSON 中的 `{"fact": "F12"}` 占位，由 [`tools/html_fact_inject.py`](./tools/html_fact_inject.py) 确定性注入，并自动产出 `fact_lock.json` 交给下游 `deck_lint.py` 与 `pptx_text_coverage.py` 跨正文、表格、原生图表 `<c:numCache>` 与演讲者备注全量核验——**源知识库里没有的数字绝不许上页**。

### 4. 我们的 PPT Agent 架构画图法（高密度编辑式版面 + 8 道零信任闸门）

为了让 AI 既能画出信息充实、不呆板的专业图示，又能 100% 在 PowerPoint 里选中改字、改表、改图、挪卡片，我们定型了一套**“视觉优先混合画图法 + 双层硬门禁”**（详见 [`docs/hybrid-diagram-recipes.md`](./docs/hybrid-diagram-recipes.md)）：

- **画图法核心原则**：
  1. **母版 Token 驱动**：`prepare` 自动从 `--base-pptx` 企业母版推导 `tokens.css`（主题色板、中性灰混色、四边安全区），页面自然融入公司视觉规范。
  2. **去“AI 孤岛卡片”**：拒绝满屏等大圆角边框盒子；优先使用全宽抬头缎带、无框开放排版、细分隔线与紧贴内容的自然高度锚点（禁止硬拉 `stretch` 制造空框）。
  3. **混合可编辑架构图（核心画图法）**：所有流程图、系统架构图、拓扑图拆成两层——**节点框与全部标注文字用 HTML `<div>` 排版（编译为 PowerPoint 原生可编辑形状与文字），精准箭头、曲线、连接线与装饰骨架用无字 `<svg data-ppt="diagram">` 绘制**。既获得超越纯代码的构图张力，又保住 **`native_char_ratio = 1.0`、`rasterized_diagram_chars = 0`**！
  4. **原生数据与实拍**：统计图表走严格 6 类原生 OOXML 图表（`column / bar / line / pie / area / doughnut`，错类型或非法 JSON 直接报错绝不静默降级），照片走原生可替换 `p:pic`（`<a:srcRect>` 无损裁切），毛玻璃卡片拆为可随文字整体移动的 `p:grpSp` 局部面板（拖拽零“幽灵底影”）。
  5. **强弱模型双轨**：强模型默认走 `--engine html` 视觉优先主引擎；弱模型或极速草稿可一键切 `--engine adaptive` 兜底模板状态机（[`tools/adaptive_render.py`](./tools/adaptive_render.py)）。

- **出包前不可调换的双层硬门禁（`visual_critic.py` + `ppt_gate.py` 8 道闸门）**：
  - **视觉协调门（[`tools/visual_critic.py`](./tools/visual_critic.py)）**：Playwright 实测拦截空框大留白（`box_inner_void` / `box_floating_center`）、标签与标题跨半屏脱节（`detached_label`）、大片死空白（`dead_sibling_gap` / `dead_canvas_void`）以及表格/图表与底部横幅碰撞（`table_or_chart_overlap`）。
  - **8 道零信任出包闸门（[`tools/ppt_gate.py`](./tools/ppt_gate.py)）**：`1. html_to_scene.py`（2.0× 捕获 IR）→ `2. asset_provenance`（实拍溯源防伪造）→ `3. deck_lint.py`（重叠/字号/去 AI 腔/数字锁/正向几何契约）→ `4. scene_to_pptx.py`（Track B2/A 原生编译 + `--base-pptx` 母版挂载 + 人工修改防覆盖锁）→ `5. pptx_package_guard.py`（纯 stdlib 包体检与逐页指纹）→ `6. pptx_text_coverage.py`（多重集逐字 + 图表数值 + 备注覆盖率）→ `7. render_pptx.py + visual_diff.py`（Windows PowerPoint COM 真机渲染与分块 SSIM）→ `8. export_manifest.py`（跨机器可移植防篡改清单）。

---

## 四、实测样片（`--engine html` 1:1 原尺寸成品 & 真实中文选图联系表）

以下 3 页 1:1 原尺寸对照成品（整包 [`html_primary_3slides_b2.pptx`](./samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)，**792.6 KB**，`native_char_ratio = 1.0`，`rasterized_diagram_chars = 0`，`visual_critic` 有效墨迹活跃率 **`0.951`**）由 `hermes_ppt.py prepare → resolve → build --engine html` 全链路真实跑出（复现脚本：[`samples/v35_showcase/run_v35_html_primary_demo.py`](./samples/v35_showcase/run_v35_html_primary_demo.py)）：

### 1. 高管经营复盘（KPI 缎带 + 原生明细表 + 管理决议）
![Slide 01 Executive Scorecard 1:1](samples/v35_showcase/html_primary/slide_01_exec_1x1.png)

### 2. 硬核科技 BP（混合架构画图法：`<div>` 可编辑节点 + 无字 `<svg>` 箭线 + 实拍溯源图）
![Slide 02 Nebula-X3 Hybrid Architecture 1:1](samples/v35_showcase/html_primary/slide_02_bp_hybrid_1x1.png)

### 3. 咨询战略与 ROI 执行页（原生柱状图 + 紧贴内容锚点卡 + 开放细线动作清单）
![Slide 03 Meridian Consulting ROI & Plan 1:1](samples/v35_showcase/html_primary/slide_03_consulting_1x1.png)

> **诚实边界披露**：上述样片在无桌面版 PowerPoint COM 的环境下通过 `--allow-render-skip` 完成全部确定性闸门（`status="passed_unverified"`，退出码 `4`，`visual_verified=false`）；展示图来自 Playwright 1:1 基准渲染图（`ref_*.png`）。在安装了桌面版 PowerPoint 的 Windows 环境去掉 `--allow-render-skip` 即可启用 PowerPoint COM 真机渲染与分块 SSIM 视觉闸（退出码 `0`，`visual_verified=true`）。

### 4. 真实中文选图联系表（带 `#0 = REJECT ALL` 防硬凑与排位反馈）

当 `hermes_ppt.py resolve` 查到多张候选图或纯软召回结果时，自动生成按目标槽位比例裁切、外置编号条不压画面的中文联系表；选 `#1..#6` 或 `#0` 拒绝后，反馈自动沉淀至 `asset_feedback` + `events.jsonl` 优化后续排位：

![Real CJK Contact Sheet Demo](samples/v35_showcase/v35_contact_sheet_demo.png)

<details>
<summary>点击展开：更多样片（3 套企业 `.pptx` 母版兜底样片 + 6 大体裁压测 + 脚本计算复杂工程 SVG）</summary>

#### A. 3 套可挂载企业 `.pptx` 母版（`--engine adaptive` 弱模型兜底对比）
复现脚本：[`samples/v35_showcase/run_v35_showcase.py`](./samples/v35_showcase/run_v35_showcase.py)

![v3.5.0 3 Templates x 4 Archetypes Showcase](samples/v35_showcase/v35_templates_gallery.png)

| 成品 Deck | 挂载企业母版 (`--base-pptx`) | 页数 | 体积 | `native_char_ratio` | 关键验证点 |
| --- | --- | :---: | :---: | :---: | --- |
| [`deck_executive_q3.pptx`](./samples/v35_showcase/deck_executive_q3.pptx) | [`corp_slate_light.pptx`](./samples/v35_showcase/templates/corp_slate_light.pptx)（浅灰蓝高管母版） | 5 | **491.5 KB** | **1.0** | 顶部统一 KPI 缎带 + 明细台账 + 唯一可信实体自动绑定 + `mark-final` 老板终稿 Diff |
| [`deck_bp_dark.pptx`](./samples/v35_showcase/deck_bp_dark.pptx) | [`corp_midnight_dark.pptx`](./samples/v35_showcase/templates/corp_midnight_dark.pptx)（深空暗色母版） | 4 | **400.2 KB** | **1.0** | 自动解析 `<p:clrMap bg1="dk1" tx1="lt1">` 反转暗色主题 + 3 候选中文联系表选 `#1` |
| [`deck_consulting_strategy.pptx`](./samples/v35_showcase/deck_consulting_strategy.pptx) | [`corp_warm_consulting.pptx`](./samples/v35_showcase/templates/corp_warm_consulting.pptx)（暖石咨询母版） | 4 | **154.2 KB** | **1.0** | 弱模型快速草稿兜底路径验证 |

#### B. 6 大体裁自由 HTML 压测 & 脚本计算复杂工程 SVG
- **6 大体裁自由 HTML 全链路压测**（科研 / BP / 汇报 / 宣传 / 商业 / 技术 · Track B2 仅 **357.7 KB**，`native_char_ratio = 1.0`）：[`genres_6_track_b2.pptx`](./samples/genres_suite/genres_6_track_b2.pptx) · [源码目录](./samples/genres_suite/html/)
  ![6-Genre Benchmark Gallery](samples/genres_suite/genres_6_gallery.png)
- **复杂工程图示（脚本从结构化数据算 SVG 坐标，禁 LLM 手敲）**：[`complex_showcase_b2.pptx`](./samples/showcase_svg/complex_showcase_b2.pptx)（2 页 **263.1 KB**，`native_char_ratio = 1.0`） · [复现脚本](./samples/showcase_svg/generate_showcase.py)

| AI 加速 SoC 芯片拓扑 + 吞吐图 | 竞争象限气泡矩阵 + 六维雷达图 |
| :---: | :---: |
| ![SoC Architecture](samples/showcase_svg/build_b2/ref/ref_01.png) | ![Quadrant & Radar](samples/showcase_svg/build_b2/ref/ref_02.png) |

</details>

---

## 五、快速上手

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
# 如在 Windows 上启用 PowerPoint COM 真机视觉验收，额外安装：
pip install pywin32
```

### 2. 路径 A：Hermes 自学习闭环主流程（推荐）

```bash
# 0. 初始化可复用资产库（增量扫描本地照片 + 反刍历史好 PPT 实拍图与原型；自动跳过 OneDrive 云占位与烘焙底图）
python tools/library_db.py ingest-assets --db lib/library.sqlite --root photos/ --entities entities.json
python tools/library_db.py ingest-pptx --db lib/library.sqlite history.pptx --genre executive_report --curate-pages 2,5 --entities entities.json

# 1. Step 1 · Prepare（优先召回自建 HTML 模板 + Top-3 判例 + 企业母版 tokens.css + 接入 Hermes 外部知识库产出的 facts.json）
python tools/hermes_ppt.py prepare \
  --project work/q3_deck \
  --genre executive_report \
  --db lib/library.sqlite \
  --judgments lib/judgments.jsonl \
  --facts facts.json \
  --base-pptx samples/v35_showcase/templates/corp_slate_light.pptx

# 2. Step 2 · Resolve（唯一可信实体自动绑定，多候选或软召回出中文 #0..#6 联系表；缺必填实体返回退出码 5）
python tools/hermes_ppt.py resolve \
  --project work/q3_deck \
  --payload work/q3_deck/payload.json \
  --db lib/library.sqlite

# 3. Step 3 · Build（主路径 --engine html：记录选图反馈 + data-fact 零幻觉注入 + slot_map.json → visual_critic → 8 道闸门）
python tools/hermes_ppt.py build \
  --engine html \
  --project work/q3_deck \
  --html-dir work/q3_deck/html \
  --payload work/q3_deck/payload.resolved.json \
  --selections work/q3_deck/selections.json \
  --db lib/library.sqlite \
  --events lib/events.jsonl \
  -o out/q3_report.pptx \
  --facts facts.json \
  --base-pptx samples/v35_showcase/templates/corp_slate_light.pptx \
  --de-ai \
  --allow-render-skip
# 弱模型或极速草稿可切换 --engine adaptive（传 --payload，无需 --html-dir）

# 4. Step 4 · Mark-Final（对比老板终稿、防生成图洗白、换图降权、保留页自动沉淀为自建 HTML 模板、输出候选判例）
python tools/hermes_ppt.py mark-final \
  --generated out/q3_report.pptx \
  --final out/q3_report_boss_final.pptx \
  --genre executive_report \
  --db lib/library.sqlite \
  --events lib/events.jsonl \
  --slot-map work/q3_deck/slot_map.json \
  --entities entities.json \
  --save-templates
```

### 3. 路径 B：直接编译自定义 HTML 目录（底层 `ppt_gate.py`）

```bash
python tools/ppt_gate.py samples/html \
  --work-dir work_b2/ \
  -o out/deck_b2.pptx \
  --track b2 \
  --fonts samples/fonts.json \
  --allow-render-skip
```

### 4. 一键复现 1:1 样片与全量 50 项回归测试

```bash
# 重新跑一遍 --engine html 1:1 视觉优先样片与全套 50 项回归测试（含两轮连续出稿自学习闭环验收）
python samples/v35_showcase/run_v35_html_primary_demo.py
pytest -v
```

---

## 六、诚实分层退出码契约（面向 Hermes / CI 自动化）

所有 CLI 统一输出结构化 JSON 并遵守严格退出码分层，**绝不给假绿灯**：

| 退出码 | 状态 (`status`) | 含义 |
| :---: | --- | --- |
| `0` | `passed` | 全部闸门通过（出包流程下代表 PowerPoint COM 视觉渲染已实测验证，`visual_verified=true`） |
| `3` | `passed_smoke` | LibreOffice 冒烟渲染通过（仅作冒烟，不可替代 COM，`visual_verified=false`） |
| `4` | `passed_unverified` | 显式 `--allow-render-skip` 跳过视觉渲染，其余全部确定性护栏已通过（`visual_verified=false`） |
| `5` | `missing_asset` | 必需实体素材缺失（需向用户索要真图，禁止模型自行 AI 编造实体图） |
| `1` | `failed` / `needs_split` | 命中红线（空框/碰表、溢出超容、数字未锁源、缺必填图、重叠越界、包损坏、覆盖率不足等） |
| `2` | `error` | 参数或运行环境异常 |

---

## 七、仓库模块总览

| 架构模块 | 核心文件 | 职责说明 |
| --- | --- | --- |
| **Hermes 自学习总控** | [`tools/hermes_ppt.py`](./tools/hermes_ppt.py) | `prepare` / `resolve` / `build` / `mark-final` 闭环调度 CLI（优先召回自建模板、`slot_map.json`、防洗白、反馈落账） |
| **① 自建模板与判例库** | [`tools/template_store.py`](./tools/template_store.py) · [`tools/ref_ingest.py`](./tools/ref_ingest.py) · [`tools/judgment_store.py`](./tools/judgment_store.py) · [`taxonomy.json`](./taxonomy.json) | 外部/企业 `.pptx` 拆解；`visual_critic` 门禁入库的自建 HTML+SVG 模板库（按留存率排序）；可证伪判例账本（含 `retire` 退役）与 ≤300 字 `MEMORY.md` 同步 |
| **② 可信复用图库** | [`tools/library_db.py`](./tools/library_db.py) · [`tools/asset_find.py`](./tools/asset_find.py) · [`tools/pdf_figure.py`](./tools/pdf_figure.py) · [`assets/icons/`](./assets/icons/) | WAL `library.sqlite` + `events.jsonl`（全量 `rebuild`）、可信实体硬过滤、跳过烘焙底图防污染、CJK FTS5、有界选图/换图反馈、中文 `#0` 联系表、PDF 300 DPI 无损裁图、24 个 MIT SVG 图标 |
| **③ 老板终稿差异学习** | [`tools/deck_diff.py`](./tools/deck_diff.py) | 内容对齐式生成稿 vs 老板终稿结构化 Diff（跨形状名 `image_replaced` 识别、`retained_pages` 保留页识别、`proposed_rulings` 候选判例提炼） |
| **④ 混合画图法 & 评审门** | [`tools/html_fact_inject.py`](./tools/html_fact_inject.py) · [`tools/visual_critic.py`](./tools/visual_critic.py) · [`tools/adaptive_render.py`](./tools/adaptive_render.py) · [`docs/hybrid-diagram-recipes.md`](./docs/hybrid-diagram-recipes.md) | `data-fact` / `data-asset-slot` 零幻觉注入 + 图表事实解析 + Playwright 视觉密度/框协调/碰表门禁 + 弱模型 `--engine adaptive` 兜底 |
| **8 道零信任出包闸门** | [`tools/ppt_gate.py`](./tools/ppt_gate.py) · [`html_to_scene.py`](./tools/html_to_scene.py) · [`scene_to_pptx.py`](./tools/scene_to_pptx.py) · [`deck_lint.py`](./tools/deck_lint.py) · [`pptx_package_guard.py`](./tools/pptx_package_guard.py) · [`pptx_text_coverage.py`](./tools/pptx_text_coverage.py) · [`pptx_fonts.py`](./tools/pptx_fonts.py) · [`render_pptx.py`](./tools/render_pptx.py) · [`visual_diff.py`](./tools/visual_diff.py) · [`export_manifest.py`](./tools/export_manifest.py) | 单源 DOM-first 双轨编译 + 零信任确定性护栏全链路 |
| **样片与自包含测试** | [`samples/v35_showcase/`](./samples/v35_showcase/) · [`tests/`](./tests/) | 3 套企业母版 + 1:1 视觉优先成品 + 50 项回归测试（含两轮连续出稿自学习闭环验收） |
| **技能与架构规范** | [`SKILL.md`](./SKILL.md) · [`docs/hermes-adaptive-architecture.md`](./docs/hermes-adaptive-architecture.md) · [`docs/`](./docs/) | Hermes 技能入口、架构演进文档、原则 ADR、Scene 契约、DrawingML 规则与排障手册 |

---

## 🔗 友情链接

- **[LINUX DO](https://linux.do/)** — 新的理想型社区，真诚、友善、团结、专业。

## 🙏 重点致谢与许可

- **[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)**：核心架构深受 PPT Master「策略与执行分离 + 中间视觉语言经确定性 Python 编译为原生可编辑 PPTX」思路与矢量工程经验的启发。
- **[LINUX DO 社区 PPT Agent 实战分享（topic/1782304）](https://linux.do/t/topic/1782304/34)**：重点借鉴了佬关于顾问式需求调研、便利贴大纲、策划与设计分治以及 Bento Grid 卡片式布局的一线实战思路。
- 确定性护栏部分亦参考了 [forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。
- 本项目基于 [MIT License](./LICENSE) 开源。
