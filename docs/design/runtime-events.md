# 运行事件

Day 5 第二小步，2026-11-03。对应 RUN-03；2026-11-04 第三小步已在 CLI 接入实时展示，工具 stdout 更新尚未接入。

## 接口与职责

`agent_core.events.RunEvent` 是运行时通知；`agent_ai.types.StreamEvent` 仍只描述单次模型响应。`agent_core.loop.run` 及应用的 `run_task / resume_task / submit_turn` 都接受可选 `on_event(event)`，支持同步返回或 Awaitable，按顺序等待通知完成。未提供回调时，原调用方式继续可用。

回调只消费通知，不能替代 `before_tools` 或 `on_checkpoint`。普通回调异常（包括其数据复制失败）只记录异常类型并停用本次运行的订阅者，不中止执行，不记录异常正文；停用后不再保证该订阅者收到结束通知。`CancelledError` 保持取消语义并传播。慢回调会延缓执行，应保持轻量，不在其中启动同一会话的新请求。

事件对象的头字段不可赋值；`data` 是脱离状态的深拷贝，允许调用方修改，但不会改变真实消息或工具结果。事件只在内存通知，不写入会话日志，不提供重放或 JSON 输出协议；包含消息和工具结果的通知可能含工作区内容。

## 关联字段

| 字段 | 含义 |
| --- | --- |
| `kind` | 下表列出的事件种类 |
| `run_id` | 每次通过运行前校验的 `run` 调用生成唯一 ID，恢复或追问生成新的 ID |
| `sequence` | 本次运行内从 1 递增的通知序号 |
| `session_id` | 保存会话 ID；直接调用核心且未绑定存储时可为空 |
| `step` | 会话累计模型请求步数，恢复后不归零；与 `run_id` 一起关联本次模型响应及工具批次 |
| `data` | 事件载荷；消息使用完整历史中的 `message_index`，工具使用模型返回的 `tool_call_id` |

与本地 Pi 一致，事件里的 **turn** 是“一次模型响应及其工具批次”。用户的一条要求可能跨多个 turn；上一小步的 `turn_start_step` 仍表示当前用户要求的预算起点，两者不能混为一谈。

## 事件与载荷

| `kind` | `data` 及触发位置 |
| --- | --- |
| `run_start` | `turn_start_step`；运行前校验通过后、准备上下文前 |
| `turn_start` | `message_index`；准备上下文及请求前 checkpoint 完成，累计步数增加后、请求模型前 |
| `text_delta` / `reasoning_delta` | `text`、`message_index`；在模型响应完成前逐片通知，两者分开 |
| `message_end` | `message`、`message_index`；完整响应通过协议校验后、追加到内存历史前；只通知 assistant 消息 |
| `tool_start` | `tool_call_id`、`tool_name`、原始 JSON 字符串 `arguments`、`skipped`；应用执行前日志成功后、参数校验与工具调用前 |
| `tool_end` | 相同调用 ID 与工具名、`result: ToolResult`、`skipped`、`elapsed`（秒）；结果已追加内存但批次未必落盘。中断时为 `result=None, interrupted=True`，不伪造工具结果 |
| `turn_end` | `stop_reason`、`persisted`；工具批次保存后，或终止时在最终保存尝试后 |
| `error` | `stop_reason`；模型/协议/上下文错误、运行异常、保存失败或取消。不包含异常正文；正常审批与预算停止由结束原因表达，单个工具错误由 `tool_end.result` 表达 |
| `run_end` | `stop_reason`、`finished`、`persisted`、累计 `tokens_in/out`、`interrupted_tools`；最终保存尝试和模型流关闭后，作为最后通知 |

`skipped=True` 的工具开始/结束通知表示该调用因前面已停止而未执行。参数不合法或未知工具也会产生失败的 `tool_end`。`elapsed` 是从工具阶段开始通知到结果通知的耗时，包含回调时间；不是精确的子进程 CPU 时间。

`persisted=True` 表示本次结束边界的 checkpoint 已成功返回；直接调用核心且没有 checkpoint 时为 False，应用装配的 checkpoint 返回意味着完整快照落盘。完成会话只读 resume 只发 `run_start/run_end`，不重复请求或保存，`persisted=False` 表示本次没有写入。

## 完整性与结束语义

- 正文分片、`message_end`、`tool_end` 都不代表落盘；UI 可流式追加正文，再用完整消息核对，不应再次打印整段正文。取消或模型异常时部分正文不进入完整历史。
- 工具请求通知中取消时，尚未追加未配对的 assistant；未开始的工具不执行。真正进入工具批次后取消或保存失败，继续依赖 pending 记录阻断不确定副作用的自动重放。`interrupted_tools=True` 表示未形成可确认保存的完整工具批次，不保证工具是否已产生副作用。
- 通过运行前校验且订阅者保持正常时，开始和结束通知配对。实际应用的工作区/锁/载入错误、核心参数错误及禁止恢复状态在运行前拒绝，不发送伪造的 `run_start`；异常仍由函数向调用方抛出。
- `run_end` 在应用释放会话锁之前发出；等待应用函数返回或抛出后，才表示外围锁作用域也已退出。回调不能把结束通知当成已经释放锁的信号。
- 没有新增工具输出回调或 `tool_update` 占位事件。当前只能看工具阶段开始和最终结果，不能宣称已支持实时 stdout。
