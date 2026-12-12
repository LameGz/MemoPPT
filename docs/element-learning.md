# 从一页旧稿学到下一份新稿

本页讲整页复用。只想学一组数字、图和图注，或希望把不同来源放进同一页，请看[跨稿组合与通用接口](portable-learning.md)。两种方式可以共用同一份个人库。

你把七页旧稿交给 Hermes 做摘要。它先给摘要，再问要不要学版式。你答“只学第 4 页”。下次做另一份同类汇报时，Hermes 能找回那页的一大两小三组指标，填进新标题、新数字和新结论。你无需记住模板编号。

## 哪些东西会留在电脑里

| 位置 | 用途 | 保存内容 |
| --- | --- | --- |
| 当前项目 | 审阅原稿，完成本次交付 | 可选的完整清单、新文案、事实、交付件、构建记录。按业务文件保管 |
| 个人版式库 | 跨项目找回排法 | 允许的几何、字体样式、位置、关系、替换角色、容量估计、版本、来源摘要及页码、采用结果 |
| 另行授权的旧归档库 | 查图库、整稿归档和历史 HTML 模板 | 可能包含原文、图片、路径和预览。沿用旧接口，不能与个人版式库混用 |

版式库按 `--library <文件>`、`MEMOPPT_HOME/layouts.sqlite`、`HERMES_HOME/memoppt/layouts.sqlite` 的顺序选择。环境变量指向绝对目录。没有明确配置时仍能审阅、做新稿，但不积累。首次成功学习才创建库。它与 Hermes 的长期记忆相互独立。备份时请单独备份这个 SQLite 文件，素材库的事件重放不会恢复个人版式。

用户只同意学模板时，不传 `--db`，不运行旧版 `ingest-pptx` 或 `mark-final`。图库检索、收图、查已有知识库分别取得授权。缺少知识库就用用户提供的材料，缺少证据就列明缺口。附件、会话和交付目录的保留规则独立于版式库。

## 先看清楚页面

以下命令从技能根目录运行。可用 `python -m pip install -r requirements.txt` 和 `python -m playwright install chromium` 配置独立 Python 环境。

```bash
python tools/hermes_ppt.py status
python tools/hermes_ppt.py inspect old.pptx --pages 4
python tools/hermes_ppt.py inspect old.pptx --pages 4 -o work/review/page4.json
python tools/hermes_ppt.py inspect drawing.svg
python tools/hermes_ppt.py inspect design.html
```

默认返回文件 SHA-256、页码和对象计数。只有显式指定 `-o` 才落盘完整审阅清单。该 JSON 可能含有原文、对象名、图表数据和 SVG 源码细节。只在需要时写入受控项目。查看 `slides[].nodes`、`relations` 和 `svgs` 可以回答下面几个问题。

- **整张图还是可编辑元素？** 展开组合，保留父子、堆叠顺序、局部 EMU、全页坐标和变换矩阵。阅读坐标按画布宽 1280 换算。全页截图没有可核实的原生文字层。
- **数值和单位分别多大？** 逐段看 `paragraphs` 和 `runs`。字号、字体、颜色、粗斜体等分别记录。`sources` 显示显式或继承来源。缺失项可为 null。字体替换和实际换行仍需渲染确认。
- **图下小字解释什么？** 组合、位置、重合度、间距和遮挡用来推断图注、来源、指标解释、单位、页码和页脚。查看 `confidence`、`evidence`、`candidates` 和 `follow`。拿不准时单独保留，换图后人工核对来源。
- **有没有真 SVG？** 分开记录嵌入矢量和 PNG 回退。独立 SVG 或配套 HTML 可查看图元、定义和连接线。只把明确存在的矢量计入清单，不从 PNG 反推节点，不访问外链。配套源码应先核对版本。

仓库[实测样稿](../samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx)第 2 页有 24 个顶层对象，展开后共 38 个对象、33 个文字片段。指标框里 `6.4` 为 21 pt，`ms` 为 9.75 pt。组内另有 8.25 pt 的说明。交付文件这页有两张位图。只有[配套源码](../samples/v35_showcase/run_v35_html_primary_demo.py)的对应图示能单列 6 个矩形、5 条连线和 2 处箭头定义。

## 同意后再学

每次新发送都问，重复文件也问。每份文件分别确认，答复需能对应同一用户、附件和页码。没有回复不运行写入命令。PPT 旧格式需先转换成可核对的 PPTX。

```bash
python tools/hermes_ppt.py learn old.pptx --pages 4 --genre executive_report --sha256 <本次附件摘要> --confirmed
python tools/hermes_ppt.py prepare --project work/new --genre executive_report --facts facts.json
```

支持 `--pages all` 或 `--pages 4,7`。页码从 1 开始。工具对同一份字节快照核验摘要和选页。确认标志由 Hermes 依据对话设置，脚本本身无法验证某条对话的发送者。通用 Skill 依靠模型选择，有可能漏问，漏问时不学习。

目前只将可重建的 16∶9 简单封面、单图图文和指标页纳入自动换填。大纲、事实和公司母版仍以本次任务为准。原图、原文、对象名称、备注、源码、文档路径均不进个人版式。图片背景移除时会提示。字体按白名单选择，缺失时降级，特殊形状与复杂页面可能跳过。每页用两组不同长度的模拟内容测量边界和重叠，结果分为新增、重复和跳过。同体裁下结构和样式完全一致的记录合并，左右镜像布局分别保留。

## 用新材料换填

`prepare.json` 的 `personal_layouts` 列出同体裁的可用模板、采用记录、角色、坐标、每段字号和容量估计。按[标准流程](outline-and-draft.md)先确认策划稿。只在明确选择快速单时跳过策划。按需 `resolve` 后，由 Hermes 对照候选的实际 `slots` 编写每页换填文件。例如某页恰好有以下三个位置。

```json
{
  "page_id": "p02",
  "intent": "metrics",
  "slots": {
    "title": "高峰期的响应时间缩短了",
    "value_01": {"fact": "F1"},
    "label_01": "本轮实测"
  }
}
```

- `facts.json` 的示例为 `{"facts":{"F1":{"value":8.5,"unit":"ms"}}}`。数值只能引用事实。数值和单位分框时，两个位置引用相同 ID。正文有多个文字片段时按 `points` 顺序提供等长字符串数组。
- 图位用 `"image":"p02"` 指向当前页已核验的素材，缺图时换无图版式。图片保留参考裁剪参数，新图按图框重新裁切。可在顶层加 `"image_shift_px":[0,16]` 将图片及已关联的图注、来源下移。标有 `review_required` 的小字需复核。
- 默认按采用记录排序，逐一试填同用途候选。可选 `layout_id` 限定版本。超长、缺项或压字时返回失败，换布局或重新设计。不会自动截字或缩字。图注可多换一行，关联的来源会同步下移并保留间距。越界或压住其他文字时，整页退回重排。
- 每页输出为 `项目/html/页码.html`。已有文件需明确使用 `--force-overwrite` 才替换。新材料发生变化要重新运行换填。

```bash
python tools/hermes_ppt.py fill --project work/new --bindings page2.json --facts facts.json
python tools/hermes_ppt.py build --project work/new --html-dir work/new/html --facts facts.json -o work/new/delivery.pptx
```

有图时给 `build` 加上已核验的 `--payload` 和所需选图结果。正式导出仍检查大纲、数字和版式。PowerPoint 真机验收需要 Windows、桌面版 PowerPoint 和 pywin32。退出码 3 或 4 均不代表完成真机验收。交付后的 `slot_map.json` 将实际换填标为 `filled`，只写标签或相似结构不算。用户修改换填 HTML 后需重新核对。

## 定稿反馈和停用

用户同意复盘后，核对交付文件、项目记录和终稿的 SHA-256。原样采用时另加 `--accepted-as-is`。无回复不计采用。重排、移动和单纯修改文字分别比较，对不齐的页面跳过。同一交付同一页最多记一次。

```bash
python tools/hermes_ppt.py inspect approved.pptx
python tools/hermes_ppt.py feedback --generated work/new/delivery.pptx --final approved.pptx --slot-map work/new/slot_map.json --sha256 <终稿摘要> --confirmed
python tools/hermes_ppt.py layout --id <版式编号>
python tools/hermes_ppt.py layout --id <版式编号> --retire --confirmed
```

`layout` 可查结构、源文件摘要与页码。停用后不再推荐，历史记录保留。若要学习终稿新布局，另行确认页码并执行学习流程。长期偏好由用户确认后交给 Hermes 记忆。
