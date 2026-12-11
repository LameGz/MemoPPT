# agent-ppt (`agent-to-ppt-kit` v3.6.0)

> **Hermes 调度的轻量化自进化 Agent-to-PPT 闭环：视觉优先 HTML+SVG 出片 × 自建可复用模板库 × 可信找图复用与不洗白反馈回路 × 确定性可编辑 PPTX 护栏**
>
> 外部业务知识直接留在 Hermes 自有知识库里，通过结构化 `facts.json` 喂入本套件；套件本身只做好两件最轻、最稳的事：**① 视觉优先 HTML+SVG 一源出可编辑 PPTX（`data-fact` 零数字幻觉 + `visual_critic` 密度/框协调硬门 + 8 道零信任闸门）**，**② 让 Hermes 自己调度打通「学习 → 内化 → 自建模板库 → 找图复用」的跨轮自进化闭环**。

[![Version](https://img.shields.io/badge/version-3.6.0-4DA3FF)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-2DD4BF.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](./pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-50%20passed-brightgreen.svg)](./tests/test_hermes_v35.py)

---

## 一、为什么要做 v3.5？解决什么真实痛点？

日常用 Agent 做 PPT，常见三种翻车：
1. **整页截图贴图**：看着像回事，老板一说“把第三页数字改一下、卡片往左挪一点”，全得推倒重来；
2. **让模型手写整页 HTML/SVG**：模型一多写两句话就压字、超界、中文字体回退宋体，还容易把源材料里没有的数字编上页；
3. **套不了公司模板、找不对自家产品图**：每次从白板开新稿，公司母版 Logo 和深浅色主题挂不上去；本地几千张产品图全靠文件名或 VLM 瞎猜，动不动把竞品图或错型号塞进正式 BP。

`agent-ppt` v3.6.0 收敛出**三大支柱 + 轻量化 Hermes 闭环调度**（不重造重型知识库，直接对接 Hermes 自有知识库输出 `facts.json`）：
- **支柱一（自建 HTML+SVG 模板库与可证伪判例：`template_store.py` + `ref_ingest.py` + `judgment_store.py`）**：老板拍板保留的 HTML+SVG 版式（保留 `data-fact` / `data-asset-slot` 占位槽、通过 `visual_critic` 实测门禁）在 `mark-final --save-templates` 时自动入库；下一次 `prepare` 按体裁优先召回老板留存率最高的自建模板（并按体裁过滤自带样稿，不再把不相关体裁全倒进上下文）；过时判例支持 `judgment_store.py retire` 干净退役并保留审计记录，同步进 Hermes `MEMORY.md` 的指针块硬控在 **≤300 字符**。
- **支柱二（视觉优先 HTML+SVG 主引擎 + `visual_critic` 密度/框协调门）**：主路径 `--engine html` 让模型基于 `prepare` 自动生成的 `tokens.css`、自建模板与构图配方撰写高密度编辑式 HTML+SVG，通过 [`html_fact_inject.py`](./tools/html_fact_inject.py) 自动注入 `<span data-fact="F12" data-fact-mode="split">`、`{"fact": "F12"}` 图表与 `<img data-asset-slot="p01">`（保零数字幻觉与跨平台 `file:///` 安全路径），图示采用 **HTML `<div>` 节点文字 + 无字 `<svg>` 连线** 兼得丰富信息图与 `native_char_ratio = 1.0`，出包前由 [`visual_critic.py`](./tools/visual_critic.py) 实测拦截空框悬浮、大片死空白、标签脱节与表格碰撞；[`adaptive_render.py`](./tools/adaptive_render.py) 作为 `--engine adaptive` 兜底服务弱模型或极速草稿。
- **支柱三（可信找图复用 + 防信任洗白反馈闭环：`library_db.py` + `deck_diff.py`）**：[`library_db.py`](./tools/library_db.py) 用单一 WAL `library.sqlite` + 追加式 `events.jsonl`（支持全量 `rebuild` 重放实体确认、找图反馈与自建模板）管齐本地实拍图与历史 PPTX 前景实拍图（自动跳过 Track B2 全画幅烘焙底图防污染）；实体硬过滤只认**可信来源**（`user` / `pptx_context` / 显式 `path_rule`）；联系表选图（`#1..#6` / `#0` 拒选）与老板删旧贴新换图（`deck_diff.py` 跨形状名识别 `image_replaced`）只微调有界排位分（`[-24, +12]`），**永不升级实体信任**；`build` 自动输出 `slot_map.json`，`mark-final` 据此严格阻止把生成稿里的软匹配图洗白为可信 `pptx_context`，同时放行老板手工新贴的真图。

---

## 二、实测样片（`--engine html` 视觉优先主引擎 1:1 成品 & 选图联系表）

以下 3 页 1:1 原尺寸对照成品（整包 [`html_primary_3slides_b2.pptx`](./samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)，**792.6 KB**，`native_char_ratio = 1.0`，`rasterized_diagram_chars = 0`，`visual_critic` 有效墨迹活跃率 **`0.951`**）由 `hermes_ppt.py prepare → resolve → build --engine html` 全链路真实跑出（复现脚本：[`samples/v35_showcase/run_v35_html_primary_demo.py`](./samples/v35_showcase/run_v35_html_primary_demo.py)）：

### 1. 高管经营复盘（KPI 缎带 + 原生明细表 + 管理决议）
![Slide 01 Executive Scorecard 1:1](samples/v35_showcase/html_primary/slide_01_exec_1x1.png)

### 2. 硬核科技 BP（混合可编辑架构图 `<div>` 节点 + 无字 `<svg>` 箭线 + 实拍溯源图）
![Slide 02 Nebula-X3 Hybrid Architecture 1:1](samples/v35_showcase/html_primary/slide_02_bp_hybrid_1x1.png)

### 3. 咨询战略与 ROI 执行页（原生柱状图 + 紧贴内容锚点卡 + 开放细线动作清单）
![Slide 03 Meridian Consulting ROI & Plan 1:1](samples/v35_showcase/html_primary/slide_03_consulting_1x1.png)

<details>
<summary>点击展开：3 套可挂载企业 `.pptx` 母版 + `--engine adaptive` 弱模型兜底 3 册样片对比</summary>

复现脚本：[`samples/v35_showcase/run_v35_showcase.py`](./samples/v35_showcase/run_v35_showcase.py)

![v3.5.0 3 Templates x 4 Archetypes Showcase](samples/v35_showcase/v35_templates_gallery.png)

| 成品 Deck | 挂载企业母版 (`--base-pptx`) | 页数 | 体积 | `native_char_ratio` | 关键验证点 |
| --- | --- | :---: | :---: | :---: | --- |
| [`deck_executive_q3.pptx`](./samples/v35_showcase/deck_executive_q3.pptx) | [`corp_slate_light.pptx`](./samples/v35_showcase/templates/corp_slate_light.pptx)（浅灰蓝高管母版） | 5 | **491.5 KB** | **1.0** | 顶部统一 KPI 缎带 + 明细台账 + 唯一可信实体自动绑定 + `mark-final` 老板终稿 Diff |
| [`deck_bp_dark.pptx`](./samples/v35_showcase/deck_bp_dark.pptx) | [`corp_midnight_dark.pptx`](./samples/v35_showcase/templates/corp_midnight_dark.pptx)（深空暗色母版） | 4 | **400.2 KB** | **1.0** | 自动解析 `<p:clrMap bg1="dk1" tx1="lt1">` 反转暗色主题 + 3 候选中文联系表选 `#1` |
| [`deck_consulting_strategy.pptx`](./samples/v35_showcase/deck_consulting_strategy.pptx) | [`corp_warm_consulting.pptx`](./samples/v35_showcase/templates/corp_warm_consulting.pptx)（暖石咨询母版） | 4 | **154.2 KB** | **1.0** | 弱模型快速草稿兜底路径验证 |

</details>

> **诚实边界披露**：上述成品在无桌面版 PowerPoint COM 的环境下通过 `--allow-render-skip` 完成全部确定性闸门（`status="passed_unverified"`，退出码 `4`，`visual_verified=false`）；展示图来自 Playwright 1:1 基准渲染图（`ref_*.png`）。在安装了桌面版 PowerPoint 的 Windows 环境去掉 `--allow-render-skip` 即可启用 PowerPoint COM 真机渲染与分块 SSIM 视觉闸（退出码 `0`，`visual_verified=true`）。

### 2. 真实中文选图联系表（带 `#0 = REJECT ALL` 防硬凑机制）

当 `hermes_ppt.py resolve` 查到某实体有多张可信候选图（或仅有软文本召回）时，绝不替用户瞎猜，而是自动生成按目标槽位比例裁切、外置编号条不压画面的选图联系表；选 `#0` 即显式拒绝全部候选并向用户索要真图：

![Real CJK Contact Sheet Demo](samples/v35_showcase/v35_contact_sheet_demo.png)

> 生成产物：[`samples/v35_showcase/v35_contact_sheet_demo.png`](./samples/v35_showcase/v35_contact_sheet_demo.png)（由 Deck B `resolve` 步骤直接生成，通过 `selections.json: {"p03": 1}` 选中 `#1` 后写入原生可替换 `p:pic`）。

### 3. 扩展样片（高定制自由 HTML 轨 & 复杂脚本计算 SVG）

除了 v3.5 自适应模板引擎，底层 DOM-first 双轨编译器（`ppt_gate.py`）依然完整支持自由定制 HTML（如发布会/科研/硬核芯片架构页）：

<details>
<summary>点击展开：6 大体裁压测套 + 复杂工程 SVG 样片 + 基础三场景样稿</summary>

- **6 大体裁自由 HTML 全链路压测**（科研 / BP / 汇报 / 宣传 / 商业 / 技术 · Track B2 仅 **357.7 KB**，`native_char_ratio = 1.0`）：[`genres_6_track_b2.pptx`](./samples/genres_suite/genres_6_track_b2.pptx) · [源码目录](./samples/genres_suite/html/)
  ![6-Genre Benchmark Gallery](samples/genres_suite/genres_6_gallery.png)
- **复杂工程图示（脚本从结构化数据算 SVG 坐标，禁 LLM 手敲）**：[`complex_showcase_b2.pptx`](./samples/showcase_svg/complex_showcase_b2.pptx)（2 页 **263.1 KB**，`native_char_ratio = 1.0`） · [复现脚本](./samples/showcase_svg/generate_showcase.py)

| AI 加速 SoC 芯片拓扑 + 吞吐图 | 竞争象限气泡矩阵 + 六维雷达图 |
| :---: | :---: |
| ![SoC Architecture](samples/showcase_svg/build_b2/ref/ref_01.png) | ![Quadrant & Radar](samples/showcase_svg/build_b2/ref/ref_02.png) |

</details>

---

## 三、核心架构与 3 步闭环

```mermaid
flowchart LR
    subgraph P0["轻量经验与资产库 (library.sqlite + events.jsonl + judgments.jsonl)"]
        A1["本地实拍图库 / 历史 PPTX<br/>可信实体源硬过滤 + CJK FTS5<br/>选图/换图有界排位反馈 [-24,+12]"]
        A2["自建 HTML+SVG 模板库<br/>template_store.py<br/>按体裁+老板留存率优先召回"]
        A3["判例台账 judgments.jsonl<br/>retire 退役 + &lt;=300字指针同步"]
    end

    subgraph P1["Hermes 闭环调度总控 (hermes_ppt.py)"]
        S1["Step 1 · prepare<br/>优先召回自建模板 + tokens.css<br/>接收 Hermes 知识库 facts.json"]
        S2["Step 2 · resolve<br/>唯一可信实体自动绑定<br/>多候选/软命中出 #0..#6 联系表"]
        S3["Step 3 · build --engine html<br/>记录选图反馈 + data-fact 注入<br/>visual_critic → 8道闸门 + slot_map"]
        S4["Post · mark-final --save-templates<br/>防信任洗白 + 换图降权<br/>老板保留页自动沉淀为自建模板"]
    end

    P0 --> S1 --> S2 --> S3 --> S4
    S4 -.->|"模板/排位自动闭环 · 判例人工确认写回"| P0
```

### 不可调换的 8 道零信任出包闸门（`tools/ppt_gate.py`）

无论上游是 `adaptive_render.py` 还是手写自由 HTML，进入出包阶段一律视作不可信输入，按固定顺序过闸：
1. **`html_to_scene.py`**：Playwright（1280×720，默认 `2.0×` → 2560×1440）提取 `scene.json`；`<img>` 转原生 `p:pic`，标准 `box-shadow` 转 `a:outerShdw`，毛玻璃卡片拆为可随文字整体移动的 `p:grpSp` 局部面板（彻底消灭拖拽“幽灵底影”），校验严格 6 类图表 JSON，提取 `<aside data-ppt="notes">` 演讲者备注。
2. **`asset_provenance`**：存在 `assets.json` 时自动触发，校验实景照片 SHA-256 与分辨率下限，**拦截把 AI 生成图冒充真实实体**。
3. **`deck_lint.py`**：导出前拦截文本/Bento 重叠、角色最小字号、禁 `text-align: justify`、禁用词、`--de-ai` 去 AI 腔、`--fact-lock` 跨正文/表格/图表/备注全量数字锁、以及 `--layout-contract` 正向几何约束。
4. **`scene_to_pptx.py`**：单源发射 Track A（整页光栅）或 Track B2（可编辑混合活字）；支持 `--base-pptx` 挂载企业母版（保留母版背景/Logo 与 `<a:schemeClr>` 主题色绑定）及**人工修改防覆盖锁**（目标文件被外部改过且未传 `--force-overwrite` 时拒绝覆写）。
5. **`pptx_package_guard.py`**：纯 stdlib 零依赖包体检（ZIP CRC、重名成员、XML/`.rels` 断链、`[Content_Types].xml`、单页重复 `cNvPr@id`、画布比例、媒体体积、逐页依赖闭包 SHA-256 指纹）。
6. **`pptx_text_coverage.py`**：两阶段单位消费多重集逐字核对 + 原生图表 `<c:numCache>` 数值核对 + 演讲者备注核对 + 字符加权 `native_char_ratio` 与光栅 SVG 文字诚实披露。
7. **`render_pptx.py` + `visual_diff.py`**：Windows PowerPoint COM 真机渲染与分块 SSIM 热力图（退出码 `0`）；LibreOffice 降级仅作冒烟（退出码 `3`，`visual_verified=false`）；跳过渲染显式标 `passed_unverified`（退出码 `4`）。
8. **`export_manifest.py`**：生成跨机器可移植的相对路径 SHA-256 防篡改清单。

> 完整架构设计与三模型共识方案见 [`docs/hermes-adaptive-architecture.md`](./docs/hermes-adaptive-architecture.md) 与 [`SKILL.md`](./SKILL.md)。

---

## 四、快速上手

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
# 如在 Windows 上启用 PowerPoint COM 真机视觉验收，额外安装：
pip install pywin32
```

### 2. 路径 A：推荐走 v3.5 Hermes 三步自适应管线（挂载企业母版 + 事实锁 + 资产库）

```bash
# 0. 初始化资产库（只需扫一次或增量执行，自动跳过 OneDrive 云占位文件）
python tools/library_db.py ingest-assets --db lib/library.sqlite --root photos/ --entities entities.json
# 可选：反刍历史好 PPT 里的实拍图（pptx_context）与精选版式原型
python tools/library_db.py ingest-pptx --db lib/library.sqlite history.pptx --genre executive_report --curate-pages 2,5 --entities entities.json

# 1. Step 1 · Prepare（一次拿齐词表、85% 字符预算、母版主题/安全区、Top-3 判例与事实摘要）
python tools/hermes_ppt.py prepare \
  --project work/q3_deck \
  --genre executive_report \
  --db lib/library.sqlite \
  --judgments lib/judgments.jsonl \
  --facts facts.json \
  --base-pptx samples/v35_showcase/templates/corp_slate_light.pptx

# 2. Step 2 · Resolve（校验 payload，唯一可信实体自动绑定，多候选或软召回出中文 #0..#6 联系表）
python tools/hermes_ppt.py resolve \
  --project work/q3_deck \
  --payload work/q3_deck/payload.json \
  --db lib/library.sqlite

# 3. Step 3 · Build（主路径 --engine html：记录选图反馈 + 注入 data-fact/溯源图 + 输出 slot_map.json → visual_critic → 8 道闸门）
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

# 4. Post · Mark-Final（老板定稿 Diff、防生成图信任洗白、换图自动降权、保留页自动沉淀为自建 HTML 模板）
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

### 4. 一键复现 1:1 视觉优先样片与全量 50 项回归测试

```bash
# 重新跑一遍 --engine html 1:1 视觉优先样片与全套 50 项回归测试（含两轮连续出稿自学习闭环验收）
python samples/v35_showcase/run_v35_html_primary_demo.py
pytest -v
```

---

## 五、诚实分层退出码契约（面向 Agent / CI 自动化）

所有 CLI 统一输出结构化 JSON 并遵守严格退出码分层，**绝不给假绿灯**：

| 退出码 | 状态 (`status`) | 含义 |
| :---: | --- | --- |
| `0` | `passed` | 全部闸门通过（出包流程下代表 PowerPoint COM 视觉渲染已实测验证，`visual_verified=true`） |
| `3` | `passed_smoke` | LibreOffice 冒烟渲染通过（仅作冒烟，不可替代 COM，`visual_verified=false`） |
| `4` | `passed_unverified` | 显式 `--allow-render-skip` 跳过视觉渲染，其余全部确定性护栏已通过（`visual_verified=false`） |
| `5` | `missing_asset` | 必需实体素材缺失（需向用户索要真图，禁止模型自行 AI 编造实体图） |
| `1` | `failed` / `needs_split` | 命中红线（溢出超容、数字未锁源、缺必填图、重叠越界、包损坏、覆盖率不足等） |
| `2` | `error` | 参数或运行环境异常 |

---

## 六、仓库模块总览

| 层级 | 模块 | 说明 |
| --- | --- | --- |
| **Hermes 总控** | [`tools/hermes_ppt.py`](./tools/hermes_ppt.py) | `prepare` / `resolve` / `build` / `mark-final` 闭环批处理总控 CLI（优先召回自建模板、`slot_map.json`、防洗白、反馈落账） |
| **自建模板库** | [`tools/template_store.py`](./tools/template_store.py) | 基于 `library.sqlite` + `events.jsonl` 的可复用 HTML+SVG 模板库（`visual_critic` 门禁、槽位提取、拉普拉斯平滑留存率排序、`retire`） |
| **HTML 视觉主引擎 & 评审门** | [`tools/html_fact_inject.py`](./tools/html_fact_inject.py) · [`tools/visual_critic.py`](./tools/visual_critic.py) · [`docs/hybrid-diagram-recipes.md`](./docs/hybrid-diagram-recipes.md) | 自由 HTML `data-fact` / `data-asset-slot` 零幻觉注入 + 图表事实解析 + Playwright 视觉密度/框内空洞/标签脱节/表格碰撞门禁 |
| **兜底模板引擎** | [`tools/adaptive_render.py`](./tools/adaptive_render.py) | 弱模型 / 极速草稿兜底（`--engine adaptive`）+ `--base-pptx` `tokens.css` 主题与安全区推导 |
| **共享资产库** | [`tools/library_db.py`](./tools/library_db.py) | WAL `library.sqlite` + `events.jsonl`、可信实体硬过滤、跳过烘焙底图防污染、CJK FTS5、有界选图/换图排位反馈、HSV+dHash 连拍折叠、中文 `#0` 联系表、`forget-deck`、`rebuild` |
| **定稿学习** | [`tools/deck_diff.py`](./tools/deck_diff.py) | 内容对齐式生成稿 vs 老板终稿结构化 Diff（含跨形状名删旧贴新 `image_replaced`、`retained_pages` 与结构化 `proposed_rulings`） |
| **统一词表** | [`taxonomy.json`](./taxonomy.json) · [`tools/_taxonomy.py`](./tools/_taxonomy.py) | 全仓唯一的 `genres` / `intents` / `archetypes` / `entity_sources` 规范 |
| **拆解与记忆** | [`tools/ref_ingest.py`](./tools/ref_ingest.py) · [`tools/judgment_store.py`](./tools/judgment_store.py) | 纯 stdlib `.pptx` 高精度拆解；可证伪判例账本（含 `retire` 退役）与 ≤300 字 Hermes `MEMORY.md` 同步 |
| **单点素材工具** | [`tools/asset_find.py`](./tools/asset_find.py) · [`tools/pdf_figure.py`](./tools/pdf_figure.py) · [`assets/icons/`](./assets/icons/) | 本地素材溯源、PyMuPDF 图注定位与 300 DPI 无损裁图、24 个离线 MIT SVG 图标 |
| **编译与 8 道闸门** | [`tools/ppt_gate.py`](./tools/ppt_gate.py) · [`html_to_scene.py`](./tools/html_to_scene.py) · [`scene_to_pptx.py`](./tools/scene_to_pptx.py) · [`deck_lint.py`](./tools/deck_lint.py) · [`pptx_package_guard.py`](./tools/pptx_package_guard.py) · [`pptx_text_coverage.py`](./tools/pptx_text_coverage.py) · [`pptx_fonts.py`](./tools/pptx_fonts.py) · [`render_pptx.py`](./tools/render_pptx.py) · [`visual_diff.py`](./tools/visual_diff.py) · [`export_manifest.py`](./tools/export_manifest.py) | 单源 DOM-first 双轨编译 + 零信任确定性护栏全链路 |
| **样片与测试** | [`samples/v35_showcase/`](./samples/v35_showcase/) · [`tests/`](./tests/) | 3 套可挂载企业模板 + 1:1 视觉优先成品 + 50 项自包含回归测试（含两轮连续出稿自学习闭环验收） |
| **规范文档** | [`SKILL.md`](./SKILL.md) · [`docs/hermes-adaptive-architecture.md`](./docs/hermes-adaptive-architecture.md) · [`docs/`](./docs/) | Hermes 技能规范、v3.5 三支柱收敛架构、原则 ADR、Scene 契约、DrawingML 规则与排障手册 |

---

## 🔗 友情链接

- **[LINUX DO](https://linux.do/)** — 新的理想型社区，真诚、友善、团结、专业。

## 🙏 重点致谢与许可

- **[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)**：核心架构深受 PPT Master「策略与执行分离 + 中间视觉语言经确定性 Python 编译为原生可编辑 PPTX」思路与矢量工程经验的启发。
- **[LINUX DO 社区 PPT Agent 实战分享（topic/1782304）](https://linux.do/t/topic/1782304/34)**：重点借鉴了佬关于顾问式需求调研、便利贴大纲、策划与设计分治以及 Bento Grid 卡片式布局的一线实战思路。
- 确定性护栏部分亦参考了 [forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。
- 本项目基于 [MIT License](./LICENSE) 开源。
