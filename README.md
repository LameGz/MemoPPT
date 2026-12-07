# agent-ppt (Agent-to-PPT Kit v2)

[![Version](https://img.shields.io/badge/version-2.0.0-4DA3FF)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-2DD4BF.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](./pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-16%20passed-brightgreen.svg)](./tests/test_kit_v2.py)

面向 AI Agent 的**双轨 HTML-to-PPTX 工程化出片方案与确定性质量护栏**。

以 **HTML 为唯一真源**，通过 Playwright 提取 DOM 几何、计算样式与渲染态 `innerText` 生成显式中间表示 `scene.json`，一次编译同时支持：

- **Track A（美学光栅轨，默认）**：高分全幅渲染图直出 16:9 PPTX，视觉与浏览器 100% 一致；
- **Track B2（混合活字轨，按需）**：氛围层（渐变、点阵、光晕、毛玻璃 `backdrop-filter`）自动烘焙为去重抖动 JPEG 4:4:4 不可拖拽底图（`p:bg`），前景卡片、成组文本、原生表格与原生图表全部以 **可编辑 DrawingML** 写出。

---

## ✨ 效果预览（3 页原创 MIT 样稿）

样稿覆盖 **KPI 对比卡 + 多行正文与原生表格 + 毛玻璃面板与原生可编辑柱状图**，3 页合并导出 B2 仅 **128.3 KB**（对比 v1 单页 PNG 底图 1.72 MB、Track A 3 页 2.94 MB），文本字符原生可编辑比 **`native_char_ratio = 1.0`**：

| Slide 01 · 双轨 KPI 对比卡 | Slide 02 · 多行正文 + 原生表格 | Slide 03 · 毛玻璃烘焙 + 原生图表 |
| :---: | :---: | :---: |
| ![Slide 01](samples/build_b2/ref/ref_01.png) | ![Slide 02](samples/build_b2/ref/ref_02.png) | ![Slide 03](samples/build_b2/ref/ref_03.png) |

---

## 🧭 为什么做 v2？（核心架构演进）

```mermaid
flowchart LR
    HTML["deck/*.html<br/>(唯一真源)"] --> EXTRACT["1. html_to_scene.py<br/>Playwright DOM + 烘焙分类"]
    EXTRACT --> IR["scene.json + bg_*.jpg + ref_*.png"]
    IR --> LINT["2. deck_lint.py<br/>重叠/字号/禁词前置检查"]
    LINT --> EMIT["3. scene_to_pptx.py<br/>Track A / Track B2 发射"]
    EMIT --> PPTX["deck.pptx"]
    PPTX --> GUARD["4. pptx_package_guard.py<br/>包/XML/Content_Types/溢出"]
    GUARD --> COV["5. pptx_text_coverage.py<br/>单位消费多重集覆盖率"]
    COV --> RND["6. render_pptx.py<br/>PowerPoint COM / LO 回退"]
    RND --> DIFF["7. visual_diff.py<br/>全局 + 逐框 SSIM & 热力图"]
    DIFF --> MAN["8. export_manifest.py<br/>SHA-256 防篡改清单"]
```

### 双轨与演进对比

| 方案 | 视觉保真 | 字符可编辑比 | 表格 / 图表 | 3 页体积 | 定位 |
| --- | --- | --- | --- | --- | --- |
| **Track A（光栅）** | 极高（像素级） | `0.0` | 光栅化 | 2,943 KB | 默认交付轨（无需二次编辑） |
| **B1（手写纯 SVG 重制）** | 低（丢失氛围） | `1.0` | 差 | ~150 KB | **已淘汰**（违反“不降设计标准”原则） |
| **v2 Track B2（DOM 混合活字）** | 高（氛围+毛玻璃保留） | **`1.0`** | **全原生 `<a:tbl>` & Chart** | **128.3 KB** | **标准可编辑交付轨** |

---

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
```

> 如需在 Windows 上启用 PowerPoint COM 真机渲染与字体嵌入，另行安装：`pip install pywin32`。

### 2. 一键运行全链路流水线 + 质量闸门

```bash
# 生成 Track B2（可编辑混合活字 PPTX）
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

> 在无桌面版 Microsoft PowerPoint 的 Linux / macOS / CI 环境中，可附加 `--allow-render-skip` 完成除 COM 渲染外的全部确定性闸门检查；最终交付前请在装有 PowerPoint 的 Windows 机器上去掉该参数跑完真机视觉闸。

### 3. 运行对抗回归测试

```bash
pytest -v tests/test_kit_v2.py
```

测试集内置 16 项对抗用例，覆盖子串碰撞、空白页伪通过、字符加权占比、HTML `<title>` 误抓、混合目录崩溃、断链 `KeyError`、`cy=0` 除零、`[Content_Types].xml` 缺项、重复 `cNvPr@id`、`a:ea` 排在 `a:rtl` 之前、表格与无 `rPr` run、`page=0` 负索引、文本重叠 lint、SSIM diff 与防篡改校验。

---

## 🛠️ 工具链一览

所有工具遵循统一契约：退出码 **`0` 通过 / `1` 失败 / `2` 异常**，标准输出统一为 JSON 信封 `{tool, version, status, problems[], warnings[], metrics{}}`。

| 工具 | 依赖 | 职责 |
| --- | --- | --- |
| [`tools/ppt_gate.py`](./tools/ppt_gate.py) | 组合调用 | 按不可变更闸序一键编排全链路并输出 `audit/gate.json` |
| [`tools/html_to_scene.py`](./tools/html_to_scene.py) | Playwright, Pillow, numpy | DOM 几何/样式/`innerText` 提取 + 原生/烘焙自动分类 + 抖动 JPEG 4:4:4 去重底图 |
| [`tools/deck_lint.py`](./tools/deck_lint.py) | stdlib | 导出前检查文本重叠（如横幅压页脚）、角色最小字号、禁 `justify`、字体白名单与禁用词 |
| [`tools/scene_to_pptx.py`](./tools/scene_to_pptx.py) | python-pptx, lxml | 发射 Track A / B2（`p:bg` 背景、单字卡内嵌 `txBody`、多字卡 `p:grpSp` 分组、原生表/图表） |
| [`tools/pptx_package_guard.py`](./tools/pptx_package_guard.py) | **stdlib 零依赖** | ZIP/XML/断链/`[Content_Types].xml`/重复 ID/媒体预算/溢出启发式/逐页视觉指纹 |
| [`tools/pptx_text_coverage.py`](./tools/pptx_text_coverage.py) | stdlib (+可选 Playwright) | 单位消费多重集文本覆盖闸（防子串碰撞、字符加权 `native_char_ratio`、识别表格与图表文本） |
| [`tools/pptx_fonts.py`](./tools/pptx_fonts.py) | lxml | 主题 `theme1.xml` 字体写入 + 按页/形状/表格补写 `a:ea`（严格 ECMA-376 XSD 顺序；附 `fix_ea_fonts.py` 兼容壳） |
| [`tools/render_pptx.py`](./tools/render_pptx.py) | pywin32 / soffice+PyMuPDF | PowerPoint COM 真机渲染（支持 `--embed-fonts`），LibreOffice 回退标为 `smoke_only` |
| [`tools/visual_diff.py`](./tools/visual_diff.py) | Pillow, numpy | 确定性全局 SSIM + 逐文本框 SSIM 对比，输出三栏误差热力图 |
| [`tools/export_manifest.py`](./tools/export_manifest.py) | stdlib | `write` / `verify` 全链路 SHA-256 防篡改清单，拦截过期导出或外部手改 |

---

## 🔒 五条工程铁律

1. **HTML 是唯一真源**：不再手写等价整页 SVG；SVG 仅用于图标与矢量流程图（[`docs/svg-contract.md`](./docs/svg-contract.md)）。
2. **禁止降级设计资产迁就导出器**：氛围光晕、纹理与毛玻璃留在烘焙底图，前景卡片、文字、表格、图表全原生（[`docs/principles.md`](./docs/principles.md)）。
3. **只读用 stdlib，写 XML 必须用 `lxml`**：Python 标准库 `ElementTree` 写出时会剥离仅出现在 `mc:Ignorable` 中的命名空间声明，导致 PowerPoint 报错修复。
4. **绝不静默放行**：空白页、贴图交付冒充活字轨、核心 KPI 子串碰撞丢字、断链与损坏 XML 一律明确返回非零退出码与结构化诊断。
5. **防篡改闭环**：交付前执行 `export_manifest.py verify`，确保源码、`scene.json`、底图与 PPTX 哈希一致。

---

## 📚 文档与目录结构

```text
agent-ppt/
├── SKILL.md                  # Agent Skill 触发说明与操作速查（54 行）
├── CHANGELOG.md              # v1 -> v2 变更日志与 P0 缺陷修复清单
├── docs/
│   ├── principles.md         # 架构决策记录（P1/P2/P3）
│   ├── scene-contract.md     # data-ppt 属性规范与原生/烘焙分类表
│   ├── drawingml-rules.md    # 文本框换行、卡片分组、字重映射与底图压缩细则
│   ├── svg-contract.md       # 矢量图示 SVG Lane 契约
│   ├── case-study-ab.md      # A / B1 / B2 实测复盘与 OOXML 踩坑记录
│   └── troubleshooting.md    # 常见报错与跨平台字体排障指南
├── tools/                    # 11 个闭环管线与护栏脚本
├── samples/                  # 3 页原创 HTML 样稿 + 实测产出的 Track A/B2 PPTX
├── tests/                    # 16 项对抗回归测试与程序化夹具生成器
├── requirements.txt
├── pyproject.toml
├── LICENSE                   # MIT License
├── NOTICE
└── THIRD_PARTY.md            # 第三方开源致谢与素材合规声明
```

---

## 🔗 友情链接

- **[LINUX DO](https://linux.do/)** — 新的理想型社区，真诚、友善、团结、专业，共建高质量技术交流氛围。

## 🙏 致谢与许可

- 护栏设计最初受 [forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT）启发，v2 已全面重写并扩展为 DOM-first 闭环产线；可选矢量图示引擎参考 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)。详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。
- 本项目基于 [MIT License](./LICENSE) 开源。
