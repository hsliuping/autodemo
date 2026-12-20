# autodemo

通用的产品演示视频流水线：**Playwright（Web）/ pywinauto+OCR（Windows 桌面）录屏 + edge-tts 配音 + SRT 字幕 + ffmpeg 合成**。

写一份 YAML（每个镜头 = 操作步骤 + 旁白文本），一条命令产出带配音的 1080p 演示视频和配套字幕文件。试用构建更新后重跑命令即可重出全套视频，画面与操作永远一致。

autodemo 只负责“按确定脚本操作页面并合成视频”，不绑定任何业务系统。业务数据准备、造数和校验应由外部系统或脚本完成，再通过通用的 `demo-context.json` 交接给 autodemo。

> 需求背景、功能规格与验收标准见 [docs/requirements.md](docs/requirements.md)；面向首个使用方的 AI 执行手册见 [docs/ai-runbook-trial.md](docs/ai-runbook-trial.md)（内部资料，开源前应移除）。

## 它解决什么

给产品做使用演示视频（新手引导、功能介绍）通常要：手动录屏 → 真人配音 → 剪字幕 → 反复返工。autodemo 把前三步自动化：

| 环节 | 实现 |
| --- | --- |
| 录屏 | Web：Playwright 按 YAML 步骤驱动浏览器，每镜头独立 webm（支持 `setup` 登录，cookie 全程保留）；Windows 桌面：UIA 定位控件、OCR/模板兜底，ffmpeg 物理屏幕捕获，每镜头 mp4 |
| 配音 | [edge-tts](https://github.com/rany2/edge-tts)（微软神经音色，中文自然）逐镜头生成 mp3，网络抖动自动重试 |
| 字幕 | 旁白文本按标点切条、按音频时长对齐生成 SRT——文本即字幕，零错字 |
| 合成 | ffmpeg：每镜显式加入旁白前静音和结尾填充，画面短于旁白自动定格补齐（克隆末帧），长于旁白自动裁剪，统一编码后拼接 |
| 交接 | 外部数据系统生成 `demo-context.json`，YAML 通过 `{{ variables.key }}`、`{{ env.NAME }}` 引用 |
| 诊断 | 失败时报告镜头 ID、步骤序号、动作和目标，并保存错误截图与页面 HTML（桌面平台另附可见窗口清单） |

## 安装

```bash
# 1. Python 3.10+
pip install -e .

# 2. Chromium（首次）
playwright install chromium

# 3. ffmpeg / ffprobe（Windows 示例）
winget install Gyan.FFmpeg

# 4.（可选）Windows 桌面平台能力：UIA 控件定位 + OCR/模板兜底
pip install -e ".[desktop]"

# 5.（可选）多格式产物：PPTX / 封面 / 图文卡片（python-pptx + pillow）
pip install -e ".[artifacts]"
```

自检：

```bash
autodemo check
```

如果 ffmpeg/ffprobe 不在系统 PATH 中，可以分别设置 `AUTODEMO_FFMPEG_BIN` 和 `AUTODEMO_FFPROBE_BIN` 指向可执行文件的绝对路径。

## 快速开始

1. 复制 [examples/example.yaml](examples/example.yaml)，把 `base_url`、`setup`（登录）、`shots` 改成你的应用；
2. 运行：

```bash
autodemo build examples/example.yaml --burn
```

产物：

- `dist/example-demo.mp4` — 成片
- `dist/example-demo.srt` — 字幕（可导入剪映/播放器）
- `dist/example-demo-burned.mp4` — 硬字幕版（`--burn` 时）
- `build_demo/report.json` — 机器可读构建报告
- `build_demo/` — 中间产物：逐镜头 webm、逐镜头 mp3、合成片段

## 与外部数据准备系统交接

autodemo 不内置任何业务数据模型。外部系统可以先准备账号、演示数据、详情页 ID 和固定环境，然后生成一个通用 JSON 文件：

```json
{
  "base_url": "http://127.0.0.1:3000",
  "variables": {
    "login_path": "/login",
    "search_text": "示例订单",
    "detail_path": "/items/123"
  }
}
```

YAML 中可以引用这些变量和环境变量：

```yaml
demo:
  name: example-demo
  # base_url 也可以写在这里；传入 --context 时，context.base_url 优先

setup:
  - goto: "{{ login_path }}"
  - fill: {selector: "#username", text: "{{ env.AUTODEMO_USER }}"}
  - fill: {selector: "#password", text: "{{ env.AUTODEMO_PASS }}"}
  - click: "text=登录"
  - wait_for: ".dashboard"

shots:
  - id: search
    narration: 在搜索框输入关键词。
    steps:
      - goto: "/items"
      - fill: {selector: "input.search", text: "{{ search_text }}"}

  - id: detail
    narration: 打开预先准备好的详情页。
    steps:
      - goto: "{{ detail_path }}"
      - wait_for: ".detail-panel"
```

构建时传入：

```bash
export AUTODEMO_USER="demo"
export AUTODEMO_PASS="demo-password"
autodemo build demo/video.yaml --context demo/demo-context.json --burn
```

交接边界：

- **外部数据系统负责**：数据创建/重置、实体关联、业务状态、页面可访问性、旁白中的业务数字与实际数据一致。
- **autodemo 负责**：变量替换、浏览器操作、录屏、配音、字幕、合成和构建报告。
- **Trae/Codex 等外部 AI Agent 负责**：读产品资料和实际页面，生成/修复 YAML，调用 CLI，根据报告与失败现场迭代；autodemo 自身不内置大模型。

## 命令

| 命令 | 作用 |
| --- | --- |
| `autodemo check` | 检查 ffmpeg/ffprobe/playwright/Chromium/edge-tts（桌面依赖、多格式产物依赖为可选项） |
| `autodemo build <demo.yaml>` | 全流程：录屏 → 配音 → 字幕 → 合成 → 报告（`--artifacts` 时追加多格式产物） |
| `autodemo preflight <demo.yaml>` | 只跑环境前置检查（`preflight` 声明的环境变量/文件/TCP/HTTP/tools，以及 `demo.login` 登录体检、`demo.disk_min_gb` 磁盘余量与 ffmpeg 探测），不录制不构建 |
| `autodemo verify <demo.yaml> [--srt x.srt]` | 交付校验：SRT 与 YAML 旁白逐字核对（剥离汉字与 ASCII 间空格属可接受差异）、未解析占位符/未设置环境变量（占位符检查前会先代入 `--context` 的 variables 与 YAML 内 `variables`）、等待预算（随镜头数缩放）与末镜 continuation 提示 |
| `autodemo voices [--locale zh-CN] [--gender male/female]` | 音色目录（默认男声 `zh-CN-YunxiNeural`，女声如 `zh-CN-XiaoxiaoNeural`）；`demo.voice` 写入目录内 id 即可切换，换音色自动失效旧音频 |
| `autodemo knowledge [topic]` | 产品内置知识包：`shot-design`（拆镜 vs 一镜到底、连续性规则、常见反例）、`narration`（开场/功能前说明/三拍叙事/收尾与口播稿写法）、`series`（视频清单/观看顺序/命名规范）、`data-prep`（演示数据准备清单）、`env-setup`（演示配置文件集中管理参数与密钥、开录前环境体检 check/preflight/verify、环境变化重录纪律）、`nav-pitfalls`（菜单点击/Element Plus sub-menu 坑、等待条件要等结构别等空态）、`release-checklist`（逐镜缓存纪律、环境脱敏、发布前四件套、系列口径与本地安装版口径）；`knowledge` 不带参数列出主题，`--json` 返回机器可读内容 |
| `autodemo cards serve <dir> [--port 8765]` | 拉起图卡素材静态服务（`demo.cards_dir` 配置后 `record`/`build` 会自动拉起并在结束时关闭） |
| `autodemo cards lint <dir>` | 图卡素材 lint：卡片目录必须含 `styles.css`、HTML 引用的类名需在样式中定义 |
| `autodemo studio [--root DIR] [--port 8899] [--no-open]` | 本地审片台（只读 Web 界面）：按系列名分组展示视频列表（系列名取 `demo.series`，无则按文件名前缀）→ 系列内视频列表（状态/时长/镜头数/findings）→ 单集成片预览 → 镜头看板（镜头画面/配音/旁白/时长/证据）→ 一键复制重跑命令；`--json` 只输出索引 JSON 不启动服务 |
| `autodemo record <demo.yaml>` | 只录屏（逐镜头 webm；win32 平台为 mp4） |
| `autodemo voice <demo.yaml>` | 只配音（逐镜头 mp3） |
| `autodemo compose <demo.yaml>` | 只合成（已有素材 → SRT + 成片；`--burn` 时增加硬字幕版本） |
| `autodemo export <demo.yaml>` | 从已有构建结果导出多格式产物（PPTX/封面/关键帧/图文卡片/文字稿/manifest） |
| `autodemo build-all <demo.yaml...>` | 批量构建多个 demo，汇总成功/失败/复用/质检/时长/待审片项 |
| `autodemo package <demo.yaml>` | 将构建报告、成片、字幕与多格式产物打成自包含交付包（目录 + zip + manifest + 校验和） |
| `autodemo distribute <pkg.zip...> --to <dir>` | 将已有交付 zip 复制到分发目录，更新 `distribution.json` 与 `distribution.html` |
| `autodemo release [--version vX.Y.Z]` | 生成发布说明与文档归档；可选同步项目版本号，默认写入 `CHANGELOG.md` |
| `autodemo ci <demo.yaml...>` | 产品侧 CI：批量构建、打包、生成 CI 报告/摘要/失败证据包并可选分发 |
| `autodemo record-screen out.mp4 --seconds 60` | 录制物理屏幕（DXGI 桌面复制，回退 gdigrab），用于无法自动化的桌面应用 |

常用参数：

| 参数 | 可用命令 | 作用 |
| --- | --- | --- |
| `--context <json>` | `preflight/record/voice/compose/build/export/build-all/package/ci` | 加载外部系统生成的通用上下文和变量 |
| `--only <shot-id>` | `record/voice/build` | 只强制重建指定镜头；可重复传入，也可用逗号分隔 |
| `--force` | `record/voice/build` | 强制重建全部镜头素材 |
| `--burn` | `build/compose/build-all/ci` | 额外输出硬字幕版本（按 `demo.subtitle` 样式烧录）；`ci` 可用 `--no-burn` 关闭 |
| `--artifacts` | `build/build-all/ci` | 构建完成后导出多格式产物到 `<out 目录>/<name>-artifacts`；`ci` 可用 `--no-artifacts` 关闭 |
| `--title <文本>` / `--subtitle <文本>` | `build/export/package` | 封面、PPTX 与文字稿的标题/副标题，默认 `demo.name` |
| `--work <dir>` | `build/compose/export/build-all/package` | 中间产物目录；`compose`/`export` 默认读取 `<work>/shots` 和 `<work>/audio` |
| `--work-root <dir>` | `build-all/ci` | 批量构建的中间产物根目录，每个 demo 用 `<work-root>/<文件名>`；`build-all` 默认 `build_all`，`ci` 默认 `ci_work` |
| `--out-dir <dir>` | `build-all/package/ci` | 批量成片输出目录；package/ci 交付包输出目录，默认 `dist` |
| `--continue-on-error` | `build-all` | 某个 demo 失败后继续处理其余 demo（默认遇错即停） |
| `--report <path>` | `build/export/build-all/package/ci` | 报告路径；`build` 默认 `<work>/report.json`，`export` 默认读取同名报告，`build-all` 默认 `<work-root>/build-all-report.json`，`ci` 默认 `<work-root>/ci-report.json` |
| `--version <版本>` | `package/ci/release` | 交付包版本号；`package`/`release` 默认项目版本，`ci` 默认 `0.1.0-ci` |
| `--docs <路径/glob...>` | `release` | 待归档文档相对路径或 glob；默认 README/LICENSE/docs/skills 等 |
| `--since <引用>` | `release` | git 起始引用（如 `v0.9.0`），用于生成发布说明 |
| `--update-version` | `release` | 同步更新 `__init__.py` 与 `pyproject.toml` 中的版本号 |
| `--no-write-changelog` | `release` | 只归档文档，不修改 `CHANGELOG.md` |
| `--dist-dir <dir>` | `package/ci` | 打包后同时发布到该分发目录并更新 `distribution.json` |
| `--base-url <URL>` | `package/distribute/ci` | 分发目录对外基础 URL，用于生成下载链接 |
| `--fail-on-findings` | `ci` | 任一质检 warning/error 即把 CI 标记为失败 |
| `--summary <path>` | `ci` | CI Markdown 摘要路径，默认 `<work-root>/ci-summary.md` |
| `--evidence <path>` | `ci` | 失败证据 zip 路径，默认 `<out-dir>/ci-evidence.zip` |
| `--keyframe-at <0~1>` | `export` | 关键帧取帧位置（镜头旁白时长的比例），默认 `0.6` |
| `--video <mp4>` | `export` | 指定主视频路径（缺省按报告 `output` → `<work>/<name>.mp4` → `dist/<name>.mp4` 探测） |
| `--debug` | 全部命令 | 出错时输出完整堆栈 |

## 单镜头返工

默认情况下，已存在且未被 `--only` 选中的 webm/mp3 会被复用。修改某一镜后，只需重建该镜：

```bash
autodemo build demo/video.yaml \
  --context demo/demo-context.json \
  --only detail \
  --burn
```

上面的命令会强制重录/重配 `detail`，其他镜头复用已有素材，但最终仍会基于全部镜头重新合成完整视频。若要强制重建所有素材：

```bash
autodemo build demo/video.yaml --context demo/demo-context.json --force --burn
```

## YAML 语法

```yaml
demo:          # 全局：name / base_url / viewport / voice / rate / headless / cursor_highlight / lead / tail / subtitle_max_chars
setup:         # 开拍前执行一次（登录等），不导出画面
shots:         # 每个镜头：id + narration + steps
```

`cursor_highlight` 默认为 `true`，会给录制页面注入通用鼠标光环和点击波纹；设为 `false` 可关闭。执行 `screenshot` 动作时会临时隐藏注入层，避免光标效果进入静态截图。

页面跳转默认等待 `domcontentloaded`，随后由 `wait_for` 等待业务元素；单个步骤可覆盖 `wait_until: load|networkidle|commit` 和 `timeout: 毫秒数`。敏感元素可通过 `demo.mask_selectors` 在首帧前隐藏；需要单独使用干净浏览器上下文的镜头可设置 `fresh_context: true`。

`steps` 支持的动作：

| 动作 | 写法 |
| --- | --- |
| 打开页面 | `- goto: /dashboard` 或 `- goto: {path: /dashboard}` |
| 点击 | `- click: "text=登录"` |
| 输入 | `- fill: {selector: "#kw", text: "订单"}` |
| 按键 | `- press: Enter` |
| 悬停 | `- hover: ".menu"` |
| 等待秒数 | `- wait: 2` |
| 等选择器出现 | `- wait_for: ".detail-panel"` |
| 滚动 | `- scroll: {dy: 400}` |
| 执行 JS | `- eval: "window.scrollTo(0,0)"` |
| 截图存档 | `- screenshot: assets/step1.png` |
| 首屏就绪遮罩 | `- ready: {selector: ".depth-option", timeout: 10, mask: "正在载入…"}`（或 `fn: "() => ..."`；超时保持遮罩不报错） |
| 等元素消失 | `- wait_gone: ".el-loading-mask"` |
| 等 JS 判据为真 | `- wait_function: "() => document.querySelectorAll('.row').length >= 3"` |
| 等文本出现 | `- wait_text: "已入库"` |
| 等按钮可用 | `- wait_enabled: "button.el-button--primary"` |

镜头 ID 只能使用字母、数字、下划线和连字符，并且在同一个 YAML 中必须唯一。

### 录制稳定性与质检增强字段

```yaml
demo:
  page_background: "#0f172a"   # 首屏深色底（init script + CDP 默认底色），配合 ready 遮罩消除开镜白屏
  freeze_animations: true      # 禁用 transition/animation 并把 loading mask 透明化，避免 SPA 快速切换灰白帧
  cards_dir: assets/cards      # 图卡根目录，record/build 自动拉起 8765 静态服务
  pre_record: [https://.../api/reset, scripts/seed.py]   # 录制前钩子（HTTP GET 或本地 Python 脚本）
  post_record: [scripts/cleanup.py]                      # 录制后清理钩子（失败不阻断）
  login: {path: /login, ready: ".dashboard"}             # 登录体检（凭据走 AUTODEMO_USER/AUTODEMO_PASS）
  disk_min_gb: 5               # 磁盘余量阈值
  fingerprint: "v4.1.0-beta.1" # 录制环境指纹；变化时缓存失效并提示全量重录
  shared_setup: true           # setup 与首镜共享同一 context/page
shots:
  - id: overview
    tail: 3.0                  # 覆盖全局 tail 的镜头级停留秒数
    allow_freeze: true         # 静态图卡/读屏镜头豁免 FREEZE_FRAME（降级 info）
    freeze_animations: false   # 镜头级覆盖 demo.freeze_animations（省略则继承全局）
```

- 质检新增 `WHITE_SCREEN`（连续 ≥3 帧纯白/无结构画面）、`CUT`/`PAD`（镜头视频超出 target 被裁切 / 不足 target 克隆末帧）与失败现场 `visibility.json`（失败元素祖先链的 display/visibility/opacity 与 collapse 状态）。
- `continuation: true` 的末镜切分已改为输出侧 `-ss` 精确重编码；末镜挂 continuation 会在录制与 `verify` 中给出提示。
- 分镜设计与叙事经验（何时拆镜、何时一镜到底、同页 continuation 规则；开场结构、功能前转场说明、三拍叙事与收尾；视频清单/观看顺序/命名；演示数据准备清单；录制环境准备与环境检查（演示配置文件集中管理参数与密钥、preflight 环境体检）；界面交互与等待踩坑；发布前验收清单与流水线纪律）随包分发为知识包：`autodemo knowledge shot-design|narration|series|data-prep|env-setup|nav-pitfalls|release-checklist` 或 MCP `get_knowledge`，写 YAML 前由外部 Agent/人阅读对齐口径。
- 配音与音色：`demo.voice` 取值见 `autodemo voices`（默认男声 `zh-CN-YunxiNeural`，女声首选 `zh-CN-XiaoxiaoNeural`），MCP 可用 `list_voices` 查询；`rate` 全片统一，换音色或语速会自动失效旧音频缓存。
- TTS 数字读法：合成前会把 4 位及以上连续数字按字符逐字念（股票代码等金融编号，如 `600001` 读「六零零零零一」），SRT 字幕保持 YAML 原文；短数字与百分比正常读。

## 脚本复用与环境前置检查（M8）

重复的登录、关闭公告、等待加载等步骤可以抽取成组件，跨文件复用：

```yaml
include:                       # 相对当前文件路径，可嵌套；检测循环引用
  - shared/common.yaml         # 仅允许顶层键 include/components/setup/preflight

components:
  login:
    params: [password]                       # 必填参数列表
    # 或 params: {username: demo, password: null}  # null 表示必填，其余为默认值
    steps:
      - goto: /login
      - fill: {selector: "#username", text: "{{ env.AUTODEMO_USER }}"}
      - fill: {selector: "#password", text: "{{ args.password }}"}
      - click: "text=登录"
      - wait_for: ".dashboard"

setup:
  - use: {name: login, args: {password: "{{ env.AUTODEMO_PASS }}"}}   # 也可写 - use: login

shots:
  - id: home
    narration: 登录后进入首页。
    steps:
      - wait_for: ".home"
```

- 组件体用 `{{ args.参数名 }}` 引用参数（布尔转 `true/false`），展开后再参与全局变量与环境变量渲染；组件可嵌套 `use`，循环引用、未定义组件、缺参/多参均在 `validate`/加载期报错（退出码 2）。
- 多文件重复定义同名组件会报错；include 的 `setup` 在前、主文件 `setup` 追加在后。

录制前环境前置检查（YAML 顶层 `preflight:`，失败归类为 `ENVIRONMENT`，不会误判成选择器问题）：

```yaml
preflight:
  env: [AUTODEMO_USER, AUTODEMO_PASS]        # 必须已设置且非空
  files: [demo/demo-context.json]            # 相对主 YAML 目录的文件必须存在
  tcp:
    - 127.0.0.1:3000                          # 或 {host: 127.0.0.1, port: 3000, timeout: 3}
  http:
    - /health                                 # 相对 demo.base_url；缺省接受 2xx/3xx
    - {url: /api/status, expect_status: 200, contains: ok, timeout: 5}
    - {url: /missing, expect_status: [404, 410]}
```

- `autodemo preflight demo.yaml --json` 只跑检查并返回 `{status, checks, exit_code}`（任一失败退出码 `1`、`error.code=ENVIRONMENT`、`type=PreflightError`）；全部通过退出码 `0`。
- `record`/`build` 等执行前自动运行 `preflight`：未通过时**不开始录制**，报告附带 `preflight` 检查明细，`failure-context` 的建议动作会提示先按失败项准备环境。

## 交付包与分发（M9）

将一次成功构建的全部交付物（视频、硬字幕版、字幕、构建报告、封面、关键帧、图文卡片、PPTX、文字稿、离线落地页）打成一个自包含交付包：

```bash
# 先构建（含产物），再打包
autodemo package examples/example.yaml --work build_demo --version 1.0.0 --out-dir dist --json

# 打包后直接发布到分发目录
autodemo package examples/example.yaml --work build_demo --version 1.0.0 \
  --out-dir dist --dist-dir serve --base-url https://cdn.example.test/demos

# 把已有交付包 zip 批量分发（幂等；同 name+version 覆盖）
autodemo distribute dist/example-1.0.0.zip dist/example-1.1.0.zip \
  --to serve --base-url https://cdn.example.test/demos --json

# 预览分发目录（任意静态文件服务器）
python -m http.server 8080 --directory serve
```

- `package` 读取 `<work>/report.json`（要求 `status=ok`，可用 `--report` 指定）；成片默认取报告 `output`，硬字幕取 `burned`，字幕取 `srt` 或成片同名 `.srt`（可用 `--video/--burned/--srt` 覆盖）。
- 多格式产物从 `--artifacts`、报告 `manifest`、`<成片目录>/<成片名>-artifacts` 或 `dist/<name>-artifacts` 顺序探测；找不到时报 `VALIDATION` 并提示先 `export`/`build --artifacts` 或加 `--no-artifacts` 只打包视频。
- 产物布局：`<out-dir>/<name>-<version>/` 暂存目录与 `<out-dir>/<name>-<version>.zip`（条目带 `<name>-<version>/` 前缀）：
  - `index.html` 离线交付页（视频 + 下载按钮 + 章节卡片 + 交付文件表 + 质检发现），`README.md`，`package-manifest.json`，`checksums.sha256`；
  - `video/<成片>`、`video/<硬字幕>`、`subtitles/<字幕>`、`report/report.json`、`artifacts/**`（含 `artifacts/manifest.json`）。
- `package-manifest.json`（`kind=autodemo-package`）含 `name/version/demo{title,subtitle,duration,shot_count,findings_count}`、`entrypoints`、`files[{path,role,size,sha256,media_type}]`、`chapters[]`、`findings[]` 与 `totals`；章节的 `keyframe/card` 改写为包内相对路径。
- `checksums.sha256` 为逐行 `<sha256>  <相对路径>`（含 `package-manifest.json`），解压后可在包目录执行 `sha256sum -c checksums.sha256` 校验。
- 分发目录内生成机器可读 `distribution.json`（`kind=autodemo-distribution`、`packages[]`、`latest{name: 最新发布条目}`、`base_url`）和可浏览的 `distribution.html`；设置 `--base-url` 时下载链接为 `<base-url>/<zip文件名>`，否则为相对文件名。
- 报告状态非 `ok`、版本/名称非法、分发目录索引损坏等校验错误退出码 `2`；缺少报告/成片/交付包等文件错误退出码 `1`；`package` 的 `--json` 输出含 `package_dir/archive/manifest/checksums/entrypoints/chapters/files/sha256/size`（带 `--dist-dir` 时附 `distribution`）。

## 自动化测试与 CI/CD（M10）

仓库自测与 GitHub Actions 使用同一套入口：

```bash
pip install -e ".[mcp,artifacts]"   # CI 还会安装 ffmpeg 与 Playwright Chromium
python scripts/ci.py --report ci-report.json
node --test extension/test/*.test.js
```

- `scripts/ci.py` 依次执行 Python unittest、Node 扩展测试与示例 demo 冒烟校验，汇总为 `ci-report.json`；任一步失败则退出码 `1`，全部通过退出码 `0`。
- `.github/workflows/ci.yml` 在 push/PR 时运行 Ubuntu + Windows × Python 3.10/3.11/3.12 矩阵，并上传 CI 报告；`.github/workflows/release.yml` 在 `v*` tag 或手动触发时运行相同自测、构建 wheel 并发布到 GitHub Release。

产品侧 CI 编排可对多个 demo 批量构建、打包并汇总交付情况：

```bash
autodemo ci demo/a.yaml demo/b.yaml \
  --context demo/context.json --burn --dist-dir serve \
  --base-url https://cdn.example.test/demos --json
```

- 成功 demo 自动调用 `package` 生成 `<out-dir>/packages/<name>-<version>.zip`；失败 demo 收集其 `report.json`、`failure-context.json` 与 `evidence/**`，打包为 `ci-evidence.zip`（附 sha256 与大小）。
- 产物：`ci-report.json`（`kind=autodemo-ci`，含每 demo 状态、交付包、findings、待审片项与失败清单）、`ci-summary.md`（中文可读摘要）、`ci-evidence.zip`、`distribution.json`/`distribution.html`（带 `--dist-dir` 时）。
- `--fail-on-findings` 把 warning/error 质检项视为 CI 失败；全部成功退出码 `0`，存在失败退出码 `1`，demo 缺失等校验错误退出码 `2`。MCP 等价工具为 `run_ci`。

## 版本发布与文档归档（M11）

```bash
autodemo release --version v0.1.0 --out-dir dist --since v0.9.0 --json
# 或先更新项目版本号再归档：
autodemo release v0.2.0 --update-version --out-dir dist --json
```

- 依据 git conventional commits 生成 `RELEASE_NOTES.md`（破坏性变更/新增/修复/其他），并将版本条目幂等写入 `CHANGELOG.md`；`--update-version` 会同时校验并同步 `src/autodemo/__init__.py` 与 `pyproject.toml`。
- 文档归档为 `<out-dir>/autodemo-v<版本>-docs/` 及同名 zip，内含 README/docs/SKILL、CHANGELOG、发布说明、VERSION、`release-manifest.json` 与 `checksums.sha256`；归档后自动逐文件校验 SHA-256。
- 显式版本必须等于项目版本；不一致时仅允许 `--update-version` 同步。校验/版本错误退出码 `2`，归档文件缺失退出码 `1`。MCP 等价工具为 `prepare_release`。
- GitHub Release 流程使用 `autodemo.cli release` 生成说明与文档归档后发布 wheel、docs zip 与 changelog；tag 与项目版本不一致会直接失败。

## Windows 桌面应用（platform: win32）

设置 `demo.platform: win32` 后，`setup` 与 `shots.steps` 使用桌面动作集，录制改为 ffmpeg **整屏捕获**（优先 ddagrab，兼容 ffmpeg 6.0+，不可用时回退 gdigrab），捕获后按 `desktop.size` 等比缩放并居中加黑边（不裁剪），其余配音/字幕/合成环节完全不变。无需 `base_url`。

```yaml
demo:
  name: notepad-demo
  platform: win32
  window: {class_name: Notepad, title_re: "^无标题.*"}   # 默认目标窗口
  desktop: {size: "1920x1080", fps: 30, monitor: 0}       # 录屏参数
shots:
  - id: type
    narration: 在记事本里输入文字。
    steps:
      - win_launch: notepad.exe
      - win_activate: {class_name: Notepad, title_re: "^无标题.*"}
      - win_type: {target: {control_type: Document}, text: "autodemo desktop demo"}
      - win_screenshot: assets/notepad.png
```

桌面动作：

| 动作 | 写法 |
| --- | --- |
| 启动程序 | `- win_launch: notepad.exe` 或 `{path: ..., args: [...], wait: 1}`（录制结束时自动关闭由其启动的进程） |
| 激活窗口 | `- win_activate: {title: ..., class_name: ..., title_re: ...}` 或标题字符串 |
| 点击控件 | `- win_click: {name: 登录, control_type: Button}` |
| 设置文本 | `- win_settext: {target: {auto_id: "1001"}, text: "demo.txt"}`（需 UIA 控件） |
| 键入文本 | `- win_type: "hello"` 或 `{target: {...}, text: "..."}`（先聚焦再键入） |
| 组合键 | `- win_hotkey: ctrl+s`（也支持 `alt`/`shift`/`win`） |
| 等待秒数 | `- wait: 2`（与 Web 共用；`win_wait` 为别名） |
| 等待文字出现 | `- win_wait_text: {text: 另存为, timeout: 10}`（OCR） |
| 等待图片出现 | `- win_wait_image: {image: assets/logo.png, timeout: 10}`（模板匹配） |
| 滚动 | `- win_scroll: {dy: -360}` 或 `{dy: ..., target: {...}}` |
| 截图存档 | `- win_screenshot: assets/step1.png` |

定位目标（`win_click`/`win_type` 的 `target` 等）支持四种形式：

1. **UIA 控件**（首选，确定性最高）：`name` / `title` / `title_re` / `class_name` / `control_type` / `auto_id` / `index`，可用 `window` 指定宿主窗口；也可用速记字符串 `"name=登录,control_type=Button"`。
2. **OCR 文字锚点**：`{text: 保存}`——截屏后 OCR 找到文字并点击其中心，用于自绘控件。
3. **模板图片锚点**：`{image: assets/toolbar.png, threshold: 0.9}`——OpenCV 模板匹配。
4. **屏幕坐标**：`{x: 960, y: 540}`——最后的兜底。

`cursor_highlight` 同样适用于桌面：一个置顶透明的点击穿透悬浮层在真实屏幕上绘制光环和点击波纹（Win11 默认音效/系统光标不受影响）。

**与 Computer Use 的关系**：运行时路径完全确定性——每一步都由 YAML 驱动（UIA/OCR/模板），不调用任何视觉大模型，重跑即可重出画面。Computer Use（视觉模型）只建议离线用于**编写** YAML：截一张应用截图让模型提出候选控件/锚点，人工在真机上验证后固化进 YAML。

`autodemo check` 会报告桌面依赖（pywinauto / pillow / opencv-python）与 OCR 后端（rapidocr 或 pytesseract）的就绪情况；缺失不影响 Web 流水线。

## 构建报告

成功时 `build_demo/report.json` 示例字段：

```json
{
  "status": "ok",
  "demo": "example-demo",
  "output": "dist/example-demo.mp4",
  "srt": "dist/example-demo.srt",
  "burned": "dist/example-demo-burned.mp4",
  "media": {"duration": 42.5, "has_video": true, "has_audio": true},
  "shots": [
    {
      "id": "open",
      "video_reused": false,
      "audio_reused": false,
      "audio_duration": 3.2,
      "target_duration": 4.7,
      "clip_reused": false
    }
  ]
}
```

失败时报告至少包含 `status: "failed"` 和错误信息；`error.code` 区分 `VALIDATION`（YAML/参数）、`ENVIRONMENT`（前置检查未通过，报告另附 `preflight` 检查明细）、`SELECTOR`（选择器失效）等类别。录制失败还会在素材目录生成 `<序号>-<shot-id>.error.png` 与 `.error.html`，方便 AI 或人工定位选择器、弹窗和页面状态问题。

## 合成规格与字幕样式（M7）

`demo.compose` 统一成片规格，所有镜头片段按同一画布/帧率归一化（等比缩放到目标尺寸并居中补黑边，不裁剪）：

```yaml
demo:
  compose:            # 默认值如下
    size: "1920x1080"
    fps: 30
    crf: 20           # x264 质量（0-51，越小越清晰）
    preset: veryfast  # ultrafast/superfast/veryfast/faster/fast/medium/slow/slower/veryslow
    audio_bitrate: "192k"
  subtitle:           # 硬字幕样式（默认值如下）
    font: ""          # 留空自动探测：Microsoft YaHei → PingFang SC → Noto Sans CJK SC → WenQuanYi Micro Hei → SimHei → SimSun
    font_size: 14     # libass 相对单位（PlayResY=288），1080p 下约 52px
    color: "#FFFFFF"
    outline_color: "#000000"
    outline: 1.0
    shadow: 0.0
    margin_v: 18
    margin_h: 40
    bold: false
    align: bottom     # bottom/bottom_left/bottom_right/middle/middle_left/middle_right/top/top_left/top_right
```

- **镜头片段缓存**：`<work>/clips/<序号>-<id>.mp4` 旁写 `.meta.json`，缓存键包含源视频/音频路径、大小、修改时间、目标时长、lead 与 `demo.compose` 规格；输入未变时 `build`/`compose` 直接复用片段，不重复编码。
- **流式播放**：`concat` 与字幕烧录输出均带 `-movflags +faststart`（moov 前置）。
- **只合成烧字幕**：`autodemo compose demo.yaml --work out/vi01 --out out/vi01/video.mp4 --burn` 只读已有 `shots/`、`audio/` 与 `clips/`，生成 SRT、执行字幕质检并输出 `<out>-burned.mp4`，不重新录屏配音。

## 多格式产物与批量构建

一条 `demo.yaml` 的动作图可以同时产出视频之外的交付物（需先 `pip install -e ".[artifacts]"`，缺少依赖时 `autodemo check` 会提示，报错类别为 `TOOL`）：

```bash
# 构建时一并导出（输出到 dist/example-demo-artifacts/）
autodemo build examples/example.yaml --burn --artifacts --title "示例演示" --subtitle "第 01 集"

# 或基于已有构建结果单独导出
autodemo export examples/example.yaml --work build_demo --out dist/example-demo-artifacts
```

产物清单（`<out_dir>/` 下）：

| 文件 | 说明 |
| --- | --- |
| `cover.png` | 1920×1080 封面：首镜关键帧虚化压暗 + 标题/副标题/时长 |
| `keyframes/<序号>-<id>.png` | 逐镜头关键帧（默认取旁白时长 60% 位置，`--keyframe-at` 可调） |
| `cards/<序号>-<id>.png` | 1920×1080 图文卡片：左图右文（序号、章节标题、旁白、时间范围） |
| `<name>.pptx` | 16:9 演示文稿：封面 + 目录 + 每镜一页（图片 + 旁白，备注含完整口播与时间） |
| `transcript.md` | 章节表 + 完整文字稿（每镜时间范围与旁白） |
| `manifest.json` | 机读清单：标题、视频/字幕路径、`chapters[]`、`shots[]`、`findings`、各产物路径 |

`build --artifacts` 会把产物路径写回构建报告的 `artifacts` / `manifest` / `chapters` 字段。

批量构建多个 demo：

```bash
autodemo build-all templates/explainer/episodes/*/demo.yaml \
  --work-root out/batch --out-dir out/batch/dist \
  --burn --artifacts --continue-on-error --json
```

- 每个 demo 用独立中间目录 `<work-root>/<文件名>`，成片输出到 `<out-dir>/<文件名>.mp4`。
- 加 `--continue-on-error` 时单个 demo 失败不会中断其余 demo；默认遇错即停，剩余项计入 `summary.skipped`。
- 汇总报告写到 `<work-root>/build-all-report.json`（或 `--report` 指定路径），`status` 为 `ok` / `partial` / `failed`，任一 demo 失败退出码为 `1`。
- `summary` 汇总 `total/processed/ok/failed/skipped`、`findings`、`reused_shots`、`total_duration` 与 `pending_review[]`（待审片的 finding，含 `demo/shot_id/code/severity/message`）；`items[]` 保留每个 demo 的状态、退出码、成片、时长、镜头数、复用数、产物与错误。

## 设计要点

- **镜头时长 = lead + 旁白时长 + tail**：视频不够自动定格，太长自动裁剪，无需手工对节奏。
- **画面永远与构建一致**：演示环境更新后，重跑 `build` 即可。
- **字幕零错字**：字幕来自旁白文本本身，不做语音识别。
- **通用优先**：autodemo 不理解业务实体，业务数据和口径由使用方系统负责。

## 已知限制

- 鼠标高亮（Web 注入层 / 桌面置顶悬浮层）是轻量光环与点击波纹，不是操作系统真实光标。
- edge-tts 需要联网（微软免费服务），偶发限频时可单镜重跑 `voice --only <id>`。
- 当前字幕按字符数比例分配时间，尚未使用 edge-tts 词级时间边界。
- 不内置数据生成、业务断言、页面选择器自愈或 AI Agent 规划循环。
- 桌面平台依赖 Windows UIA：WPF/WinForms/Qt/大部分原生应用可直接定位；完全自绘或无 UIA 树的应用需改用 OCR 文字锚点或模板图片；OCR 需要 rapidocr/pytesseract，模板锚点需要人工截取素材图。
- 桌面录屏捕获整屏物理像素（高 DPI 缩放的屏幕也是完整画面），录制期间不要遮挡目标应用或切换虚拟桌面；`desktop.size` 是输出画布尺寸，实际画面等比缩放适配（宽高比不同会加黑边）；多显示器用 `desktop.monitor` 指定，gdigrab 回退路径仅覆盖主屏。
- 桌面 OCR 与模板锚点均基于整屏截图定位，无需按应用窗口位置调整 `desktop.size`。

## License

MIT
