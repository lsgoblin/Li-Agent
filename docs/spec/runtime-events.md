# 运行事件协议

本文定义 `agent_core.events.RunEvent` 的接口、关联字段、事件种类与结束语义，是运行时与 CLI、外部消费者之间的契约。具体终端展示见 [产品说明书](../product/manual.md)，模块结构见 [架构说明](../design/architecture.md)。

## 接口与职责

`RunEvent` 是运行时通知；`agent_ai.types.StreamEvent` 仍只描述单次模型响应。`agent_core.loop.run` 及应用的 `run_task / resume_task / submit_turn` 都接受可选 `on_event(event)`，支持同步返回或 Awaitable，按顺序等待通知完成。未提供回调时，原调用方式继续可用。

回调只消费通知，不能替代 `before_tools` 或 `on_checkpoint`。普通回调异常（包括其数据复制失败）只记录异常类型并停用本次运行的订阅者，不中止执行，不记录异常正文；停用后不再保证该订阅者收到结束通知。`CancelledError` 保持取消语义并传播。慢回调会延缓执行，应保持轻量，不在其中启动同一会话的新请求。

事件对象的头字段不可赋值；`data` 是脱离状态的深拷贝，允许调用方修改，但不会改变真实消息或工具结果。事件只在内存通知，不写入会话日志，不提供重放或 JSON 输出协议；包含消息和工具结果的通知可能含工作区内容。

## 关联字段

| 字段 | 含义 |
| --- | --- |
| `kind` | 下表列出的事件种类 |
| `run_id` | 每次通过运行前校验的 `run` 调用生成唯一 ID，恢复或追问生成新的 ID |
| `sequence` | 本次运行内从 1 递增的通知序号 |
| `session_id` | 保存会话 ID；直接调用核心且未绑定存储时可为空 |
| `step` | 会话累计主循环模型步数，恢复后不归零；同一步的额外重试按请求指标另计；与 `run_id` 一起关联本次模型响应及工具批次 |
| `data` | 事件载荷；消息使用完整历史中的 `message_index`，工具使用模型返回的 `tool_call_id` |

事件里的 **turn** 是“一次模型响应及其工具批次”。用户的一条要求可能跨多个 turn；`turn_start_step` 表示当前用户要求的预算起点，两者不能混为一谈。

## 事件与载荷

| `kind` | `data` 及触发位置 |
| --- | --- |
| `run_start` | `turn_start_step`；运行前校验通过后、准备上下文前 |
| `turn_start` | `message_index`；准备上下文及请求前 checkpoint 完成，累计步数增加后、请求模型前 |
| `text_delta` / `reasoning_delta` | `text`、`message_index`；在模型响应完成前逐片通知，两者分开 |
| `message_end` | `message`、`message_index`；完整响应通过协议校验后、追加到内存历史前；只通知 assistant 消息 |
| `tool_start` | `tool_call_id`、`tool_name`、原始 JSON 字符串 `arguments`、`skipped`；应用执行前日志成功后、参数校验与工具调用前 |
| `tool_end` | 相同调用 ID 与工具名、`result: ToolResult`、`skipped`、`elapsed`（秒）；结果已追加内存但批次未必落盘。中断时为 `result=None, interrupted=True`，不伪造工具结果 |
| `tool_update` | 支持更新的工具在 `tool_start` 与 `tool_end` 之间的有界快照，见下文 |
| `retry_wait` / `retry_end` | 重试等待与结束，见下文 |
| `turn_end` | `stop_reason`、`persisted`；工具批次保存后，或终止时在最终保存尝试后 |
| `error` | `stop_reason`；模型/协议/上下文错误、运行异常、保存失败或取消。不包含异常正文；正常审批与预算停止由结束原因表达，单个工具错误由 `tool_end.result` 表达 |
| `run_end` | `stop_reason`、`finished`、`persisted`、累计 `tokens_in/out`、`interrupted_tools`；最终保存尝试和模型流关闭后，作为最后通知 |

`skipped=True` 的工具开始/结束通知表示该调用因前面已停止而未执行。参数不合法或未知工具也会产生失败的 `tool_end`。`elapsed` 是从工具阶段开始通知到结果通知的耗时，包含回调时间；不是精确的子进程 CPU 时间。

`persisted=True` 表示本次结束边界的 checkpoint 已成功返回。应用装配的 checkpoint 返回后，已落盘日志可回放出该边界的完整状态。直接调用核心且未提供 checkpoint 时为 False。完成会话只读 resume 只发 `run_start/run_end`，不重复请求或保存，`persisted=False` 表示本次没有写入。

## 完整性与结束语义

- 正文分片、`message_end`、`tool_end` 都不代表落盘；UI 可流式追加正文，再用完整消息核对，不应再次打印整段正文。取消或模型异常时部分正文不进入完整历史。
- 工具请求通知中取消时，尚未追加未配对的 assistant；未开始的工具不执行。真正进入工具批次后取消或保存失败，继续依赖 pending 记录阻断不确定副作用的自动重放。`interrupted_tools=True` 表示未形成可确认保存的完整工具批次，不保证工具是否已产生副作用。
- 通过运行前校验且订阅者保持正常时，开始和结束通知配对。实际应用的工作区/锁/载入错误、核心参数错误及禁止恢复状态在运行前拒绝，不发送伪造的 `run_start`；异常仍由函数向调用方抛出。
- `run_end` 在应用释放会话锁之前发出；等待应用函数返回或抛出后，才表示外围锁作用域也已退出。回调不能把结束通知当成已经释放锁的信号。

## 工具更新与重试

`Tool.supports_updates` 默认 false；声明支持的工具由运行时注入 `on_update`，它不进入模型 Schema，额外工具参数仍被拦截。`tool_update` 与 `tool_start/tool_end` 使用相同工具 ID，data 含有界 `ToolResult` 快照和 elapsed；不是新增历史消息，也不是已持久化结果。普通执行仍先 begin_tools，最终保存顺序不变。批准路径在 choose_approval 已落盘后生成独立 run_id 及完整开始/工具/结束事件，结果保存成功后才发布完成；之后模型续跑另有 run_id。回调异常不授予执行权限，不中止保存；取消传播，未确认结果按未决工具处理。

`retry_wait` 包含 attempt、max_retries、delay、reason（错误类型，不含异常正文）；`retry_end` 包含 outcome/attempt。额外尝试不增加 step，每次尝试的指标独立。重试条件与退避见 [重试策略](retry.md)。

## 会话日志与恢复边界

- 会话日志是 UTF-8 JSONL。v2 日志的增量 checkpoint 包含 `base` 和 `state`。`base` 的两项依次是回放到此条之前的消息数、保留的动作签名前缀长度。`state.messages` 和 `state.recent_actions` 保存后缀，其余状态字段仅记录变化。完整消息、工具结果、累计步数和用量都可按顺序回放。新动作保存固定长度的 SHA-256 签名，无进展检测可继续比较旧的原文签名。
- 读取器识别 v1/v2 原有全量 `state` 记录。旧 v2 日志可直接追加增量 checkpoint，原有记录保留。历史查询、分叉、HTML 和 JSONL 导出沿用原始记录顺序及消息编号。含增量记录的 JSONL 需要支持该格式的 Li-Agent 读取或导入。
- chat 展开的工作区文件引用以用户消息正文保存。布尔标记 `workspace_files: true` 单独记录在首条任务的头记录、后续用户消息或分支编辑提交记录中，并随 JSONL 导出及导入保留。历史、HTML 和分支草稿只为带标记的快照取回原输入，普通用户正文中的同名标签照原样保留。模型请求携带冻结正文，内部标记留在本地。
- 同一次持会话锁的追加可复用已校验的状态和文件位置。文件变化或追加失败后，后续追加重新从磁盘回放。只有缺少末尾换行的尾行可以忽略并在下次追加时截掉。带换行的损坏记录会使读取失败。
- 工具执行前的 `pending` 刷盘后才能开始工具。只有与其匹配、工具结果齐全的有效 checkpoint 才能清除普通 `pending`。结果 checkpoint 缺失或只有残缺尾行时，恢复仍拒绝自动重放。审批结果遵循[审批契约](approval.md)。取消时等待在途磁盘操作结束再释放会话锁。

## Bash 快照数据

底层为管道合流；`ToolResult.meta` 含 `output`、`content`（同一尾部正文）、`truncation`、可选值 `full_output_path`，结束结果增加 `exit_code`/`timed_out`。短输出路径为 null。旧结果的 stdout/stderr 仍是历史数据，不改写。

truncation 字段对应 Pi 的 snake_case 映射：truncatedBy→truncated_by、totalLines/Bytes→total_lines/bytes、outputLines/Bytes→output_lines/bytes、lastLinePartial→last_line_partial、firstLineExceedsLimit→first_line_exceeds_limit、maxLines/Bytes→max_lines/bytes；content/truncated 同名。全局原始/解码字节、行数及末行字节由累积器跟踪，截断元数据的 total_bytes 为解码后 UTF-8 字节数。工具参数与输出契约见 [工具契约](tools.md)。

## 完整更新与审批绑定

Bash 用 dirty Event、100ms publisher 和 mutex 串行快照；末块静默仍发布，退出/失败/取消停止数据源和更新任务并完成增量解码、最终快照及日志关闭。观察器普通异常只记录类型，不影响命令/保存；取消仍传播。取消的最终 `tool_update.result.meta` 可有 `cancelled=true`、部分 output/日志路径；随后 `tool_end.result=None` 表示结果未确认，UI 不将它显示为成功。副作用未确认时仍留 pending，不自动重放。普通/批准后执行的序号、run_id、工具 ID 及落盘前后顺序保持。

模型正文同时给出退出码、耗时、可见行范围或部分末行及完整路径；meta 的 truncation 不被 UI 视觉行预览替代。Bash 折叠仅正文保留最近 5 个视觉行，警告/完整路径/耗时独立；`--no-stream` 从已保存的 Bash 结果显示最终结果和日志入口，NO_COLOR 无 ANSI。审批绑定与契约版本见 [审批契约](approval.md)。

## Skills 目录诊断

应用层在每次运行首次 `turn_start.data` 中附带 `skill_diagnostics` 字符串元组，包含类型、来源路径、原因及同名胜者路径；与既有 `rule_files` 一起由 run/resume/chat 消费。流式和 no-stream 均显示诊断，不增加主循环事件种类，也不向模型 API 发送内部字段。技能正文只通过 read 结果或一次显式展开的用户消息进入历史。扫描/读取失败不触发代码执行，未知技能及显式展开预算失败不发请求、不新增消息。契约细节见 [Skills 契约](skills.md)。
