# 子 Agent 基础能力评估

> 此报告保留 2026-12-29 的评估范围和当时结论。后续进展见[功能清单](../product/features.md)与[最新验收](20270101-minimal-host-acceptance.md)。

- 评估日期：2026-12-29
- 评估范围：`LOCAL-02` 子 Agent 委派、子会话权限、审批、取消、恢复、事件和安全边界
- 当前结论：基础委派链路已可用，完整子 Agent 能力仍处于部分完成状态

## 1. 结论

当前项目已经实现 `LOCAL-02.1` 的基础范围。普通和全屏 `chat` 可以把一项独立任务交给单层子会话，子会话使用当前模型和工作区执行，主会话接收正文或失败原因后继续。委派状态、审批等待、超时和取消均有明确结果。

这还不能视为“完整的子 Agent 系统”。当前入口限定在 `chat`，委派是单层、顺序执行，子会话结果以文本为主，`run`、SDK 和 RPC 没有独立的委派控制面。跨平台、真实模型和完整安全矩阵也没有在本轮重新验收。

产品状态建议保持为 **可用（基础范围）**，完整交付状态记为 **部分完成**。

## 2. 能力盘点

| 能力域 | 当前状态 | 代码或测试证据 | 尚未覆盖的范围 |
| --- | --- | --- | --- |
| 委派工具注册 | 已实现 | `src/coding_agent/tools/subagent/__init__.py`、`builtin/subagent`；`test_delegation.py` | 只在宿主允许子任务审批的 `chat` 路径注册 |
| 独立子会话 | 已实现 | `app._delegate_task` 创建独立 session，保存 `delegated_from`、模型、工作区和委派范围 | 没有跨工作区子任务，符合当前设计 |
| 上下文隔离 | 已实现 | 子会话只接收 `task`，不继承父历史、记忆、待办、Web、MCP、扩展或再次委派能力 | 仍与父进程共享系统用户能力，Bash 不是操作系统级沙箱 |
| 权限和预算继承 | 已实现 | `harness/delegation.py` 保存权限、审批、工具和预算上限，恢复时只取交集；`test_child_limits.py` | 需要继续做跨平台和完整撤权矩阵 |
| 审批联动 | 已实现 | 子会话审批回到当前聊天，支持允许、拒绝、停止和等待超时；`test_delegation.py` | Windows ConPTY 和原生终端窗口未在本轮重验 |
| 生命周期状态 | 已实现 | `running`、`waiting_approval`、`done`、`failed`、`timed_out`、`cancelled` 元数据及运行事件 | 缺少独立的子任务进度查询和统一管理界面 |
| 取消和清理 | 已实现 | `supervise` 只复用一次清理任务，父任务取消时停止子任务和子进程；委派专项回归通过 | 真实平台上的进程树、断线和长时间并发清理未在本轮重验 |
| 会话恢复 | 部分完成 | 恢复配置会重新应用委派范围，旧委派缺少范围记录时降为只读；`test_child_limits.py` | 缺少“恢复子任务”专门验收，未定义恢复后主会话如何继续消费旧结果 |
| 结果交付 | 部分完成 | `delegation_result` 将正文或失败原因回传主会话，并标记子会话 ID | 没有结构化证据、变更摘要、测试结果和产物引用的稳定协议 |
| 并发和接口覆盖 | 未开始 | 当前产品明确为单层、顺序委派 | 没有并发子任务编排，也没有 `run`、SDK、RPC 的委派控制入口 |

按上述能力域统计，7 项已具备可复用实现，2 项有基础但还缺完整验收，1 项尚未开始。这个统计用于范围判断，不作为产品完成率。

## 3. 已验证结果

本轮使用离线回归验证了以下范围：

- 委派工具独立构造、空任务拒绝和结果回传
- 父子会话关联、工作区和模型绑定
- 子任务读取越界路径时的拒绝，以及随后读取工作区文件
- 审批允许、拒绝、停止和超时
- 子任务失败、超时、父任务取消和 Bash 子进程清理
- 子会话不继承父扩展、记忆、待办、Web、MCP 和再次委派
- 重开时权限、工具列表、预算和安全审计只能收紧
- 父会话撤权只停止同一委派组，不影响其他委派组

执行结果如下：

```text
uv run pytest -q tests/coding_agent/test_delegation.py \
  tests/coding_agent/test_tool_layer.py \
  tests/coding_agent/builtin/test_groups.py \
  tests/coding_agent/test_branch_summary.py \
  tests/coding_agent/test_session_tree.py \
  tests/coding_agent/plugin_runtime/test_permissions.py \
  tests/coding_agent/plugin_runtime/test_isolated.py
48 passed, 1 skipped

uv run pytest -q tests/coding_agent/test_child_limits.py \
  tests/coding_agent/test_activity_limits.py \
  tests/coding_agent/builtin/test_plan_todo.py \
  tests/coding_agent/builtin/test_review_memory.py \
  tests/coding_agent/test_security_continuation.py \
  tests/coding_agent/test_permission_modes.py \
  tests/coding_agent/harness/test_builder.py \
  tests/coding_agent/harness/test_presets.py \
  tests/coding_agent/prompts/test_assembly.py \
  tests/coding_agent/test_diagnostics.py \
  tests/coding_agent/test_session_tree.py
186 passed
```

历史记录 `docs/history/log-20261213-chat-delegation.md` 记载过 macOS 终端和真实模型验收。本轮没有重新发起真实模型请求，也没有把历史记录当作当前平台的重新通过证据。

## 4. 对应的后续工作

### P0：把基础委派补成可发布的安全能力

1. 为跨项目切换、并发委派、审批等待中止、工具执行中止、落盘中止和父会话撤权补齐组合回归。
2. 在 macOS、Linux 和 Windows ConPTY 分别核对子进程清理、未决工具保护、终端审批和断线收尾。
3. 明确 Bash 子任务的系统权限边界，在产品文档中继续保持“工具列表限制不等于操作系统沙箱”的表述。

### P1：补齐可观察性和接续能力

1. 定义子任务查询、停止和结果详情的统一接口，至少包含子会话 ID、状态、停止原因、耗时和未决工具。
2. 定义结构化交付结果，区分正文、证据、测试结果、变更摘要和未解决项，避免主会话只能解析一段文本。
3. 为子会话恢复建立独立契约，说明恢复后的结果如何回到父会话，以及旧结果是否允许再次消费。

### P2：扩大入口和调度范围

1. 如果产品需要脚本化委派，再为 `run`、Python SDK 和 RPC 增加显式的委派控制入口和权限绑定。
2. 如果产品需要并行工作，再单独设计并发子任务的工作区冲突、结果合并、预算和取消语义。当前顺序委派不能直接扩展成并发实现。

## 5. 当前建议

下一步优先做 P0 的安全矩阵和 P1 的结果协议。基础委派无需重写，后续工作应围绕现有 `delegate_task`、`delegation_scope`、子会话事件和清理监督补齐验收与接口。
