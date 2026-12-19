# autodemo

通用的 Web 产品演示视频流水线：**Playwright 录屏 + edge-tts 配音 + SRT 字幕 + ffmpeg 合成**。

写一份 YAML（每个镜头 = 操作步骤 + 旁白文本），一条命令产出带配音的 1080p 演示视频和配套字幕文件。试用构建更新后重跑命令即可重出全套视频，画面与操作永远一致。

autodemo 只负责“按确定脚本操作页面并合成视频”，不绑定任何业务系统。业务数据准备、造数和校验应由外部系统或脚本完成，再通过通用的 `demo-context.json` 交接给 autodemo。

> 需求背景、功能规格与验收标准见 [docs/requirements.md](docs/requirements.md)；面向首个使用方的 AI 执行手册见 [docs/ai-runbook-trial.md](docs/ai-runbook-trial.md)（内部资料，开源前应移除）。

## 它解决什么

给产品做使用演示视频（新手引导、功能介绍）通常要：手动录屏 → 真人配音 → 剪字幕 → 反复返工。autodemo 把前三步自动化：

| 环节 | 实现 |
| --- | --- |
| 录屏 | Playwright 按 YAML 步骤驱动浏览器，每个镜头独立 webm（支持 `setup` 登录，cookie 全程保留） |
| 配音 | [edge-tts](https://github.com/rany2/edge-tts)（微软神经音色，中文自然）逐镜头生成 mp3，网络抖动自动重试 |
| 字幕 | 旁白文本按标点切条、按音频时长对齐生成 SRT——文本即字幕，零错字 |
| 合成 | ffmpeg：每镜显式加入旁白前静音和结尾填充，画面短于旁白自动定格补齐（克隆末帧），长于旁白自动裁剪，统一编码后拼接 |
| 交接 | 外部数据系统生成 `demo-context.json`，YAML 通过 `{{ variables.key }}`、`{{ env.NAME }}` 引用 |
| 诊断 | 失败时报告镜头 ID、步骤序号、动作和目标，并保存错误截图与页面 HTML |

## 安装

```bash
# 1. Python 3.10+
pip install -e .

# 2. Chromium（首次）
playwright install chromium

# 3. ffmpeg / ffprobe（Windows 示例）
winget install Gyan.FFmpeg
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
| `autodemo check` | 检查 ffmpeg/ffprobe/playwright/Chromium/edge-tts |
| `autodemo build <demo.yaml>` | 全流程：录屏 → 配音 → 字幕 → 合成 → 报告 |
| `autodemo record <demo.yaml>` | 只录屏（逐镜头 webm） |
| `autodemo voice <demo.yaml>` | 只配音（逐镜头 mp3） |
| `autodemo compose <demo.yaml>` | 只合成（已有素材 → 成片） |
| `autodemo record-screen out.mp4 --seconds 60` | 录制物理屏幕（DXGI 桌面复制，回退 gdigrab），用于无法自动化的桌面应用 |

常用参数：

| 参数 | 可用命令 | 作用 |
| --- | --- | --- |
| `--context <json>` | `record/voice/compose/build` | 加载外部系统生成的通用上下文和变量 |
| `--only <shot-id>` | `record/voice/build` | 只强制重建指定镜头；可重复传入，也可用逗号分隔 |
| `--force` | `record/voice/build` | 强制重建全部镜头素材 |
| `--burn` | `build` | 额外输出硬字幕版本 |
| `--work <dir>` | `build/compose` | 中间产物目录；`compose` 默认读取 `<work>/shots` 和 `<work>/audio` |
| `--report <path>` | `build` | 构建报告路径，默认 `<work>/report.json` |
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

镜头 ID 只能使用字母、数字、下划线和连字符，并且在同一个 YAML 中必须唯一。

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
      "target_duration": 4.7
    }
  ]
}
```

失败时报告至少包含 `status: "failed"` 和错误信息；录制失败还会在素材目录生成 `<序号>-<shot-id>.error.png` 与 `.error.html`，方便 AI 或人工定位选择器、弹窗和页面状态问题。

## 设计要点

- **镜头时长 = lead + 旁白时长 + tail**：视频不够自动定格，太长自动裁剪，无需手工对节奏。
- **画面永远与构建一致**：演示环境更新后，重跑 `build` 即可。
- **字幕零错字**：字幕来自旁白文本本身，不做语音识别。
- **通用优先**：autodemo 不理解业务实体，业务数据和口径由使用方系统负责。

## 已知限制

- 鼠标高亮是注入页面的轻量光环/点击波纹，不是操作系统真实光标；复杂桌面应用仍需后期放大框或 `record-screen`。
- edge-tts 需要联网（微软免费服务），偶发限频时可单镜重跑 `voice --only <id>`。
- 当前字幕按字符数比例分配时间，尚未使用 edge-tts 词级时间边界。
- 不内置数据生成、业务断言、页面选择器自愈或 AI Agent 规划循环。
- 桌面（非浏览器）应用请用 `record-screen` 手动操作录制，再用 `voice`/`compose` 拼配音字幕。

## License

MIT
