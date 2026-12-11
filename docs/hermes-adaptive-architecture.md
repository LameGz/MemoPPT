# Hermes 调度型 PPT 三支柱架构定稿设计（三模型会审收敛版）

> **会审来源**：初稿由 Gemini 4 Neon 起草，经 **Devin Claude Opus 5.5**（[10_arch_review_by_DevinOpus55.md](../../research_reports/10_arch_review_by_DevinOpus55.md)，压测与失效模式）与 **Codex Astra 6.2**（[11_arch_review_by_Astra62.md](../../research_reports/11_arch_review_by_Astra62.md)，系统收敛与 ROI）独立评审后，吸收全部共识与关键修正，收敛为本定稿蓝图。
>
> **总判断**：三根支柱方向完全正确，但**实施顺序反转**为 **`M0 统一词表与基准 → M1 自适应模板薄切片 → M2 本地图库智能复用 → M3 策展式 PPT 档案库`**；持久化状态收敛为 **`1 个共享 library.sqlite + 追加式事件日志 + 单项目不可变 assets.json 快照`**；Hermes 在线出稿收敛为 **`prepare → resolve → build` 3 步批量调用链**。

---

## 一、三方会审达成的 6 条核心架构铁律（改掉初稿的坑）

| # | 初稿原设计（已废止） | 会审发现的真风险 | **最终定稿决策** |
|---|---|---|---|
| **1** | 排期 `M1 档案库 → M2 图库 → M3 模板` | 先建档案库抽出的拓扑字符串没人消费；没有模板槽位契约，图库也没有命中标准。 | **反转排期：`M0 词表与评测基线 → M1 自适应模板 → M2 本地搜图 → M3 精选档案库`**。先让日常汇报与 BP 稳定一次过稿，再按真实瓶颈投图库和档案库。 |
| **2** | 5 处分散存储 + `sync-memory` 写 12 条进 `MEMORY.md` | 3 套页型词表已分裂导致静默空召回；Hermes 官方 `MEMORY.md` 上限仅 **2,200 字符**且为启动冻结快照，脚本硬写会爆仓/冲突；可变 `rating` 列会与裁决库裂开。 | **单一真相源收敛**：① 新增 `taxonomy.json` 统一所有词表（非法值报错不静默）；② 跨项目合并为 **1 个 `library.sqlite`**（WAL 模式，定位为可重建缓存/索引）+ 不可变 `events.jsonl`（人的判断与定稿事件，评分由事件计算）；③ 每份交付保留独立 `assets.json` 快照（历史不随库纠错漂移）；④ `MEMORY.md` 只放 ≤ 300 字符的召回指针。 |
| **3** | 无名图全盘 VLM 打标 + 文本向量 + `dHash` 自动删连拍 | VLM 不认公司私有型号/人名/厂区；全盘打标又贵又有隐私风险；`qwen3-embedding` 嵌入文本描述和 FTS5 搜的是同一份信息；FTS5 默认不切中文、trigram 查不到 2 字词；`dHash` 会误杀白底不同型号/配色产品图。 | **可信来源分级 + 真正惰性 + 零误删**：① 实体标签必带 `source`，硬过滤只认 `user / pptx_context（历史 PPT 配图自带标题！）/ path_rule / ocr_exact / exif(地点)`，VLM 描述只做软召回；② 批量打标用 CLI + **Hermes cron `no-agent` 模式**（移出对话循环）且配目录隐私策略；③ FTS5 建预切 **CJK bigram 列**，首期不上向量服务；④ `dHash` **只折叠不删除**，且须同时满足 `EXIF 时间差 ≤ 10s + 同相机 + 色直方图相近`。 |
| **4** | 6 格原图接触表盲选 | 缩略图看不清模糊/水印；原图与 4:3 cover 槽位裁切不同导致切掉主体；VLM 有位置偏好且全不合适时仍硬挑。 | **两段式确定性预检 + 槽位裁切拼图**：先在原图分辨率做清晰度/水印确定性预检；拼图**直接展示按目标槽位裁切后的预览**，显式加 `#0 = 全部不合适`；未有文件级证据的私有型号由供图人用**反向拼图（1 实体 × 24 候选）**一次勾选认证并缓存。 |
| **5** | 自适应模板 3 级自由循环自愈 + 12 套骨架 | `compact ⇄ 换网格` 会死循环震荡；`overflow:hidden` 会让网页裁字但 PPTX 全文溢出；经济模型在 10 套骨架里会众数坍缩重复选同一种；`--base-pptx` 未算母版安全区会压 Logo、背景错色。 | **单调有限状态机 + 企业母版一等公民**：① 首版精简为 **1 套默认主题 + 4 类核心参数化骨架**，代码控制整册节奏（同骨架连续 ≤ 2 页）；② 文本槽禁 `overflow:hidden`，填充率 ≤ 92% 算 fit，自愈只能单向推进（≤ 4 步，拆页深度 ≤ 1，CLI 定切分点禁模型增条目）；③ 有 `--base-pptx` 时母版为最高权威（派生主题色、计算 Logo/页脚安全区、映射封面/章节版式、标题进 title 占位符）。 |
| **6** | 档案库全量自动抽槽位容量 + `rating + 1` | 单个样本观测字数 ≠ 物理容量；自由文本框稿自动抽废率高；`rating + 1` 丢掉了“老板具体改了哪里”的高价值信号。 | **策展式范例库 + 定稿 Diff 学习**：整册入库只自动抽 **Theme DNA** + **把 `ppt/media/*` 连同幻灯片标题灌入素材库（打通支柱一和支柱二！）**；版式只对人点名的精选页抽取，且必须落到模板骨架的参数空间；新增 **生成稿 → 老板定稿结构化 diff** 提炼候选裁决。 |

---

## 二、收敛后的系统全景（Hermes 3 步批量调度）

```mermaid
flowchart TB
    subgraph TAX["M0 · 统一底座（唯一词表 + 单一真相源）"]
        T1["taxonomy.json<br/>统一 genre / intent / page_type / archetype"]
        T2[("library.sqlite (WAL)<br/>assets + archive_decks + archive_pages + rulings 视图")]
        T3["events.jsonl (Append-Only)<br/>人的裁决 / 实体确认 / 定稿记录"]
        T3 -->|"物化计算评分与状态"| T2
    end

    subgraph INGEST["离线 / Cron no-agent 入库（零 Agent 对话上下文消耗）"]
        P1["历史好 PPT / 老板定稿"] --> I1["ref_ingest v2（修占位符继承/组坐标/fontScale）"]
        I1 -->|"Theme DNA + 精选页参数"| T2
        I1 -->|"ppt/media/* + 所在页标题 (pptx_context)"| T2
        P2["本地无名图库 + 研报 PDF"] --> I2["asset_ingest CLI<br/>SHA主键 + CJK bigram FTS + 目录规则 + 按需VLM批处理"]
        I2 --> T2
    end

    subgraph ONLINE["在线出稿：Hermes 3 步批量调用链（黄金路径 1 次生成 + 2~3 次工具调用）"]
        S1["1. prepare(project, genre, source_refs)<br/>一次返回：事实表 Fxx + 主题/母版安全区 + 词表 + 字数预算 + Top3 裁决"]
        S2["2. Hermes 一次吐出整册 SlidePayload JSON<br/>仅含：intent(<=10) + claim + items + {fact:Fxx} + media实体需求 + notes"]
        S3["3. resolve(project, payload)<br/>校验 Schema/事实引用 + 批量查图(实体硬滤→bigram FTS→裁切拼图)<br/>仅未决槽返回 1 张带 #0 的 contact_sheet.png 供 1 次批量视觉/人工确认"]
        S4["4. build(project, payload, selections?)<br/>锁定项目 assets.json 快照 → 参数化 HTML → 单调自愈 FSM(<=4步)<br/>→ html_to_scene → scene_to_pptx → ppt_gate"]
        S1 --> S2 --> S3 --> S4
    end

    T1 & T2 --> S1
    T2 <--> S3
    S4 -->|"老板改完定稿 → 结构化 diff 学习"| T3
```

---

## 三、三大支柱定稿规范

### 支柱 A（最先建）：自适应模板引擎 & `SlidePayload` 契约

1. **核心原则：模型决定“说什么”，代码决定“摆在哪”**
   - 首版聚焦 **1 套精致默认主题 + 4 大参数化骨架族**（覆盖日常汇报与 BP）：
     1. `narrative`（封面 / 章节 / 总结 / 行动建议）
     2. `metrics`（KPI 指标组，参数支持 `2..5` 项及 `hero+sub` 非对称变体）
     3. `evidence_media`（图文证据页，参数空间：`media_ratio ∈ [0.35, 0.58]`、`media_side ∈ {left, right}`、`bleed`）
     4. `native_data`（原生表格或 6 类原生图表 + 侧栏/底栏洞察结论）
   - **逃生舱边界**：仅限架构拓扑、复杂流程等确需特殊视觉的页面申请自由 HTML，首轮每册最多 1 页，必须过同一套事实锁、素材溯源与包/覆盖率闸门。
2. **`SlidePayload` 黄金粒度（杜绝数字幻觉与 CSS 崩坏）**
   ```json
   {
     "page_id": "p04",
     "intent": "evidence_media",
     "claim": "封装段新治具上线后，Q3 良率稳定提升",
     "items": [
       {"head": "封装段良率", "metric": {"fact": "F12"}, "body": "连续 8 周达标，报废率同步收敛", "emphasis": true},
       {"head": "交付节奏", "metric": {"fact": "F15"}, "body": "已完成 3 家头部客户送样验证"}
     ],
     "media": {"entity_id": "ent:tf-3721", "subject": "封装产线送样实物", "required": true},
     "source_note": "来源：MES 周报 W27–W39",
     "notes": "先抛结论，重点强调连续 8 周稳定，再带出送样进展。"
   }
   ```
   - **数字引用化**：模型只写 `{"fact": "F12"}`，CLI 从核对好的 `facts.json`（含数值、单位、期间、出处）渲染显示值——根治经济模型抄错数、错期、漏单位。
   - **先给预算再写稿**：`prepare` 按 85% 物理容量下发字数预算（如 `claim ≤ 24 字, head ≤ 10 字, body ≤ 34 字`）。
3. **单调有限状态机自愈（绝不振荡）**
   - 状态 `(density ∈ {normal, compact}, variant_idx, split_depth ∈ {0, 1})` 严格单向前进，总步数 `≤ 4`；
   - 文本槽禁用 `overflow:hidden` / `line-clamp`，实测 `scrollHeight <= clientHeight` 且填充率 `≤ 92%`（为 Chromium ↔ PowerPoint 度量差预留缓冲）；
   - `compact` 保持整册同角色一致；网格切换只走各骨架声明的**语义等价白名单**；超容需拆页时由 CLI 按条目边界给切分点，Hermes 仅补过渡标题且禁止新增条目；仍装不下则诚实返回 `needs_human`。
4. **`--base-pptx` 企业母版一等公民**
   - 挂载企业母版时：自动从 `theme1.xml` 派生 Theme Tokens；计算母版 Logo/页脚/装饰条安全区并注入 CSS 保留边距；按 `cover → Title` / `section → Section Header` / 其余 → 对应版式映射；改写模板主题字体需显式 `--rewrite-template-fonts`。

### 支柱 B（第二建）：本地图库智能复用（解决私有实体 + 无名照片）

1. **实体注册表 `entities.json` + 可信来源分级**
   - 注册表记录核心私有实体及反例（如 `{"id": "ent:tf-3721", "names": ["TF-3721", "3721"], "not": ["TF-372", "TF-3721A"]}`）；
   - 每条素材的 `entities[]` 必须带 `{id, source, confidence, evidence}`：
     - **允许进 `--require` 硬过滤**：`user`（人工确认）、`pptx_context`（历史 PPT 配图自带人类标题）、`path_rule`（用户配置的目录规则）、`ocr_exact`（铭牌 OCR 精确命中注册表）、`exif`（仅地点/时间）；
     - **仅作软召回**：`vlm` 自由描述、`visual_knn`。
2. **冷启动破局（低成本、零隐私泄漏）**
   - **金矿优先**：历史 PPT 入库时，自动解包 `ppt/media/*` 并绑定所在页标题作为 `pptx_context` 写进 `library.sqlite`；
   - **反向拼图批量认证**：按“1 个实体 × 24 张候选”出拼图，供图人 10 秒勾选确认即永久写入 `events.jsonl`；
   - **真正惰性打标**：先用目录/EXIF/OCR/CJK bigram FTS5 缩小候选，仅对候选或经 `cron no-agent` 批处理跑 VLM（受目录级 `vlm_policy: local_only | cloud_ok | none` 约束）；扫描自动跳过 Windows OneDrive 云端占位文件（避免拉爆磁盘）。
3. **无误杀折叠 + 槽位裁切拼图**
   - `dHash`（先 `exif_transpose`）**只折叠不删除**，且须同时满足 `dHash 距离 ≤ 6` + `EXIF 拍摄时间差 ≤ 10s` + `同相机` + `色直方图相近`；
   - 选图先在原图做清晰度/文字水印预检，再把 Top-6 按**目标槽位实际比例裁切**后拼成带 `#0 = 全部不合适` 的 `contact_sheet.png`；同册已用图自动降权；无 VLM 主模型（如纯文本 DeepSeek）时支持优雅降级为确定性预检 + 人工确认。

### 支柱 C（第三建）：策展式 PPT 档案库 & 定稿 Diff 学习

1. **先修 `ref_ingest.py` 4 个底层精度问题**（占位符从 layout/master 继承 bbox、组内 `chOff/chExt` 坐标空间、组内子文本槽独立几何、`normAutofit fontScale` 实显字号）。
2. **策展入库而非全量堆垃圾**：
   - 整册入库：自动抽 **Theme DNA** + 自动抽取 `ppt/media/*`（`pptx_context`）进素材库；
   - 版式原型入库：只对**人点名精选的 3–5 页**抽取，且输出必须落到支柱 A 骨架的**参数空间**（落不进去的标记 `reference_only` 只供人看或贡献主题），物理容量由 `槽宽 × 实显字号 × 行数` 计算，与 `observed_chars` 分开存。
3. **最高价值学习闭环：生成稿 → 老板定稿结构化 Diff**
   - 老板改完交付的 `.pptx` 回传时，CLI 对比 `manifest` 中的生成稿与定稿（哪些框被挪、字号改了多少、哪张图被换、哪张卡被删），生成结构化 diff 交给 Hermes 提炼候选裁决，经人确认后写入 `events.jsonl`——彻底替代空洞的 `rating + 1`。

---

## 四、修订后的 4 阶段实施路线与可量化验收线

| 阶段 | 范围与交付物 | 砍掉什么（首版不做） | 量化退出验收标准 |
|---|---|---|---|
| **M0 · 底座统一与基线** | `taxonomy.json`（统一词表与归一化报错）+ `events.jsonl` + `library.sqlite` 统一表结构（WAL）+ 修复 `ref_ingest` 4 处精度缺陷 + 缩小 `MEMORY.md` 同步为 ≤300 字符指针 + 建立基线评测集（汇报 + BP 真实 brief） | 不写守护进程、不接入向量服务 | 全部 CLI 共享同一套词表，非法 `genre/page_type` 必报错；跑出旧自由 HTML 路径的首次通过率与人工修稿分钟数基线 |
| **M1 · 自适应模板薄切片** | 1 套默认主题 + 4 类参数化骨架 + `SlidePayload` 事实引用渲染 + `payload_budget` + 单调自愈 FSM（≤4 步，禁 `overflow:hidden`）+ `--base-pptx` 安全区与版式映射 + `prepare / build` 批量入口 | 首版不做 12 套骨架和 4 套花哨主题 | 同一份真实汇报与 BP（6–10 页）在浅色/深色/企业母版 3 种模式均 0 重叠、0 压 Logo、0 错期错单位，≥80% 页面无需人工调版；4 册盲测中模型总费用较自由 HTML 下降 ≥25% |
| **M2 · 本地图库复用闭环** | `library.sqlite` 素材表（SHA 主键 + CJK bigram FTS5 + `entities.json` 注册表 + 可信来源分级）+ `pptx_context` 历史配图抽取 + 槽位裁切 `contact_sheet`（含 `#0`）与反向 24 格批量确认 + `resolve` 批量入口 + `cron no-agent` 批处理打标脚本 | 首版不上图像向量、不自动删连拍图、不做人脸识别 | 50 张真实无名图（含混装型号与连拍）盲测 10 个有图槽 + 3 个缺图槽：Top-6 命中 ≥8/10、**错型号绑定 0 次**、3/3 缺图正确报缺、热轮复跑新增 VLM 调用 0 次 |
| **M3 · 策展档案库 & 定稿 Diff** | 精选页入库落到骨架参数空间 + `deck_diff.py`（生成稿 vs 老板定稿结构化差异提取）+ 级联删除/遗忘命令 | 不做全量自动抽自由拓扑字符串、不存可变 `rating` 列 | 5 份好稿精选 10 页入库 + 6 匹配/2 无匹配查询测试：≥5/6 命中可执行原型、贴图误选 0 次；3 份老板定稿 diff 能准确输出移动/改字号/换图记录并生成有效候选裁决 |

## Versioned style profiles

A profile in `lib/styles/` records observed values, evidence pages, source and revision. The SQLite index
and JSONL events allow reconstruction with `library_db.py rebuild`. Raster pages supply color and rhythm
evidence. Font sizes require native text with identifiable roles. Prepare applies a selected profile to CSS
tokens and reports conflicts with the supplied master. Mark-final groups style changes by their before and
after values and includes the affected shapes for review. A confirmed apply-update increments the revision.
