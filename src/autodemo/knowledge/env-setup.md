# 录制环境准备与环境检查

这份知识包沉淀的是「开录之前，环境侧必须准备什么」的经验：
依赖就绪、参数/密钥集中到一个演示配置文件、录制前体检。
数据本身（实体、状态、造数）见 `data-prep`；发布纪律见 `release-checklist`。
"环境没准备好就开录"和"数据没准备好就开录"是同级别的录制失败原因。

> 获取方式：CLI `autodemo knowledge env-setup`，或 MCP 工具
> `get_knowledge(topic="env-setup")`。写 YAML 之前先过一遍清单。

## 1. 演示配置文件：参数与密钥集中管理

把这次录制用到的**非脚本参数**全部收进一个演示配置文件（建议 `demo/demo.env`
或 `demo/demo-context.json`），YAML 剧本里只引用、不写明文：

- **必收项**：`base_url`（演示环境地址）、账号/Token 的环境变量名（不是值）、
  各种 API key 的变量名、演示用的实体 ID（详情页路径、搜索词等）。
- **注入方式二选一**：
  - `demo.env` 文件 → `set -a; source demo.env; set +a` 后用 `{{ env.NAME }}`
    引用（环境变量名写进 `preflight.env` 供体检）；
  - `demo-context.json` → `--context` 注入，YAML 用 `{{ variables.key }}` 引用，
    `context.base_url` 优先于 YAML 内默认值。
- **纪律**：配置文件不提交版本控制（`.gitignore` 加上）；YAML/旁白/录制证据里
  不出现明文密钥；`.apptoken` 这类文件走文件注入而不打印输出。
- **为什么**：参数散落在脚本命令行里，换人换机就丢；明文密钥出现在 YAML 里
  会被提交进仓库；配置文件让"这套视频是在什么环境录的"有据可查。

## 2. 开录前环境检查（固定顺序，不要跳）

```text
autodemo check                       # 依赖自检：ffmpeg/ffprobe、edge-tts、Playwright
autodemo preflight demo.yaml         # 体检：preflight 声明的 env/files/tcp/http/tools
                                     # + demo.login 登录体检 + disk_min_gb 磁盘余量
autodemo verify demo.yaml            # 占位符/环境变量全部解析、等待预算、末镜 continuation
关键页面手动可达一次                   # 清单里每个 goto 的页面
autodemo build demo.yaml --burn
```

- `preflight` 的声明写在 YAML 顶层 `preflight:`（`env` 变量名列表、`files`、
  `tcp` host:port、`http` URL+期望状态、`tools: true` 探测 ffmpeg），
  失败统一归类 `ENVIRONMENT`，不会误判成选择器问题。
- `record`/`build` 执行前会自动跑 `preflight`，未通过不开始录制。
- `verify` 报「未解析占位符/未设置环境变量」时：把缺的参数补进演示配置文件，
  不要回 YAML 里填明文。
- 端口占用（前端/后端/图卡/审片台）在 `preflight.tcp` 里声明，
  录制环境避免与本地服务抢端口。

## 3. 环境变了怎么处理

- `base_url`、环境变量、密钥变化 → 环境指纹变化，缓存失效，全量重录
  （`--force` 或删产物目录），不要指望旧镜头复用。
- 换录制机/换账号 → 演示配置文件整体替换，YAML 不动；系列口径（术语、
  数字）保持不变。
- 同一天多集连录：每集录制前都重置演示数据（`pre_record`），
  不要假设"上一集录完状态还在"。

## 4. 与 autodemo 的边界

- autodemo 提供：`check` 依赖自检、`preflight` 环境体检（可声明 env/files/
  tcp/http/tools）、`--context`/`{{ env.NAME }}` 参数注入、`fingerprint`
  环境指纹、`verify` 占位符体检。
- 演示环境本身（服务、账号、造数脚本）由使用方负责；autodemo 不内置
  环境管理，也不读取任何密钥文件内容，只读取其声明的环境变量名做存在性检查。

## 5. 自检清单

- [ ] base_url、账号变量名、key 变量名、演示实体 ID 都收进演示配置文件了？
- [ ] 配置文件不进版本控制，YAML/旁白/证据里没有明文密钥？
- [ ] `autodemo check` 通过（ffmpeg/ffprobe、edge-tts、Playwright 就绪）？
- [ ] `autodemo preflight` 全部通过（env/files/tcp/http/tools、登录、磁盘）？
- [ ] `autodemo verify` 没有未解析占位符/未设置环境变量？
- [ ] 关键页面在录制前手动可达一次？
- [ ] 端口占用已核对（前端/后端/图卡/审片台不冲突）？
- [ ] 演示数据每集录制前重置（`pre_record`）？
