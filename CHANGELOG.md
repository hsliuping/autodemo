# 更新日志

## 未发布

- 新增：本地审片台 `autodemo studio [--root DIR] [--port 8899] [--no-open]`：只读 Web 界面，汇总分散在各目录的构建产物——按系列分组展示视频列表（系列名取 `demo.series`，无则按文件名前缀）→ 系列内视频列表（状态/时长/镜头数/findings）→ 单集成片与字幕预览 → 镜头看板（镜头画面/配音/旁白/时长/证据）→ 一键复制重跑命令；`--json` 只输出索引 JSON 不启动服务
- 新增：VS Code 扩展「autodemo: 打开审片台」命令：自动在浏览器打开本地审片台，进程常驻至窗口关闭
- 知识包新增两个主题：`nav-pitfalls`（导航走左侧菜单、Element Plus sub-menu 别重复点已展开分组、等待条件等结构别等空态文案）、`release-checklist`（逐镜缓存纪律、环境脱敏、发布前四件套、系列口径与本地安装版口径）；`shot-design` 补充导航规范与开场遮罩/首帧封面一节，`narration` 补充「旁白措辞与导航方式一致」
- 知识包新增 `env-setup` 主题：演示配置文件集中管理参数与密钥（不写明文、不进版本控制）、开录前环境体检（`check` → `preflight` → `verify`）、环境变化重录纪律；`data-prep`/`release-checklist` 补充交叉引用
- 录制引擎兜底：片头加载遮罩默认自动裁掉——以 `goto` 开场的镜头，遮罩隐藏前只有空白页与加载遮罩，成片默认从遮罩隐藏点开始（无需 YAML 手工声明 `record_after_ready`；显式 `ready` + `record_after_ready` 仍用于裁到首个就绪点）；旧片段缓存键加入行为版本自动失效重录，配音不受影响；`shot-design` 知识包同步说明

## v0.3.0 - 2026-12-20

- 发布日期：2026-12-20
- 提交数量：10

## 新增

- 产品内置知识包随包分发：`autodemo knowledge shot-design`（拆镜 vs 一镜到底、连续性规则、常见反例）与 `autodemo knowledge narration`（开场结构、功能前转场说明、三拍叙事、收尾与口播稿写法），MCP 暴露 `get_knowledge` (de9e5cc, 04c643b)
- 音色目录：内置 15 个男女声/方言/英文音色，`autodemo voices` 与 MCP `list_voices` 可查；`demo.voice` 写入目录内 id 即可切换女声/男声，换音色自动失效旧音频 (fb34a71)
- TTS 数字读法：4 位及以上连续数字按字符逐字念（股票代码等金融编号），字幕保持 YAML 原文 (4a866c5, aafe16f)

## 修复

- 禁动画：支持镜头级 `freeze_animations` 覆盖并纳入缓存键；init script 改为 IIFE，并对 `documentElement` 判空兜底（图卡页不再报错） (f8d2841, 91e49e5)
- `verify`：占位符检查前先代入 `--context` 与 YAML 内 variables；等待预算随镜头数缩放，避免长片误报 (073730b)
- 发布：`release --update-version` 同步更新 VS Code 扩展清单版本 (025cf75)

## 文档

- CHANGELOG 补未发布说明、README 补配音音色与 TTS 数字读法、残留英文代码注释改为中文；后续提交信息改用中文 (1a77860)

## v0.2.0 - 2026-12-19

- 发布日期：2026-12-19
- 提交数量：1

## 新增

- 落地 v4 试用改进清单（白屏防护/等待原语/质检/verify/cards/preflight） (46cd4f0)

## v0.1.0 - 2026-12-19

- 发布日期：2026-12-19
- 提交数量：19

## 新增

- **release**: M11 version release and docs archive (33f951e)
- **ci**: M10 automated tests and CI/CD integration (52c7257)
- **deliver**: M9 final artifact packaging and distribution (05b096c)
- **dsl**: M8 include/components reuse and preflight environment checks (7644fbf)
- **compose**: M7 unified compose spec, styled subtitle burn and clip cache (13e4830)
- **artifacts**: add multi-format artifacts export and batch build-all (4825e86)
- **templates**: add explainer stage template and value-investing-01 episode (4e2330b)
- **qc**: add freeze, audio, subtitle and page-diagnostic findings (b9bed47)
- **record**: record continuation shots in one continuous clip (5fbea4d)
- **extension**: add VS Code-compatible thin extension for demo QC loop (ae6d7c7)
- **mcp**: add stdio MCP server and Agent skill for demo QC loop (dd1f5d0)
- **qc**: add agent-native reporting, quality checks and cache keys (6c58097)
- **desktop**: 支持 Windows 桌面应用演示视频（UIA + OCR/模板兜底） (7933647)

## 修复

- **ci**: handle cross-platform evidence and preflight paths (15acb33)
- **ci**: pin mcp<2 and handle Windows CI environment (a5a6eb8)
- **desktop**: 修复 ddagrab 兼容性与录屏裁剪、输入丢空格 (a6b4fec)

## 其他

- [chore] ignore out/ build artifacts (55dca3e)
- [docs] add agent-first product strategy (17688b2)
- [chore] initial commit — autodemo v0.1 demo video pipeline (3172987)
