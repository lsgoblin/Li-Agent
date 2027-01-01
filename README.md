# Li-Agent

Li-Agent 是一个用 Python 实现的终端编程 Agent，定位为可日常使用的完整终端产品。你可以先让它读代码、定位失败的测试，再决定改哪些文件。它会在终端里展示每次工具调用、代码差异和命令结果，退出后还能接着上次的会话继续。

[安装](#安装) · [快速开始](#快速开始) · [命令](#常用命令) · [架构](#架构) · [评测](#评测) · [手册](docs/product/manual.md)

![Li-Agent 终端欢迎页，工作区为 ./demo，选中的模型为 DeepSeek-V4.1-Flash](docs/assets/li-agent-welcome.png)

## 快速演示

给 Li-Agent 一张[目标图](docs/reports/20261221-vision/target.png)和一份[初始 CSS](docs/reports/20261221-vision/initial.css)，要求它只调整按钮顺序和背景色，复用原有的三种颜色。

| 修改前 | 修改后 |
| --- | --- |
| ![蓝色 Export、红色 Save、绿色 Share](docs/reports/20261221-vision/initial.png) | ![绿色 Save、蓝色 Share、红色 Export](docs/reports/20261221-vision/actual.png) |

这次实测中，模型依次调用了 `read_image`、`read` 和 `edit`。测试程序用 Chromium 独立渲染[修改后的 CSS](docs/reports/20261221-vision/actual.css)，生成的 PNG 与目标图逐字节一致。[查看任务条件和完整结果](docs/reports/20261221-vision/README.md)

## 安装

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/) 和支持工具调用的模型服务。Windows 运行命令需要 Bash，建议使用 Git for Windows 自带的 Git Bash。

### 安装预发布版

从 GitHub 安装 [v0.1.0-beta.1](https://github.com/lsgoblin/Li-Agent/releases/tag/v0.1.0-beta.1)，对应的 Python 包版本为 `0.1.0b1`。

```bash
uv tool install --python 3.12 https://github.com/lsgoblin/Li-Agent/releases/download/v0.1.0-beta.1/li_agent-0.1.0b1-py3-none-any.whl
li-agent --version
```

如果找不到命令，运行 `uv tool ensurepath` 后重新打开终端。此版本尚未完成 Windows 和 WSL 验收，`li-agent update` 暂不提供自动更新。详见[更新日志](CHANGELOG.md)。

### 从源码运行

```bash
git clone --branch v0.1.0-beta.1 https://github.com/lsgoblin/Li-Agent.git
cd Li-Agent
uv sync
uv run li-agent --version
uv run li-agent --help
```

从源码运行时，留在仓库根目录，把下文的 `li-agent` 换成 `uv run li-agent`。例如，用 `uv run li-agent chat --workspace ../demo` 打开已有的相邻项目。

## 配置

使用 **OpenAI Chat Completions 兼容接口**时，在可信的启动目录里运行预发布版的 `li-agent init`。向导把服务地址和模型 ID 写入新建的 `.env`，不收集密钥，也不覆盖已有文件。再通过环境变量提供 `AGENT_API_KEY`。

也可以直接编辑启动目录下的 `.env`，源码用户可参考 [`.env.example`](.env.example)。进程环境变量优先于同名文件配置。请勿提交密钥。

| 变量 | 填写内容 |
| --- | --- |
| `AGENT_BASE_URL` | 服务商提供的 API 基础地址，按要求包含版本路径 |
| `AGENT_MODEL` | 账号可以调用的模型 ID |
| `AGENT_API_KEY` | 该服务的密钥 |

**使用多个服务商**时，在 `~/.coding-agent/settings.json` 中配置 `providers`，为每个端点指定独立的密钥环境变量。可以用 `@服务商/模型` 指定默认模型，在聊天中用 `/model` 切换。只使用这套配置时，删除模板中留空的 `AGENT_MODEL=`，否则它会覆盖用户设置中的默认模型。

Anthropic Messages 和 Gemini 原生接口已通过模拟测试，尚未用真实账号验收。[查看多服务商配置和历史发送范围](docs/product/manual.md#多服务商配置和历史确认)

## 快速开始

预发布版可用 `li-agent doctor` 离线检查配置和目录权限，用 `li-agent config show` 查看脱敏后的生效配置。检查通过后，仍需实际请求才能确认模型服务可用。

在有 README 的项目里，用 `run` 试一次只读任务。需要多轮对话时，用 `chat` 新建会话。交互终端也可以直接运行 `li-agent`，管道输入请用 `li-agent run --stdin`。

```bash
li-agent run --permissions read-only "读 README.md，列出启动项目需要的配置"
li-agent chat
```

在欢迎页确认工作区和模型，按 Enter 开始。用 `--workspace` 指定已有目录，或用 `AGENT_WORKSPACE` 设置默认工作区。切换工作区时，程序仍读取**启动目录**下的 `.env`。

如果遇到测试失败，可以在聊天中分两轮处理。

1. 重新运行失败的测试，说明原因和涉及的文件，先别改代码。
2. 只修改出错的实现，保留原测试。重新运行测试并说明结果。

按 **F4** 查看最近一次编辑的差异，按 **F7** 回看工具调用。输入 `/session` 查看会话 ID，`/exit` 退出。下次用 `li-agent chat --session ID` 继续对话。

> 默认模式允许修改文件和执行 Bash 命令。工作区是 Bash 的起始目录，路径检查和命令审批无法隔离整个文件系统。请核对代码差异和测试结果，处理不可信代码时使用独立容器或虚拟机。[权限与审批](docs/product/manual.md#permissions)

## 能做什么

| 场景 | 操作 |
| --- | --- |
| 读写和搜索代码 | 默认提供 `read`、`edit`、`write` 和 `bash`。设置 `AGENT_DISCOVERY_TOOLS=true` 可启用 `grep`、`find` 和 `ls`，前两项需要 ripgrep。 |
| 调整任务 | 在 `chat --full-screen` 中查看工具时间线。用 `/steer` 补充当前要求，用 `/follow` 安排下一项任务。 |
| 读图改代码 | 为支持图片的模型配置 `AGENT_IMAGE_MODELS` 或 `imageInput`，用 `run --image 路径` 或聊天中的 `/image 路径` 附图。 |
| 处理长对话 | 按输入预算自动摘要或截断，保留会话历史。用 `compact` 手动压缩上下文，或用 `fork` 试另一种改法。 |
| 分派工作 | 在聊天中要求[子 Agent](docs/product/manual.md#43-子-agent-委派)核对某个问题。也可用 `/subagents start review 检查最近改动`。子任务共用工作区，可指定角色和获授权的模型。 |
| 同时检查两处代码 | 用 [`/subagents group start`](docs/product/manual.md#并行运行只读任务) 并行发起只读子任务，按输入顺序查看结果。 |
| 保留项目约定 | 启用并授权[项目记忆](docs/product/manual.md#44-项目记忆)，用 `/memory propose` 预览并确认笔记。 |
| 按文档查证 | 用 [`/knowledge preview`](docs/product/manual.md#45-项目知识库) 选择来源。本地建库与向模型发送片段分别确认。 |
| 定制工具 | 用 [Skills](docs/product/manual.md#15-skills-使用) 复用工作流程，用[预设与插件](docs/product/manual.md#agent-预设与插件)选择工具。项目记忆默认关闭，需单独授权。 |
| 查资料和操作网页 | [抓取、搜索和隔离 Chromium](docs/product/manual.md#web-plugins) 需要可选依赖，默认关闭，按项目授权。 |
| 连接本地 MCP | [安装依赖并授权可信服务](docs/product/manual.md#mcp-plugin)后，用 `/mcp` 核对授权。`/mcp tools` 会启动服务并列出工具。每次调用都要单独批准。 |

## 常用命令

下面省略了 `li-agent` 前缀。把 `ID` 换成 `sessions` 列出的会话 ID。设置默认模型（`config model MODEL_ID`）和安装命令补全的步骤见[启动与维护](docs/product/manual.md#cli-setup)。

| 命令 | 用途 |
| --- | --- |
| `run "任务"` / `run --stdin --json` | 执行单次任务，或读取管道输入并逐行输出 JSON 事件 |
| `chat` / `chat --session ID` | 新建对话或打开已有会话 |
| `sessions` / `tree` | 列出会话或查看分支关系 |
| `show ID` / `diagnose ID` | 查看会话内容、停止原因和恢复建议 |
| `resume ID` | 继续可恢复的未完成任务。交互终端可重新打开审批面板 |
| `approval ID` | 查看待审批的 Bash 或 MCP 请求，不执行操作 |
| `usage ID` | 按模型查看用量，配置单价后可估算费用 |
| `fork ID` / `compact ID` | 从已完成的会话创建分支，或请求模型生成历史摘要 |
| `export ID 文件.jsonl` / `import 文件.jsonl` | 导出会话或导入为新会话 |
| `rpc` | 启动持久 JSONL 服务，默认使用标准输入输出，也支持回环 TCP |

`run` 正常结束返回 0，未完成返回 1，配置或存储错误返回 2。使用 `--json` 或重定向输入输出时，遇到待审批请求会暂停。请先[核对请求](docs/product/manual.md#51-人工审批与安全继续)。工具可能已执行但结果未确认时，程序会阻止自动重放。

默认不限步数，`--max-steps N` 限制每轮主循环的模型请求步数。未指定单次输出上限时，OpenAI 兼容接口和 Gemini 由服务端决定，Anthropic 默认请求 8,192 token。本地输出预留用于计算[输入预算](docs/product/manual.md#聊天与接续的-token-预算)。

## 架构

CLI、[Python SDK](docs/spec/sdk.md) 和 [RPC](docs/spec/runtime-events.md) 共用一个运行循环。以一次读取 README 的任务为例，应用层提供工具和模型接口，主循环把读取结果交给模型继续回答。

```mermaid
sequenceDiagram
    participant App as coding_agent · 应用
    participant Core as agent_core · 主循环
    participant AI as agent_ai · 模型适配
    App->>Core: 提交任务、工具和模型接口
    Core->>AI: 发送消息和工具定义
    AI-->>Core: 请求读取 README.md
    Core->>App: 调用应用注册的 read 工具
    App-->>Core: 返回文件内容
    Core->>AI: 带上工具结果继续请求
    AI-->>Core: 流式返回正文和已报告的用量
    Core-->>App: 通知本轮结束
```

Li-Agent 参考 [Pi Coding Agent](https://github.com/earendil-works/pi) 的分层设计，用 Python 独立实现。应用层负责配置、会话和工具注册。主循环通过传入的接口调用工具，无需依赖具体的终端界面或文件工具。[查看模块依赖和数据流](docs/design/architecture.md)

## 评测

[同模型配对评测提案](docs/design/agent-evaluation.md)和[离线样例](docs/design/evaluation/acceptance.md)说明如何固定任务、预算和判分条件。三方对照尚未实施。

以下是历史实测，结果只适用于报告中的版本、模型和样本。编程任务要求 Agent 正常结束且通过独立测试，失败任务计入总数。

| 样本 | 结果 | 验证范围 |
| --- | --- | --- |
| [Aider Polyglot Python 选定子集](docs/reports/day4-public-eval.md) | 3/5 通过 | `deepseek-flash`，两项停在命令审批 |
| [同一组题目复验](docs/reports/day6-public-eval.md) | 首次 0/5，恢复连接后 4/5 | `DeepSeek-V4.1-Flash`，首次请求全部被拒，复验时一题达到输出上限 |
| [图片与浏览器](docs/reports/20261221-vision/README.md) | 6/6 符合预期 | `DeepSeek-V4.1-Flash`，每个场景运行一次，覆盖多图、会话追问、截图读数和 CSS 修改 |

两次编程评测使用的模型不同，无法据此判断代码改动带来的提升。五道选题也不能代表完整基准成绩。

## 开发

在源码根目录安装开发依赖，运行测试或列出评测任务。已配置 `AGENT_API_KEY` 时，`pytest` 会运行真实 API 用例，可能产生费用。

```bash
uv sync --extra dev
uv run pytest -q
uv run python -m evals.runner --list
```

用 `uv run python -m evals.runner --only 001-sum-off-by-one` 运行一次真实模型评测。评测器复制初始工程，在独立工作区执行任务和验证，结果写入 `evals/results/`。[任务集与统计口径](evals/tasks/README.md)

## 文档

- **使用** · [配置参考](docs/product/manual.md#3-配置参考) · [命令速查](docs/product/manual.md#9-命令速查) · [功能清单与已知限制](docs/product/features.md#15-已知限制)
- **实现** · [提示词组装](docs/spec/context.md#系统提示与规则发现) · [工具](docs/spec/tools.md) · [审批](docs/spec/approval.md) · [运行事件](docs/spec/runtime-events.md)
- **扩展** · [项目扩展加载条件](docs/spec/context.md#可执行项目扩展) · [现有模块与接入约定](docs/design/architecture.md#接入约定) · [设计决策](docs/design/decisions.md)
- **外部工具接入** · [DSH 的可选 Li-Agent 工具](dsh-plugins/li-agent-tool/README.md)
- **启动组合** · [配置示例](docs/product/manual.md#harness-profile) · [三层架构与插件组合](docs/design/harness-refactor.md) · [服务接口](docs/spec/harness-services.md) · [验收记录](docs/history/log-20270101-harness-refactor.md)
- **功能插件与组合包** · [独立功能插件](docs/design/plugin-packages.md) · [Todo 迁移试点](docs/design/plugin-todo-pilot.md) · [分阶段实施与验收](docs/product/roadmap.md#plugin-migration) · [安装与回退实测](docs/reports/20270101-plugin-acceptance.md)
- **第三阶段重构** · [最小宿主与七项顶层](docs/design/minimal-host.md) · [迁移顺序](docs/product/roadmap.md#minimal-host) · [验收与限制](docs/reports/20270101-minimal-host-acceptance.md) · [Python 导入迁移](docs/spec/sdk.md#第三阶段的-python-导入迁移)

## 许可证

[MIT](LICENSE)
