# 从大纲到定稿

在仓库根目录运行。示例中的 project 为项目目录。事实材料由 Hermes 从 WeKnora 或其他可信来源检索并核对。工具只消费本地材料。

```shell
python tools/hermes_ppt.py prepare --project project --genre executive_report --facts facts.json --pages 6-12
python tools/hermes_ppt.py plan --project project --outline outline.json --facts facts.json
python tools/hermes_ppt.py draft --project project --payload project/payload.json --facts facts.json -o project/draft.pptx
```

## 审阅大纲

制作内部带教、技术培训和科普课件时，按[培训模式](training.md)在 `prepare` 加 `--training`。该模式从开场案例直接进入正文，按封面、正文和收尾练习计页。下文的目录和章节页规则适用于普通汇报。

可从 [完整示例](../samples/v40_plan_demo/outline.json) 开始。填写全篇结论、页数范围、封面、分章主张、正文页与收尾页。总页数包含自动生成的目录和章节页。目录固定使用 agenda，每个章节页使用 section- 加 part_id。全稿 page_id 唯一。

正文和收尾页应给出 supports、带 source 的论据或明确的 evidence_gap。points 的 fact 必须出现在同页 supports 中。所有引用都要能在 facts.json 中找到。页型和体裁使用 taxonomy.json 中的规范名，标题长度以 prepare.json 的 budgets 为准。

结构错误返回 1。缺口返回 6，并写出 retrieval_queries.json 和 storyline.md。逐条检索并核对来源后更新大纲。短标题、连续同型、相似主张、篇章长度或未用事实会产生提示。程序无法判断因果关系、来源质量与战略取舍，这些判断由审阅人负责。

## 审批与生产

展示策划稿，等待审阅人决定。以下命令在获得明确确认后执行。

```shell
python tools/hermes_ppt.py approve-plan --project project --outline outline.json --facts facts.json --by user
python tools/hermes_ppt.py resolve --project project --payload project/payload.json --db library.sqlite
python tools/hermes_ppt.py build --project project --engine html --html-dir slides --facts facts.json --payload project/payload.resolved.json -o project/final.pptx
```

明确豁免审阅时使用 --by waived。保留已知证据缺口需额外指定 --allow-gaps。HTML 文件按名称排序，每页填写 ppt-page-id 元标签，主张写在 data-ppt-role="title" 或 h1 中。事实用 data-fact 或图表 series.values 的 fact 引用。默认忽略空白与标点，允许双字组相似度达到 0.75 的精简标题。--strict-claim 要求去除空白和标点后完全一致。新增事实提示、漏用事实失败。更换大纲后需重新确认。

## 重跑与文件保护

运行 `plan` 会写入 `plan_pending.json`。再次规划后需要重新确认。只有 `approve-plan` 成功才会解除等待状态。草稿预览和找图可在等待期间继续。需要快速制作时，为快速单使用单独的项目目录。

- 文件名中的页码按相同宽度补零，例如 `01_项目9.html` 排在 `02_进度.html` 前面。模板预览和页面映射都跟随成品页序。
- 提供 `--facts` 时必须能读到对应文件。构建按页校验数字。备用引擎核对页面内容所用的事实编号，备注和大纲中的引用不能代替展示内容。已审批项目请通过 HTML 主引擎制作自定义页面，或使用结构化的备用引擎输入。
- 草稿和成品重建前会核对之前的导出记录。手改过文件或缺少记录时，请另存为新文件。仅在明确要丢弃手改内容时使用 `--force-overwrite`。即使指定该参数，导出检查失败也会保留旧成品。
- `slot_map.json` 记录交付文件的摘要和本次模板源码快照。复盘时使用同一次交付的原始成品、对应的页面映射和人工定稿。逐次生成的源文件、预览和检查记录保存在项目目录内，复盘前请保留它们。

## 从修改稿回写

```shell
python tools/hermes_ppt.py plan-sync --project project --draft project/draft.pptx --edited edited.pptx --outline outline.json
```

先读 outline.patch.json，再加 --apply 应用能由大纲表示的顺序、删页和标题改动。修改后的大纲需重新确认。事实数字改动进入 fact_conflict，交由资料维护人核实。定稿 mark-final 后可审阅 proposed_outline_rulings，并显式使用 judgment_store record --page-type deck_outline 录入确认的规则。

## 复现实例

在安装了桌面版 PowerPoint 的 Windows 上执行 `python -m pip install pywin32`，然后运行 `python samples/v40_plan_demo/run_v40_plan_demo.py` 生成示例策划稿。使用 --by waived 可对随附虚构材料运行完整的演练。脚本要求策划稿和成品都通过 PowerPoint COM 视觉闸门，输出二者的同页截图与 metrics.json。
