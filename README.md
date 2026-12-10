# agent-ppt

> **不预设模板的 Agent-to-PPT in one word 方案体系**
>
> 丢给 Agent 一句话或一个主题，不靠硬套死模板，而是通过**多职责分工提示词 + 可生长的题材库 + HTML 自绘/双轨混合出片 + 确定性代码/渲染/视觉多道审计闸 + 判例法持续学习**，跑完从策划到可交付 `.pptx` 的全流程。

[![Version](https://img.shields.io/badge/version-3.5.0-4DA3FF)](./CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-2DD4BF.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](./pyproject.toml)
[![Tests](https://img.shields.io/badge/pytest-47%20passed-brightgreen.svg)](./tests/test_hermes_v35.py)

---

## 为什么要折腾这套东西？

市面上绝大多数 AI PPT 工具都有两个通病：要么输个标题就急着往死模板里硬塞文字，做出来一眼“AI 模板味”；要么拿网页截张大图贴进 PPT，好看是好看，可一到真要改几个字、或者出现压字/丢字/中文字体回退成宋体的时候，直接抓瞎。

我们做了很久的一件事，其实就一句话：

**不预设固定模板，而是让 Agent 像一个分工明确的真实 PPT 团队一样干活，并且通过学习优秀 PPT 不断扩充自己的题材库与判例库——越跑越会做。**

这套方案不是闭门造车，而是吸收了多位社区大佬的一线实践（比如 LINUX DO 社区关于“先做顾问式调研 + 便利贴大纲 + 策划稿与设计稿解耦 + Bento Grid 卡片式布局”的思路、开源社区 `ref-to-pptx-skill` 的确定性护栏、`ppt-master` 的矢量工程经验），再叠加我们自己在真实交付里踩坑沉淀下来的 **十二工位流水线、可检验规则库、数据诚实红线与判例法写回机制**，最终收敛成现在的 v2 方案。

---

## 先看实测效果

### 1. 六大体裁全链路压测（科研 / BP / 汇报 / 宣传 / 商业 / 技术）

不预设模板，按题材动态切换浅色学术、深紫创投、藏青汇报、暖光发布会、暖石咨询、暗青工程 6 套风格与 Bento 组合；6 页导出 Track B2 可编辑 PPTX 仅 **357.7 KB**（Track A 光栅包 3,092.7 KB，缩小 8.6×），全套 **`native_char_ratio = 1.0`**、包级体检 0 报错 0 警告：

![6-Genre Benchmark Gallery](samples/genres_suite/genres_6_gallery.png)

> 源码与产物：[`samples/genres_suite/html/`](./samples/genres_suite/html/) · 可编辑 B2 成品 [`genres_6_track_b2.pptx`](./samples/genres_suite/genres_6_track_b2.pptx)

### 2. 复杂工程图示 & 脚本精确计算 SVG 样片

验证硬核技术/战略场景（脚本从结构化数据算坐标，禁止 LLM 手敲坐标），全数通过 `ppt_gate.py`（2 页 B2 成品 [`complex_showcase_b2.pptx`](./samples/showcase_svg/complex_showcase_b2.pptx) 仅 **263.1 KB**，`native_char_ratio = 1.0`）：

| AI 加速 SoC 芯片拓扑 + 吞吐图 + 毛玻璃遥测 | 竞争象限气泡矩阵 + 六维能力雷达图 + Bento 洞察 |
| :---: | :---: |
| ![SoC Architecture](samples/showcase_svg/build_b2/ref/ref_01.png) | ![Quadrant & Radar](samples/showcase_svg/build_b2/ref/ref_02.png) |
| 独立矢量图：[`soc_floorplan.svg`](./samples/showcase_svg/soc_floorplan.svg) | 独立矢量图：[`market_radar_matrix.svg`](./samples/showcase_svg/market_radar_matrix.svg) |

> 复现脚本：[`samples/showcase_svg/generate_showcase.py`](./samples/showcase_svg/generate_showcase.py)

### 3. 基础三场景对比样稿（KPI 卡 / 原生表 / 毛玻璃 + 原生柱状图）

3 页 B2 整包仅 **128.3 KB**（对比 v1 单页 PNG 底图 1.72 MB、Track A 3 页 2.94 MB），**`native_char_ratio = 1.0`**：

| Slide 01 · KPI 对比卡 | Slide 02 · 多行正文 + 原生表格 | Slide 03 · 毛玻璃 + 原生图表 |
| :---: | :---: | :---: |
| ![Slide 01](samples/build_b2/ref/ref_01.png) | ![Slide 02](samples/build_b2/ref/ref_02.png) | ![Slide 03](samples/build_b2/ref/ref_03.png) |

---

## 整体怎么运作：分工、管线与持续学习

我们放弃了“用一个大 Prompt 既写文案又排布局又画图”的做法，把整条产线拆成了**职责清晰的分工环节**和**顺序不可调换的十二工位**（独立高清矢量版：[`architecture_blueprint.svg`](./samples/showcase_svg/architecture_blueprint.svg)）：

![Agent-to-PPT System Blueprint](samples/showcase_svg/renders/architecture_blueprint.png)

### 1. 不同职责独立分工（不靠单一 Prompt 糊一切）

- **结构与策划提示词（先定骨架，不谈特效）**
  - 先像咨询顾问一样反问澄清受众与目标，结合外部检索整理事实，用金字塔原理 + 便利贴方式排出每页结论句与逻辑顺序；
  - 锁死**数字白名单**（同时也是排除清单——不在源材料里的数字上页就是 P0 事故，一册一源禁止跨任务串数）；
  - 策划稿阶段按内容动态选用 **Bento Grid 卡片组合**（单一焦点、对称/非对称两栏、三栏、主次结合、顶部英雄式、混合网格），先定“什么内容占多大权重”，再谈皮肤。
- **版面研判（写代码前先过预算）**
  - 动笔写 HTML 前先让研判模型审一遍：页面会不会太散、太挤、重心失衡或层级不清？必须给出各模块的 **px 空间预算表** 且判定 GO 才允许动工，把返工拦在写页面之前。
- **素材检索与出图提示词（先找再画，画完必审）**
  - 不是每页都无脑生图：先用语义向量库检索已有结构化资产（复用前人工过目），确实缺图才调图像 API；
  - 专职出图提示词严格约束主体动作、构图占比、风格基因、单强调色，以及负面清单（专门防廉价“卡通霓虹味”）；
  - 每张生成图必须先过视觉审；原图留出处，**生成示意图明确标注，绝不冒充实拍**。
- **页面自绘与双轨出片（不预设模板，但有两条明确交付轨）**
  - **默认 Track A（HTML 美学轨）**：1280×720 一页一文件自绘，保住美学上限；遇到数据图表，SVG 坐标必须由脚本从数据算出来，**禁止大模型手敲坐标**。
  - **按需 Track B2（混合活字轨）**：只有明确要可编辑 `.pptx` 时启用。v2 直接以 HTML 为唯一真源，通过 Playwright 自动把氛围层（渐变、点阵、光晕、毛玻璃 `backdrop-filter`）烘焙成去重抖动 JPEG 4:4:4 锁定底图（写进 `p:bg` 防止误拖），前景卡片（单字入卡、多字成 `p:grpSp` 组）、自动换行正文、原生 `<a:tbl>` 表格与原生图表全以 DrawingML 写出——**既不用像纯 SVG 方案那样手算坐标踩坑，也不会把原稿降级成纯色扁平重制**。

### 2. 不预设模板，怎么越做越稳？靠「可生长的题材库 + 规则库 + 判例法」

不预设死模板，不代表每次从零瞎蒙。我们靠三套持续生长的知识资产托底：

1. **可生长的题材库（学好模板的“筋骨”，而不是硬套皮囊）**
   - 平时拆解优秀 PPT 模板和真实好稿，沉淀的是**体裁结构、Bento 布局组合、风格基因、排版密度与行业专题规律**，而不是几个写死的 `.pptx` 母版；
   - 做的行业与体裁越多，题材库越厚，下次来新主题时就能动态拼出贴合内容的版式。
2. **规则库入库铁律：空话一律禁入**
   - 像“注意视觉层级”“保持高级感”这种没法在单页截图里验真伪的废话，**绝对不让进规则库**；
   - 每一条规则都必须能在单页截图或代码里客观检验（如密度合同、致命缺陷组、对比度档位、Bento 间距底线、字号下限、OOXML 工程约束）。
3. **判例法持续学习闭环**
   - 每次人工拍板“这页行 / 那页不行”，当场记成判例（原场景、裁决、机器可读规则），下次同类任务先召回历史判例；
   - 攒够一定数量的新判例后，走人工审批把共性规律蒸馏回基线规则库；
   - 冲突时的裁决顺序写死：**`本次反馈 > 历史判例 > 题材模板 > 基线规则`**。比如“默认保 HTML 观感基准”“禁止用纯色简化重制替代原设计资产”这两条核心原则，就是从真实 A/B 裁决里长出来的。

### 3. 零信任审计与工位完整性（顺序不可换）

不管前面的模型吹得有多好，产出的页面和 `.pptx` 一律当“不可信输入”过闸：

1. **代码闸（零成本先行）**：导出前对 `scene.json` / 页面直接跑检查——文本重叠（拦截横幅压页脚）、出界、最小字号、禁 `text-align: justify`、字体白名单、禁用词；
2. **导出护栏三件套**：
   - **包级体检（`pptx_package_guard.py`，stdlib 零依赖）**：查 ZIP 完整性、重名成员、全 XML/`.rels` 断链、`[Content_Types].xml`（含 `_rels/.rels` dotfile 特判）、单页重复 `cNvPr@id`（PowerPoint 修复弹窗头号元凶）、画布比例（`1e-4` 容差兼容 305-EMU 偏移）、媒体体积预算、穿透表格与 `mc:AlternateContent` 的溢出启发式，并产出逐页依赖闭包 SHA-256 视觉指纹；
   - **逐字覆盖率闸（`pptx_text_coverage.py`）**：用**两阶段单位消费多重集匹配**替代容易被子串碰撞绕过的 `str.count()`（删掉与标题重字的 KPI 大字 100% 现形）；穿透读取表格单元格与原生图表 XML；按字符数加权算 `native_char_ratio`（堵死“整页贴图 + 1 个页码 = 1.0”漏洞）；空白页直接 FAIL；
   - **东亚字形槽修正（`pptx_fonts.py`，基于 `lxml`）**：写 `theme1.xml` 三槽 + 按页/形状/表格补写 `a:ea`（严格按 ECMA-376 22 节点 XSD 顺序插在 `a:rtl` 之前，避开 `ElementTree` 剥离 `mc:Ignorable` 引发修复弹窗的坑），根治中文实机回退成宋体；
3. **真机渲染 + 视觉闸（`render_pptx.py` + `visual_diff.py`）**：
   - **验收底图必须来自真 `.pptx` 的 PowerPoint COM 渲染，绝不允许拿 HTML 截图冒充 PPTX 交差**；LibreOffice 降级回退强标 `smoke_only: true`，仅作冒烟不可过视觉闸；
   - 计算全局 8×8 分块 SSIM + 基于 `scene.json` 坐标的逐文本框 SSIM，输出三栏误差热力图供终审；
4. **防篡改清单（`export_manifest.py`）**：源码、`scene.json`、底图、`fonts.json`、PPTX 与逐页指纹全写 SHA-256，防止源改忘重导或 PPTX 被外部手改；
5. **工位完整性纪律**：样片与正式稿同标准；每个工位要么真跑、要么在审计记录里明写欠账，“待跑”不是合法交付状态。

---

## 本仓库开源了什么（边界说明）

上面讲的是我们完整的生产体系。考虑到内部素材库、私有出图网关与商业模型端点不便直接公开，**本仓库做过彻底脱敏，开源的是整套方法论文档 + 可以直接克隆跑通的后半程 DOM-first 双轨编译与确定性护栏代码**：

| 模块 | 路径 | 说明 |
| --- | --- | --- |
| Hermes 3 步总控 CLI | [`tools/hermes_ppt.py`](./tools/hermes_ppt.py) | `prepare` / `resolve` / `build` / `mark-final`：把完整造页流程压缩为 3 次批次工具调用 + 老板定稿回流学习 |
| 自适应引擎 & 防溢出 FSM | [`tools/adaptive_render.py`](./tools/adaptive_render.py) | 4 族参数化原型（`narrative`/`metrics`/`evidence_media`/`native_data`）、`{"fact":"F12"}` 强绑定、企业 `--base-pptx` Theme 与安全区推导、单向 ≤4 步 Playwright 实测防溢出状态机 |
| 统一共享资产与经验库 | [`tools/library_db.py`](./tools/library_db.py) | 单一 WAL `library.sqlite` + `events.jsonl`、SHA-256 去重、CJK 双字 FTS5、`entities.json` 可信来源硬过滤、历史 PPTX 随页图反刍、防误折 `dHash` 连拍折叠、带 `#0 拒绝` 槽位裁切选图画板与 `forget-deck` 级联遗忘 |
| 老板定稿 Diff 学习器 | [`tools/deck_diff.py`](./tools/deck_diff.py) | 对比系统初稿与老板手工终稿的删减/字数/字号/图片替换/页面增删，输出可证伪候选判例 |
| 统一枚举真源 | [`taxonomy.json`](./taxonomy.json) · [`tools/_taxonomy.py`](./tools/_taxonomy.py) | 全仓唯一的 `genres` / `intents` / `archetypes` / `entity_sources` 规范与别名归一化 |
| 参考 PPT 拆解 | [`tools/ref_ingest.py`](./tools/ref_ingest.py) | 纯 stdlib 只读拆解外部 `.pptx`：继承占位符 bbox、分组 `chOff/chExt` 换算、`normAutofit fontScale`、物理字符容量、`master_chrome_shapes` |
| 判例记忆与召回 | [`tools/judgment_store.py`](./tools/judgment_store.py) | 可证伪版式判例 `record/recall/distill-preview/sync-memory`，严格遵守 Hermes `MEMORY.md` 2200 字符上限（≤300 字符紧凑指针） |
| 本地素材检索与溯源 | [`tools/asset_find.py`](./tools/asset_find.py) | 零常驻本地图库索引 + 实体/型号硬过滤优先于像素排序 + 中英概念别名 + `assets.json` 防造假实景闸门 |
| PDF 原图提取 | [`tools/pdf_figure.py`](./tools/pdf_figure.py) | PyMuPDF 扫中英文图注 → 200 DPI 归一化网格预览 → 300 DPI 无损裁图与自动入账 `assets.json` |
| 一键总控 | [`tools/ppt_gate.py`](./tools/ppt_gate.py) | 按不可变闸序串联提取→溯源→Lint→出包→包体检→覆盖率（含图表数值/备注/图示披露）→渲染→视觉 Diff→清单，退出码诚实分层（`0/3/4/1/2`） |
| DOM 分层提取 | [`tools/html_to_scene.py`](./tools/html_to_scene.py) | Playwright 提取 `scene.json` + 原生 `<img>` + `box-shadow` 转 `a:outerShdw` + 可移动局部毛玻璃卡片（零幽灵底影）+ 严格图表校验 |
| 双轨 PPTX 编译 | [`tools/scene_to_pptx.py`](./tools/scene_to_pptx.py) | 单源发射 Track A / B2（原生可替换 `p:pic` + `srcRect`、`a:outerShdw`、可移动毛玻璃分组、6 类严格图表、演讲者备注） |
| 导出前代码闸 | [`tools/deck_lint.py`](./tools/deck_lint.py) | 文本框与 Bento 重叠检测、角色最小字号、图片分辨率下限、禁 `justify`、字重降级预警、禁用词与事实数字锁 |
| 包级体检闸 | [`tools/pptx_package_guard.py`](./tools/pptx_package_guard.py) | stdlib 零依赖，断链/损坏安全输出失败 JSON 不崩溃 |
| 文本与数值覆盖率闸 | [`tools/pptx_text_coverage.py`](./tools/pptx_text_coverage.py) | 单位消费多重集匹配 + 原生图表 `<c:numCache>` 数值核对 + 演讲者备注核对 + 光栅化 SVG 文字诚实披露 |
| 东亚字体管理 | [`tools/pptx_fonts.py`](./tools/pptx_fonts.py) | `lxml` 写主题与局部 `a:ea`（附 [`fix_ea_fonts.py`](./tools/fix_ea_fonts.py) v1 兼容壳） |
| 真机渲染 & 视觉闸 | [`tools/render_pptx.py`](./tools/render_pptx.py) / [`tools/visual_diff.py`](./tools/visual_diff.py) | Windows PowerPoint COM（退出码 `0`）+ LibreOffice 冒烟 SSIM（退出码 `3`）+ 跳过未验（退出码 `4`） |
| 防篡改清单 | [`tools/export_manifest.py`](./tools/export_manifest.py) | `write` / `verify` 跨机便携相对路径 SHA-256 校验 |
| 样稿与对抗测试 | [`samples/`](./samples/) · [`tests/test_kit_v2.py`](./tests/test_kit_v2.py) · [`tests/test_kit_v3.py`](./tests/test_kit_v3.py) · [`tests/test_hermes_v35.py`](./tests/test_hermes_v35.py) | 6 大体裁压测套 + 复杂 SVG 样片 + 3 页基础样稿 + 47 项自包含对抗与端到端回归测试 |
| 规范与架构文档 | [`SKILL.md`](./SKILL.md) · [`docs/hermes-adaptive-architecture.md`](./docs/hermes-adaptive-architecture.md) · [`docs/`](./docs/) | Hermes 技能规范、v3.5 三大支柱收敛架构、原则 ADR、Scene 契约、DrawingML 规则、排障手册 |

---

## 快速跑起来

```bash
# 1. 安装依赖
pip install -r requirements.txt
playwright install chromium
# Windows 上如需启用 PowerPoint COM 真机渲染，额外执行：pip install pywin32

# 2. 一键跑 3 页样稿的 Track B2（可编辑混合活字）全链路
python tools/ppt_gate.py samples/html \
  --work-dir work_b2/ \
  -o out/deck_b2.pptx \
  --track b2 \
  --fonts samples/fonts.json

# 无桌面版 PowerPoint 的环境可加 --allow-render-skip 先跑完其余全部确定性护栏

# 3. 跑一遍 47 项对抗与端到端回归测试（v2 + v3 + v3.5 Hermes M0-M3 + 独立审计回归）
pytest -v
```

所有工具遵循诚实分层退出码：**`0` 通过（COM 视觉已验证）/ `3` LibreOffice 冒烟通过（`visual_verified=false`）/ `4` 跳过渲染未验证（`--allow-render-skip`）/ `1` 失败 / `2` 异常**，统一输出结构化 JSON，方便直接接进 Hermes 或 CI 流水线。

---

## 🔗 友情链接

- **[LINUX DO](https://linux.do/)** — 新的理想型社区，真诚、友善、团结、专业。

## 🙏 重点致谢与许可

- **[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)**：核心架构深受 PPT Master「策略与执行分离 + 中间视觉语言经确定性 Python 编译为原生可编辑 PPTX」思路与矢量图示工程经验的启发。
- **[LINUX DO 社区 PPT Agent 实战分享（topic/1782304）](https://linux.do/t/topic/1782304/34)**：重点借鉴了佬关于顾问式需求调研、便利贴大纲、策划与设计分治以及 Bento Grid 卡片式布局的一线实战思路。
- 确定性护栏部分亦参考了 [forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。
- 本项目基于 [MIT License](./LICENSE) 开源。
