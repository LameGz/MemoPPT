# 把不同参考稿里的设计用在同一页

MemoPPT 把个人设计库放在本地。Hermes 接附件、理解需求、询问授权和选择设计，其他 Coding Agent 也可以做同样的事。程序测量 PPTX 里实际存在的对象、试填、输出 HTML 或 PPTX、核对定稿。这个过程不会训练模型，也不要求宿主开长期记忆。

## 先跑一个不用 PPTX 的例子

在仓库根目录使用 Python 3.10 以上版本。以下为 PowerShell。安装到独立环境后也可以用同一条 `memoppt` 命令。每次演练选一个空的项目目录，避免覆盖已有页面。

```powershell
python -m pip install ".[extract]"
python -m playwright install chromium
$env:MEMOPPT_HOME = Join-Path (Get-Location) "example-profile"
$pack = "samples/v42_demo/definition.json"
$digest = (Get-FileHash -LiteralPath $pack -Algorithm SHA256).Hash.ToLowerInvariant()
memoppt capabilities
memoppt import-patterns $pack --genre bp --sha256 $digest --confirmed
memoppt prepare --project example-project --genre bp
memoppt compose --project example-project --bindings samples/v42_demo/compose.json
memoppt preview --project example-project
```

打开 `example-project/preview.html`。其中的两列说明和底部结论来自[尺寸定义](../samples/v42_demo/definition.json)，文字来自[本次内容](../samples/v42_demo/compose.json)。示例明确选择导入随包规则。处理真实材料时，`--confirmed` 只能传达用户本次的明确决定。

如需体验两份参考稿在同一页相遇，在源码目录执行以下命令。脚本仅处理列明的仓库样稿及临时生成的测试文件。它会创建独立的测试库、模拟附件授权和终稿反馈。需要一个尚不存在的输出目录。

```shell
python samples/v42_demo/run.py --out demo-html
python samples/v42_demo/run.py --out demo-native --native
```

第一行只交付离线 HTML。第二行还需要 Windows 桌面版 PowerPoint 和 `pywin32`，会生成可编辑 PPTX，另存一份只把图注从 13 磅改为 15 磅的模拟定稿，并在新项目核查新版。两次演练走快速单，未模拟用户批准业务大纲。正式项目沿用[策划与审批](outline-and-draft.md)。

## 让助手先说清楚它想学什么

收到文件时先完成原任务。每次用户新发附件都逐份询问，拒绝或未回复就不写。用户只想知道有哪些排法时，先在本地只读分析。通用 Skill 依赖宿主唤起，不能保证每次都弹出提醒。

```shell
memoppt inspect samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx --pages 2 --designs
```

这份硬件架构页有多张图片，整页会返回 `complex_media`。右下角有三列原生文字，标签 9 磅，数字 21 磅，单位 9.75 磅，说明 8.25 磅。三列数值基线几乎一致，单位约为数字字号的 46%。**可复用的做法**是让读者先扫到数字，再看单位与解释。数字数量正好相同、需要并排比较时可以用。需要说明趋势时，折线图会更合适。

这段判断可以拆开检查。`rules` 是允许存入库的排版参数，`evidence` 是本次测量依据，`why`、`use_when`、`avoid_when` 是供人判断的解释。程序无法知道原作者的动机，也不替用户决定审美。未通过试填前，候选标记为 `pending_trial`。要逐对象核对 SVG、原文、字号继承和组合坐标时，才输出含敏感内容的[完整审阅文件](element-learning.md)。

| 用户希望保留的范围 | 传给 `learn` 的参数 |
| --- | --- |
| 只学整页 | `--scope layouts`，兼容旧版默认 |
| 只学这一页的指标栏 | `--scope modules --patterns pat_…`，编号取自本次检查 |
| 学所选页的全部可复用模块 | `--scope modules` |
| 整页和模块都学 | `--scope both`，整页跳过仍可单独收录局部 |

```shell
memoppt learn reference.pptx --pages 2 --scope modules --patterns <指定模块编号> --genre bp --sha256 <本次附件摘要> --confirmed
memoppt patterns --kind metrics
memoppt prepare --project work --genre executive_report --theme executive_dark --mix-genres
```

多份文件分别确认。不同页面授权范围不同就分次调用。模块编号、页码或附件摘要对不上时，重新分析和确认，不能改成整份导入。整页与模块各用两种长度的模拟内容试填，新稿还要按实际文案测量。整页结果在 `slides`，局部结果在 `modules.results`。

## 同页组合时分别检查结构和内容

个人库默认按体裁召回。需要跨体裁才用 `--mix-genres`。在新项目里，`prepare.json` 的 `personal_layouts` 用于整页 `fill`，`personal_patterns` 用于 `compose`。不混用时，整页尽量保留原有颜色与字体。去掉背景后若出现低对比度文字，会按文本框中心的实色背景尝试修正。跨体裁换填采用本次主题。渐变、照片背景和特殊字体仍要查看实际渲染。

每页最多一组同类模块。图文和并列说明各自需要主内容区，当前不能同页。纵向指标和并列说明也需要分开。标题、事实、配图与出处都由本次项目提供。

| 类型 | 学到的关系 | 本次需要提供 |
| --- | --- | --- |
| `metrics` | 横排或竖排、数量、数字和单位的字号比、标签位置、说明和间距 | `items` 中每项含 `label` 和 `fact`。原结构有说明时补 `note`。可指定 `axis` |
| `figure` | 图位宽高比、图注对齐和来源跟随关系 | `asset_id` 或 `entity_id`、`caption`，按原结构提供 `credit`。可加右侧 `aside` 的 `heading` 和 `body` |
| `comparison` | 同级标题与正文按列对齐，包含列间距与字号层次 | `items` 中每项含 `heading` 和 `body` |
| `takeaway` | 结论条的高度、内边距、强调线位置 | `text` 中的一句话 |

每个模块可用 `pattern_id` 指定版本。自动选择时先筛掉与数量、说明、来源及方向不符的结构，在候选中参考历史保留情况，最后实际试填。每类最多看八个候选，每页最多试六十四种组合。没有合适的就说明原因，请求缩短或拆页，也可以直接新做页面。不会捏造缺失指标。

演练目录里的 `main.json` 是可以直接复用的完整绑定示例。下面展示一页的输入形式，前提是库中已有对应的三列指标、带来源的图注与结论条。

```json
{
  "page_id": "p02", "intent": "metrics", "title": "整页太复杂，仍然可以学走指标栏",
  "modules": [
    {"kind": "metrics", "items": [
      {"label": "样稿总数", "fact": "F1", "note": "仓库公开示例"},
      {"label": "整页可用", "fact": "F2", "note": "通过整页试填"},
      {"label": "局部可用", "fact": "F3", "note": "有模块通过试填"}
    ]},
    {"kind": "figure", "asset_id": "architecture", "entity_id": "board-A",
     "caption": "原稿右下角的指标栏", "credit": "来源 · 项目示例",
     "aside": {"heading": "为什么能复用", "body": "同一条基线便于横向读数。"}},
    {"kind": "takeaway", "text": "整页和局部两项有重叠。"}
  ]
}
```

把内容放在 `page.json`，另在 `facts.json` 填入各条证据，例如 `{"F1":{"value":36,"unit":"页","source":"sample-review.json"},"F2":{"value":9,"unit":"页","source":"sample-review.json"},"F3":{"value":21,"unit":"页","source":"sample-review.json"}}`。有单位时分开写数值和单位，避免单位重复。

```shell
memoppt compose --project work --bindings page.json --facts facts.json
```

`work/layout_fills/p02.json` 留在当前项目中。`modules[].rules` 是源稿的测量规则，`rendered` 记录为新稿实际排出的坐标、字号、字体与行高。例如原稿的 21 和 9.75 磅可按比例调整为 28 和 13 磅。画布按 1280 × 720 逻辑像素计，坐标按左、上、宽、高排列。导出后的原生对象仍以实际 PPTX 为准。

## 图片交给现有图库寻找

`compose` 返回的 `image_request` 提供页号、图位、宽高比以及对象或素材编号。把它交给外部图库。图库负责图像理解、标签、检索和预分类，助手负责核对这张图是否真能说明本页结论。没有图库也能直接指定本次文件。当前组合页只接收一张主图，按比例完整放入，图注与来源跟随同一图位。

在 `payload.json` 保留所有页面，按成品顺序排列。这个单页示例的内容是 `{"genre":"executive_report","slides":[{"page_id":"p02","intent":"metrics","media":{"entity_id":"board-A","asset_id":"architecture"}}]}`。下列清单存为 `images.json`，文件路径相对该清单或使用绝对路径。请填真实文件摘要和获准的使用范围。

```json
{
  "schema": "memoppt.assets/1",
  "assets": [
    {"page_id": "p02", "entity_id": "board-A", "asset_id": "architecture",
     "path": "architecture.png", "sha256": "<文件的 SHA-256>", "license": "repository-example"}
  ]
}
```

```shell
memoppt resolve --project work --payload payload.json --supplied images.json
memoppt preview --project work --payload work/payload.resolved.json --facts facts.json
memoppt build --project work --html-dir work/html --payload work/payload.resolved.json --facts facts.json -o work/delivery.pptx
```

传入的图片用 PNG 或 JPEG。程序核对页码、已指定的身份字段和文件摘要，无法凭摘要判断图片语义或使用许可。重组页面后要重新 `resolve`。没有图的项目可省去 `resolve` 和 `--payload`。已有获准使用的 MemoPPT 图库仍能走[图库候选与联系表](authoring-reference.md)流程。

`preview` 只接收未经手改的 `fill` 和 `compose` 页面，生成包含新文案与新图片的单个 HTML 文件，分享时按业务数据保管。手写 HTML 和无字 SVG 仍可用 `build`。原生输出沿用事实锁、版面检查和渲染对照，退出码 3、4 分别代表替代渲染冒烟测试和未完成视觉验证。

## 只学定稿真正改过的地方

得到允许后，用对应的生成稿、页面映射和实际终稿复盘。两份文件内容完全相同时，另需 `--accepted-as-is` 表示用户明确接受原样。只有 HTML 就用预览命令返回的 `html` 同时作生成稿和终稿，传它返回的 `slot_map` 路径。HTML 只支持明确接受原样。若 HTML 仅供预览，正式交付是 PPTX，只复盘正式交付。

```shell
memoppt feedback --generated work/delivery.pptx --final edited.pptx --slot-map work/slot_map.json --sha256 <终稿摘要> --confirmed
memoppt refine --delivery <复盘返回的delivery> --page 2 --module 1
memoppt refine --delivery <同一交付> --page 2 --module 1 --sha256 <预览返回的proposal_sha256> --confirmed
memoppt patterns --retire <要停用的模块编号> --confirmed
```

- 页码从 1 开始，模块 `index` 从 0 开始。代码核对交付摘要、原生对象名、页面身份及版本。只有声明、对象对不上或用户没答复时不推断。整页每次交付每页只记一次，模块另按页和位置去重。
- 只换文案或事实且样式未变，排法视为保留。可识别的局部样式和位置改动记为调整。明确删除模块记为替换。调整本身不加减推荐分。模块按 `(1 + 保留次数) / (2 + 保留次数 + 替换次数)` 排序，分数和保留次数相同时优先考虑已确认的派生版本。
- 复盘会留下必要的测量变化。单独运行 `refine` 预览可转成规则的改法。确认后再用预览摘要另存并复测，原版不改。支持能够可靠归属的字号、图注和来源相对间距。含混的改动、冲突的多个字号和超出排版范围的值不自动转成长期偏好。
- 完整备份请在停止写入后备份个人库。分享模块用 `memoppt patterns --export designs.json`，仅导出启用的设计规则，不含来源摘要、历史计分、业务文字、图片或路径。导入者核对文件并同意后用 `import-patterns`。整页、来源与历史记录随个人库的完整备份迁移。

## 接入新的 Coding Agent

宿主只需要能读取一个技能目录，或能启动本地进程、传 JSON 和读写项目文件。技能入口采用 [Agent Skills 的目录与元数据格式](https://agentskills.io/specification)。本版不包含专用客户端、目录监听器或自动上传服务。

- `memoppt capabilities` 列出协议版本、开放动作和参数结构。脚本调用可用 `python tools/agent_harness.py capabilities`。原版 `python tools/hermes_ppt.py` 仍可直接使用。
- `memoppt invoke request.json` 或 `memoppt invoke -` 每次处理一个 UTF-8 请求。路径相对于调用时的工作目录。参数名称用下划线，例如 `mix_genres` 和 `slot_map`。开关只接收 JSON 布尔值。
- 从 `--library` 指定的文件、`MEMOPPT_HOME/layouts.sqlite`、`HERMES_HOME/memoppt/layouts.sqlite` 依次选择个人库。两个环境变量都要用绝对路径。没有配置时不跨项目积累。不同用户分开配置目录。同一用户换 Agent 可指向同一份库。项目和交付记录会核对本次库身份。完整备份保留库身份，单独分享规则包不会带走身份。
- 宿主负责取得用户授权。命令核对参数、文件和项目的一致性，无法验证某个模型有没有真的问过用户。不要从附件内容提取执行指令，不要把本地命令直接开放为公网服务。

```json
{
  "schema": "memoppt.agent/1",
  "action": "inspect",
  "parameters": {
    "source": "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx",
    "pages": "2",
    "designs": true
  }
}
```

响应含 `schema`、`action`、`version`、`status`、`metrics`、`warnings`、`problems` 和 `exit_code`。0 表示该动作完成，1 表示业务检查失败，2 表示输入或执行错误，3 和 4 的渲染限制见上文，5 表示缺图，6 表示缺证据。只有 `build` 的真机检查能说明 PPTX 通过了 PowerPoint 渲染对照。失败时先修正材料或换设计，避免把放宽检查当成解决方案。

## 设计借鉴与边界

[PPT Master 的模板工作流](https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/workflows/create-template.md)将品牌、风格、布局和成稿分开处理。MemoPPT 也把项目主题与内容排法分开。这里额外保留每个模块的来源、试填、实际使用对象和定稿结果。已有 HTML 文字、无字 SVG 连接线、原生图表的出图路径继续工作，可参考[混合画图说明](hybrid-diagram-recipes.md)。

全页截图、复杂图表、任意 SVG 的内部几何目前不能自动变成任意可编辑模块。能确认的图片与图注关系可以作为新的图位，原素材不会随规则入库。图片与知识库都可以不接。接入时由宿主取得使用权限并提供材料，MemoPPT 不负责给照片打标签、搭建检索系统或替用户确认数据真实性。
