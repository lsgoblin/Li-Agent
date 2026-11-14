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


## Bash 输出更新

`Tool.supports_updates` 默认 false；声明支持的工具由运行时注入 `on_update`，它不进入模型 Schema，额外工具参数仍被拦截。tool_update 与 tool_start/tool_end 使用相同工具 ID，data 含有界 ToolResult 快照和 elapsed；不是新增历史消息，也不是已持久化结果。普通执行仍先 begin_tools，最终保存顺序不变。批准路径在 choose_approval 已落盘后生成独立 run_id 及完整开始/工具/结束事件，结果保存成功后才发布完成；之后模型续跑另有 run_id。回调异常不授予执行权限，不中止保存；取消传播，未确认结果按未决工具处理。

## Bash 快照数据（2026-11-13，01～04 实施）

底层改为管道合流；ToolResult.meta 含 `output`、`content`（同一尾部正文）、`truncation`、可选值 `full_output_path`，结束结果增加 `exit_code`/`timed_out`。短输出路径为 null。旧结果的 stdout/stderr 仍是历史数据，不改写。truncation 字段对应 Pi 的 snake_case 映射：truncatedBy→truncated_by、totalLines/Bytes→total_lines/bytes、outputLines/Bytes→output_lines/bytes、lastLinePartial→last_line_partial、firstLineExceedsLimit→first_line_exceeds_limit、maxLines/Bytes→max_lines/bytes；content/truncated 同名。全局原始/解码字节、行数及末行字节由累积器跟踪，截断元数据的 total_bytes 为解码后 UTF-8 字节数。

审批暂停的工具历史允许内部 `approval_contract=2`，与参数一起参与原有状态哈希，仅用于区分新旧省略超时语义；发送视图删除该标记和 approval_required。旧状态不添加标记、不改 token。当前保留既有节流回调；任务 07 的完整尾沿节流、最终更新与取消事件矩阵尚未验收，任务 08 展示尚未实施。


## 11-13 完整更新与审批绑定（待审核）

Bash 用 dirty Event、100ms publisher 和 mutex 串行快照；末块静默仍发布，退出/失败/取消停止数据源和更新任务并完成增量解码、最终快照及日志关闭。观察器普通异常只记录类型，不影响命令/保存；取消仍传播。取消的最终 tool_update.result.meta 可有 cancelled=true、部分 output/日志路径；随后 tool_end.result=None 表示结果未确认，UI 不将它显示为成功。副作用未确认时仍留 pending，不自动重放。普通/批准后执行的序号、run_id、工具 ID 及落盘前后顺序保持。

模型正文同时给出退出码、耗时、可见行范围或部分末行及完整路径；meta 的 truncation 不被 UI 视觉行预览替代。Bash 折叠仅正文保留最近 5 个视觉行，警告/完整路径/耗时独立；--no-stream 从已保存的 Bash 结果显示最终结果和日志入口，NO_COLOR 无 ANSI。新输入契约 3 要求实际上下文绑定，Store 对该版本缺少绑定的正式审批拒绝；仍兼容输入契约 2 的省略无超时和旧无标记的省略 60 秒。

approval_choice 记录允许 execution_binding（command/cwd/shell/env_sha256/operations）。审批详情显式展示实际绑定与脱敏 env 差异，变化使 token 失效；选择写入后不重新调用 hook。旧已完成记录保持原哈希校验，未带完整绑定的旧待批原 token 只作 legacy_token 展示，需重新核对当前上下文后使用当前 token，原请求不改写。发送视图不包含内部审批标记，未决日志不重放。
