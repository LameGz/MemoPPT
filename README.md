<p align="center">
  <img src="docs/assets/banner.png" alt="MemoPPT：跑在 Hermes 上长了记性的自学习 PPT 助手，学别人的好 PPT、用你自己的图和知识库，出能直接改的原生 PPTX" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0F766E?style=flat-square" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/version-4.0.0-0F172A?style=flat-square" alt="Version 4.0.0">
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563EB?style=flat-square" alt="Python 3.10+">
  <a href="tests/test_v40_plan_stage.py"><img src="https://img.shields.io/badge/tests-91%20passed-0F766E?style=flat-square" alt="91 tests passed"></a>
</p>

<p align="center">
  <b>MemoPPT —— 一个跑在 Hermes 上、长了记性的自学习 PPT 助手。</b><br>
  给它看你喜欢的好 PPT、你本地的图片和你的业务资料，它帮你出能直接改的 PPT；<br>
  每次你改完定稿，它会把好版式存进自己的模板库，下次越做越顺手。
</p>

<p align="center">
  <a href="#它是怎么工作的">它是怎么工作的</a> ·
  <a href="#攒下来的东西长什么样">目录结构</a> ·
  <a href="#实测效果">实测效果</a> ·
  <a href="#跑起来">跑起来</a> ·
  <a href="#文档">文档</a>
</p>

<br>

## 大纲与策划稿

标准单先按结论写大纲，用 WeKnora 补齐逐页证据，再交付可编辑的线框策划稿。审阅人确认后，正式设计逐页核对标题、顺序和事实编号。快速单仍可直接从素材解析进入构建。[操作指南](docs/outline-and-draft.md)

| 策划稿 · 审阅论点和证据 | 成品 · 同一页的正式设计 |
| --- | --- |
| ![线框策划稿](samples/v40_plan_demo/draft.png) | ![正式设计](samples/v40_plan_demo/final.png) |

两张图均来自 [本机 PowerPoint 演示](samples/v40_plan_demo/run_v40_plan_demo.py)。

## 这是什么

大部分 AI 做 PPT 的工具都是一次性的：给一段话、吐一份稿子，下次再做还是从零开始——记不住老板上次删了什么、套不上公司自己的母版，还容易把数字编错、把不相关的图贴上去，或者整页压成图片没法改。

**`MemoPPT`** 换了一种做法：它以 **Hermes 的自学习能力**为底座，把“做 PPT”变成一个能攒家底的闭环。你可以先拿别人的好 PPT 或公司母版让它学，把本地实拍图和 PDF 原图建进可复用图库，业务资料继续放在你原有的知识库里；每次定稿后，没怎么大改的好页面会自动存成你自己的模板，被换掉的图会自动降权，改动的偏好也会记下来。

## 说在前面

- **它不是用来取代专业设计师的。** 它解决的是日常汇报、商业计划书、项目复盘这类 PPT“从零到能交稿、且打开就能改”的问题。
- **它吃模型。** 主路径是让大模型直接写高密度页面，指令遵循弱的模型容易跑偏；如果模型较弱或只要快速草稿，可以切到自带的保底模式（`--engine adaptive`）。
- **没有内置笨重的知识库。** 业务文档、行业研报继续留在你 Hermes 现有的知识库里，出稿前由 Hermes 整理出一份 `facts.json` 传进来即可，尽量轻量。
- **关于真机渲染校验。** 仓库自带 69 项自动化测试全部在本地可跑通；要把生成的 `.pptx` 交给桌面版 PowerPoint 截图做逐像素比对，需要 Windows 上装有桌面版 PowerPoint。演示脚本通过 COM 渲染，逐页比对通过后返回退出码 `0`。

## 它是怎么工作的

自学习账本由 MemoPPT 维护，Hermes 按技能说明调度。定稿后，偏好指针由 Hermes 的 `memory` 工具同步。


<p align="center">
  <img src="docs/assets/architecture.png" alt="MemoPPT 整体架构：模板库、图片库、外部知识库、Hermes 自学习调度中枢与混合画图法" width="100%">
</p>

整套方案围绕 **Hermes 自学习闭环**，拆成了四块最实在的事情：

1. **学别人的 PPT，攒自己的模板库**
   用 `style_profile.py learn` 从 PPTX 或 PDF 提取有证据的配色、字号和页面节奏，档案记录来源和页码，未测得的字段留空。`prepare --style` 可复用已学风格，指定公司母版时优先遵循母版。使用 `mark-final --save-templates` 可保存终稿保留的版式，按体裁和页型供下次调用。
2. **复用你已有的图，绝不瞎编产品图**
   直接扫你本地的照片文件夹、以前 PPT 里用过的实拍图、甚至 PDF 报告里的原图。能确定唯一对应产品时自动贴上；有多张候选或拿不准时，自动拼一张带编号的选图联系表交给你挑（选 `#0` 就是都不合适，不会硬凑，更不会偷偷用 AI 编一张假图）。你挑过的图下次排更前，老板手工换掉的旧图会自动降权。
3. **接你已有的知识库，上页数字锁死源头**
   不重复造知识库。Hermes 从你已有的知识库查完资料后，输出一份简单的 `facts.json`（每条事实给个编号和数值）。页面里只写占位编号，出稿时由脚本把数字填进去并全量核对——源材料里没有的数字上不了页。
4. **用网页画、转成能直接改的原生 PPT**
   不用整页截图，也不硬堆满屏雷同的 AI 方块。架构图和流程图里，**所有文字框和卡片用 HTML 写（转出来全是 PowerPoint 原生可编辑文字），箭线和拓扑连线用无字 SVG 画**，表格和统计图也走原生图表。出包前脚本会自动检查空框、压字、越界、表格碰撞、中文字体和文件完整性，没过红线直接打回。

## 攒下来的东西长什么样

和把一切塞进黑盒向量库不同，你用这套助手攒下来的所有家底，都是硬盘上看得见、随时能删改的普通文件：

```text
workspace/
├── facts.json                # Hermes 从你已有知识库整理出的事实清单（数字唯一来源）
├── entities.json             # 你的产品/型号白名单（防止把错型号或竞品图贴进正式稿）
└── lib/
    ├── library.sqlite        # 图片库与自建模板库索引（单文件，无需启动任何数据库服务）
    ├── templates/            # 老板定稿认可的好页面，自动存成带占位槽的 HTML 模板
    ├── judgments.jsonl       # 偏好本：记下“喜欢什么 / 不要什么”，旧规则随时可退役
    └── events.jsonl          # 每次确认实体、选图、定稿的流水记录，删库也能一键重放恢复
```

> `sync-memory` 返回一条不超过 300 字符的偏好指针。Hermes 按技能说明调用自己的记忆工具，将指针新增到记忆或更新已有条目。

## 实测效果

下面三页是同一套管线直接跑出来的 1:1 真实样片（可下载打开直接编辑：[`html_primary_3slides_b2.pptx`](samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)，共 3 页 599.0 KB，原生可编辑文字占比 100%）：

| 高管经营复盘（KPI 缎带 + 原生明细表 + 决议栏） |
| --- |
| ![高管经营复盘 1:1 样片](samples/v35_showcase/html_primary/slide_01_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM 0.8968 |

| 硬核科技 BP（HTML 可编辑节点 + 无字 SVG 箭线 + 实拍图） |
| --- |
| ![科技 BP 混合架构图 1:1 样片](samples/v35_showcase/html_primary/slide_02_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM 0.9046 |

| 咨询战略与执行页（原生柱状图 + 锚点结论 + 开放式清单） |
| --- |
| ![咨询战略与执行页 1:1 样片](samples/v35_showcase/html_primary/slide_03_powerpoint.png)<br>Microsoft PowerPoint 真机渲染 · 全局 SSIM 0.9116 |

当图库里有多张候选图拿不准时，会自动拼出这样一张中文选图联系表（选 `#1..#N` 直接绑定，选 `#0` 全部拒绝）：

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

## 跑起来

环境需要 Python 3.10+ 和 Playwright Chromium（可选 Windows 桌面版 PowerPoint 用于真机截图比对）。

<details open>
<summary><strong>方式一：直接让你的 Hermes 帮你装</strong></summary>

把仓库（或 Release 里的 Hermes 安装 zip）丢给你的 Hermes，发这段话即可：

```text
请帮我安装并配置这个目录里的 MemoPPT 技能：
1. 阅读 SKILL.md，安装 requirements.txt 依赖和 playwright chromium；
2. 帮我初始化 lib/library.sqlite，并问我本地图片文件夹路径、历史好 PPT 路径（可选）和公司母版 .pptx（可选）；
3. 以后我让你做 PPT 时，先从我的知识库整理 facts.json，再按 prepare -> resolve -> build 的顺序走完，等我改完定稿后跑一次 mark-final --save-templates 存进我的模板库。
```

</details>

<details>
<summary><strong>方式二：手动命令行跑通一轮</strong></summary>

```bash
# 1. 安装依赖
pip install -r requirements.txt
playwright install chromium

# 2. 把你本地的图片文件夹和历史好 PPT 扫进库（按需增量跑）
python tools/library_db.py ingest-assets --db lib/library.sqlite --root photos/ --entities entities.json
python tools/library_db.py ingest-pptx --db lib/library.sqlite history.pptx --genre executive_report --entities entities.json

# 3. 准备（优先翻出你的自建模板、偏好本、公司母版色板和 facts.json）
python tools/hermes_ppt.py prepare \
  --project work/q3 --genre executive_report \
  --db lib/library.sqlite --judgments lib/judgments.jsonl \
  --facts facts.json --base-pptx corp_template.pptx

# 4. 找图（唯一匹配自动绑，多候选自动出 #0..#6 联系表）
python tools/hermes_ppt.py resolve --project work/q3 --payload work/q3/payload.json --db lib/library.sqlite

# 5. 出稿（注入真实数字与实拍图 -> 视觉检查 -> 打包可编辑 PPTX）
python tools/hermes_ppt.py build --engine html \
  --project work/q3 --html-dir work/q3/html \
  --payload work/q3/payload.resolved.json --selections work/q3/selections.json \
  --db lib/library.sqlite --events lib/events.jsonl \
  --facts facts.json --base-pptx corp_template.pptx \
  -o out/q3.pptx --allow-render-skip
# 本机没有 PowerPoint 且跳过渲染时，退出码 4 表示未经 PowerPoint 真机渲染验证。

# 6. 老板改完定稿后复盘（好页自动存模板库、换掉的图自动降权）
python tools/hermes_ppt.py mark-final \
  --generated out/q3.pptx --final out/q3_final.pptx \
  --genre executive_report --db lib/library.sqlite --events lib/events.jsonl \
  --slot-map work/q3/slot_map.json --entities entities.json --save-templates
```

想先跑一遍仓库自带的样片和全部 69 项回归测试：

```bash
python samples/v35_showcase/run_v35_html_primary_demo.py
pytest -v
```

</details>

## 文档

平时用只需要看 `SKILL.md`；想了解底层原理、画图配方或排障，按需翻阅：

| 文档 | 内容 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 给 Hermes 看的完整技能说明与全部命令速查 |
| [`docs/hybrid-diagram-recipes.md`](docs/hybrid-diagram-recipes.md) | HTML 文字 + 无字 SVG 连线的混合画图法与常见排版避坑 |
| [`docs/hermes-adaptive-architecture.md`](docs/hermes-adaptive-architecture.md) | 架构演进与各模块分工说明 |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/principles.md`](docs/principles.md) | 底层编译链路、8 道检查闸门与退出码契约 |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | 字体回退、渲染环境、重叠拦截等常见问题排查 |
| [`CHANGELOG.md`](CHANGELOG.md) | 版本更新记录 |

## 友情链接与致谢

- **友情链接**：[LINUX DO](https://linux.do/) — 新的理想型社区，真诚、友善、团结、专业。
- **架构灵感**：感谢 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（策略与执行分离、中间视觉语言编译原生 PPTX 的工程思路）以及 [LINUX DO 社区 PPT Agent 实战分享](https://linux.do/t/topic/1782304/34)（策划设计分治与卡片式排版实践）。
- **部分校验参考**：[forguse/ref-to-pptx-skill](https://github.com/forguse/ref-to-pptx-skill)（MIT），详见 [THIRD_PARTY.md](THIRD_PARTY.md)。
- 本项目基于 [MIT License](LICENSE) 开源。
