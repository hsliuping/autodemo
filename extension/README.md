# autodemo VS Code 兼容薄扩展

把 autodemo 的校验、构建、质检 findings 和证据预览接进 VS Code 兼容 IDE（VS Code / Trae 等）。扩展本身零 npm 依赖，只做 UI 与命令编排，所有能力复用 `autodemo` CLI 的 `--json` 报告。

## 功能

| 能力 | 入口 |
| --- | --- |
| YAML 校验 | 命令 `autodemo: 校验 demo.yaml`；`Problems` 面板显示 findings |
| Schema 补全 | `schemas/autodemo.schema.json`（配合 Red Hat YAML 扩展的 `yamlValidation` 生效） |
| 镜头树 | 活动栏 autodemo → 「镜头」，显示每个镜头步数/状态/错误 |
| 单镜运行 / 重试 | 树项右键 `运行镜头`；标题栏 `重试失败镜头`、`构建全部镜头` |
| Findings 列表 | 构建后写入 `Problems`，定位到对应镜头行范围 |
| 证据预览 | 命令 `autodemo: 预览证据`，选择截图/日志/视频打开 |
| Agent diff 审查 | 命令 `autodemo: 查看 Agent diff`，对比 HEAD 与当前 YAML |
| 报告入口 | 状态栏或标题栏 `打开构建报告` |

## 配置

- `autodemo.pythonPath`：运行 autodemo CLI 的 Python 解释器，留空用 `python`。
- `autodemo.workDir`：工作目录，默认 `build_demo`（相对 `demo.yaml` 所在目录）。
- `autodemo.contextFile`：可选 `demo-context.json`，传给 `--context`。

前置条件：已完成 `pip install -e .`（或设置 `PYTHONPATH` 指向 `src`），`autodemo` 依赖就绪。

## 开发与验证

```bash
# 单测（零依赖，node:test）
node --test extension/test/*.test.js

# 在扩展宿主中调试
code --extensionDevelopmentPath=extension .

# 或打包 vsix 后安装
code --install-extension out/autodemo-0.2.0.vsix
```

Trae 实机验证步骤：
1. 安装 vsix（或把 `extension/` 拷贝到 Trae 的扩展目录并重启）。
2. 打开仓库内 `demo.yaml`：活动栏出现 autodemo 图标，镜头树列出全部镜头；编辑 YAML 时字段有补全/校验提示。
3. 执行「autodemo: 校验 demo.yaml」→ 镜头树刷新，非法 YAML 在 Problems 显示错误。
4. 对某个镜头执行「运行镜头」→ 完成后状态栏变绿/红，`report.json` 的 findings 出现在 Problems，点「预览证据」可看截图/日志。
5. 用 Agent 修改 YAML 后执行「查看 Agent diff」→ 打开 HEAD 与当前文件并排 diff。
