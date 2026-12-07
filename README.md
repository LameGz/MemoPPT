# agent-ppt (Agent-to-PPT Kit v2)

[![Version](https://img.shields.io/badge/version-2.0.0-4DA3FF)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-2DD4BF.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](./pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-16%20passed-brightgreen.svg)](./tests/test_kit_v2.py)

> **让 AI Agent 产出真正达到“设计稿美学基准 + 工程级确定性验收 + 真可编辑 DrawingML”的演示文稿系统。**

绝大多数 Agent-to-PPT 方案要么沦为“纯代码拼简陋色块（可编辑但丑）”，要么沦为“网页截图贴图（好看但不可编辑、丢字/压字无人兜底）”。`agent-ppt` 不是一个单一的转换脚本，而是一套经过真机 A/B 实测与对抗审计打磨出的 **五层架构 × 八阶段确定性管线** 工程体系：

- **决断层（Decision & Governance Layer）**：判例驱动规则 + 单页试排闸 + 按页定规（Detail-by-Job）+ 双轨路由；
- **感知与分层提取层（Perception & Extraction Layer）**：HTML 单一真源 → Playwright DOM/样式/`innerText` 采集 → 原生/烘焙自动分类 → 显式 `scene.json` IR；
- **出图与编译层（Emission & OOXML Synthesis Layer）**：`scene.json` 双轨发射 + 抖动 JPEG 4:4:4 去重底图入 `p:bg` + DrawingML 卡片成组/自动换行/原生表/原生图表 + 东亚字形三槽 XSD 精确编译；
- **确定性审核层（Deterministic Audit & Guardrail Layer）**：五道硬程序闸门（前置重叠 Lint → 包级 OOXML 体检 → 单位消费多重集覆盖率 → COM 真机渲染与逐框 SSIM 视觉闸 → SHA-256 防篡改溯源清单）；
- **总控与对抗验证层（Orchestration & Verification Layer）**：不可重排闸序总控 `ppt_gate.py` + 16 项程序化畸形 PPTX 对抗回归测试。

---

## 🖼️ 实测出片效果（3 页原创 MIT 多场景样稿）

样稿覆盖真实汇报中最容易翻车的 3 类版式：**高对比 KPI 卡片、多行正文 + 原生表格、毛玻璃（`backdrop-filter`）+ 原生可编辑柱状图**。3 页全量走完 B2 管线后整包仅 **128.3 KB**（对比 v1 单页 PNG 底图 1.72 MB、Track A 3 页 2.94 MB），字符原生可编辑比 **`native_char_ratio = 1.0`**：

| Slide 01 · 双轨 KPI 对比卡 | Slide 02 · 多行正文 + 原生表格 | Slide 03 · 毛玻璃烘焙 + 原生图表 |
| :---: | :---: | :---: |
| ![Slide 01](samples/build_b2/ref/ref_01.png) | ![Slide 02](samples/build_b2/ref/ref_02.png) | ![Slide 03](samples/build_b2/ref/ref_03.png) |

---

## 🏗️ 系统全景：五层架构与八阶段确定性管线

```mermaid
flowchart TB
    subgraph L1["1. 决断层 (Decision & Governance Layer)"]
        P1["判例/ADR 机器可读规则<br/>P1 美学基准 · P2 禁降级资产 · P3 单源 IR"]
        TRIAL["单页试排闸 (First-Pass Trial)<br/>先做最难页过闸再扩全稿"]
        ROUTER{"双轨路由决策<br/>Track A 默认光栅 | Track B2 按需活字"}
        P1 --> TRIAL --> ROUTER
    end

    subgraph L2["2. 感知与提取层 (Perception & Extraction Layer)"]
        HTML["HTML/CSS 唯一真源 (1280×720)"]
        PW["html_to_scene.py (Playwright @1.5x -> 1920×1080)<br/>等待 fonts.ready · 采 Range.getClientRects · 读渲染态 innerText"]
        CLS["原生/烘焙自动分类器 (Native vs Bake)<br/>纯色/渐变/表/图 -> Native | blur/光晕/纹理 -> Bake"]
        BAKE["非破坏性双态截底 + 抗色带管线<br/>注入 visibility:hidden · ±1 LSB 抖动 · JPEG Q88 4:4:4 · SHA-256 去重"]
        IR[("scene.json (显式 IR)<br/>+ backgrounds/bg_*.jpg + ref/ref_*.png")]
        HTML --> PW --> CLS --> BAKE --> IR
    end

    subgraph L3["3. 出图与编译层 (Emission & OOXML Synthesis Layer)"]
        EMIT["scene_to_pptx.py (python-pptx + lxml)"]
        TA["Track A: 16:9 高分全幅光栅 PPTX"]
        TB2["Track B2: p:bg 锁定底图 + p:grpSp 成组卡片<br/>wrap=square/+6%+2pt · 原生 a:tbl · 原生 Chart · Theme 三槽字体"]
        FONT["pptx_fonts.py (lxml 写库)<br/>theme1.xml 写入 + 严格 ECMA-376 XSD 顺序补写 a:ea"]
        EMIT --> TA
        EMIT --> TB2 --> FONT
    end

    subgraph L4["4. 确定性审核层 (Deterministic Audit & Guardrail Layer · 五道硬闸)"]
        G1["闸 1 · deck_lint.py<br/>成对文本框重叠 / 角色最小字号 / 禁 justify / 禁词"]
        G2["闸 2 · pptx_package_guard.py (stdlib)<br/>ZIP/XML/断链/Content_Types/重复ID/溢出/视觉指纹"]
        G3["闸 3 · pptx_text_coverage.py<br/>单位消费多重集匹配 / 字符加权 native_char_ratio / 空白页拦截"]
        G4["闸 4 · render_pptx.py + visual_diff.py<br/>Windows PowerPoint COM 真机渲染 + 全局/逐框 SSIM + 热力图"]
        G5["闸 5 · export_manifest.py<br/>源码/IR/底图/PPTX/逐页依赖闭包指纹 SHA-256 防篡改"]
    end

    subgraph L5["5. 总控与对抗验证层 (Orchestration & Verification Layer)"]
        GATE["ppt_gate.py · 不可重排闸序总控 -> audit/gate.json"]
        TEST["tests/make_fixtures.py + test_kit_v2.py · 16 项畸形 PPTX 对抗回归"]
    end

    ROUTER --> HTML
    IR --> G1 --> EMIT
    EMIT --> G2 --> G3 --> G4 --> G5
    GATE -.编排与审计留痕.-> L2
    GATE -.编排与审计留痕.-> L4
```

> 更细粒度的底层数据结构与算法推演见 [docs/architecture.md](./docs/architecture.md)。

---

## 🔬 五大核心层技术深挖

### 一、决断层（Decision & Governance Layer）

解决的核心问题：**“什么时候该出图、什么时候该出活字、如何防止工具链反向拉低设计水准？”**

1. **判例固化为机器可读策略（[docs/principles.md](./docs/principles.md)）**：
   - **P1（美学基准裁决）**：真实 A/B 对比证明，受众偏好 Track A 并非因为“图片本身更好”，而是因为 HTML 保留了氛围光晕、渐变层次与细腻字重。因此确立默认策略：`default_track=html_raster; native_track=on_request; native_track_requires=atmosphere_baked && gate_pass`。
   - **P2（设计资产零降级红线）**：禁止为了迁就某个 PPT 导出器，把高质感原稿退化成纯色扁平重制稿（B1 已被实测否决）。凡走活字轨，必须通过混合烘焙保住氛围资产。
   - **P3（单一真源 IR 原则）**：v1 时代“先写 HTML、再手动隐字截底图、再人工手写一份 SVG”导致双源维护漂移；v2 用 `scene.json` 彻底打通单一真源。
2. **单页试排闸（First-Pass Trial Gate）**：20~30 页长稿绝不一口气盲跑。先挑版式最复杂的一页走完完整管线与真机渲染，确认字体、字重、换行与视觉差达标、锁定 `fonts.json` 规范后再扩全稿。
3. **按页面任务裁剪规格（Detail-by-Job）**：证据/数据页强制检查图表完整性与阅读层级，艺术封面页侧重字体系统与光影氛围，不搞形式主义的全项 checklist。

---

### 二、感知与分层提取层（Perception & Extraction Layer）

核心实现：[`tools/html_to_scene.py`](./tools/html_to_scene.py) ｜ 契约规范：[`docs/scene-contract.md`](./docs/scene-contract.md)

1. **浏览器态真值采集（杜绝静态正则/剥标签失真）**：
   - 在固定 `1280×720` 视口（`device_scale_factor=1.5` 输出 `1920×1080`）下等待 `document.fonts.ready`；
   - 文本真值读取浏览器渲染态 **`innerText`**（自动把 CSS `text-transform: uppercase`、伪元素与 `display:none` 的最终视觉结果固化进 IR）；
   - 通过 `Range.getClientRects()` 对每个文本节点的真实客户端矩形按 Y 轴聚类，精确测算**实际视觉行数与最大行宽**。
2. **原生 vs 烘焙自动分类器（Native-vs-Bake Classifier）**：
   - 结合显式 `data-ppt` 属性（`card` / `native` / `banner` / `chart` / `diagram` / `bake` / `ignore`）与自动 CSS 样式探测：
   - **纯原生发射**：叶子文本、仅含纯色/线性渐变/圆角/边框的卡片、`<table>`、`data-ppt="chart"`；
   - **自动混合分层（毛玻璃闭环）**：当卡片带有 `backdrop-filter`、`filter`、模糊 `box-shadow`、`radial-gradient`、`mask` 或 `mix-blend-mode` 时，自动标为 `baked_panel: true`——**玻璃模糊面板留在底图烘焙，内部文案自动走 `text-only` 隐字模式并以原生文本框叠加**，既不丢毛玻璃质感、又不重影、还能改字。
3. **非破坏性双态截底 + 抗色带压缩管线**：
   - 无需改动原 HTML 源码，直接向页面注入临时 `<style>` 对 Native 节点施加 `visibility: hidden !important`，截出纯氛围底图；
   - **暗色渐变抗条带（Anti-Banding）**：8-bit 暗蓝/暗灰渐变直接转 JPEG 极易出现色带断层。管线对 RGB 像素施加确定性种子（`seed=42`）的 **`±1 LSB` 细微抖动噪声**，再以 **JPEG Q88 + `subsampling=0`（4:4:4 色度不降采样）** 编码；
   - **SHA-256 内容寻址去重**：相同氛围的页面自动复用同一张底图文件（本仓库 3 页样稿自动去重为 2 张底图：57.5 KB + 48.6 KB，较 v1 单页 1.72 MB PNG 缩减 **30×**）。

---

### 三、出图与 OOXML 编译层（Emission & OOXML Synthesis Layer）

核心实现：[`tools/scene_to_pptx.py`](./tools/scene_to_pptx.py) · [`tools/pptx_fonts.py`](./tools/pptx_fonts.py) ｜ 规范：[`docs/drawingml-rules.md`](./docs/drawingml-rules.md)

1. **防误触背景架构（`p:bg` 替代 `p:pic`）**：
   - 烘焙底图不作为普通图片插在顶层形状树（防止用户在 PPT 里一拖就把背景拖跑），而是写入 `<p:cSld><p:bg><p:bgPr><a:blipFill>`，并跨页共享同一个底层 `image_part` 关系，包内零重复。
2. **真可编辑排版规则（告别“伪可编辑”）**：
   - **坐标换算**：1280×720 → 12192000×6858000 EMU（`screen16x9`），严格满足 `1 px = 0.75 pt = 9525 EMU`；
   - **智能换行与冗余缓冲**：默认全部 `wrap="square"`，并在实测宽上叠加 **`× 1.06 + 2pt`** 水平冗余吸收 Chromium 与 PowerPoint 的字体度量差异（居中对齐按原中点对称外扩）；仅当 `role ∈ {label, kpi}` 且单行 ≤ 24 字符时才启用 `wrap="none"` + `<a:spAutoFit/>`；**严禁 `<a:normAutofit/>`**（防 PowerPoint 静默缩字）；
   - **卡片真成组（Grouping）**：单文本卡片把文案直接写进卡片形状的 `<p:txBody>`（按 CSS padding 设边距，缩放卡片文字自动随动换行）；多文本卡片自动计算外接框与 `chOff/chExt`、分配唯一 `cNvPr@id`，包裹为 `<p:grpSp>` 并赋予语义名称（如 `s01/card-track-b2/kpi-2`）；
   - **原生表与原生图表**：`<table>` 直出 `<a:tbl>`（保留列宽、行高、表头加粗与半透明背景填充）；`data-ppt="chart"` 读取 JSON 载荷直出 `python-pptx` 原生可编辑图表（含系列色与暗色网格/坐标轴）。
3. **东亚字形三槽与 OOXML XSD 合规写入**：
   - DrawingML 每个 run 有 `latin` / `ea` / `cs` 三个独立字体槽，缺省 `a:ea` 是中文字体在实机回退成宋体（SimSun）的病根；
   - **主题优先 + 局部补写**：`scene_to_pptx.py` 与 `pptx_fonts.py --theme` 直接改写 `ppt/theme/theme1.xml` 的 `majorFont`/`minorFont`（含 `script="Hans"`），run 绑定 `+mj-*`/`+mn-*` 实现一键换字体；特殊形状/表格/无 `<a:rPr>` 裸 run 通过 `pptx_fonts.py --map` 精确补齐；
   - **字重阶梯**：`100–300` 映射 `light_face`、`600–700` 写 `b="1"`、`800–900` 映射 `heavy_face`（无 Heavy 字族时由 `deck_lint.py` 提前预警）；
   - **为什么写 XML 必须用 `lxml`**：Python 标准库 `xml.etree.ElementTree` 写出时会丢弃仅出现在 `mc:Ignorable="p14 ..."` 属性中的命名空间前缀声明，引发 PowerPoint 修复提示；且 `pptx_fonts.py` 使用完整 22 节点 **ECMA-376 `CT_TextCharacterProperties` XSD 顺序表**插入节点，保证 `<a:ea>` 永远位于 `<a:rtl>` 之前。

---

### 四、确定性审核层（Deterministic Audit & Guardrail Layer · 五道硬程序闸）

核心设计原则：**验收绝不看 Agent 自报，只认确定性程序输出。** 全部工具共享退出码 **`0` 通过 / `1` 失败 / `2` 异常** 与统一 JSON 信封 `{tool, version, status, problems[], warnings[], metrics{}}`。

| 闸序 | 工具 | 核心技术机制与拦截的经典事故 |
| :---: | --- | --- |
| **闸 1** | [`deck_lint.py`](./tools/deck_lint.py) | **导出前版式与口径闸**：直接审 `scene.json`。通过**成对文本框重叠检测**（重叠面积占较小框 > 8% 即阻断）在导出前拦截“横幅压住页脚”等布局事故；同时校验角色最小字号、禁 `text-align: justify`、越界文本、Heavy 字重降级、字体白名单与可配置禁用词。 |
| **闸 2** | [`pptx_package_guard.py`](./tools/pptx_package_guard.py) | **零依赖（stdlib）OOXML 包级体检闸**：单遍解析全包 XML/`.rels`；检查 ZIP CRC 与重名成员、OPC 内部关系断链（支持 URL `%20` 解码与 `#fragment` 剥离）、**`[Content_Types].xml` 全包覆盖校验（含 `_rels/.rels` dotfile 特判）**、**单页重复 `cNvPr@id`**（PowerPoint 修复弹窗头号诱因）、画布比例 `1e-4` 相对容差（兼容 305-EMU 导出偏移）、单图/总媒体体积预算、穿透 `p:sp`/`p:grpSp`/`a:tbl`/`mc:AlternateContent` 的继承字号与宽高溢出启发式，并输出**逐页依赖闭包 SHA-256 视觉指纹**。断链或 `cy=0` 时安全输出 `status: failed` JSON，绝不异常崩溃。 |
| **闸 3** | [`pptx_text_coverage.py`](./tools/pptx_text_coverage.py) | **单位消费多重集文本覆盖闸**：彻底废除会被子串碰撞绕过的扁平 `str.count()`——采用**两阶段单位消费算法**（Phase 1 精确段落/单元格 1 对 1 消费 → Phase 2 剩余缓冲最长优先无重叠切片消费），删除与主标题重叠的核心 KPI 大字（如 `"百万年"`/`"千年"`）100% 检出；穿透读取形状、表格单元格与原生图表 XML（`ppt/charts/chart*.xml` 的 `<a:t>` 与 `<c:strCache>`）；按字符数加权计算 **`native_char_ratio`**（堵死“整页贴图 + 1 个原生页码 = 1.0”漏洞）；严格区分 `blank_pages`（0 图 0 字直接 FAIL）与 `image_embedded_pages`，并反向告警无源码对应的残留占位文案。 |
| **闸 4** | [`render_pptx.py`](./tools/render_pptx.py) + [`visual_diff.py`](./tools/visual_diff.py) | **真机渲染 + 确定性视觉闸**：优先调 Windows **PowerPoint COM**（`win32com`）导出真值 PNG（可选 `--embed-fonts` 嵌入 TrueType 子集）；无 COM 时自动降级 LibreOffice `soffice --headless` → PDF → PyMuPDF 并强标 `smoke_only: true`（**冒烟结果不可通过生产视觉闸**）。视觉对比采用 **8×8 分块全局亮度 SSIM + 基于 `scene.json` 坐标的逐文本框局部 SSIM**（防止大面积暗背景稀释局部错位），自动生成 `ref \| rnd \| 4×误差热力图` 三栏审阅图。 |
| **闸 5** | [`export_manifest.py`](./tools/export_manifest.py) | **全链路防篡改溯源闸**：对 HTML 源码、`scene.json`、烘焙底图、`fonts.json`、PPTX 整包及**逐页依赖闭包视觉指纹**写入 SHA-256 清单。交付前 `verify` 一键拦截“改了 HTML 忘重导”或“PPTX 被外部手工篡改”。 |

---

### 五、总控编排与对抗验证层（Orchestration & Verification Layer）

- **不可重排闸序总控（[`tools/ppt_gate.py`](./tools/ppt_gate.py)）**：强制按 `html_to_scene → deck_lint → scene_to_pptx → pptx_package_guard → pptx_text_coverage → render_pptx → visual_diff → export_manifest` 顺序执行，每步独立留痕 `audit/*.json` 并汇聚为单一决策报告 `audit/gate.json`。
- **程序化对抗测试（[`tests/make_fixtures.py`](./tests/make_fixtures.py) + [`tests/test_kit_v2.py`](./tests/test_kit_v2.py)）**：每次改动自动构造 16 类畸形/对抗 PPTX 验证护栏不退化。

---

## 📊 方案实测对比（Track A vs B1 vs v2 B2）

| 维度 | Track A（光栅轨） | B1（v1 纯 SVG 重制） | v2 Track B2（DOM 混合活字） |
| --- | --- | --- | --- |
| 视觉保真与氛围 | 最高（浏览器像素一致） | 低（光晕/纹理/毛玻璃全丢） | **高（氛围+毛玻璃烘焙保留）** |
| 字符原生可编辑比 | `0.0` | `1.0` | **`1.0`** |
| 卡片拖拽与多行换行 | 不可编辑 | 散落未分组 / 全 `wrap=none` | **单字入卡 / 多字成组 / `wrap=square`** |
| 原生表格 & 原生图表 | 不支持（全压成图） | 手写极难维护 | **原生 `<a:tbl>` & `python-pptx` Chart** |
| 3 页 PPTX 体积 | 2,943.3 KB | ~150 KB | **128.3 KB**（2 张去重 JPEG 底图） |
| 适用场景 | **默认交付（不需改稿）** | **已淘汰** | **按需可编辑交付标准轨** |

---

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
```

> 如需在 Windows 上启用 PowerPoint COM 真机渲染与字体子集嵌入，请额外安装：`pip install pywin32`。

### 2. 单命令跑完 8 阶段全链路

```bash
# 生成 Track B2（可编辑混合活字 PPTX）并落全套 audit/*.json
python tools/ppt_gate.py samples/html \
  --work-dir work_b2/ \
  -o out/deck_b2.pptx \
  --track b2 \
  --fonts samples/fonts.json

# 生成 Track A（美学光栅 PPTX）
python tools/ppt_gate.py samples/html \
  --work-dir work_a/ \
  -o out/deck_a.pptx \
  --track a \
  --fonts samples/fonts.json
```

> 在未安装桌面版 Microsoft PowerPoint 的 Linux / macOS / CI 环境中，可加 `--allow-render-skip` 完成除真机渲染外的全部确定性闸门检查；正式交付前请在 Windows PowerPoint 环境下移除该参数通过视觉闸。

### 3. 单独调用护栏与防篡改校验

```bash
# 包级体检（stdlib 零依赖）
python tools/pptx_package_guard.py out/deck_b2.pptx --expected 3 --canvas-ratio 16:9 --report audit/guard.json

# 文本覆盖率（支持 --scene / --src-json / --src-svg / --src-html）
python tools/pptx_text_coverage.py out/deck_b2.pptx --scene work_b2/scene.json --track b2

# 主题/局部东亚字体补写（安全 -o 写出，需覆写才显式加 --in-place）
python tools/pptx_fonts.py out/deck_b2.pptx --theme samples/fonts.json -o out/deck_themed.pptx

# 防篡改清单验证
python tools/export_manifest.py verify --manifest work_b2/audit/manifest.json --html-dir samples/html
```

### 4. 运行 16 项对抗回归测试

```bash
pytest -v tests/test_kit_v2.py
```

---

## 📚 仓库结构与文档索引

```text
agent-ppt/
├── SKILL.md                  # Agent Skill 触发入口与五条工程铁律（54 行）
├── CHANGELOG.md              # v1 -> v2 架构演进与全部 P0 缺陷修复记录
├── docs/
│   ├── architecture.md       # 五层架构、八阶段管线与核心算法深度解析
│   ├── principles.md         # 决断层 ADR（P1/P2/P3 判例与机器可读策略）
│   ├── scene-contract.md     # 感知提取层 data-ppt 契约与原生/烘焙分类表
│   ├── drawingml-rules.md    # 出图层排版、成组、字重映射与底图压缩规则
│   ├── svg-contract.md       # 矢量图示 SVG Lane 契约
│   ├── case-study-ab.md      # A / B1 / B2 实测复盘与 OOXML 深坑备忘
│   └── troubleshooting.md    # COM 渲染、字体回退与修复弹窗排障指南
├── tools/                    # 11 个闭环管线与确定性护栏脚本（含 _ooxml.py 共享内核）
├── samples/                  # 3 页原创 HTML 样稿 + 实测产出的 Track A/B2 PPTX 与审计数
├── tests/                    # 16 项对抗回归测试与程序化畸形 PPTX 夹具生成器
├── requirements.txt
├── pyproject.toml
├── LICENSE                   # MIT License
├── NOTICE
└── THIRD_PARTY.md            # 第三方开源致谢与素材版权声明
```

---

## 🔗 友情链接

- **[LINUX DO](https://linux.do/)** — 新的理想型社区，真诚、友善、团结、专业，共建高质量技术交流氛围。

## 🙏 致谢与许可

- 护栏工程理念最初受 [forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT）启发，v2 已全面重构并演进为 DOM-first 闭环五层管线；可选矢量图示路径参考 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)。详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。
- 本项目基于 [MIT License](./LICENSE) 开源。
