# 项目架构

目标是用 Python 复刻 Pi Coding Agent 的终端产品。本文描述第二阶段接入 write、Bash 配置和项目规则后的代码结构；规划功能与验收目标见 [功能清单](../product/features.md)，交付顺序见 [产品路线](../product/roadmap.md)。

阶段过程见 [文档导航](../README.md#阶段历史)。

## 目录

```text
coding-agent/
├── pyproject.toml
├── README.md
├── .env.example
├── src/
│   ├── agent_ai/
│   │   ├── __init__.py
│   │   ├── openai_compatible.py
│   │   └── types.py
│   ├── agent_core/
│   │   ├── __init__.py
│   │   ├── events.py
│   │   ├── loop.py
│   │   ├── state.py
│   │   └── tools.py
│   └── coding_agent/
│       ├── __init__.py
│       ├── __main__.py
│       ├── config.py
│       ├── app.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── context.py
│       │   ├── prompt.py
│       │   ├── session.py
│       │   ├── safety.py
│       │   └── tools/
│       │       ├── __init__.py
│       │       ├── registry.py
│       │       ├── read.py
│       │       ├── edit.py
│       │       ├── write.py
│       │       ├── discovery.py
│       │       └── bash.py
│       └── cli/
│           ├── __init__.py
│           ├── main.py
│           └── render.py
├── tests/
│   ├── ai/
│   ├── agent_core/
│   ├── coding_agent/
│   └── evals/
├── evals/
│   ├── runner.py
│   ├── verify_aider.py
│   ├── tasks/
│   └── fixtures/
└── docs/
    ├── README.md
    ├── product/
    ├── design/
    ├── history/
    └── reports/
```

## 依赖边界

```text
coding_agent -> agent_core -> agent_ai
      └────────────────────> agent_ai
```

- `agent_ai`：模型通信与事件结构。`openai_compatible.stream_chat` 接收显式的 API key、地址和模型名，不读取 `.env`，不导入运行时或编程应用。`stream_chat(messages, tools, ...)` 的契约是返回可供 `async for` 消费的异步事件流。
- `agent_core`：主循环、可变状态、通用工具类型与注册表。主循环接收模型流函数、工具注册表和运行限制，不导入具体协议适配器、编程工具或终端库。
- `coding_agent`：读取环境配置并组装依赖。负责具体编程工具、工作区安全策略、上下文管理、会话存储和 CLI。

`coding_agent/core` 表示编程应用的核心能力；`agent_core` 表示通用 Agent 运行时。两个目录的使用范围不同。

三个源码包通过 setuptools 的 `src` 包发现机制一并安装，共用版本和依赖。`uv sync --extra dev` 安装项目与测试依赖；启动入口为 `python -m coding_agent` 或 `coding-agent`。旧的 `python -m agent` 入口已移除。

## 入口与数据流

当前已接通的调用链为：

```text
__main__ / coding-agent
    -> cli.main：解析 run / resume / chat / sessions / show
    -> config：读取应用配置
    -> app.run_task：绑定模型参数、输出上限、上下文策略和编程工具注册表
    -> agent_core.loop.run：恢复状态、准备发送视图、工具前写日志、稳定边界保存
```

`loop.run` 已实现消息组装、模型调用、顺序调度工具与结果回灌。每步代表一次模型请求尝试，消费完整响应并确认 done 后才执行工具。CLI 通过 `render.py` 的 `StreamRenderer` 消费通知，stdout 逐片显示正文，stderr 显示模型/会话、等待模型、工具开始、结果摘要、耗时和错误；最终展示累计步数及 token 汇总并抑制已显示的最终正文。正文关闭 Rich 标记解析、语法高亮和 emoji 替换，不展示 reasoning。`--no-stream` 使用原最终结果渲染，`--verbose-tools` 展示完整工具返回。渲染器不修改状态或驱动保存。

`AgentState` 是运行状态的唯一入口，保存消息、步数、token 用量、近期动作和停止原因。`Tool` 与 `ToolResult` 属于通用运行时；read、edit、write、bash 及默认工具集的组装属于编程应用。

`agent_core.events.RunEvent` 提供独立于存储的通知接口。主循环及三个应用入口接受 `on_event`，串行通知正文/reasoning 分片、完整 assistant、工具开始/结束、turn 与运行结束以及错误；载荷为独立副本，普通订阅异常只停用订阅者，取消继续传播。工具开始事件在执行前日志成功后发出，结束通知区分结果是否落盘；完整消息通知中取消不会保存未配对的工具请求。具体关联字段、回调和保存语义见 [运行事件](runtime-events.md)。模型流在退出消费时显式关闭，覆盖通知回调中的取消；CLI 已消费事件实时渲染，工具 stdout 更新尚未接入。

运行时的可选 `prepare_messages(messages, schemas)` 回调支持同步结果或 Awaitable，接收完整历史并返回本次发送视图，不覆盖 `AgentState.messages`。应用默认注入 `SummaryContext`，按完整 assistant 与本批全部 tool 结果分组，保留所有 system、初始任务和最新非 system 组，reasoning 随对应消息保留。超预算时对移除范围生成事实摘要，成功与失败范围分别缓存；失败时回退到 `compact()`。固定内容仍无法容纳时以 `context_overflow` 停止，不增加请求步数；取消向上传播。

摘要正文、覆盖边界和错误保存在 `AgentState`，已报告的成功或失败摘要用量通过可重复调用的 flush 并入总用量。摘要模型不接收工具，旧 reasoning 不作为摘要来源，摘要以标记为数据的 user 消息注入，不提升为 system 指令。

`loop.run` 接收可选 `initial_state`、`on_checkpoint` 和 `before_tools`，不导入会话存储实现。恢复从已保存步数 + 1 开始，预算终点为 `turn_start_step + max_steps`；旧单轮会话起点为 0，行为相同。恢复不重置起点；已完成状态不再请求模型，审批、无进展和不确定工具状态禁止自动恢复。消息准备完成后、工具批次完成后和稳定的停止边界调用 checkpoint；尚未配齐结果的工具历史不会覆盖完整快照。

`AgentState.next_turn(prompt)` 仅从 `done` 生成新轮副本，追加 user、清空停止标记及近期动作，将起点设为当前累计步数；历史、用量和摘要保留。应用 `submit_turn` 持锁加载并检查工作区，先保存该新轮，再复用 `_execute`。存储校验该转换，禁止中途改变起点；旧快照缺少起点字段时按 0 读取，其余字段仍须完整。重新打开完成会话追加与 `resume_task` 恢复分别定义，CLI 暂无追问入口。

应用默认创建会话，使用存储在头记录的绝对工作区续跑，并通过线程执行文件 IO；取消时等待在途写入结束后才释放锁。每次 checkpoint 先 flush 摘要元数据及新增已报告用量，恢复时重用保存的摘要与边界。

会话名称使用独立的 name 日志记录，修改时获取会话锁。`SessionStore.summaries` 按绝对工作区筛选，按文件修改时间排序，供离线 sessions 和 chat 的列表及最近会话选择复用。打开时仍使用已有的完整状态检查。

`SessionStore.fork` 持有源会话锁，验证完成状态后复制有效日志前缀，重写会话 ID 并记录来源 ID。完整新文件刷盘后通过同目录硬链接发布，目标冲突时失败。分支继承工作区、全部状态快照及用量，后续追问仍由 `submit_turn` 处理。

`SessionStore.history` 从完整状态快照定位已完成轮次，每轮选择最近的一份完成快照。`fork(turn=N)` 截取到该快照为止，继承该点的摘要和计数，记录来源轮次。历史中后续轮次的摘要和状态保留在源会话内。

`SessionStore.user_history` 按完整历史位置列出用户消息，`fork(message=N)` 截取到所选用户消息首次保存的记录，并追加 `fork_draft` 标记。所选原文是未执行的最后一条 user 消息；此前的工具批次完整保留，后续记录不复制。待编辑状态由日志回放派生，打开 chat 时取回原文，resume、compact、快照推进及工具执行均拒绝此状态。

`submit_turn` 对待编辑分支调用 `submit_draft`，追加 `fork_prompt` 记录，仅允许替换尚未执行的最后一条用户原文，随后复用 `_execute`。首次提问的任务绑定随此记录更新；此前快照仍按当时的任务校验。记录只改变这条原文，不改变历史前缀、摘要、步数、用量或本轮起点。普通追问和方向调整分别沿用所选保存点的新轮与原轮预算；不使用 `done` 伪造中间完成状态。现有 v2 JSONL 增加这两类记录，旧读取器会拒绝包含新记录的日志，其他日志格式保持原样。

显式 `fork(summary=True)` 在源锁内记录 `branch_summary_source`，包含源 ID、零起点半开消息范围和源消息前缀 SHA-256。`app.summarize_branch` 持有目标锁，仅在读取源时短暂获取源锁，核验冻结前缀后使用现有 summarize / stream_chat 请求。用户消息选择从原文开始，完成轮次选择从轮次末尾之后开始；源分支后续追加不扩大冻结范围。新分支先发布，失败、取消或来源不可用时仍可打开；`/branch-summary` 可重试尚未成功的请求。

`branch_summary` 日志记录正文或错误、来源、模型、已报告用量和用量是否已知。回放只在目标正常完成或待编辑状态接受记录，用量并入目标累计计数，不改变原历史、步骤与轮次预算；重复读取不重新计费，成功记录禁止再次生成。追加完整记录后刷盘报错时仍以回放结果为准。源会话不追加新记录。已保存摘要的导入、导出和重开不依赖源文件；重试尚未完成的摘要需要原来源可访问且指纹一致。

运行及手动压缩共用 SummaryContext，载入当前分支成功的摘要记录，在发送视图的固定初始 user 中附加带来源的历史数据，不提升为 system，也不改变原 user 消息。分支摘要与 compact 摘要分别保存；分支摘要为固定预算内容，源请求或发送视图无法容纳时明确报错，不偷偷截断来源。多次分叉保留目标日志前缀已有的摘要；未保留的源侧摘要会作为源数据参与新的摘要生成。完整工具请求/结果配对与现有恢复保护保持不变。

CLI 使用 `SessionStore.summaries` 中的来源元数据渲染会话分支树。树构建采用迭代遍历，每个 ID 展示一次，导入会话作为独立根节点。旧版分叉继承的导入标记按父子关系识别，当前分叉会清除该继承标记，来源关系仍由父会话 ID 表达。

`message_nodes` 从完整历史及快照列出所有消息。用户节点复用原文回填；非用户节点只有处于完整快照末尾且停止状态安全时才可选择。工具请求与批次中间结果仅供查看，不能截断分叉。`fork(node=N)` 复制所选日志前缀，记录 parent_node；完成回复沿用正常追问，中间安全节点追加 navigation 记录，保留计数和原轮预算并暂停为 steered。该记录只能在无未决工具的非用户安全边界出现，直到提交唯一一条新 user 才解除等待。resume、compact、直接推进快照或执行工具均拒绝自动越过这一等待状态。

应用 submit_turn 对 navigation 分支复用 steer 转换和单一主循环，事件、快照、锁及取消收尾不另建实现。导航分支可重开、导入导出及显式生成分叉摘要，现有 /open 切换已完成或待导航输入的会话。以独立日志分叉提供用户操作，不实现 Pi 的同文件 leaf 指针格式；不恢复文件系统。旧读取器会拒绝新 navigation 记录，旧日志保持可读。

应用 `_execute` 在主模型流外包一层请求记录：模型调用前刷盘 `request_info`，只保存请求步数、模型 ID、发送视图粗估输入量、输入预算、输出上限、轮次步数预算和发送消息数；不保存凭据、端点或正文。此记录不是事件订阅者，显示回调失败不能绕过它；写入失败时不会调用底层模型流。摘要请求仍复用原模型适配，不写为主循环请求。外层流关闭时继续关闭原流。

请求记录必须位于没有未决工具且非完成、非等待用户输入的边界，step 为最近快照 step+1。解析器回放白名单字段，不改变 AgentState、历史或累计计数。`diagnostics` 在会话锁内读取稳定日志，最后请求、未形成完整快照的请求和未决工具分开显示；旧日志字段不推断。CLI 统一渲染停止原因及建议、摘要范围和失败文本标记对应工具节点，当前配置仅在 chat 另行展示；已知凭据和 sk- 字符串显示时过滤，存储原文不修改。

运行时仅在真实 ToolResult 带 requires_approval 时，在持久化 tool 消息中加入 approval_required 标记；发送视图移除该内部标记。视图与原历史按位置对应，避免复制消息后用对象身份计算错误的自动摘要边界。

core/approval.py 从暂停快照提取唯一的 Bash 审批请求，校验 ASK 及参数，将完整状态、工作区和 Bash 路径绑定为标识。CLI/chat 的用户入口显式提交标识和决定，应用持目标会话锁重新核对后追加 approval_choice。批准记录刷盘后才调用原 Bash 执行器，内部 approved_command 参数不在模型 Schema 中；DENY 始终先拒绝。同批其他工具保持原来的跳过结果。

批准期间派生未决工具状态，普通快照无法清除。只有匹配的 approval_result 才追加审计 user、独立调用 ID 的 assistant 和完整 tool 结果，再复用 _execute 继续。拒绝追加用户拒绝决定后继续模型，取消只保留审计和暂停。工具执行不增加模型步数，继续沿用原轮起点及原请求记录的 max_steps。历史回放用记录中的原绑定会话/工作区核验，重绑导入不能变成新授权；脱敏改变绑定时拒绝导入。底层通用 resume 和不确定副作用保护不放宽。

`app.compact_session` 持锁加载原工作区，用 `SummaryContext.manual` 主动摘要新增历史。已有摘要参与增量生成，候选摘要与系统提示、工具及保留消息一起校验预算。成功或模型返回失败后保存摘要元数据和已报告用量。原始消息与主循环步数沿用原值。

`SessionStore.export` 在源会话锁内读取有效日志，通过 `core/export.py` 过滤凭据并生成 HTML 或 JSONL。HTML 对动态文本做转义，JSONL 保留日志结构。输出用已刷盘的临时文件经硬链接发布，已有目标会使操作失败。导出允许查看未决工具记录，并在 HTML 中突出显示未确认状态。

`SessionStore.import_session` 对有界读入的完整 JSONL 复用存储解析器，验证版本、消息配对和快照转换。分配新 ID 后过滤凭据并再次验证，随后原子发布到存储目录。来源 ID 作为元数据保存，工作区仅在用户显式指定时重绑，导入后的状态继续由已有恢复入口检查。

`MemorySessionStore` 使用内存中的同格式日志，复用存储解析器、转换校验、命名、历史和导出操作。会话互斥使用进程内锁，发布和修改时间查询由内存实现提供。应用入口继续使用相同的模型及工具循环。

主循环可在模型请求前和正常正文响应结束后检查方向调整信号。已请求的工具批次先完成并保存，再进入该检查；受保护的停止原因优先返回。安全暂停记为 steered，`AgentState.steer` 追加用户要求并保留本轮预算。存储以精确状态转换校验该追加。

CLI 的 `RunInput` 同时等待原生终端输入和当前执行任务，分别维护方向调整与后续消息队列。队列项在新用户消息保存后移除，取消发生在写入收尾时会核对实际快照。Ctrl+C 保留未消费队列与编辑草稿，后续消息仅在正常完成后提交。消息级历史的轮次编号以完成状态转换为准，方向调整属于原轮次。

`evals/runner.py` 已复用 `coding_agent.app.run_task`：复制初始工程、执行 Agent、独立验证，再保存结构化结果与汇总。公开题另由 `verify_aider.py` 加载原始测试并核对哈希，任务与初始工程位于 `evals/`，报告见 [Day 4 公开评测](../reports/day4-public-eval.md)。

## 当前完成范围

已实现配置读取、状态结构、重复动作检测、通用工具注册表、编程工具 Schema、应用组装、CLI 参数与结果展示，以及 read、edit、write、bash 的实际执行。

默认工具注册表为四个工具绑定工作区。read、edit、write 在访问文件前检查解析后的目标路径。write 自动创建父目录，与 edit 共用同目录临时文件和等待磁盘操作收尾的机制。bash 执行前检查命令规则，按 DENY、ASK、ALLOW 的优先级处理。ASK 返回 `requires_approval`，命令不会启动，人工审批交互尚未实现。

可选的 grep、find、ls 共用工作区路径检查和输出上限。grep 和 find 直接启动 ripgrep 进程，从管道按记录读取。ls 在磁盘线程中读取一层目录。

bash 直接启动选定的 Bash，命令作为 `-c` 参数传入。应用配置经工具注册表传递给执行器。stdout 和 stderr 分别按 UTF-8 优先、指定编码回退的规则解码，支持头尾截断、退出码回收，以及超时和取消时的进程树清理。工作区仅作为 Bash 的初始目录，命令仍可能访问工作区外的路径；当前检查不构成文件系统沙箱。Windows 进程清理已有测试，POSIX 分支尚未实测。

Chat Completions 兼容协议的流式适配已实现正文和 reasoning 分流、按 index 累积工具调用，以及请求用量和结束原因输出。完整工具调用在响应流读完后发出，适配器不执行工具。真实集成测试已验证文本与用量、鉴权失败、两个同名工具调用按 ID 回传结果，以及提前关闭、取消和主动关闭真实 HTTP 响应后的清理。中断响应不输出伪造的 done，实际 SDK 客户端和 HTTP 响应均被关闭。

最小 Agent 主循环已接通模型与实际工具执行，按调用 ID 回灌结果，并保留 reasoning。工具参数需为 JSON 对象且参数名必须在工具 Schema 中声明；工具错误回传模型，步数耗尽、重复动作、审批需求和模型异常都有明确的停止原因。真实集成测试已验证读取、修改和再次读取文件的闭环，以及步数上限、重复动作停止、工具错误回传、鉴权失败和 CLI 启动。补充验收覆盖审批后不执行同批后续工具并补齐结果配对、缺参、错误参数类型、未知工具及额外 workspace_root 参数拦截；取消继续向上传播。

Day 3 的预算、分组、截断、摘要、逐步保存与恢复已实现，CLI 提供 run、resume、chat、sessions、show。Day 4 已接通评测执行和固定公开子集；Day 5 第一小步增加应用层连续追问，实时展示已接入 run/resume，chat 已支持终端连续追问，人工审批交互尚未实现。非法 JSON、非对象参数、重复调用 ID、缺少或重复 done、特定分片顺序等模型异常情况尚无专项验收；主动断开真实 HTTP 响应的测试不等同于穷尽所有服务端断流方式。

## 会话与上下文的实现边界

预算、截断、摘要和持久化在 Day 3 分步接入；过程与历史验收见 [Day 3 开发记录](../history/day3.md)。

- `session.py` 已实现 v2 快照与执行前日志，校验状态类型、原始任务、工具配对、摘要边界和状态不倒退。完整的 pending 记录尚未被对应请求和结果快照结束时拒绝自动恢复。旧 v1 快照只保留读取兼容，不能作为新式工具执行日志使用。Windows 使用 msvcrt、POSIX 使用 flock 的非阻塞进程锁；本轮实测 Windows，POSIX 分支未在此环境实测。
- `prompt.py` 按工作区发现规则，读取文本并组装基础系统提示。`app.py` 在一轮首次准备模型请求时读取，流式终端通过 `turn_start` 显示路径。
- `context.py` 实现预算估算、完整消息组截断和增量摘要缓存。系统提示是主请求的固定内容，规则文本与历史共用预算，摘要覆盖范围仍按会话历史索引计算。
- `safety.py` 已在具体工具执行前接入路径和命令检查；人工审批交互后续由应用层接入。
- `app.py` 已绑定上下文、持久化回调与模型输出上限。默认 32000 是开发用的粗估阈值，不等于模型窗口大小，预算校准和 tokenizer 留待后期。`cli/chat.py` 使用 prompt_toolkit 实现多行编辑、输入历史与基础命令。新任务调用 `run_task`，后续追问调用 `submit_turn`，每轮复用 StreamRenderer。打开会话时检查锁、快照、完成状态及工作区，追问时由应用层再次检查；chat 不自动恢复未完成任务。运行时将 SIGINT 转给当前轮次，等待模型、工具和文件操作清理后再显示输入。工具中止可能留下 pending，阻止自动续跑。

## 新功能放在哪里

| 功能 | 所属目录 |
| --- | --- |
| 模型协议与流式解析 | `src/agent_ai/` |
| 通用调度、终止、状态逻辑 | `src/agent_core/` |
| grep、glob 等编程工具 | `src/coding_agent/core/tools/` |
| 编程上下文、安全、会话管理 | `src/coding_agent/core/` |
| 终端参数和展示 | `src/coding_agent/cli/` |
| 行为测试 | `tests/` 对应分层 |
| 评测任务和独立样例仓库 | `evals/tasks/`、`evals/fixtures/` |

按职责扩展现有模块，出现实际复杂度后再增加目录。终端继续使用现有库，暂不自建 TUI 框架或多包发布流程。

2026-11-10 当前接口：应用通过 `agent_ai.openai_compatible` 绑定模型请求，通用模块不提供默认地址/模型，也不读取配置。Config 必须显式提供 api_key、base_url、model；from_env 只读取 AGENT_API_KEY、AGENT_BASE_URL、AGENT_MODEL，三项均必填。旧模块和旧配置别名已删除，导出收集 AGENT_API_KEY 的环境/.env 来源脱敏。该整理不引入提供商注册表，不代表非兼容协议已接入。
