# 参考截图与 `memoppt.blueprint/2` 编写速查

当用户发送参考截图、信息图、咨询 PDF 渲染页（PNG / JPG / WebP）或复杂旧 PPTX 要求学版式时，先通过只读测量取得空间网格，再生成不含原文与原图的 `memoppt.blueprint/2` 可组合多面板 Block-Graph。

## 1. 标准学习步骤

1. **只读测量**：`memoppt inspect-image <图片> --grid-out grid.png`，在本地测量色板、空间墨迹网格、主体栏数与品牌色覆盖。
2. **宿主生成蓝图**：结合网格图生成 `memoppt.blueprint/2` JSON（绝不含原文与原图），可先过 `block_graph.normalize_host_blueprint` 归一化，再用 `block_graph.collect_validation_errors` 一次获取全部字段报错与合法枚举。
3. **两阶段入库**：
   - 先运行不带 `--confirmed` 的 `learn-image`：依次过原图空间/品牌色核验、3 组跨主题试填、`deck_lint`、`topology_lint(strict=True)` 与 `visual_critic`（含框内空洞、字阶层级与图表冗余告警）。
   - 经用户明确同意后，再带 `--confirmed --sha256` 存入隔离的 `image_archetypes` / `image_styles` 表（绝不混入 OOXML `personal_layouts`）。
   - 竖版长图仅允许 `--scope style`。
4. **复用与补全**：
   - 写 `bindings.json` 前先跑 `slot-brief --id <arc_id>` 获取逐块字号、行列比例与 `[min, target, max]` 字数/行数预算。
   - 用 `apply-archetype`（返回 `budget_audit` 差额诊断，可选 `--emit-recipe` / `--emit-payload`）编译异构区块，或用只读 `recipe` 导出动态参数化的 `memoppt.design-recipe/1`。
   - 有漏项的旧原型见 [蓝图补全](blueprint-completion.md)（`complete-blueprint`）。

## 2. 视觉还原与禁止降级规则

- 用 `style.type_scale` 拉开大标题 / 栏标题 / 正文字号层级。
- 白底无描边外阴影卡用 `elevated`；头在线上 + 下方浅底要点面板用 `ruled` + `header_above_rule: true` + `body_fill: "tint"` + `inline_lead` 同行粗体要点。
- 横向括注用 `bracket`；左侧强调条用 `accent_left`；顶 / 窄侧导航用 `nav_strip` / `nav_rail`。
- 标题 / 副标题品牌色用 `title_color_role` / `subtitle_color_role` / `subtitle_compact`。
- 原生多系列图表用 `column_grouped` / `bar_grouped` / `line_series` + `chart_style: "consulting"`（自动带 `%` 单位、隐藏冗余纵轴与深色网格、右侧纵排图例）；多行来源注释用 `footer`，并写无路径溯源 `source_ref`。
- **禁止**把多系列数据图降级成 KPI 卡片，禁止把有栏头/阴影/品牌色的页面退化成全 `header="none"` 素颜灰框。
- 品牌签名类特例装饰（如特殊后缀符号、旋转按钮等）走 `recipe` 交由宿主在 HTML+SVG 轨自由精作。

## 3. 字段硬约束速查

| 字段 | 合法值 / 约束 |
|---|---|
| `media.asset_policy` | `"new_text_free_asset"`（或省略；禁止原图复用/裁剪） |
| `media.visual` | 对象，键取 `role / view / composition / finish / backdrop / texture / colour / clear_space` |
| `media.focal` | `[x, y]` 浮点数组 |
| `group.combinator` | 仅取 `stack / grid / split / overlay` |
| `flow.direction` / `stat.direction` | 仅取 `row / column` |
| `style.ladder` | 2–6 个 `#RRGGBB` 色值 |

## 4. 从复杂旧 PPTX 提取风格 DNA 或块图谱

- **风格 DNA**：`learn-style <文件> --genre <体裁>` 两阶段预览，经 `--confirmed --sha256` 存入 `pptx_style_dna` 表，`compose --style-id` 透传（含无卡片 `flat` / 细线 `divider`），`styles --retire / --restore --confirmed` 对称停用恢复。
- **多面板块图谱**：`inspect-blocks <文件> [--pages ...]` 只读提取实测 `memoppt.blueprint/2`（不含原文原图）；`learn-blocks <文件> --genre <体裁> --page <页码>` 经 3 组跨主题试填与 `topology_lint(strict=True)` 预览后，带 `--confirmed --sha256` 存入 `image_archetypes`（永久保留 `origin="ooxml_measured"`，绝不污染 `personal_layouts`）。
