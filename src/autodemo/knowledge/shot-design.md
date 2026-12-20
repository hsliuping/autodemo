# 分镜设计：拆镜 vs 一镜到底

这份知识包沉淀的是「演示一个功能要拆几个镜头、还是一个长镜头讲完」的判断方法，
以及跨镜连续性规则与踩过的坑。它不改变引擎能力：分镜决策由写 `demo.yaml` 的
Agent/人来做出，autodemo 负责用 `verify`、`preflight`、录制与质检把问题暴露出来。

> 获取方式：CLI `autodemo knowledge shot-design`，或 MCP 工具 `get_knowledge(topic="shot-design")`。
> 旁白与开场/收尾写法见 `narration` 主题（`autodemo knowledge narration`）。
> 写 YAML 之前先读一遍；换 Agent 或换项目时也先用它对齐口径。

## 1. 先定信息点，再定镜头

- **一个镜头 = 一段连续录制 = 一个主信息点**（一个结论、一个操作或一个视图）。
- **旁白是时间轴**：先写口播稿，再决定镜头数。中文口播约 4 字/秒，
  40 字 ≈ 10 秒、100 字 ≈ 25 秒；镜头时长由配音时长驱动，不是靠 `wait` 硬撑。
- 镜头顺序按观众的认知顺序排：定位 → 概览 → 核心细节 → 操作 → 结果确认。

## 2. 默认拆镜（推荐起步）

满足任一条件就拆成两镜或更多：

1. 有 **两个及以上独立信息点**（各有各的结论，而不是同一结论的补充说明）。
2. 预计单镜 **> 25 秒**，或旁白 **> 100 字**。
3. 单镜步骤 **> 8 步**，或显式等待累计 **> 15 秒**。
4. 需要重新导航/重新进入页面才能继续讲。
5. 某一步容易失败（慢接口、复杂交互、登录跳转）——单独成镜，失败只用 `--only`
   重录该镜，不拖累整段。

**粒度参考**：常规镜头 6–15 秒（旁白 25–60 字）；开场/收尾 3–6 秒；
单镜硬上限 30 秒，超过基本可以确定该拆。

## 3. 一镜到底（长镜头）

只有同时满足下面几条才保留长镜头：

- 连续操作流本身就是卖点：拖拽、实时联动、图表展开、动画过渡，
  切镜会破坏「一气呵成」的观感；
- 操作依赖强，切镜后需要重复铺垫才能接上；
- 单镜 ≤ 25 秒、步骤 ≤ 8 步、显式等待 ≤ 15 秒；
- 能接受失败时重录整段（或把易失败步骤拆出去）。

**反例**：详情页功能多，把「概览 + 指标 + 操作 + 结果」全塞进一个镜头，
旁白 60 秒以上、等待累计超 60 秒，`verify` 会报 `STRUCTURE_WARN`，
录制失败还得整段重来——这种要拆。

## 4. 同页拆多镜：用 continuation 保持页面状态

同一个详情页拆成几镜时，第 2 镜起加 `continuation: true`，复用上一镜的页面与状态：

```yaml
shots:
  - id: detail-overview
    narration: "这里是标的详情页，顶部是综合评分与关键结论。"
    steps: [...]
  - id: detail-metrics
    continuation: true   # 同一页面，不重新 goto
    narration: "往下看核心指标，这里展示估值、盈利与风险提示。"
    steps: [...]
```

规则与约束：

- `continuation: true` **只能用于 web、从第 2 镜开始**；
- 与 `fresh_context: true` **互斥**；
- **末镜不要挂 continuation**（长链末段切分可能有冻结帧提示，`verify` 会报 `STRUCTURE_WARN`）；
  末镜需要新画面就独立 `goto`；
- `demo.shared_setup: true` 让 `setup` 与首镜共享同一浏览器上下文，避免登录态丢失；
- 换页面/换状态时用默认的独立上下文或 `fresh_context`，不要滥用 continuation。

## 5. 示例：一个功能丰富的详情页

推荐 4 镜方案：

| 镜头 | 信息点 | 时长 | 说明 |
| --- | --- | --- | --- |
| 01-overview | 定位与概览 | 8–12s | 导航进详情页，标出页面整体结构 |
| 02-metrics | 核心指标 | 10–15s | `continuation: true`，滚动/展开指标区 |
| 03-action | 关键操作 | 10–15s | `continuation: true`，点开操作入口并填写 |
| 04-result | 结果确认 | 6–10s | 展示提交反馈；可独立镜头或 continuation 后结束 |

如果页面只有一个核心卖点（如一张实时联动图），才考虑 1 个 15–25 秒长镜头。

## 6. 跨镜连续性规则

- **画面连续**：同页多镜用 continuation；不同页每镜独立 `goto`，不要假设上一镜的页面还在。
- **旁白连续**：每镜旁白自成一句完整的话，结尾留出停顿（`demo.tail` 或镜头 `tail`/`hold`）。
- **操作与旁白对齐**：关键动作前后用 `wait`、`ready`、`wait_text` 等原语对齐，
  避免旁白还在讲上一块、画面已经切走。
- **素材连续**：图卡/插图放 `cards_dir`，构建时自动拉起静态服务并 lint；
  录制前后需要准备数据用 `pre_record` / `post_record` 钩子。
- **术语一致**：同一功能在不同镜头里用同一个叫法，避免观众重新理解。

## 7. 常见反例（v4 试用踩坑）

1. **一镜塞完整个详情页**：旁白过长、等待累积超标，失败重录成本高 → 按信息点拆镜。
2. **拆镜后忘了 continuation**：每镜都回到初始页面，操作状态丢失 → 同页第 2 镜起加 `continuation: true`。
3. **末镜挂 continuation**：长链末段切分容易停在上一镜末帧 → 末镜改为独立镜头。
4. **操作太快、旁白跟不上**：画面已切换，口播还在说上一段 → 加 `wait`/`hold` 对齐。
5. **静态讲解页被误判冻结**：`FREEZE_FRAME` 告警 → 镜头加 `allow_freeze: true`，或调 `quality.freeze_frame_ratio`。
6. **每换一个 Agent 就重新拍脑袋分镜**：口径反复 → 先读本知识包，再写 YAML。

## 8. 写 YAML 前后的自检清单

- [ ] 每个镜头只有一个主信息点？
- [ ] 单镜预计 ≤ 25 秒、步骤 ≤ 8、显式等待 ≤ 15 秒？超了就考虑拆镜。
- [ ] 同页续接的镜头从第 2 镜起都加了 `continuation: true`？
- [ ] 末镜没有挂 `continuation`？
- [ ] 登录态/共享上下文是否需要 `shared_setup: true`？
- [ ] 旁白与步骤顺序一致，关键操作前后有等待对齐？
- [ ] 跑过 `autodemo verify`（占位符、等待预算、末镜提示）与 `validate_demo`？
- [ ] 先 `run_shot` 单镜试跑，再 `run_build` 全量构建？

## 9. 与工具配合

| 阶段 | 工具 | 作用 |
| --- | --- | --- |
| 写之前 | `autodemo knowledge shot-design` / MCP `get_knowledge` | 对齐分镜与连续性口径 |
| 写完 | `autodemo verify` | 占位符、等待预算（>60s 报 `STRUCTURE_WARN`）、末镜 continuation 提示 |
| 写完 | MCP `validate_demo` / `list_shots` | 校验 YAML 并确认镜头与旁白清单 |
| 试跑 | MCP `run_shot` | 单镜验证选择器、旁白时长与画面 |
| 构建 | MCP `run_build` / `autodemo build` | 全量录制、配音、合成与质检 |
| 返工 | MCP `diagnose_quality_findings` → 改 YAML → `rerun_failed_shots` | 读证据后只重跑失败镜头 |
