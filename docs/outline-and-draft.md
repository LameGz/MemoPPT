# 从大纲到定稿

在仓库根目录运行。示例中的 project 为项目目录。事实材料由 Hermes 从 WeKnora 或其他可信来源检索并核对。工具只消费本地材料。

```shell
python tools/hermes_ppt.py prepare --project project --genre executive_report --facts facts.json --pages 6-12
python tools/hermes_ppt.py plan --project project --outline outline.json --facts facts.json
python tools/hermes_ppt.py draft --project project --payload project/payload.json --facts facts.json -o project/draft.pptx
```

## 审阅大纲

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

## 从修改稿回写

```shell
python tools/hermes_ppt.py plan-sync --project project --draft project/draft.pptx --edited edited.pptx --outline outline.json
```

先读 outline.patch.json，再加 --apply 应用能由大纲表示的顺序、删页和标题改动。修改后的大纲需重新确认。事实数字改动进入 fact_conflict，交由资料维护人核实。定稿 mark-final 后可审阅 proposed_outline_rulings，并显式使用 judgment_store record --page-type deck_outline 录入确认的规则。

## 复现实例

运行 python samples/v40_plan_demo/run_v40_plan_demo.py 可生成示例策划稿。使用 --by waived 可对随附虚构材料运行完整的演练。脚本要求策划稿和成品都通过 PowerPoint COM 视觉闸门，输出二者的同页截图与 metrics.json。
