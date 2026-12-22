# Li-Agent

Li-Agent 是一个用 Python 实现的终端编程助手：你描述任务，它读文件、改代码、跑命令，直到测试变绿。基于 OpenAI Chat Completions 兼容接口，面向真实本地仓库。

`Python 3.12+` · `终端 CLI` · `MIT`

[下载 v0.1.0-beta.1 预发布版](https://github.com/lsgoblin/Li-Agent/releases/tag/v0.1.0-beta.1) · [更新日志](CHANGELOG.md)

## 快速演示

```text
$ uv run li-agent run "修复 tests 里的失败用例" --workspace D:/work/demo
[model] 工作区 D:/work/demo
[read] tests/test_sum.py
[read] src/sum.py
[edit] src/sum.py
[bash] uv run pytest -q
...
完成 · 6 步 · ↑12.4k ↓1.8k
```

## 能做什么

- **持续对话**从 `chat` 的欢迎页选择工作区和模型后开始。`chat` 与一次性 `run` 共用同一运行时和会话。
- **真实工具**：`read` / `edit` / `write` / `bash`，可选 `grep` / `find` / `ls`。
- **[本地 MCP](docs/product/manual.md#mcp-plugin)** 可连接指定的 stdio 服务。用 `/mcp` 核对授权，用 `/mcp tools` 查看实际发现的工具。每次调用需单独审批，暂停后可继续。
- **[网页工具](docs/product/manual.md#web-plugins)** 支持抓取、搜索和隔离 Chromium，按项目分别授权，默认关闭。
- **上下文管理**：按预算截断、自动摘要、手动 compact，完整历史不丢。
- **会话能力**：自动保存、恢复、命名、分支、导出与导入。
- **安全边界**：[四档权限与独立审批](docs/product/manual.md#permissions)、真实路径检查、危险命令规则和 Bash 审批绑定。
- **可扩展**：Skills 发现与显式调用；主模型请求有限重试。
- **可评测**：内置任务集与 runner，输出通过率、步数和 token。

## 安装

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、支持工具调用的模型接口；Windows 需要 Bash（建议 Git for Windows）。

### 安装预发布版

```bash
uv tool install --python 3.12 https://github.com/lsgoblin/Li-Agent/releases/download/v0.1.0-beta.1/li_agent-0.1.0b1-py3-none-any.whl
li-agent --version
```

如果找不到命令，运行 `uv tool ensurepath` 并重新打开终端。版本号应显示 `0.1.0b1`。进入可信项目目录后运行 `li-agent init`，按下文配置凭据。通过这种方式安装后，后续示例中的 `uv run li-agent` 可直接写成 `li-agent`。

### 从源码运行

```bash
git clone --branch v0.1.0-beta.1 https://github.com/lsgoblin/Li-Agent.git
cd Li-Agent
uv sync --extra dev
uv run li-agent --version
uv run li-agent init
```

仅在可信目录运行向导。它只新建 `.env` 并填写端点和模型。请通过进程环境提供 `AGENT_API_KEY`，已有文件请手动编辑。

## 配置

单端点配置需要以下三项，进程环境优先于启动目录的 `.env`。

| 变量 | 说明 |
| --- | --- |
| `AGENT_API_KEY` | 模型服务凭据 |
| `AGENT_BASE_URL` | Chat Completions 兼容端点 |
| `AGENT_MODEL` | 模型 ID，需与账号可用名称一致 |

常用可选项：`AGENT_WORKSPACE`（工具工作区）、`AGENT_SESSION_DIR`（会话目录）、`AGENT_MODEL_MAX_RETRIES`（重试次数）。完整配置见[产品说明书](docs/product/manual.md#3-配置参考)。

## 快速开始

先用 `uv run li-agent doctor` 离线检查配置，再用 `uv run li-agent` 进入对话。输入或输出重定向时请显式选择子命令，例如 `uv run li-agent run --stdin`。用 `uv run li-agent --help` 查看分组命令和示例。

`config show` 查看脱敏配置，`config model MODEL_ID` 管理用户默认模型。`update` 缺少可信发布源时返回 1，不安装。补全预览、`--install-completion` 和加载方式见[启动与维护](docs/product/manual.md#cli-setup)。

```bash
uv run li-agent run "把 README 里的命令补全" --workspace D:/work/demo
uv run li-agent chat --workspace D:/work/demo
```

首次运行会创建会话并打印 ID。`run` 正常结束返回 0，未完成返回 1，配置或存储错误返回 2。模型说“完成”只表示本轮结束，是否改对应看测试和实际运行。

默认不限步数。需要限制本轮模型请求时，在命令行加 `--max-steps N`。

`run`、`rpc`、`chat` 和 `resume` 默认由服务端决定单次输出上限。本地输出预留只参与输入预算计算。[预算说明](docs/product/manual.md#聊天与接续的-token-预算)

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `run "任务"` | 单次任务，适合脚本 |
| `chat` | 持续对话 |
| `resume ID` | 恢复未完成的轮次 |
| `sessions` | 列出本地会话 |
| `show ID` / `diagnose ID` | 查看状态与诊断 |
| `fork ID` | 从历史位置创建分支 |
| `compact ID` | 压缩上下文 |
| `export ID 路径` / `import 路径` | 导出或导入会话 |

完整参数与 chat 内命令见[产品说明书](docs/product/manual.md#9-命令速查)。

## 文档

| 文档 | 内容 |
| --- | --- |
| [提示词组装](docs/spec/context.md#系统提示与规则发现) | 轮次快照、工具筛选、预览与发送计量 |
| [产品说明书](docs/product/manual.md) | 安装、配置、日常操作、命令速查、排障 |
| [功能清单](docs/product/features.md) | 能力、状态、优先级、验收标准、已知限制 |
| [实现契约](docs/spec/runtime-events.md) | 事件协议、工具、审批、Skills、上下文、重试 |
| [Python SDK](docs/spec/sdk.md) | 从 Python 创建、恢复和控制会话 |
| [架构说明](docs/design/architecture.md) | 模块、依赖、数据流 |
| [插件化目标架构](docs/design/plugin-harness.md) | 目录、功能清单、迁移与验收方案 |
| [决策记录](docs/design/decisions.md) | 关键取舍与理由 |
| [评测说明](evals/tasks/README.md) | 任务集、运行方式与统计口径 |

## 架构

```text
coding_agent -> agent_core -> agent_ai
      └────────────────────> agent_ai
```

`agent_ai` 负责模型通信与事件结构，`agent_core` 负责主循环、状态与工具调度，`coding_agent` 组装配置、工具、会话与 CLI。三层通过注入的模型流和工具接口解耦，通用运行时不知道具体模型与编程工具。

## 状态与限制

项目处于活跃开发，核心链路已通过真实模型验收。受信项目扩展与本地 wheel 的加载条件见[扩展契约](docs/spec/context.md#可执行项目扩展)。JSON 事件与 stdin/stdout、回环 TCP RPC 见[运行事件协议](docs/spec/runtime-events.md)。路径与命令检查**不构成文件系统沙箱**。完整列表见[功能清单的已知限制](docs/product/features.md#15-已知限制)。

## 评测

```bash
uv run python -m evals.runner --list
uv run python -m evals.runner --only 001-sum-off-by-one
```

runner 复制 fixture 到独立工作区，复用真实 Agent，再执行独立验证，输出通过率、平均步数与 token，结果保存在 `evals/results/`。公开子集结果见[报告](docs/reports/day4-public-eval.md)。

## 开发

```bash
uv sync --extra dev
uv run pytest -q
```

源码在 `src/`，分为 `agent_ai`、`agent_core`、`coding_agent` 三个包；测试按同样分层放在 `tests/`。真实 API 用例需要配置 `AGENT_API_KEY`，未配置时自动跳过。

## 参考

分层思路参考 [pi-agent](https://github.com/earendil-works/pi)：模型层、通用 Agent 运行时、编程应用层分别对应本项目的 `agent_ai`、`agent_core`、`coding_agent`。本项目为独立 Python 实现。

## 许可证

[MIT](LICENSE)。
