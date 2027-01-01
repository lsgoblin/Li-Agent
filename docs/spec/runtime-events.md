# 运行事件协议

本文定义 `agent_core.events.RunEvent` 的接口、关联字段、事件种类与结束语义，是运行时与 CLI、外部消费者之间的契约。具体终端展示见 [产品说明书](../product/manual.md)，模块结构见 [架构说明](../design/architecture.md)。

## 接口与职责

`RunEvent` 是运行时通知；`agent_ai.types.StreamEvent` 仍只描述单次模型响应。`agent_core.loop.run` 及应用的 `run_task / resume_task / submit_turn` 都接受可选 `on_event(event)`，支持同步返回或 Awaitable，按顺序等待通知完成。未提供回调时，原调用方式继续可用。

回调只消费通知，不能替代 `before_tools` 或 `on_checkpoint`。普通回调异常（包括其数据复制失败）只记录异常类型并停用本次运行的订阅者，不中止执行，不记录异常正文；停用后不再保证该订阅者收到结束通知。`CancelledError` 保持取消语义并传播。慢回调会延缓执行，应保持轻量，不在其中启动同一会话的新请求。

已授信的项目扩展也可通过 `register(registry).on_event(kind, callback)` 订阅同一 `RunEvent`。扩展 hook 按登记顺序运行，支持同步或 Awaitable；每个 hook 收到独立的 `RunEvent` 副本（含 `data` 深拷贝），修改不会影响外层消费者或其他 hook；单个 hook 失败只停用自身并记录异常类型，不影响运行、其他 hook 或事件消费者。扩展 hook 与 `on_event` 一样只消费通知，不写入会话日志，不支持重放。

事件对象的头字段不可赋值；`data` 是脱离状态的深拷贝，允许调用方修改，但不会改变真实消息或工具结果。事件在运行时以通知发布，不写入会话日志，也不支持重放。CLI 可以将通知输出为 JSONL。消息和工具结果可能含工作区内容。

## JSONL 输出

`run --json` 和 `resume --json` 把通知作为单行 UTF-8 JSON 对象即时写入并刷新 stdout。每行包含 `version: 1` 和下文的六个运行事件字段。工具的 `ToolResult` 转换为带 `ok`、`content`、`meta` 的 JSON 对象，中断时仍为 `null`。分片中的换行采用 JSON 转义。

stdout 只包含事件行。命令错误和非协议诊断走 stderr。输入、配置、恢复等运行前失败返回 2，不生成事件。已开始的运行沿用原退出码，完成为 0，未完成为 1，CLI 错误为 2，Ctrl+C 为 130。完成会话的只读恢复遵循下文的两事件规则，没有历史重放。事件输出失败后运行时仍按原语义收尾及保存，CLI 报告不完整并返回 2。

载荷中出现的完整已知 API key（进程环境、启动目录 `.env` 及发送端有效配置中的值）和 `sk-` 形式凭据按事件遮蔽。事件的固定 `stop_reason` 与固定重试结果保留协议原值。端点提供的自由格式结束原因在投递给运行时以前已过滤已知凭据，因此本地状态、请求指标和终端摘要共享脱敏值。事件仍可能包含项目文件内容、路径和工具输出，也不提供跨分片的凭据识别。按本地会话记录的范围保管 JSONL。

## 本地持久 RPC（stdin/stdout）

`rpc` 子命令在 stdin/stdout 上提供单连接的本地持久协议，复用同一套 `RunEvent` 事件、`version: 1` 载荷与脱敏规则，不复制 Agent 循环。协议是一行一个 UTF-8 JSON 对象，只用 LF 分隔；读取时接受并去掉行尾 `\r`。stdout 只写协议记录，诊断仍走 stderr。

请求是带可选 `id` 的 JSON 对象，`type` 指定命令：

| `type` | 字段 | 作用 |
| --- | --- | --- |
| `submit` | `message`（非空字符串） | 提交任务；首个提交创建会话，后续提交在同一连接内续接该会话 |
| `new` | `message`（非空字符串） | 在空闲时启动一个独立的新会话/新任务（新 `session_id` 与新 `run_id`）；旧会话仅作历史保留 |
| `stop` | 无 | 取消当前运行，返回是否停止及结束原因 |
| `status` | 无 | 查询忙碌状态、会话、最近运行与用量 |
| `subscribe` / `unsubscribe` | 无 | 打开或关闭运行事件推送，默认开启 |
| `shutdown` | 无 | 停止当前运行并结束服务，返回后进程正常退出 |

响应形如 `{"type":"response","command":<命令>,"success":true|false,"id":<回显>,"data"|"error":...}`；`id` 仅在请求带 `id` 时回显，用于关联请求与响应。事件形如 `{"type":"event", ...RunEvent 六字段}`，即上文 JSONL 记录再加 `type:"event"` 判别字段。事件可与响应交错，客户端按 `type` 区分、按 `id` 关联响应、按 `run_id`/`sequence` 关联同一运行的事件。

一条连接同时最多一个活动运行。运行中再次 `submit` 或 `new` 返回 `success:false` 且 `data.busy:true`，不新建运行、不产生重叠运行。`submit`/`new` 在运行通过运行前校验（发出 `run_start`）后返回成功，事件随后异步推送；运行前校验失败（工作区/锁/载入错误等）返回 `success:false` 与错误正文，不发送伪造事件。`stop` 取消运行，`run_end.stop_reason` 为 `cancelled`，会话锁随既有 `claim` 作用域释放。

### 停止后启动独立新任务：`new`

`submit` 保持既有续接语义：它续接同一会话的下一轮，并且**不绕过**应用层守卫——被取消（`cancelled`）或存在未决工具等未完成状态时，普通 `submit` 会被既有守卫拒绝（`success:false`），既不会自动重放旧轮，也不会放宽守卫。若要在同一连接上开始一个与旧会话无关的新任务，使用显式的 `new`：

- 仅在空闲（无活动运行）时接受；忙碌时返回 `data.busy:true`，不抢占、不重叠。
- 通过应用入口 `run_task` 创建**全新会话**：返回新的 `session_id` 与新 `run_id`，与旧会话无消息继承关系。
- 旧会话保持原样（不删除、不改写），仍可经既有 `status`/会话存储机制查询与持久化；`status` 的 `previous_session_id` 给出被替换的旧会话引用。
- 不自动重放被取消或待决的旧轮；新任务只执行本次 `message`。

`submit` 与 `new` 之外没有隐式会话切换入口，避免绕过守卫或自动重放。

`unsubscribe` 后不再推送事件，但运行仍按原语义执行并保存，之后可 `subscribe` 恢复。

### 输出断开与退出码

stdout 断开（消费端关闭读端）是可观察的写失败：服务端在第一次写失败时记录并唤醒读取循环，不再阻塞于等待输入，取消当前运行并按既有机制收尾、保存会话，进程以约定退出码 **2** 稳定结束。写失败后复用 06 的断管处理（把已断开的 stdout 指向空设备），并以约定码直接退出，避免解释器收尾时的 stdout 刷新把退出码覆盖为 120，也不残留阻塞在 stdin 的读取线程。该行为覆盖「stdin 仍开、运行中、以及运行中 stdout+stdin 同时关闭」等消费端消失场景。

读取到 EOF（仅关闭 stdin、期间未观察到写失败）时停止当前运行并正常退出（退出码 **0**）。边界：若只关闭 stdout 且此后既无写操作也无输入（无可观察的写失败、也无 EOF），服务端不主动探测/轮询，需等到下一次写失败或收到 EOF 才结束——这是刻意的被动语义。非法行（非 JSON、非对象、非法 UTF-8、缺少 `type`、未知命令）返回 `success:false` 的错误响应，连接继续可用。

RPC 与 `run/resume --json` 共享事件载荷、`version: 1`、脱敏和 `data` 结构。RPC 失败响应的未知命令回显和错误正文应用同一凭据过滤，请求 `id` 按协议原样回显。审批与项目资源信任沿用既有入口，不在 RPC 内新增授权面。

## 回环 TCP RPC

`rpc --listen PORT` 在 IPv4 回环地址 `127.0.0.1` 启动 TCP 监听。端口 `0` 由系统分配，实际地址写入 stderr。启动进程必须显式提供 `AGENT_RPC_TOKEN`，长度为 32–128 个 URL 安全字符（字母、数字、下划线或连字符）。TCP 使用明文，仅供同机、受信任的客户端和服务进程使用。

连接后 5 秒内发送首行 `{"type":"auth","token":"<AGENT_RPC_TOKEN>"}`，再等待 `{"type":"response","command":"auth","success":true}`。鉴权帧不使用请求 ID，凭据不进入运行请求。错误或缺少凭据返回通用失败并关闭连接，鉴权超时直接关闭。通过鉴权后使用 [本地持久 RPC](#本地持久-rpcstdinstdout) 的消息、响应关联与事件顺序。

每条连接有独立的会话绑定、活动运行和订阅状态，首次提交创建自己的会话。相同令牌允许多个受信任的客户端使用服务端配置的同一工作区和会话存储，因此连接状态的隔离不提供文件访问隔离。`stop` 只取消本连接的运行，`shutdown` 只结束本连接。EOF、连接错误或输出缓冲超限时，服务按既有取消、保存和会话锁语义收尾。进程收到 Ctrl+C 时停止监听并收尾活动连接。

客户端 EOF、连接断开或监听关闭可以取消尚在运行前校验的提交。断开后停止处理该连接的请求并等待应用清理。尚未发出 `run_start` 的运行不补发事件或提交响应。

监听最多处理 32 条并发连接，含鉴权中的连接。TCP 请求必须以 LF 结束，每帧最多 1 MiB（含 LF），读到超长或未完整结束的帧时关闭该连接。单个连接的待发送缓冲与下一条记录合计超过 4 MiB 时关闭该连接。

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
| `turn_start` | `message_index`、`answer_only`（是否为禁用工具的补答）；准备上下文及请求前 checkpoint 完成，累计步数增加后、请求模型前 |
| `text_delta` / `reasoning_delta` | `text`、`message_index`；在模型响应完成前逐片通知，两者分开 |
| `message_end` | `message`、`message_index`；完整响应通过协议校验后、追加到内存历史前；只通知 assistant 消息 |
| `tool_start` | `tool_call_id`、`tool_name`、原始 JSON 字符串 `arguments`、`skipped`；应用执行前日志成功后、参数校验与工具调用前 |
| `tool_end` | 相同调用 ID 与工具名、`result: ToolResult`、`skipped`、`elapsed`（秒）。工具已有结果，批次未必已形成内存历史或落盘。中断时为 `result=None, interrupted=True`，不伪造工具结果 |
| `tool_update` | 支持更新的工具在 `tool_start` 与 `tool_end` 之间的有界快照，见下文 |
| `retry_wait` / `retry_end` | 重试等待与结束，见下文 |
| `turn_end` | `stop_reason`、`persisted`；工具批次保存后，或终止时在最终保存尝试后 |
| `error` | `stop_reason`；模型/协议/上下文错误、运行异常、保存失败或取消。不包含异常正文；正常审批与预算停止由结束原因表达，单个工具错误由 `tool_end.result` 表达 |
| `run_end` | `stop_reason`、`finished`、`persisted`、累计 `tokens_in/out`、`interrupted_tools`；最终保存尝试和模型流关闭后，作为最后通知 |

主模型以 `stop` 结束但正文为空或仅含空白时，不发出 `message_end`。步数允许时，保存本步并发出 `turn_end`，随后以相同的 `message_index` 请求一次补答。补答不执行工具。无剩余步数、补答仍为空或补答请求工具时，以 `model_empty_answer` 发出 `error` 和未完成的 `run_end`。请求异常保留原错误原因。

`skipped=True` 的工具开始/结束通知表示该调用因前面已停止而未执行。参数不合法或未知工具也会产生失败的 `tool_end`。`elapsed` 是从开始通知到工具返回或中断的耗时，可包含开始回调及调度时间。

Chat 的 `delegate_task` 在主会话发出工具事件。结果元数据使用 `child_session_id` 和 `delegation_status`，状态为 `running`、`waiting_approval`、`done`、`failed`、`timed_out` 或 `cancelled`。状态为 `timed_out` 时同时设置 `timed_out=true`。停止主任务时，清理完成后以 `tool_update` 报告 `cancelled`，随后按通用中断约定发出 `tool_end`，并保留未确认批次的保护。单独停止子任务时，父级收到带 `cancelled` 结果的 `tool_end` 并继续原循环。子会话确定后，委派进度及结果的元数据用 `delegation_turn` 区分同一子会话的不同轮次，从 1 开始。已绑定角色或模型的子任务同时报告 `role`、`model`、`model_source` 和 `reasoning_effort`。手动新建和追问通过委派工具的进度回调及返回值展示结果，不生成父模型流。关联字段、结构化结果及交付判定见[委派日志](tools.md#委派日志和补交)。

应用在主请求的 `turn_start.data.request` 附加步数、模型、输入估算、预算和分类等请求诊断，在 `message_end` 与 `turn_end` 附加 `request_usage`。后者为接口用量字段或 `null`。全屏侧栏按请求更新两份数据，摘要请求的用量独立。核心循环直接调用时不附加这些应用字段。

主请求事件和 JSONL 的 `request_info.context_trace` 为可选诊断字段。旧日志缺失时显示未知。仅在形成主请求时记录，主请求组装前的溢出和取消依赖停止原因及已有指标。诊断字段不进入模型输入。

- `before/after` 是本次裁剪前后、扩展变换前的消息数，含系统提示及已插入的摘要。最终消息数用 `message_count`。`kept/removed` 是原始历史组的闭区间列表，从 1 起算，工具调用和配对结果算一组。移除包括已被历史摘要覆盖的原文。系统提示与合成摘要不占历史组号。
- `trigger` 为 none 或 input_budget。`estimate/source` 记录裁剪前估算及来源，`input_estimate` 与 `sent_source` 对应发送视图。local 为通用字节估算，calibrated 为按型号校准的本地估算，prefix_usage 为前缀实测加当前模型的增量估算。tokenizer 为官方模板离线分词，prefix_tokenizer 为前缀实测加本地分词增量。快照以校验值绑定模型、端点和推理档位，不另存端点。`recovered` 表示使用恢复缩减视图。
- `covered_before/covered_after/target` 按原始消息计数，与 summary_until 同口径。`summary_input` 为最后选取批次的摘要输入估算，无估算或目标时相应字段为 null。`summary` 区分 disabled、not_needed、no_room、already_attempted、prepare_error、local_overflow、stream_error、response_error、candidate_overflow 和 applied。
- 每次请求的 `request_metrics.stream` 可记录 SDK 已解析分片数 `chunks`、相对请求开始的首末片秒数 `first/last`、最近内容阶段 `phase` 和至多六层异常类型 `errors`。无片时阶段为 before，时间为空。text、reasoning、tool 表示内容类别，other 表示仅见其他片。工具参数即使尚未拼完也阻止自动重试。时间包含客户端消费间隔。断流前已报告的用量可见于独立指标，零值保留，缺失为 null。旧记录可无 stream。
- 按日志顺序关联主请求和对应的 request_metrics。独立指标以 after_step 标明当时已保存的步数。每次重试独立展示，回放不向快照累加用量。审批后工具结果只认 approval_result 日志。检查种类与退出码来自已配对的 Bash 调用和结果，诊断不另存命令、输出、摘要正文或图像。

请求诊断的 `max_steps` 默认为 `null`，显式设定上限时为正整数。同一字段保存在会话 JSONL 的 `request_info` 中，用于诊断历史请求。旧会话的整数记录可直接回放，恢复的步数上限由本次调用决定。旧版读取器需要升级才能读取含 `null` 的记录。

`request.budget_sources` 与 JSONL `request_info.budget_sources` 记录 `context_token_budget`、`max_output_tokens` 和 `context_safety_margin` 的生效来源。每项是脱敏的来源标签，旧记录可以缺少此字段。请求省略 `max_tokens` 时记录 `max_output_tokens: null`，会话预算另存 `output_token_reserve` 及其来源。模型返回 `length` 时保存请求诊断和完整进度，部分正文和工具调用不会进入消息历史。接续以同一份完整历史发出新请求，实际请求步数继续累计。

成功的 `edit` 在 `tool_end.result.meta.edit_diff` 携带本次写入差异，字段见[工具契约](tools.md#write--edit)。变更行和上下文均可能包含工作区代码，随运行事件按既有规则输出和脱敏。

`persisted=True` 表示本次结束边界的 checkpoint 已成功返回。应用装配的 checkpoint 返回后，已落盘日志可回放出该边界的完整状态。直接调用核心且未提供 checkpoint 时为 False。完成会话只读 resume 只发 `run_start/run_end`，不重复请求或保存，`persisted=False` 表示本次没有写入。

## 完整性与结束语义

- 正文分片、`message_end`、`tool_end` 都不代表落盘；UI 可流式追加正文，再用完整消息核对，不应再次打印整段正文。取消或模型异常时部分正文不进入完整历史。
- 工具请求通知中取消时，尚未追加未配对的 assistant；未开始的工具不执行。真正进入工具批次后取消或保存失败，继续依赖 pending 记录阻断不确定副作用的自动重放。`interrupted_tools=True` 表示未形成可确认保存的完整工具批次，不保证工具是否已产生副作用。
- 通过运行前校验且订阅者保持正常时，开始和结束通知配对。实际应用的工作区/锁/载入错误、核心参数错误及禁止恢复状态在运行前拒绝，不发送伪造的 `run_start`；异常仍由函数向调用方抛出。
- `run_end` 在应用释放会话锁之前发出；等待应用函数返回或抛出后，才表示外围锁作用域也已退出。回调不能把结束通知当成已经释放锁的信号。

## 工具更新与重试

`Tool.parallel_safe` 默认为 false。只有无需审批、无副作用且无共享可变状态的工具可以显式声明。默认注册表启用 `read` 和 `ls`（后者需启用发现工具）。运行时只并发相邻的可并行调用，每组最多四个。其他调用逐个完成后才进入下一组，包括未知工具、写入、Bash 和声明支持更新的工具。工具 Schema 与参数校验沿用原契约。

无进展检测按实际调用顺序计数。成功签名包含工具名和按键排序的参数，失败签名另含工具提供的稳定错误标识（缺省用错误正文）。连续相同签名达到配置阈值时停止。对包含多个调用且全部失败的响应，若连续达到同一阈值的各批调用数量、顺序及签名完全一致，也会在批次结束时停止。单批不同参数的相同报错不会合并计数。审批和跳过的调用不计入。旧版仅含错误内容的签名保留在历史中，不与新格式失败签名合并。

单调用轮次还可按稳定错误比较。工具通过 `compare_across_arguments` 标记可比错误，运行时将当前 `error_signature` 与各轮工具名、原参数组合，逐一核对已有动作摘要。连续 `no_progress_limit + 2` 轮匹配则触发 `no_progress`。Bash 仅对非零退出、非超时、完整且非空的输出开启此判断。不同参数但相同输出仍可能来自有效探索。

同组的 `tool_start` 按请求顺序发出，`tool_end` 按完成顺序发出，消费者以 `tool_call_id` 配对。工具消息与无进展签名按原请求顺序写入。普通工具失败生成结构化结果并参与同一顺序；无进展停止在组尾生效，已启动的只读调用保留其真实结果，后续调用标记跳过。审批工具独占执行，未获审批时后续调用仍标记跳过。

开始任何调用前先保存整批 `pending`。取消后先等待已启动任务收尾，已发出开始但尚无结束通知的调用补发中断事件。批次完成后才写完整结果快照；执行中取消或批次保存失败会保留未确认状态，以磁盘回放结果决定能否继续，禁止自动重放 pending。

`Tool.supports_updates` 默认 false；声明支持的工具由运行时注入 `on_update`，它不进入模型 Schema，额外工具参数仍被拦截。`tool_update` 与 `tool_start/tool_end` 使用相同工具 ID，data 含有界 `ToolResult` 快照和 elapsed；不是新增历史消息，也不是已持久化结果。普通执行仍先 begin_tools，最终保存顺序不变。批准路径在 choose_approval 已落盘后生成独立 run_id 及完整开始/工具/结束事件，结果保存成功后才发布完成；之后模型续跑另有 run_id。回调异常不授予执行权限，不中止保存；取消传播，未确认结果按未决工具处理。

`retry_wait` 包含 attempt、max_retries、delay、reason（错误类型，不含异常正文）；`retry_end` 包含 outcome/attempt。额外尝试不增加 step，每次尝试的指标独立。重试条件与退避见 [重试策略](retry.md)。

## 会话日志与恢复边界

[磁盘会话](../../src/coding_agent/host/session/store.py)与[内存会话](../../src/coding_agent/plugins/session/memory/store.py)共用[日志编解码和回放规则](../../src/coding_agent/host/session/session_log.py)。新建前先校验头记录及初始模型选择。只读回放无需加载或激活项目插件。恢复执行还要核对当前工作区、权限和会话绑定。

- 会话日志是 UTF-8 JSONL。v2 日志的增量 checkpoint 包含 `base` 和 `state`。`base` 的两项依次是回放到此条之前的消息数、保留的动作签名前缀长度。`state.messages` 和 `state.recent_actions` 保存后缀，其余状态字段仅记录变化。完整消息、工具结果、累计步数和用量都可按顺序回放。新动作保存固定长度的 SHA-256 签名，无进展检测可继续比较旧的原文签名。
- 读取器识别 v1/v2 原有全量 `state` 记录。旧 v2 日志可直接追加增量 checkpoint，原有记录保留。历史查询、分叉、HTML 和 JSONL 导出沿用原始记录顺序及消息编号。含增量记录的 JSONL 需要支持该格式的 Li-Agent 读取或导入。
- chat 展开的工作区文件引用以用户消息正文保存。布尔标记 `workspace_files: true` 单独记录在首条任务的头记录、后续用户消息或分支编辑提交记录中，并随 JSONL 导出及导入保留。历史、HTML 和分支草稿只为带标记的快照取回原输入，普通用户正文中的同名标签照原样保留。模型请求携带冻结正文，内部标记留在本地。
- 图片以用户消息、`read_image` 或 [browser 的 screenshot](web.md#browser) 工具结果的 `images` 侧车字段保存，每项含名称、MIME、字节数、SHA-256 与 base64 数据，`content` 保持字符串。首条任务的头记录与后续用户消息都可带该字段，随 JSONL 导出及导入保留。读取旧会话时缺少该字段按纯文本处理。仅在模型请求组装阶段把图片转换为多模态内容，本地会话与导出仍保留侧车结构。
- 图片工具结果只允许一张附件，恢复时核对调用归属、字节数、类型和摘要。工具结束事件不携带图片。请求按原顺序保留整批文本工具结果和调用 ID，随后为每张图追加标注来源和调用 ID 的 user 多模态消息。该消息只存在于请求中，不形成用户输入或新的授权。
- 同一次持会话锁的追加可复用已校验的状态和文件位置。文件变化或追加失败后，后续追加重新从磁盘回放。只有缺少末尾换行的尾行可以忽略并在下次追加时截掉。带换行的损坏记录会使读取失败。
- 工具执行前先提交 `pending`，持久会话还须完成刷盘。只有与其匹配、工具结果齐全的有效 checkpoint 才能清除普通 `pending`。结果 checkpoint 缺失或只有残缺尾行时，恢复仍拒绝自动重放。审批结果遵循[审批契约](approval.md)。取消时等待在途磁盘操作结束再释放会话锁。

### 会话状态与安全记录

持锁期间，宿主把会话存储位置和会话 ID 绑定到当前执行上下文。插件访问会话状态时仍须通过授权检查。嵌套持锁结束后恢复外层绑定，已退出的内层绑定对继承它的异步任务同样失效。临时会话的日志、会话级插件状态和安全记录保留在该内存存储实例内。

父子会话用同一份[安全记录](../../src/coding_agent/host/security.py)预留模型、工具和并发额度。存储通过 `security_transaction` 串行读取、更新和提交，策略在更新前后检查字段与计数。更新失败不提交部分结果。读取返回独立副本。磁盘后端还在同一文件锁内核验已有记录和可选的认证标记，再原子替换文件。见[存储一致性测试](../../tests/coding_agent/test_session_storage.py)。

### 会话保留期与归档

- 保留期按日志文件最后修改时间计算，每天为 86,400 秒。一次批处理固定一个截止时间，仅处理严格早于截止时间的会话。默认范围为指定会话存储目录，`--workspace` 按日志中保存的绝对工作区路径筛选，缺失工作区的旧会话仍可通过全目录范围处理。
- 只处理可完整回放且正常完成的 v1/v2 日志。待审批、未决工具、待恢复、分支草稿、待继续的历史节点、损坏及带残缺尾行的文件保持原位。维护要求普通的归档目录及独立的普通日志和锁文件，拒绝会话路径逃逸、链接和 Windows 重解析点。
- `prune` 默认将日志移动到存储目录内的 `archive/`，`restore` 将日志移回原位置。两种移动保留 ID、日志字节和修改时间。归档只进入 `sessions --archived` 的发现范围，恢复后可通过常规命令打开。`prune --purge` 只永久删除归档日志，按原最后修改时间判断，不使用归档日期，不删除锁、外部工具日志或其他产物。
- 预览只读，`--limit` 限制本次候选数，按修改时间从早到晚，同时间按 ID 排序。执行逐会话获取与运行共用的锁，复核文件版本、年龄、状态和同 ID 冲突。批量归档、恢复移动和清理分别以单个文件为单位，同一存储内的移动使用一次文件替换操作。批量中每项独立成功、跳过或失败，可重新运行处理剩余会话；预览不预留锁，也不保证实际执行时的候选仍可处理。
- 永久清理需要按句柄删除。Windows 上使用拒绝共享写入和删除访问的句柄，以文件标识核对归档对象，在同一打开句柄上回放并确认日志状态，最后用该句柄标记删除。待删除句柄关闭后由系统完成删除。文件身份不一致、文件消失、句柄被占用或平台缺少此能力时，清理跳过该项并保留文件。

## Bash 快照数据

底层为管道合流；`ToolResult.meta` 含 `output`、`content`（同一尾部正文）、`truncation`、可选值 `full_output_path`，结束结果增加 `exit_code`/`timed_out`。短输出路径为 null。旧结果的 stdout/stderr 仍是历史数据，不改写。

truncation 字段对应 Pi 的 snake_case 映射：truncatedBy→truncated_by、totalLines/Bytes→total_lines/bytes、outputLines/Bytes→output_lines/bytes、lastLinePartial→last_line_partial、firstLineExceedsLimit→first_line_exceeds_limit、maxLines/Bytes→max_lines/bytes；content/truncated 同名。全局原始/解码字节、行数及末行字节由累积器跟踪，截断元数据的 total_bytes 为解码后 UTF-8 字节数。工具参数与输出契约见 [工具契约](tools.md)。

## 完整更新与审批绑定

Bash 用 dirty Event、100ms publisher 和 mutex 串行快照；末块静默仍发布，退出/失败/取消停止数据源和更新任务并完成增量解码、最终快照及日志关闭。观察器普通异常只记录类型，不影响命令/保存；取消仍传播。取消的最终 `tool_update.result.meta` 可有 `cancelled=true`、部分 output/日志路径；随后 `tool_end.result=None` 表示结果未确认，UI 不将它显示为成功。副作用未确认时仍留 pending，不自动重放。普通/批准后执行的序号、run_id、工具 ID 及落盘前后顺序保持。

模型正文同时给出退出码、耗时、可见行范围或部分末行及完整路径；meta 的 truncation 不被 UI 视觉行预览替代。Bash 折叠仅正文保留最近 5 个视觉行，警告/完整路径/耗时独立；`--no-stream` 从已保存的 Bash 结果显示最终结果和日志入口，NO_COLOR 无 ANSI。审批绑定与契约版本见 [审批契约](approval.md)。

## Skills 目录诊断

应用层在每次运行首次 `turn_start.data` 中附带 `skill_diagnostics` 字符串元组，包含类型、来源路径、原因及同名胜者路径；与既有 `rule_files` 一起由 run/resume/chat 消费。流式和 no-stream 均显示诊断，不增加主循环事件种类，也不向模型 API 发送内部字段。技能正文只通过 read 结果或一次显式展开的用户消息进入历史。扫描/读取失败不触发代码执行，未知技能及显式展开预算失败不发请求、不新增消息。契约细节见 [Skills 契约](skills.md)。
