# autodemo 实现计划（Agent-first v0.2）

> 日期：2026-12-19  
> 依据：[product-strategy.md](product-strategy.md) 与 [requirements.md](requirements.md) FR-11。  
> 目标：让外部 Agent 能通过机器可读输出与证据包完成“发现问题 → 读取证据 → 提出补丁 → 局部重跑 → 通过”的闭环。

## 现状差距

- CLI 只有人类可读输出；`build` 失败报告字段不统一（缺 shots/evidence/findings），无 `--json`、无退出码契约。
- 失败证据只有截图 + DOM/窗口清单，没有控制台日志、网络请求、ffmpeg 日志、关键帧。
- 空白页/黑帧/静音等质检完全缺失。
- 素材复用只看文件是否存在，没有缓存键。
- 无 MCP/Skill、无 IDE 扩展、无 `manifest.json`。

## M1（P0）：机器可读 CLI + 统一报告 + 证据包 ✅ 已完成（2026-12-19）

**改动**

- 新增 `src/autodemo/reporting.py`：统一报告 schema
  `status / demo / platform / output / shots[] / findings[] / evidence{} / error{code,message}`，提供 `write_report`、`write_failure_context`（生成 Agent 可读的 `failure-context.json` + `.md`）。
- `check / record / voice / compose / build` 增加 `--json`，stdout 输出同一 schema；退出码：0 成功、1 执行失败、2 校验/用法错误。
- 证据目录 `work/evidence/<shot_id>/`：`error.png`、`dom.html`、`console.log`、`network.json`、`windows.txt`、`ffmpeg.log`。
- `record.py` 的 `run_steps` 挂 console / pageerror / 失败请求收集；失败时写证据并把错误映射为 `error.code`（SELECTOR / NAVIGATION / TIMEOUT / BLANK_PAGE …）。
- desktop 侧同样产出 evidence 目录（已有 error.png / windows.txt，补齐日志）。

**验收**：失败运行后 Agent 不看视频即可从 JSON 定位镜头/步骤/错误类别；`failure-context.md` 可直接交给 Agent。

## M2（P0）：内置质检器 `qc.py` ✅ 已完成（2026-12-19；M5 后扩展冻结帧/音频缺失与截断/字幕覆盖/控制台与网络错误）

- 页面级（录制中）：URL/title 断言、`body` 文本长度阈值、截图方差判全白/全黑、console error、失败请求。
- 成片级（合成后）：黑帧/冻结帧（抽帧 + PIL 方差）、静音/音频截断（ffmpeg volumedetect）、时长 vs 目标、SRT 覆盖率。
- 桌面级：窗口缺失/未前置、OCR 文本过少、锚点未命中。
- findings 结构：`{severity, code, shot_id, step_index, message, evidence[], retryable, suggested_action}`。
- schema 增加可选 `quality` 段：阈值、白名单、合法空状态声明，避免误判。
- 单测：假页面/假视频驱动每个 checker，含“合法空数据页不误报”用例。

**验收**：注入空白页/黑帧/静音三类故障可被检出并给出证据与建议；合法状态可声明豁免。

## M3（P1）：可靠缓存键 + 失败重跑 ✅ 已完成（2026-12-19）

- 素材旁写 `.meta.json`（YAML 哈希 + 旁白 + context 哈希 + platform + 浏览器/ffmpeg 版本），不匹配才重录。
- `build --retry-failed`：读上次 report，只重跑 `failed` 镜头。

## M4（P1）：MCP Server / Agent Skill ✅ 已完成（2026-12-19）

- 新增 `src/autodemo/mcp_server.py`（FastMCP stdio）：8 个工具 `validate_demo`、`list_shots`、`run_shot`、`run_build`、`get_run_report`、`get_failure_evidence`、`diagnose_quality_findings`、`rerun_failed_shots`，全部复用 CLI 的 `--json` 报告。
- 新增 Agent Skill `skills/autodemo/SKILL.md`（固定闭环：校验 → 单镜 → 读证据 → 改 YAML → 重跑 → 审片）。
- `pyproject.toml` 增加可选依赖 `mcp` 与入口 `autodemo-mcp`；`build` 失败报告现在包含失败镜头条目（`shots[]` / `failed_shots`）。

- 新增 `mcp_server.py`（stdio），工具：`validate_demo`、`list_shots`、`run_shot`、`run_build`、`get_run_report`、`get_failure_evidence`、`diagnose_quality_findings`、`rerun_failed_shots`，全部基于 M1/M2 的 JSON。
- 配套 `SKILL.md`：固化“校验 → 单镜执行 → 读证据 → Agent 提补丁 → 重跑 → 审片”流程；MCP 只读 + 受控执行，不开放生产写操作。

## M5（P2）：VS Code 兼容薄扩展 ✅ 已完成（2026-12-19，VS Code 清单安装/卸载验证，Trae 交互验证步骤见 `extension/README.md`）

- `extension/`：零 npm 依赖薄扩展。贡献命令 `validateDemo` / `runShot` / `retryFailed` / `buildAll` / `openReport` / `previewEvidence` / `showAgentDiff`；活动栏「镜头」树显示镜头步数与通过/失败/告警状态；findings 写入 Problems 并定位到镜头行范围；证据预览支持截图/日志/视频；Agent diff 对比 HEAD 与当前 YAML。
- `extension/schemas/autodemo.schema.json`：demo.yaml 补全与校验 schema（通过 `yamlValidation` 接入 Red Hat YAML 扩展）。
- CLI 新增 `validate <demo.yaml> [--context] --json`：输出 `{status, demo, platform, shots[{index,id,narration,actions,fresh_context,step_count}], quality}`，供扩展镜头树与校验复用；非法 YAML 退出码 2、`error.code=VALIDATION`。
- 测试：`extension/test/*.test.js`（node:test，20 个）覆盖行定位、findings→诊断、证据汇总、CLI 跑真实 `validate`、git diff 与扩展激活（stub vscode + 真实 CLI）；Python 侧补 `validate` 用例，全量 56 个测试通过。
- vsix 产物构建于 `out/autodemo-0.1.0.vsix`（未跟踪）；已在 VS Code 实测 `code --install-extension` / `--uninstall-extension` 通过，Trae 内需按 `extension/README.md` 手动安装并走 5 步交互验证。

## P1（内容生产）：`templates/explainer/` 模板层 + 第一集样板 ✅ 已完成（2026-12-19）

- 边界：模板层是可替换的上层资产（舞台 HTML/CSS/JS + 分镜数据 + 口播稿），放在 autodemo 仓库但**不进入核心引擎**；Agent 负责写结构化分镜（`scenes.js` + `demo.yaml` + `script.md`），autodemo 负责录制/配音/字幕/质检。
- `templates/explainer/`：`stage.html` + `theme.css` + `stage.js`。1920×1080 深蓝金主题；9 种布局 `hero / compare / threeq / grid4 / statement / formula / math / steps3 / outro`；顶部系列标签、底部免责声明与进度条；`.rise` 逐项入场动画；`.scene.is-active` 供录制等待。
- 持续氛围动画（`ambient-breathe` + `stage-breathe`）保证静态讲解页帧间像素变化高于 `freezedetect -60dB`，避免 `FREEZE_FRAME` 误报。
- 样板集 `templates/explainer/episodes/value-investing-01/`：`scenes.js`（9 个场景）、`demo.yaml`（9 个镜头，旁白与 `wait` 时长匹配配音时长）、`script.md`（分镜表 + 口播稿 + 复核清单）。来源文章 `TradingAgentsCN/docs/08-blog/investment-schools/value-investing-01-buffett-a-share.md`。
- 运行方式：`python -m http.server 8791 -d templates/explainer` 启动本地静态服务，再 `autodemo build templates/explainer/episodes/value-investing-01/demo.yaml --work out/vi01 -o out/vi01/value-investing-01.mp4 --burn`。
- 测试：`ExplainerTemplateTests` 校验舞台资源、布局覆盖、`scenes.js` 与 `demo.yaml` 镜头/场景 id 一致性、`goto` 指向对应场景、`script.md` 包含全部口播稿。
- 实测：9 镜录制 + edge-tts 配音 + 字幕 + 合成（约 4 分 44 秒成片）+ 质检，无 `BLANK_PAGE` / `BLACK_FRAME` / `FREEZE_FRAME` / `SILENCE` / `AUDIO_*` / `SUBTITLE_*` findings。

## M6（P2）：多格式产物 + 批量构建 ✅ 已完成（2026-12-19）

**依据**：requirements v0.4「脚本复用、批量交付与多格式产物」（从同一动作图输出图文步骤、截图、manifest.json、章节与完整文字稿）；product-strategy.md「`build-all --continue-on-error`，汇总成功、失败、复用、质检、时长和待审片项」。

**改动**

- 新增 `src/autodemo/artifacts.py`：`export_artifacts(demo, work, out_dir, video, title, subtitle, keyframe_ratio, findings, srt)`，从同一动作图导出
  - `cover.png`（1920×1080：首镜关键帧虚化压暗 + 标题/副标题/时长/镜头数）
  - `keyframes/<序号>-<id>.png`：逐镜头关键帧（默认取旁白时长 60% 处，`--keyframe-at` 可调）
  - `cards/<序号>-<id>.png`：图文卡片（左图右文：金色序号、章节标题、旁白、时间范围）
  - `<name>.pptx`：16:9（封面 + 目录 + 每镜一页：图片 + 旁白，备注含完整口播与时间）
  - `transcript.md`：章节表 + 完整文字稿
  - `manifest.json`：机读清单（标题、视频/字幕路径、`chapters[]`、`shots[]`、`findings`、各产物路径）
- 时间线解析顺序：报告 `shots[].audio_duration/target_duration` → 缺少时回退探测 `clips/`、`shots/` 素材（`ffprobe_duration`），无主视频时按各镜头素材时长拼接。
- `cli.py` 新增 `export <demo.yaml>` 与 `build-all <demo.yaml...>` 子命令；`build --artifacts`（配套 `--title/--subtitle`）在报告写出前调用导出，并把 `artifacts/manifest/chapters` 写回报告。
- `build-all`：每个 demo 独立中间目录 `<work-root>/<文件名>`，成片 `<out-dir>/<文件名>.mp4`；`--continue-on-error` 遇错继续（默认遇错即停，剩余计入 `skipped`）；汇总报告默认 `<work-root>/build-all-report.json`，`summary` 含 `total/processed/ok/failed/skipped/findings/reused_shots/total_duration/pending_review[]`；任一失败退出码 `1`，全部成功 `0`。
- MCP 新增 `export_artifacts`、`run_build_all` 两个工具（复用 CLI 行为）。
- `pyproject.toml` 新增可选依赖 `artifacts = ["python-pptx>=1.0", "pillow>=10.0"]`；`artifacts.py` 懒加载，缺失时给可读的 `TOOL` 错误并提示 `pip install -e ".[artifacts]"`；`check` 相应提示；`reporting.classify_error` 识别可选依赖缺失为 `TOOL`。
- 未改 YAML schema：章节标题由旁白首分句派生（≤18 字），标题/副标题走 CLI `--title/--subtitle`。

**测试**：`ArtifactExportTests`（产物齐全、manifest 章节与时间、关键帧取帧位置、无报告时回退镜头素材、无媒体报 FileNotFoundError、可选依赖缺失为 TOOL、CLI JSON 干净）与 `BuildAllTests`（continue-on-error 聚合、遇错即停、缺 demo 退出码 2 VALIDATION）；全量 74 个 Python 测试通过。

**实测**：`build templates/explainer/episodes/value-investing-01/demo.yaml --work out/vi01 -o out/vi01/value-investing-01.mp4 --artifacts --title ... --subtitle ...` 复用素材快速重合成并导出 9 关键帧 + 9 卡片 + 封面 + 11 页 PPTX + 文字稿 + manifest；PPTX 可用 python-pptx 重开校验（16:9、备注含旁白），封面/卡片为 1920×1080。

## M7（P2）：视频合成与烧录字幕 ✅ 已完成（2026-12-19）

**依据**：requirements「一套动作图 → 成片交付」的收口环节：统一成片规格、可配置硬字幕样式、片段级缓存复用，并让 `compose` 独立完成 SRT + 烧录。

**改动**

- `schema.py`：新增 `ComposeConfig`（`size/fps/crf/preset/audio_bitrate`，默认 `1920x1080/30/20/veryfast/192k`）与 `SubtitleStyle`（`font/font_size/color/outline_color/outline/shadow/margin_v/margin_h/bold/align`，默认白字黑边底部居中）；`load_demo` 校验未知字段、尺寸格式、crf 0-51、x264 preset 枚举、比特率格式、颜色 `#RRGGBB`、对齐枚举等，错误统一 `ValueError`（退出码 2）。
- `compose.py`：镜头片段按 `demo.compose` 归一化：`tpad` 定格补足 + `fps` + `scale=size:force_original_aspect_ratio=decrease` + `pad` 居中黑边 + `setsar=1` + `format=yuv420p`；音频 `adelay` + `apad`，`x264 -preset/-crf` 与 `aac -b:a`；新增 `clip_cache_key`；`concat_clips` 与 `burn_subtitles` 输出带 `-movflags +faststart`；`burn_subtitles` 按 `SubtitleStyle` 生成 libass `force_style`。
- `subtitles.py`：新增 `resolve_subtitle_font`（跨平台字体探测回退）、`ass_color`（`#RRGGBB → &H00BBGGRR`）、`build_force_style`（字体/颜色/描边/阴影/加粗/对齐/边距）。
- `cache.py`：新增公共 `cache_key(payload)`。
- `cli.py`：`build`/`compose` 每条镜头片段按缓存键复用（`[合成] ...（复用已有片段）`），报告 `shots[]` 增加 `clip_reused`；`compose` 现在生成 SRT + 字幕质检 findings，新增 `--burn`；`--json` 模式下进度日志统一走 stderr，stdout 仅保留可解析 JSON；`build --burn` 使用 `demo.subtitle`。
- `extension/schemas/autodemo.schema.json`：同步 `demo.compose` 与 `demo.subtitle` 校验及枚举。
- 向后兼容：`compose`/`subtitle` 均可省略（默认值即旧行为）；`templates/` 样板无需改动。

**测试**：新增 `ComposeSpecAndBurnTests`（9 项）：默认值/解析/非法字段校验、滤镜与编码参数（tpad/fps/scale/pad/setsar/adelay、crf/preset/bitrate）、concat `+faststart`、force_style 颜色/对齐/加粗与字体探测回退、clip 缓存键复用与失效、`compose --burn --json` 端到端（复用片段、SRT、findings、烧录调用与样式透传、改音频后仅重建该镜）、真实 ffmpeg 归一化到 1280×720/25fps 且时长对齐。全量 83 个 Python 测试与 20 个 Node 测试通过。

**实测**：`compose templates/explainer/episodes/value-investing-01/demo.yaml --work out/vi01 --out out/vi01/value-investing-01.mp4 --burn` 复用 9 个已有片段（无重编码），成片 283.7s / 1920×1080 / 30fps / H.264+AAC，moov 前置；默认样式烧录字为白字黑边底部居中，抽帧 6s/130s 目检无溢出；自定义样式（`#FFE866` 加粗右下角）抽帧确认颜色、对齐与加粗生效。

## M8（P2）：脚本复用 + 环境前置检查 ✅ 已完成（2026-12-19）

**依据**：requirements「脚本复用」与「环境未就绪与选择器失效分离」：消除重复登录/关公告/等待加载逻辑，录制前确认环境变量、文件、端口和 HTTP 就绪。

**改动**

- 新增 `src/autodemo/components.py`：`load_document` 递归合并 `include`（相对路径、循环检测、include 文件仅允许 `include/components/setup/preflight`，跨文件重复组件报错，合并顺序 includes 在前、主文件 setup 追加，include 的 `preflight.files` 相对该文件目录解析）；`expand_components` 展开 `use` 组件（`params` 参数名列表或 `{名: 默认值|null}`，`null` 表示必填；组件体用 `{{ args.名 }}`，支持嵌套 `use`，校验未定义组件、循环引用、缺参/多参/非法键）。
- `schema.py`：`load_demo` 先合并 include、展开组件，再走变量渲染与既有校验；新增顶层 `preflight` 配置 `PreflightConfig`（`env/files/tcp/http`，拒绝未知字段；`tcp` 支持 `host:port` 或 `{host,port,timeout}`；`http` 支持 URL 或 `{url,expect_status,contains,timeout}`，状态码可单值或列表、缺省接受 2xx/3xx）。
- 新增 `src/autodemo/preflight.py`：`run_preflight/require_preflight` 实际检查环境变量、文件、TCP 连接与 HTTP（urllib GET，含 `expect_status`/`contains` 判定）；失败抛 `PreflightError`（`code="ENVIRONMENT"`、携带 `checks`）。
- `reporting.py`：`classify_error` 优先识别异常自带 `code`；`SUGGESTED_ACTIONS[ENVIRONMENT]` 提示按 preflight 失败项准备环境并说明不是选择器问题。
- `cli.py`：新增 `preflight <demo.yaml>` 子命令（`--context`、`--json`，失败退出码 1、`error.code=ENVIRONMENT`）；`record/build` 执行前对非空 `preflight` 自动检查，未通过立即失败并停止录制；失败报告与 `failure-context` 附带 preflight 检查明细；`--json` 下日志走 stderr 保持 stdout 纯 JSON。
- `extension/schemas/autodemo.schema.json`：补全 `include`、`components`（含 `params`/`steps` 与 `use` 步骤）及 `preflight` 校验。
- 向后兼容：不写 `include/components/preflight` 时行为不变；`preflight` 为顶层键（与 `demo/setup/shots` 并列）。

**测试**：新增 `ComponentAndPreflightTests`（7 项）：组件参数默认值/必填/嵌套 `use`/env 渲染、include 合并与循环/非法顶层键/重复组件报错、7 类组件校验错误、preflight 配置解析与 12 类非法输入、真实本地 HTTP/TCP/文件/环境变量检查（含 4xx 预期通过、失败明细、`PreflightError` 与 `ENVIRONMENT` 分类）、CLI `preflight` JSON 与退出码、`build` 环境未就绪时不录制且报告/失败上下文带 preflight 信息。全量 90 个 Python 测试与 20 个 Node 测试通过。

## M9（P2）：最终产物打包与分发 ✅ 已完成（2026-12-19）

**依据**：requirements NFR-07 交付物（视频、字幕、PPTX、封面、关键帧、文字稿、manifest JSON）需要以自包含、可校验、可分发的形式交付。

**改动**

- 新增 `src/autodemo/bundle.py`：
  - `package_demo`：校验 `<work>/report.json` 存在且 `status=ok`，解析成片/硬字幕/字幕与多格式产物目录（`--artifacts` → 报告 `manifest` → `<成片目录>/<成片名>-artifacts` → `dist/<name>-artifacts`，缺失且未 `--no-artifacts` 时抛 `ValueError`）；生成暂存目录 `dist/<name>-<version>/`（`video/`、`subtitles/`、`report/report.json`、`artifacts/**`、`README.md`、`index.html`、`package-manifest.json`、`checksums.sha256`）与 `<name>-<version>.zip`（条目带 `<name>-<version>/` 前缀，DEFLATE）。`package-manifest.json`（`kind=autodemo-package`）含 `name/version/demo/entrypoints/files[{path,role,size,sha256,media_type}]/chapters/findings/totals`，章节 `keyframe/card` 改写为包内相对路径；`checksums.sha256` 逐行覆盖全部交付文件与 manifest；无 artifacts 时按镜头 `target_duration` 或 `lead+audio+tail` 派生章节。
  - `read_package_manifest`：读取 zip 内 `package-manifest.json` 并校验 `name/version`。
  - `publish_package` / `distribute_packages`：复制 zip 到分发目录并幂等更新 `distribution.json`（`kind=autodemo-distribution`，`packages[]` 按 name+version 去重排序、`latest{name: 最新发布条目}`、`base_url`）与 `distribution.html` 目录页（卡片、最新徽标、下载/在线地址）。
- `cli.py`：新增 `package <demo.yaml>`（`--version/--out-dir/--work/--report/--artifacts/--no-artifacts/--video/--burned/--srt/--title/--subtitle/--dist-dir/--base-url/--context/--json`）与 `distribute <zip...> --to <dir> [--base-url] [--json]`；`--json` 输出纯 JSON，`ValueError` 退出码 2，文件缺失等退出码 1。
- `mcp_server.py`：新增 `package_deliverables`、`distribute_deliverables` 工具（复用 CLI `--json` 链路）。
- `README.md` / `skills/autodemo/SKILL.md`：补充命令表、参数、M9 交付包结构与分发目录用法。

**测试**：新增 `PackageAndDistributionTests`（5 项）：CLI 打包产物布局/entrypoints/包内描述与校验和逐文件校验/HTML 转义、无 artifacts 模式章节派生与缺失产物校验错误（退出码 2）、失败报告/非法版本/缺报告或成片报错及退出码、分发目录 catalog 幂等/`latest`/`--dist-dir` 自动发布/损坏索引报错/缺 zip 退出码 1、MCP 工具注册与调用。全量 95 个 Python 测试与 20 个 Node 测试通过。

## M10（P2）：自动化测试与 CI/CD 集成 ✅ 已完成（2026-12-19）

**依据**：requirements NFR-07 与产品策略要求仓库级自动化测试、CI 多平台验证、tag 发布自动化，以及可批量运行并输出 CI 报告/待修复清单/失败证据包的产品侧 CI 编排。

**改动**

- 新增 `src/autodemo/ci.py`：`run_ci` 复用 `_build_all` 批量构建（默认继续执行其余 demo），对成功 demo 调用 `package_demo` 生成 `<out-dir>/packages/<name>-<version>.zip`；对失败 demo 收集 `report.json`、`failure-context.json` 与 `evidence/**`（无报告时写 `error.json`）打包为 `ci-evidence.zip` 并输出 sha256/大小；汇总 `pending_review`（各报告 findings）与 `failure_checklist{failed_demos,findings,suggested_actions}`；输出 `ci-report.json`（`kind=autodemo-ci`、`schema_version=1`）与中文 `ci-summary.md`；可选 `distribute_packages` 更新分发目录；`--fail-on-findings` 把 warning/error 质检项视为失败；状态为 `ok/partial/failed`，成功退出码 0、存在失败 1、校验错误 2。
- `cli.py`：新增 `ci <demo.yaml...>` 子命令（`--context/--work-root/--out-dir/--version/--no-burn/--no-artifacts/--fail-on-findings/--dist-dir/--base-url/--report/--summary/--evidence/--json`，默认版本 `0.1.0-ci`）；`mcp_server.py` 新增 `run_ci` 工具（复用 CLI `--json` 链路）。
- 新增 `scripts/ci.py`：仓库自测入口，依次运行 Python unittest（`PYTHONPATH=src`）、Node 扩展测试（`node --test extension/test/*.test.js`）与 `examples/example.yaml` 冒烟校验，汇总 `ci-report.json`（`kind=autodemo-repo-ci`），支持 `--python-only/--node-only/--skip-smoke/--json`。
- 新增 `.github/workflows/ci.yml`：push（main/master）/PR/手动触发，Ubuntu 与 Windows × Python 3.10/3.11/3.12 矩阵，安装 ffmpeg、Playwright Chromium 后运行 `scripts/ci.py` 并上传报告。
- 新增 `.github/workflows/release.yml`：`v*` tag 或手动触发，运行自测、`pip wheel . --no-deps -w dist` 构建 wheel，上传产物并在 tag 推送时发布 GitHub Release。
- `README.md` / `skills/autodemo/SKILL.md`：补充 `ci` 命令/`run_ci` 工具、参数字典与 M10 自动化测试/CI 用法。

**测试**：新增 `tests/test_ci.py`（7 项）：CI 工作流矩阵/步骤/报告上传、Release 工作流 tag/wheel/GitHub Release 权限与条件、仓库自测脚本报告生成与失败判定、产品 CI 打包成功 demo 与失败证据收集（交付包/分发/落地面转义/摘要/证据 sha256）、`--fail-on-findings` 将 warning 升级为失败、CLI 校验错误与参数传递、MCP `run_ci` 参数拼接、Markdown/HTML 摘要转义。仓库自测 `scripts/ci.py` 实跑通过：全量 102 个 Python 测试（1 项按环境跳过）与 20 个 Node 测试通过，冒烟校验通过。

## M11（P2）：版本发布与文档归档 ✅ 已完成（2026-12-19）

**依据**：requirements NFR 要求将版本发布、CHANGELOG 与文档归档纳入流水线；M10 已提供 CI/release 工作流，M11 补足产品侧发布说明、版本同步与可校验文档归档能力。

**改动**

- 新增 `src/autodemo/release.py`：
  - 版本工具：`normalize_version`（vX.Y.Z / X.Y.Z，可带预发布后缀）、`bump_version`、`read_project_version`（校验 `__init__.py` 与 `pyproject.toml` 一致）、`write_project_version`。
  - git 集成：`collect_commits` 解析 conventional commit 的 type/scope/breaking，分类生成 `render_release_notes`（破坏性变更/新增/修复/其他）。
  - 文档归档：`build_release` 将 README/docs/SKILL 等文档复制到 `<out-dir>/autodemo-v<版本>-docs/`，写入 VERSION、CHANGELOG、RELEASE_NOTES、`release-manifest.json` 与 `checksums.sha256`，并生成同名 zip；幂等更新 CHANGELOG，显式版本与项目版本不一致时要求 `--update-version`。
  - 完整性校验：`verify_release_archive` 支持目录或 zip，校验 kind/version/tag、VERSION 与 manifest、逐文件 SHA-256 及未登记文件。
- `cli.py`：新增 `release [--version ...] [--root ...] [--out-dir ...] [--docs ...] [--since ...] [--changelog ...] [--notes ...] [--update-version] [--no-write-changelog]`；`mcp_server.py` 新增 `prepare_release` 工具。
- `.github/workflows/release.yml`：tag/workflow_dispatch 触发后先运行仓库自测，再调用 `autodemo.cli release` 生成发布说明与文档归档（`--no-write-changelog`），构建 wheel，上传并发布 wheel、docs zip、RELEASE_NOTES 与 CI 报告。
- `README.md` / `skills/autodemo/SKILL.md`：补充 `release` 命令、`prepare_release` 工具、参数字典与 M11 用法。

**测试**：新增 `tests/test_release.py`（8 项）：版本规范化/递增/同步与不一致校验、git conventional commit 解析及发布说明分类、CHANGELOG 幂等写入、文档归档文件与 manifest/checksums/zip 前缀及自动校验、版本不一致与 `--update-version`、归档篡改/缺失/未登记文件检测、CLI 校验与参数接线、MCP `prepare_release` 参数接线。更新 `tests/test_ci.py` 校验 Release 工作流的 release 命令、docs zip/发布说明资产与 `body_path`。新增测试后全量 Python 测试与 Node 测试均通过。

## 顺序与依赖

M1 → M2（可并行写 checker 接口）→ M3 → M4 → M5。M1 + M2 构成“Agent 能诊断”的最小闭环，也是 MCP/IDE 的地基。
