---
name: autodemo
description: 用 Agent-native 流程驱动 autodemo 生成与质检演示视频：校验 demo.yaml → 单镜执行 → 读证据/诊断 findings → 修改 YAML → 重跑失败镜头 → 审片验收。适用于需要录制网页或 Windows 桌面演示视频、排查空白页/黑帧/静音等录制质量问题的场景。
---

# autodemo：演示视频构建与质检（Agent Skill）

本 Skill 描述如何通过 MCP Server（`autodemo-mcp`）或 CLI（`autodemo --json`）驱动 autodemo，
把「写 YAML → 录制/配音/合成 → 读证据 → 提补丁 → 重跑 → 审片」固化为可重复的闭环。

## 何时使用

- 用户要求根据 `demo.yaml` 生成演示视频（Web / Windows 桌面）。
- 录制或构建失败，需要定位是选择器、超时、导航还是桌面窗口问题。
- 需要排查成片质量问题：空白页（`BLANK_PAGE`）、黑帧（`BLACK_FRAME`）、冻结帧（`FREEZE_FRAME`）、静音（`SILENCE`）、音频缺失/截断（`AUDIO_MISSING`/`AUDIO_TRUNCATED`）、字幕缺失/覆盖不足（`SUBTITLE_MISSING`/`SUBTITLE_COVERAGE`）、控制台与网络错误（`CONSOLE_ERROR`/`NETWORK_ERROR`）。
- 需要增量重跑：只重录失败镜头、复用其余素材（缓存键 + `--retry-failed`）。

## 接入方式

- MCP（推荐）：`autodemo-mcp`（stdio）。客户端配置示例：

```json
{
  "mcpServers": {
    "autodemo": {
      "command": "autodemo-mcp",
      "args": []
    }
  }
}
```

- CLI 兜底：任何子命令都支持 `--json`，输出统一报告结构；
  退出码 `0` 成功、`1` 执行失败、`2` 校验错误（YAML / 参数问题）。

## 写 YAML 之前：先读知识包（分镜设计 + 旁白叙事 + 系列规划 + 数据准备 + 录制环境 + 交互踩坑 + 发布清单）

镜头拆分/合并、连续性判断、开场与功能前的说明等叙事决策，都由 Agent/人做出；
产品把踩过的坑沉淀为随包分发的知识包（`shot-design`、`narration`、`series`、`data-prep`、
`env-setup`、`nav-pitfalls`、`release-checklist`），写或改 `demo.yaml` 前先读一次，避免换一个 Agent 就反复出问题：

- MCP：`get_knowledge(topic="shot-design")` / `get_knowledge(topic="narration")` / `get_knowledge(topic="series")` / `get_knowledge(topic="data-prep")` / `get_knowledge(topic="env-setup")` / `get_knowledge(topic="nav-pitfalls")` / `get_knowledge(topic="release-checklist")`（`topic="list"` 列出全部主题）
- CLI：`autodemo knowledge shot-design` / `autodemo knowledge narration` / `autodemo knowledge series` / `autodemo knowledge data-prep` / `autodemo knowledge env-setup` / `autodemo knowledge nav-pitfalls` / `autodemo knowledge release-checklist`（`autodemo knowledge` 列出主题）

速记规则（详见知识包）：

- 开录前先准备演示环境：参数与密钥集中进演示配置文件（`demo.env` 或 `demo-context.json`，不写明文、不进版本控制），YAML 只引用 `{{ env.NAME }}` / `{{ variables.key }}`；`autodemo check` → `preflight` → `verify` 全过再开录。

- 进功能页一律走左侧菜单点击，不用 goto 直跳（例外：登录页、`/dashboard` 落地页、8765 静态图卡）；改了导航同步改旁白措辞。
- Element Plus 菜单别重复点已展开的 `.el-sub-menu__title`（会折叠）；用 `closest('.el-sub-menu')` 限定容器 + `text-is` 精确匹配。
- 等待条件等结构/内容（`.el-tabs__item` → 点页签 → 等目标内容），别等空态文案。
- 片头加载遮罩引擎默认裁掉（以 goto 开场的镜头从遮罩隐藏点开始）；等业务内容就绪时加 `ready` + `record_after_ready: true` 裁到就绪点；验收抽 t=0 首帧拼接触表看封面。
- 发布前四件套：导航规范扫描、统一质检、菜单导航抽帧接触表、首帧封面接触表；本地安装版不出现「云端用户/云端地址」字样。

- 默认按「一镜一个主信息点」拆镜；单镜预计 >25s、步骤 >8 或显式等待 >15s 先考虑拆镜。
- 一镜到底只用于连续操作本身就是卖点的场景，且时长 ≤25s。
- 同一页面拆多镜：第 2 镜起 `continuation: true`（仅 web、非首镜、不与 `fresh_context` 互斥）；末镜不要挂 continuation。
- 全片结构：开场（钩子+本集看点+进入操作）→ 功能逐段（每个功能前 1–2 句转场说明，按「定位→演示→小结」三拍）→ 收尾（回顾+统一合规声明+下一步）。
- 单镜旁白 25–60 字、口语短句、术语首次给全称；旁白逐字进 YAML，不要为凑字幕改写。
- 音色与语速同一系列统一：默认男声 `zh-CN-YunxiNeural`，女声首选 `zh-CN-XiaoxiaoNeural`；完整目录见 MCP `list_voices` / CLI `autodemo voices`。
- 金融编号（股票代码等）逐字念：YAML 照常写 `600001`，配音时自动拆分 4 位以上数字逐字读，字幕不变。
- `verify` 的 `STRUCTURE_WARN`（等待预算、末镜 continuation）是结构体检信号，按知识包调整分镜，不要只靠加等待硬撑。
- 系列级：先列视频清单（编号/标题/覆盖内容/观看顺序/状态），编号跟观看顺序走；文件命名 `demo/<系列前缀>-<两位序号>-<短主题>.yaml`，镜头 ID 用语义化英文连字符。
- 数据准备：每集录制前先重置数据（`pre_record`）→ 登录体检（`preflight`）→ 关键页面可达；旁白数字与画面数据逐一对上，金融编号逐字念。

## 固定流程

1. **校验**：`validate_demo`（CLI：`autodemo check` 只查依赖）。
   拿到 `shot_ids` 与 `quality` 阈值；失败直接按 `error.message` 修 YAML，不要先录制。
2. **看清单**：`list_shots` 确认每个镜头的旁白与动作清单。
3. **单镜试跑**：`run_shot(shot_id=...)`。
   素材不全时只录制 + 配音；其余镜头素材齐全时直接合成并质检。
4. **读结果**：
   - 执行失败 → `get_run_report` 看 `error{code,message}` 与 `shots[].status`，
     再 `get_failure_evidence` 拿截图、DOM、`console.log`、`network.json`、`windows.txt`、`ffmpeg.log`。
   - 质量告警 → `diagnose_quality_findings` 按 `code` 分组，查看 `suggested_action` 与证据路径。
5. **改 YAML（由 Agent 完成）**：服务本身不写 YAML。
   - 选择器类：按证据修正 `click/fill/wait_for` 的目标或补 `wait_for`。
   - 合法空状态被误报 `BLANK_PAGE`：在 `demo.quality.allow_blank_selectors` 声明承载内容的选择器（已带图形/图表的页面会按 `blank_pixel_stddev` 自动豁免）。
   - 静态讲解页误报 `FREEZE_FRAME`：提高 `demo.quality.freeze_frame_ratio` 或 `min_freeze_duration`。
   - 阈值过严/过松：调整 `demo.quality`（`min_text_length`、`black_frame_ratio`、`silence_ratio`、`min_subtitle_coverage`、`audio_truncation_tolerance` 等）。
6. **重跑**：
   - 只重跑失败镜头：`rerun_failed_shots`（CLI：`autodemo build demo.yaml --retry-failed`）。
   - 全量构建：`run_build`（CLI：`autodemo build demo.yaml --work build_demo --burn`）。
   - 只重建指定镜头：`run_build(only=["shot_id"])`（CLI：`--only shot_id`）。
   - 批量构建多个 demo：`run_build_all`（CLI：`autodemo build-all ... --continue-on-error --json`）。
7. **审片**：读最终报告 `report.json` 的 `output`、`srt`、`burned`、`media`、`findings`；
   `findings` 清空或仅剩预期项，且 `media.duration`、音视频流存在，才算验收通过。
   **已生成的视频用审片台查看**（管理界面）：`autodemo studio --root <仓库根>`（本地只读 Web 界面，浏览器打开 `http://127.0.0.1:8899`；系列列表 → 系列内视频列表 → 单集成片/镜头看板/证据/重跑命令）。审片台启动后把地址告诉用户，让用户在界面里看片；agent 自己清点产物时用 `autodemo studio --root <仓库根> --json`（只输出索引 JSON 不启动服务）。系列名优先取 YAML `demo.series`，未配置时按文件名前缀 `<系列>-<两位序号>-<主题>` 推断。
   需要交付视频之外产物时跑 `export_artifacts`（CLI：`autodemo export ...`），读 `manifest.json`
   的 `chapters` / `shots` / `findings` 与各产物路径。
   需要把全部交付物打包成分发件时跑 `package_deliverables`（或 `export_artifacts` 前用
   `run_build(..., artifacts=True)`），再用 `distribute_deliverables` 发布到分发目录。

## 工具与 CLI 对照

| MCP 工具 | CLI 等价 | 作用 |
| --- | --- | --- |
| `get_knowledge` | `autodemo knowledge [topic]` | 读取分镜设计与连续性知识包 |
| —（CLI） | `autodemo studio --root . [--json]` | 审片台：浏览器界面查看已生成的视频（系列 → 视频列表 → 单集）；`--json` 只输出索引 JSON |
| `validate_demo` | 无（`autodemo check` 仅查依赖） | 校验 YAML、返回镜头与 quality 阈值 |
| `list_shots` | 无 | 列出镜头 id、旁白、动作 |
| `run_shot` | `record --only` + `voice --only` / `build --only` | 单镜执行与质检 |
| `run_build` | `autodemo build ... --json` | 全流程构建并写报告 |
| `run_build_all` | `autodemo build-all ... --json` | 批量构建多个 demo，汇总成功/失败/复用/质检/时长/待审片项 |
| `export_artifacts` | `autodemo export ... --json` | 从已有构建结果导出多格式产物（PPTX/封面/关键帧/图文卡片/文字稿/manifest） |
| `get_run_report` | 读取 `<work>/report.json` | 返回上次报告与 failure-context 路径 |
| `get_failure_evidence` | 读取 `<work>/evidence/` | 证据清单、文本预览、findings |
| `diagnose_quality_findings` | 读取报告 `findings` | 按类别分组并补全建议动作 |
| `rerun_failed_shots` | `autodemo build ... --retry-failed` | 只重跑上次失败镜头 |
| `package_deliverables` | `autodemo package ...` | 将成片/字幕/报告/多格式产物打成自包含交付包（目录+zip+manifest+校验和+离线页） |
| `distribute_deliverables` | `autodemo distribute ... --to` | 将交付包 zip 复制到分发目录并更新 `distribution.json`/`distribution.html` |
| `run_ci` | `autodemo ci ... --json` | 产品侧 CI：批量构建、打包、产出 CI 报告/摘要/失败证据包并可选分发 |
| `prepare_release` | `autodemo release --version ... --json` | 生成发布说明与文档归档；可选同步项目版本号 |

## 多格式产物与批量交付

同一份 `demo.yaml` 构建后还可交付视频之外的产物（CLI `export`/`build --artifacts`，MCP `export_artifacts`；需 `pip install -e ".[artifacts]"`，缺失时错误类别为 `TOOL`）：

```text
<out_dir>/
├── cover.png            # 1920×1080 封面（首镜关键帧虚化 + 标题/副标题/时长）
├── keyframes/NN-id.png  # 逐镜头关键帧（--keyframe-at 比例，默认 0.6）
├── cards/NN-id.png      # 1920×1080 图文卡片（左图右文：序号/章节标题/旁白/时间）
├── <name>.pptx          # 16:9：封面 + 目录 + 每镜一页（图片+旁白，备注含完整口播）
├── transcript.md        # 章节表 + 完整文字稿
└── manifest.json        # 机读清单：章节、镜头、findings、各产物路径
```

- 时间线优先取构建报告 `shots[].audio_duration/target_duration`；缺失时回退探测 `clips/`、`shots/` 素材。
- `build-all`（MCP `run_build_all`）：每个 demo 独立 `<work-root>/<文件名>` 中间目录，成片 `<out-dir>/<文件名>.mp4`；`--continue-on-error` 遇错继续，否则遇错即停。
- 读汇总报告：`summary.ok/failed/skipped/findings/reused_shots/total_duration` 与 `summary.pending_review[]`（待审片项，含 `demo/shot_id/code/severity/message`）；`status` 为 `ok`/`partial`/`failed`，任一失败退出码 `1`。
- 时间线/章节标题由旁白派生；标题副标题用 `run_build` 后 `export_artifacts(title=..., subtitle=...)` 或 CLI `--title/--subtitle`。

## 合成规格与字幕样式（M7）

- `demo.compose`（`size/fps/crf/preset/audio_bitrate`）统一所有镜头片段规格（等比缩放 + 居中黑边）；片段按源素材指纹与规格缓存于 `<work>/clips/`，未变自动复用，报告 `shots[].clip_reused` 标记。
- `demo.subtitle`（`font/font_size/color/outline_color/outline/shadow/margin_v/margin_h/bold/align`）控制 `--burn` 硬字幕样式；`font` 留空自动探测系统 CJK 字体。
- 素材已录好只需重出片/重烧字幕：CLI `autodemo compose demo.yaml --work <work> -o out.mp4 --burn --json`（不重录屏配音，输出 SRT 与字幕质检 findings）。

## 脚本复用与环境前置检查（M8）

- YAML 支持顶层 `include`（相对路径，仅合并 `components/setup/preflight/include`，检测循环）与 `components`/`use` 参数化组件（`params` 列表或 `{名: 默认值|null}`，`null` 为必填；组件内用 `{{ args.名 }}`；同文件/跨文件重名、未定义组件、循环引用、缺参/多参在加载期报 `VALIDATION`）。
- YAML 顶层 `preflight:` 声明 `env` / `files` / `tcp`（`host:port` 或 `{host,port,timeout}`）/ `http`（URL 或 `{url, expect_status, contains, timeout}`，相对 URL 拼 `demo.base_url`，缺省接受 2xx/3xx，指定状态码时 4xx/5xx 也按预期判定）。
- 先跑检查：CLI `autodemo preflight demo.yaml --json`（退出码 0 全通过 / 1 有失败 / 2 校验错误）。`record`/`build` 也会自动执行，未通过时不录屏，错误码为 `ENVIRONMENT`（非 `SELECTOR`），报告含 `preflight` 检查明细；此时按失败项启动服务、导出环境变量或准备文件后重跑，不要改选择器。

## 交付包与分发（M9）

- 前提：`<work>/report.json` 存在且 `status=ok`；缺省取报告 `output/burned/srt` 的成片、硬字幕与字幕，多格式产物从 `--artifacts` → 报告 `manifest` → `<成片目录>/<成片名>-artifacts` → `dist/<name>-artifacts` 探测。
- CLI `autodemo package <demo.yaml> --work <work> [--version 1.0.0] [--out-dir dist] [--no-artifacts] [--dist-dir serve] [--base-url URL] --json`（MCP `package_deliverables`）。
- 产物：`dist/<name>-<version>/` 与 `dist/<name>-<version>.zip`（包内前缀 `<name>-<version>/`），含 `index.html` 离线落地页、`README.md`、`package-manifest.json`（`kind=autodemo-package`，含 entrypoints/files+sha256/chapters/findings/totals）、`checksums.sha256`（可 `sha256sum -c`）、`video/`、`subtitles/`、`report/report.json`、`artifacts/**`。
- 分发：`autodemo distribute <zip...> --to <dir> [--base-url URL] --json`（MCP `distribute_deliverables`）；复制 zip 并生成/更新 `distribution.json`（`kind=autodemo-distribution`，`packages[]` 按 name+version 去重、`latest{name: 条目}`、`base_url`）与 `distribution.html` 目录页。
- 退出码：报告非 `ok`/版本或名称非法/分发索引损坏等校验错误为 `2`，缺报告/成片/交付包等文件错误为 `1`；找不到多格式产物时提示先 `export`/`build --artifacts` 或加 `--no-artifacts`。

## 自动化测试与 CI/CD（M10）

- 仓库自测：`python scripts/ci.py --report ci-report.json`（Python unittest + Node 扩展测试 + `examples/example.yaml` 冒烟校验，报告 `kind=autodemo-repo-ci`）。GitHub Actions：`.github/workflows/ci.yml` 在 Ubuntu/Windows × Python 3.10/3.11/3.12 运行；`.github/workflows/release.yml` 在 `v*` tag 跑自测、构建 wheel 并发布 GitHub Release。
- 产品侧 CI：CLI `autodemo ci <demo.yaml...> [--context c.json] [--work-root ci_work] [--out-dir dist] [--version 0.1.0-ci] [--no-burn] [--no-artifacts] [--fail-on-findings] [--dist-dir serve] [--base-url URL] --json`（MCP `run_ci`）。
- 成功 demo 自动 `package` 到 `<out-dir>/packages/<name>-<version>.zip`；失败 demo 的 `report.json`/`failure-context.json`/`evidence/**` 汇总进 `ci-evidence.zip`；输出 `ci-report.json`（`kind=autodemo-ci`，含每 demo 状态、交付包、findings、`pending_review`、`failure_checklist`）与 `ci-summary.md`，带 `--dist-dir` 时更新 `distribution.json`/`distribution.html`。
- 退出码：全部成功 `0`；存在构建/打包失败或 `--fail-on-findings` 命中质检项 `1`；demo 未找到/配置非法等校验错误 `2`。

## 版本发布与文档归档（M11）

- CLI：`autodemo release [--version vX.Y.Z] [--root dir] [--out-dir dist] [--docs pattern...] [--since ref] [--changelog CHANGELOG.md] [--notes dist/RELEASE_NOTES.md] [--update-version] [--no-write-changelog] --json`（MCP `prepare_release`）。
- 生成 `RELEASE_NOTES.md`（按 conventional commit 分类破坏性变更/新增/修复/其他），幂等更新 `CHANGELOG.md`；`--update-version` 同步 `__init__.py` 与 `pyproject.toml`，显式版本与项目版本不一致时必须使用。
- 文档归档输出 `<out-dir>/autodemo-v<版本>-docs/` 与 `<out-dir>/autodemo-v<版本>-docs.zip`，含 `release-manifest.json`、`checksums.sha256`、VERSION、CHANGELOG 与发布说明，并自动完成逐文件 SHA-256 校验。
- 退出码：成功 `0`；归档文件缺失等执行错误 `1`；版本/文档/归档校验错误 `2`。

## 报告与证据速查

- 统一报告字段：`status`、`demo`、`platform`、`output`、`srt`、`burned`、`media`、
  `shots`、`findings`、`evidence`、`error{code,message,type}`。
- 错误类别：`VALIDATION`、`TOOL`、`TIMEOUT`、`NAVIGATION`、`SELECTOR`、`ENVIRONMENT`、`DESKTOP`、`UNKNOWN`。
- finding 结构：`{severity, code, shot_id, step_index, message, evidence[], retryable, suggested_action}`。
- 证据目录：`<work>/evidence/<镜头>/`（`error.png`、`dom.html`、`console.log`、`network.json`、
  `windows.txt`、`ffmpeg.log`、`<shot>.blank.png`）；失败时另有 `failure-context.json/md`。
- 依赖缺失（`TOOL`）时：安装 ffmpeg / `playwright install chromium`，或设置
  `AUTODEMO_FFMPEG_BIN` / `AUTODEMO_FFPROBE_BIN`；桌面采集需 `pip install -e ".[desktop]"`。
- 不开放生产写操作：服务不会修改 YAML、不会操作与演示无关的外部系统；桌面录制前确认目标窗口由演示脚本自行启动。
