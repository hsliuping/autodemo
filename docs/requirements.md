# autodemo 需求文档

> 版本：v0.1 ｜ 日期：2026-12-17 ｜ 状态：v0.1 已实现，AI 驱动协议待执行
> AI 驱动的具体执行手册见 [ai-runbook-trial.md](ai-runbook-trial.md)（内部资料）。

## 1. 背景（为什么做）

1. **发布需求**：TradingAgents-CN v4.0 首轮小范围试用（5–8 名有效用户、开通起 30 天、2026-12 下旬陆续开通）。试用用户开通后需要 7 支入门演示视频，降低"不会用导致的测试噪音"。逐镜头录制脚本已定稿（约 700 行），但制作方式未定。
2. **人工制作的痛点**：录屏 + 配音 + 字幕 + 剪辑全手工，单支视频返工成本高；试用构建迭代（修 bug、调界面）后必须整套重录；人工操作画面与脚本内容容易漂移（念旧稿、点错路径）。
3. **现成工具调研结论**（2026-12-17）：
   - 微软开源 Skill Recorder：产出 SKILL.md/Automation 给 Agent 复用，**不产出视频**，也不重放 UI 点击；
   - 剪映「图文成片」/腾讯智影：文本→TTS+字幕+**素材库画面**，不含屏幕操作；
   - Guidde / Loom AI：接近但为收费 SaaS，画面样式不可控。
   - 结论：**"屏幕操作演示 + TTS 配音 + 字幕"全链路开源方案空缺**；模块都是现成开源件（Playwright 录屏、edge-tts 配音、ffmpeg 合成），缺的只是拼装。
4. **决策**：独立开源项目 **autodemo**（本仓库）；并要求 **AI Agent 驱动整个制作过程，人不操作**——AI 读资料、生成 YAML、跑流水线、核对产物，人只做最后审片。

## 2. 目标与非目标

**目标（v1）**

| 编号 | 目标 |
| --- | --- |
| G1 | 一份 YAML 描述一支视频：每个镜头 = 操作步骤（steps）+ 旁白（narration） |
| G2 | `autodemo build` 一条命令端到端产出：1080p 成片 mp4 + SRT 字幕（可选硬字幕版） |
| G3 | 构建更新后重跑命令即可重出全套视频，画面与脚本永远一致 |
| G4 | **AI 驱动协议**：AI 依据执行手册与资料清单自动完成"生成 7 份 demo YAML → 逐支 build → 校验产物 → 输出核对报告"，全程无人工操作 |

**非目标**

- 不做转场、特效、配乐等艺术加工（留给后期）；
- 不做实时直播推流；
- 不做依赖视觉大模型的运行时 UI 重放——桌面自动化必须确定性、可按 YAML 重放（Computer Use 仅离线辅助编写 YAML）；
- 不做语音识别字幕——字幕来自旁白文本本身，零错字。

## 3. 用户与场景

- **主要用户：AI Agent**（编码代理 / 自动化流水线），按执行手册全流程操作；
- 次要用户：产品/开发人员，为任意 Web 产品手工制作演示与教学视频。

## 4. 功能需求

| 编号 | 需求 | 状态 |
| --- | --- | --- |
| FR-1 | demo.yaml 规范：`demo` 全局段（name/base_url/viewport/voice/rate/headless/lead/tail/subtitle_max_chars）+ `setup` 段（登录等一次性步骤，cookie 跨镜头保留）+ `shots`（id/narration/steps） | ✅ 已实现 |
| FR-2 | steps 动作集：goto / click / fill / press / hover / wait / wait_for / scroll / eval / screenshot | ✅ 已实现 |
| FR-3 | Playwright 逐镜头录屏：每镜头独立 webm；setup 页不导出 | ✅ 已实现 |
| FR-4 | edge-tts 配音：音色/语速 YAML 可配，逐镜头 mp3 | ✅ 已实现 |
| FR-5 | 字幕：旁白按标点切条、按音频时长比例对齐生成 SRT；`--burn` 可烧录硬字幕（默认中文字体） | ✅ 已实现 |
| FR-6 | 镜头时长规则：时长 = lead + 音频 + tail；画面短于旁白→克隆末帧定格，长于→裁剪；统一 libx264/yuv420p/30fps/aac 48k 后拼接 | ✅ 已实现 |
| FR-7 | CLI：`check / record / voice / compose / build / record-screen` 六命令，中间产物落 `build_demo/` 便于单镜重跑 | ✅ 已实现 |
| FR-8 | 物理屏幕录制兜底：DXGI 桌面复制优先（ffmpeg ddagrab），回退 gdigrab | ✅ 已实现 |
| FR-9 | **AI 驱动协议**：资料清单 → YAML 生成规则 → 构建 → 校验 → 审片交接，见执行手册 | ⏳ 执行手册已写，待 AI 执行 |
| FR-10 | **Windows 桌面应用支持**：`platform: web\|win32`（默认 web）；win32 用 UIA（pywinauto）确定性定位控件，自绘应用回退 OCR 文字锚点（rapidocr/pytesseract）与 OpenCV 模板匹配；桌面动作集 win_launch/win_activate/win_click/win_settext/win_type/win_hotkey/win_wait/win_wait_text/win_wait_image/win_scroll/win_screenshot；透明置顶点击穿透覆盖层绘制光标光环与点击波纹；失败时保存错误截图与可见窗口清单；Computer Use 视觉模型只离线用于编写 YAML，不进入运行时/重放路径；复用配音/字幕/合成与 `record-screen` 捕获 | ✅ 已实现（OCR 引擎为可选依赖，未安装时仅 `win_wait_text` 类动作报友好错误） |

## 5. 质量需求

- 报错必须带镜头 id 与步骤内容，便于 AI 定位修复；
- 同一 YAML 重跑产物应一致（TTS 为微软免费网络服务，音频可能有微差，可接受）；
- 依赖缺失时报中文提示与安装命令（`autodemo check` 前置自检）。

## 6. 验收标准

| 编号 | 标准 |
| --- | --- |
| AC-1 | `autodemo check` 全绿（ffmpeg/ffprobe/playwright/edge-tts） |
| AC-2 | `examples/example.yaml` 端到端 build 成功，产出 mp4 + srt |
| AC-3 | 7 份 `demo/*.yaml` 全部生成，narration 与脚本文档逐镜一致（旁白逐字抄录，占位符按手册替换） |
| AC-4 | 每支成片时长落在脚本目标区间 ±20% |
| AC-5 | 产物通过人工审片三查：无敏感信息、口径正确、示例标的带"仅演示"标注 |

## 7. 项目现状（v0.1）

```
src/autodemo/
├── schema.py      # YAML 加载与校验
├── record.py      # Playwright 逐镜头录屏（web）
├── desktop.py     # Windows 桌面引擎：UIA 定位 / OCR 与模板兜底 / 光标覆盖层 / 屏幕捕获（win32）
├── tts.py         # edge-tts 配音
├── subtitles.py   # SRT 生成
├── compose.py     # ffmpeg 镜头装配 + 拼接 + 烧录
├── screen.py      # 物理屏幕录制（ddagrab/gdigrab）
├── av.py          # ffmpeg/ffprobe 封装
└── cli.py         # 六个子命令
```

已知限制：边缘情况见 README「已知限制」；edge-tts 需联网；桌面 OCR 需另装 rapidocr/pytesseract，桌面录屏捕获物理屏幕（录制期间勿遮挡目标窗口）。

## 8. 路线图

- **v0.1（当前）**：单支 YAML 全流程可用；
- **v0.2**：`build-all` 批量构建、单镜头重跑、鼠标指针模拟层、片头/片尾模板、登录态从环境变量注入。
