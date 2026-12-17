# 旧原型补齐与复核

`complete-blueprint` 根据一张参考图、同一页的 `memoppt.blueprint/2`、新内容绑定和事实生成副本。原件保持不变，命令不访问 SQLite、网络或宿主记忆。宿主按客户和稿件选择输入，完成后自行决定是否保存经验。

## 运行一页

```sh
memoppt complete-blueprint reference.png --blueprint blueprint.json --bindings bindings.json --facts facts.json
memoppt complete-blueprint reference.png --blueprint blueprint.json --bindings bindings.json --facts facts.json --out-dir completed
```

第一条只返回报告。第二条创建新目录，拒绝覆盖已有目录。从源码运行时把 `memoppt` 换成 `python tools/agent_harness.py`。没有事实引用的纯文字页可以省略 `--facts`。

如宿主已有这份原稿的人工标注，可以显式传入 `--prior-bindings 手动版/bindings.json`。仅检查 `bottom_strip` 和 `alerts`。当前绑定优先。区块 ID 和该字段以外的整块内容都要匹配。内容不匹配时报告 `prior_content_mismatch`，继续按本次输入判断。不会从旧稿带回图表数值或按文件名猜测归属。

## 给宿主的 JSON 请求

```json
{
  "schema": "memoppt.agent/1",
  "action": "complete-blueprint",
  "parameters": {
    "image": "reference.png",
    "blueprint": "blueprint.json",
    "bindings": "bindings.json",
    "facts": "facts.json",
    "out_dir": "completed"
  }
}
```

使用 `memoppt invoke request.json` 或 `memoppt invoke -`。外层 `status` 表示命令是否执行成功。覆盖情况看 `metrics.status`。主流程应保留所有 `needs_input`、`review` 和未解释的 `after.findings`。预算提示与真实渲染溢出分别报告。

| 输出 | 用法 |
|---|---|
| `blueprint.json`、`bindings.json`、`facts.json` | 一起用于下一次编译。补齐时新增的差值和流程序号有独立事实引用。 |
| `page.html` | 参数化源页，保留事实占位。 |
| `html/page.html`、`fact_lock.json` | 已注入事实的预览和逐页数字约束。多页合并前给各页唯一文件名，并同步改名 `numbers_by_source` 的键。不要把各页重复的事实 ID 扁平拼接。 |
| `report.json` | `memoppt.completion/1`，含逐项操作和依据、待补字段、复核项、前后两次原图审查、排版和字数检查。 |

## 自动判断的边界

| 参考信号 | 自动处理 | 仍需宿主判断 |
|---|---|---|
| 卡片底部有实色条 | 优先用当前或匹配的历史底栏，否则尝试把独立尾句移到底栏 | 如需审批文案，提供 `blocks.<id>.bottom_strip`。正文拆句不代表批准。 |
| 分组横条缺单位 | 标题末尾包含完整指标名，且恰有一个整数系列的合计与该指标相等时，复用指标的计数单位 | 合计或名称不匹配时保留原样。 |
| 横条旁有两列对齐数字 | 从可识别的前后期、实际与目标等两组同单位事实做减法。百分数的差显示为百分点。每个分类单独绑定 | 第二列需要另一组基准。可提供 `delta_columns`，每列的 `values` 按分类名映射事实。 |
| 横条有相邻色段 | 只有提供 `stackable: true` 且系列同单位、可相加才堆叠。跨期比较保留分组 | `target_line.value` 需要独立的目标事实。保留原分类，禁止从像素读数补值。 |
| 折线区存在等间距柱形 | 两个有名字且同单位的系列、柱数与分类数相同时，第一组为柱，第二组为线 | 双轴和多义顺序需显式指定。 |
| 流程节点上方有红色标记 | 映射到唯一的步骤间隙。可用 `alerts` 指定 `after_step` 和 `label`，从 1 开始 | `reference_geometry` 仅表明原图位置，不能证明新流程的业务断点。 |
| 左表右图、线尾标注、并排指标栏 | 核对图文结构及参考图信号，补分隔线、末值标签和分栏。共享图例要求系列名称、次序、颜色一致 | 线尾和共享图例是独立可编辑文本。直接在 Office 更改工作表后需同步更新这些文本，或从新事实重新生成。 |
| 小趋势图 | 从 `items[i].sparkline` 读取至少三个按时间升序排列的同口径观测，支持数值或事实引用 | 单次快照只保留当前值。不同类别不能拼成时间序列。 |
| 步骤编号、表格时点 | 仅在节点和表头按顺序对应时，复用表头、派生序号并对齐列中心 | 检查步骤含义。类别及表格数量只在绑定提供完整内容时更新。 |

## 补数据后重跑

例如需要为一个指标补趋势时，在原绑定的对应项填写 `"sparkline": [{"fact":"M1"},{"fact":"M2"},{"fact":"M3"}]`。在本页事实表提供三个同口径观测，最后一个可复用当前值。用新目录重跑原命令。输入新的事实时，已补齐副本也支持重算本工具生成的差值。更改了计算口径、表头或步骤结构时，从原蓝图重跑，避免沿用旧的对应关系。

每个候选都会重新编译。新增溢出、碰撞或不支持的布局会撤回该候选及其派生事实，原因记入 `review`。工具不会添加忽略项来消除警告。交付前还要核对网页和 PPTX 的实际渲染、图表内嵌工作表、横条与差值的行中心。WPS 导出只提供兼容性证据。
