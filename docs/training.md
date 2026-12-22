# 培训课件怎么讲

适用于学员需要学会一种判断、识别一个故障或掌握一项操作的课程。沿用原主题体裁，给 `prepare` 加 `--training`。管理汇报和课程宣讲仍可用常规大纲。

## 先定一道课后题

动笔前写出一个学员没见过、但可以用所学方法解决的情境。写下怎样才算答对，倒推他必须看懂的那一处变化。若任务只说“做个培训 PPT”，先问培训主题、对象和课后希望他们会做的事。已给的条件直接使用。

这套方法来自对一条电迁移科普视频的拆解。最关键的追问是，所有原子一起移动，为什么偏偏只有一个位置出现空洞？先让人看到进出相等时存量不变，再只改变补入速度。把反例说完整，学员才知道旧解释缺了哪一步。

## 把动作转成页面

| 需要学会什么 | 页面怎么安排 | 讲师怎么接 |
| --- | --- | --- |
| 发现异常 | 封面直接给案例。把日常状态和意外结果放在同一对象上，暂缓专业术语 | 请学员猜原因，记录最可能的误判 |
| 识别一个变量 | 保留原对象、视角、颜色和单位，只改一个条件。先亮出基准，再揭示变化 | 先问如果原猜测成立，会看到什么 |
| 理解机制 | 简化到一次动作，再回到实物。类比要有适用边界 | 追问“只发生这一步，就足以得到结果吗” |
| 读懂证据 | 先指出样品和量尺，再读数，最后解释。先讲单个样品的判据，再讲整批比例 | 问数据能支持哪一句，哪一句还需对照 |
| 避免误判 | 给一个相同结果、不同原因的反例。给出解决措施可能带来的代价 | 让学员列出还缺哪些信息 |
| 做出行动 | 回到开场，指出具体工序、核查记录或决策动作 | 换条件出题，先收回答，再看讲师备注 |

一页只要求学员更新一个判断。遇到新分母、新单位或换实验组，先说清基准；必要时多给一页。相同对象上的几次指认可以共用一页。视频的字幕段、主标题段和 PPT 页没有固定换算比例。

真实显微图、现场照片和原报告图应保留出处、图例、比例尺及授权范围。没有真实图时先列缺口。机制示意允许抽象，说明省略了哪些条件。实测、趋势重绘、条件推算和外推分开标。多组倍率不得跨对照组相乘。

## 试跑

以下为虚构的班组长教学案例。所有输入都在本地，无需个人库、图库或模型接口。

```shell
python tools/agent_harness.py prepare --project lesson-demo --genre technical --training --no-local-store --pages 8-8 --facts samples/training/facts.json
python tools/agent_harness.py plan --project lesson-demo --outline samples/training/outline.json --facts samples/training/facts.json
python tools/adaptive_render.py render lesson-demo/payload.json --facts samples/training/facts.json -o lesson-demo/preview
```

最后一步需本机已有 Playwright 和 Chromium。也可以只执行前两步，打开 `lesson-demo/rehearsal.html`，用左右键翻页，先答题再点“查看讲解与追问”。讲师预演页面不含外部依赖。它包含完整答案，不能直接作为保密测验发给学员。

案例中两条线的良率分别从 90% 升到 100%、60% 升到 70%，全厂却从 87% 降至 73%。上一天甲、乙各做 90 件和 10 件，次日两线产量对调。控制两条线当天各自的良率，按上一天配比试算得到 97%。最后让学员独立计算第三种配比，并说清为何不能把试算写入生产实绩。

## 接入现有大纲

参考 [完整八页示例](../samples/training/outline.json) 和 [模拟数据](../samples/training/facts.json)。JSON 调用在 `prepare.parameters` 里设 `"training": true`。也可以直接提交带有 `training` 的大纲，适合不使用本地库的宿主。已启用培训的项目若误传普通大纲，会明确报错。

- `training` 写 `audience`、`objective`、`misconception` 和 `debrief`，分别交代学员、可观察目标、常见误判、开场案例的解释。
- `cover.claim` 写现场问题。各章仍保留章名和主张供备课，培训模式按封面、正文、结尾的顺序排页，不插入目录与章节页。页数预算据此计算。
- 正文的 `teach` 对象写 `role`、`ask`、`focus`、`explain`。分别指定教学任务、要问的问题、让学员看哪一处、教师如何讲。角色可从 `observe / mechanism / contrast / evidence / boundary / action` 中按需选取、重复。下一页的问题会自动接到上一页讲师备注里。
- `contrast` 写 `fixed` 与 `change`。写了 `analogy` 就补 `limit`。缺少对照或反例、没有行动页会提示复核，不强制课程长度或顺序。
- `evidence` 要有带来源的事实、带来源的论据或 `evidence_gap`。该页如需配图，把 `media.visual.role` 标成相应真实素材，例如 `micrograph`、`screenshot`、`photo`、`source_figure`。不要在证据页放装饰插画。真实图被标记为必需、完整显示、禁止生图。最终还要核对原始来源，结构检查无法替代这一步。
- `closing.claim` 是新情境中的问题。给学员的已知条件放在 `subtitle` 和 `points`。答案与判据写在 `closing.answer`。不要放入可见的正文、页标题、图题或事实显示值。备注可以被阅读，考试版需另行去掉。
- `plan` 输出 `storyline.md`、`rehearsal.html` 和证据检索表。证据未齐时沿用原流程返回 6。通过后才生成本轮 `payload.json`。课题内容与讲法由宿主根据材料填写，工具负责校验、衔接与编排。
- 正式交付继续按[大纲与审核](outline-and-draft.md)执行。HTML 主引擎带上培训 payload 和逐页 `ppt-page-id`，程序按 ID 放入隐藏讲师备注并保留手写备注。稿件回改后重新规划，核对追问能否接上；跨章交叉移动或删掉收尾练习需人工复核。
