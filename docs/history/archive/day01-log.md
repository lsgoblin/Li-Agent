# Day 1：工程分层与本地工具

> 历史阶段记录：正文状态与验收对应当时，当前范围与进度从 [文档导航](../../README.md) 查看。

## 目标与阶段结果

建立终端 Coding Agent 的工程边界，实现能独立调用的 read、edit、bash 工具，为后续模型适配和主循环提供基础。

项目使用 Python 3.12+、uv 和 src 布局。架构参考 pi-agent 的模型层、通用运行时和编程应用分层，以 Python 实现本项目所需能力。

Day 1 完成工具层，模型请求和 Agent 主循环当时仍为占位接口。Windows 删除命令与文档的收尾在进入 Day 2 时完成，归入本页记录。

## 工程分层

```text
coding_agent -> agent_core -> agent_ai
      └────────────────────> agent_ai
```

| 包或入口 | 职责 |
| --- | --- |
| `agent_ai` | 定义模型事件和用量结构，预留 DeepSeek 流接口 |
| `agent_core` | 定义 Tool、ToolResult、ToolRegistry 和 AgentState，预留主循环 |
| `coding_agent` | 配置读取、具体编程工具、安全检查及 CLI |
| `coding_agent.app` | 绑定模型参数、为工具绑定工作区、调用运行时 |

三个源码包共用一个 `pyproject.toml`。模型层和运行时不读取应用配置，不反向依赖 CLI 或具体编程工具。`app.py` 使用的工作区字段是 `config.workspace`。

CLI 支持 `python -m coding_agent` 和 `coding-agent`。当时运行任务会因主循环未实现而提示“尚未实现”；该阶段行为在 Day 2 已更新。

## 工具接口与运行状态

- `Tool` 保存名称、描述、JSON Schema 和异步执行函数。
- `ToolResult` 保存成功标记、可回传内容及结构化 meta。
- `ToolRegistry` 负责注册、查找和生成模型可用的工具 Schema。
- 默认工具注册表通过 `partial` 为 read、edit、bash 分别绑定工作区。
- `AgentState` 集中保存 messages、step、token 用量、近期动作、完成标记和停止原因；`record_action()` 已能判断连续相同签名，Day 2 再接入循环。

## read

实现位置：[read.py](../../../src/coding_agent/core/tools/read.py)。

- 读取 UTF-8 文本，兼容 UTF-8 BOM，返回行号。
- 支持 offset、limit，提示尚未显示的行数。
- 处理空文件、越界、非文本内容和文件访问错误。
- 读取前检查解析后的真实路径，通过 `asyncio.to_thread` 执行文件读取。

## edit

实现位置：[edit.py](../../../src/coding_agent/core/tools/edit.py)。

- 使用 old_string / new_string 唯一精确替换，拒绝重复及重叠匹配。
- 未匹配时返回近似定位提示，帮助重新读取和修正参数。
- 适配 LF/CRLF，保留 UTF-8 BOM。
- 临时文件写入后使用 `os.replace`，保留基本权限，清理临时文件。
- 写回前重新核对原文件内容，发现变化则拒绝覆盖；meta 记录前后 SHA256。

## bash

实现位置：[bash.py](../../../src/coding_agent/core/tools/bash.py)。

- 使用系统 shell，Windows 当前为 cmd.exe，工作区作为初始 cwd。
- 返回 stdout、stderr 和真实退出码；输出暂存临时文件，保留有限头尾内容。
- 支持超时和任务取消；Windows 使用 `taskkill /T /F` 清理进程树。
- POSIX 分支使用新会话和进程组终止，尚未在 POSIX 实测。
- DENY 不启动进程；ASK 返回 `requires_approval`，命令尚未执行。

曾在临时仓库验证 read → 检查失败 → edit → 再次检查通过。这是工具串联验收，Day 1 当时尚无模型驱动的自动循环。

## 安全检查与收尾

实现位置：[safety.py](../../../src/coding_agent/core/safety.py)。

`check_path()` 解析真实路径，检查目标是否处于工作区内。`check_command()` 先统一大小写，再依次匹配 DENY、ASK，其余 ALLOW。

收尾补入 Windows 删除命令：`del`、`erase`、`rmdir`、`rd`、`remove-item`。测试检查大小写、组合命令、DENY 优先级，以及拦截时不会启动进程。

文档同时修正了“工具尚未实现”和“bash 不允许离开工作区”的过时描述，并清理 `safety.py` 的尾随空格与多余空行。

**工作区初始 cwd 和命令规则不构成文件系统沙箱。** read、edit 的路径检查不等于限制任意 shell 命令的文件访问；人工审批交互也尚未实现。

## 提交与历史验收

| 提交 | 内容 |
| --- | --- |
| `8aeffa4` | 工程分层与项目架构调整 |
| `f57762c` | read、edit、bash 工具与工作区检查 |
| `4401bd6` | Day 1 文档、安全规则和格式收尾，包含进入 Day 2 的接口准备 |

`f57762c` 交接时全量验收为 51 项通过。补齐 Windows 命令规则后，工具相关专项测试 33 项通过，阶段全量 64 项通过。数字按开发阶段记录，后续新增测试另行验收。

常用命令：

```powershell
uv sync --extra dev
uv run --extra dev pytest -q
```

## 交给 Day 2

下一阶段实现 DeepSeek 流适配，明确工具调用身份、分片与结束语义，再接通消息 → 模型 → 工具 → 结果回灌的主循环。完成情况见 [Day 2 开发记录](day02-log.md)，分层取舍见 [决策记录](../../design/decisions.md) 的 D1–D7。
