# 项目架构

Li-Agent 是用 Python 实现的终端编程 Agent，采用模块化单体架构，通过插件组合可选能力。模型适配、通用运行时和编程应用一起发布。功能与验收目标见[功能清单](../product/features.md)，交付顺序见[路线图](../product/roadmap.md)。

服务选择见[启动组合与服务接口](../spec/harness-services.md)和[决策 D37](decisions.md#d37)。阶段过程见[文档导航](../README.md#3-阶段历史)。

## 目录

下图列出主要模块与入口。

```text
Li-Agent/
├── pyproject.toml
├── README.md
├── .env.example
├── src/
│   ├── agent_ai/
│   │   ├── __init__.py
│   │   ├── catalog.py          # 模型目录与推理档位探测
│   │   ├── native.py           # Anthropic 与 Gemini
│   │   ├── responses.py        # OpenAI Responses
│   │   ├── openai_compatible.py
│   │   ├── tokenization.py
│   │   ├── retry.py
│   │   └── types.py
│   ├── agent_core/
│   │   ├── __init__.py
│   │   ├── events.py
│   │   ├── loop.py
│   │   ├── state.py
│   │   └── tools.py
│   └── coding_agent/
│       ├── __main__.py        # 控制台与模块入口
│       ├── sdk.py             # 进程内会话句柄
│       ├── host/              # 选择、权限、会话和执行
│       │   ├── main.py、entry.py、console/  # 命令路由与受控输出
│       │   ├── runtime.py、approvals.py、session/  # 持锁操作与回放
│       │   ├── builder.py、lifecycle.py、capabilities.py  # 轮次资源
│       │   ├── requests.py、runner.py、logged_tools.py   # 发送与工具执行
│       │   └── shell/         # 进程启动、受限执行、取消与清理
│       ├── plugin_runtime/    # 安装来源、协议、清单、依赖和注册
│       ├── plugins/           # catalog.toml 列出的服务与业务插件
│       │   ├── entry/         # 普通终端、全屏和 RPC
│       │   ├── model/、loop/、tools/、context/、session/
│       │   └── …              # 文件、搜索、知识库、子任务等
│       ├── bundles/           # 插件集合
│       └── profiles/          # 启动组合
├── tests/
│   ├── ai/
│   ├── agent_core/
│   ├── architecture/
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
    ├── spec/
    ├── design/
    ├── history/
    ├── reports/
    └── tasks/
```

## 依赖边界

```text
coding_agent -> agent_core -> agent_ai
      └────────────────────> agent_ai
```

- `agent_ai`：模型通信、事件结构与可选离线文本分词。`tokenization.FlashCounter` 负责模板、词表校验和片段缓存，计数不可用时由应用层 `CompactPolicy` 选择估算方式。`openai_compatible.stream_chat` 接收显式的 API key、地址和模型名，不读取 `.env`，不导入运行时或编程应用。`stream_chat(messages, tools, ...)` 的契约是返回可供 `async for` 消费的异步事件流。
- `agent_core`：主循环、可变状态、通用工具类型与注册表。主循环接收模型流函数、工具注册表和运行限制，不导入具体协议适配器、编程工具或终端库。
- `coding_agent`：读取环境配置并组装依赖。负责具体编程工具、工作区安全策略、上下文管理、会话存储和 CLI。

应用层的 [host](../../src/coding_agent/host/) 持有选择和执行权限。[plugin_runtime](../../src/coding_agent/plugin_runtime/) 只处理插件和服务协议、发现、依赖、注册、撤销及来源检查。两者都不直接导入具体插件。插件通过清单声明所需能力，由宿主按当前组合核准。实际使用前重新检查权限、绑定和来源。

根目录使用隐式命名空间包，子包保留初始化文件。安装、升级和回退后，在目标解释器运行 `python scripts/check_installation.py`，确认只有一个应用来源。旧普通包优先时 Python 可能根本不会运行新版入口。接口迁移见 [SDK](../spec/sdk.md)。

三个源码包通过 setuptools 的 `src` 包发现机制一并安装，共用版本和依赖。`uv sync --extra dev` 安装项目与测试依赖，启动入口为 `python -m coding_agent` 或 `li-agent`。

### 宿主模块的职责

以下路径相对 `src/coding_agent/host/`。宿主保存决定权限和会话一致性的状态。插件代码只在相应功能可用时加载。

| 决定 | 实现位置 | 边界 |
| --- | --- | --- |
| 启动与选择 | `config`、`settings`、`profiles`、`presets`、`services`、`entry`、`main`、`setup`、`completion`、`version` | 可信配置、凭据和操作选择。终端交互在 `plugins/entry`，共享展示与脱敏在 `console` |
| 发现后的授权 | `catalog`、`compatibility`、`policy`、`permissions`、`trust`、`extension_access`、`extensions`、`packages`、`storage`、`events`、`contributions` | 固定历史身份，核验工作区与项目授权。框架注册时只接受已核定的能力 |
| 命令与资源 | `commands`、`command_index`、`terminal_commands`、`skill_settings`、`skills`、`templates`、`ui_settings` | 检查可见性、保留名、资源读取授权和本地输入。技能、模板与功能命令的具体处理由对应插件提供 |
| 轮次与发送 | `builder`、`lifecycle`、`capabilities`、`binding`、`runner`、`requests`、`environment`、`prompt`、`project_rules`、`view`、`images`、`metrics`、`budgets`、`convergence` | 绑定与回收、最后一次发送前核对、计量和暂停。协议与上下文策略随服务包发布 |
| 会话与委派 | `runtime`、`session/`、`approvals`、`preset_binding`、`security`、`children`、`groups`、`delegation`、`subagent_roles` | 在锁内核对父子身份、执行前日志、权限上限、预算和交付证据。委派调度和业务规则由 `plugins/subagent` 与 `plugins/agents` 提供 |
| 执行与清理 | `tools`、`tool_registry`、`logged_tools`、`safety`、`workspace`、`file_access`、`file_references`、`disk`、`shell/`、`shell_shortcuts`、`isolated`、`isolated_worker`、`network`、`web`、`web_output`、`output_accumulator` | 注入受限操作，约束读写、进程、网络和结果大小。工具声明、选项和调用由实际安装的插件提供 |

## 入口与数据流

CLI 按操作选择处理路径。查看会话列表与历史时无需进入模型循环。

```text
python -m coding_agent / li-agent → __main__.main → host.main
    ├── sessions / show → _offline_store → 列表或历史
    ├── services → 静态检查启动组合
    └── run / resume / chat / rpc
          → host.config                                        读取配置
          → host.runtime.run_task / submit_turn / resume_task   SDK 也复用这些操作
          → AgentBuilder → AgentRuntime.turn                    取得本轮能力
          → AgentCapabilities.execution_tools                   持锁绑定工具
          → host.runner.run_turn                                连接模型流、计量和检查点
          → 所选循环                                             默认由 agent_core.loop.run 推进
```

**实现选择。** [内置服务](../../src/coding_agent/plugins/catalog.toml)由[服务解析器](../../src/coding_agent/plugin_runtime/services.py)按启动组合、协议和当前操作选择，普通终端、全屏终端与 RPC 也由同一解析器选择。主请求、子任务和摘要使用对应模型适配器，切换模型前也由目标适配器校验历史。上下文工厂取得预算策略和摘要实现。业务插件沿用 [PluginContext](../../src/coding_agent/plugin_runtime/context.py)，没有替换核心服务的权限。

**执行与恢复。** [runner](../../src/coding_agent/host/runner.py) 核验启动与发送决策，只传递通过预算检查的消息副本。[工具执行表](../../src/coding_agent/host/logged_tools.py)绑定到持锁会话已记录的请求，逐条核对参数和结果。磁盘与内存后端共用日志回放和审批格式，父子预算与审计通过后端事务更新。单项委派和任务组编排在 `host/children.py` 和 `host/groups.py` 中，由 `host/runtime.py` 注入会话检查、子轮和审批操作。

CLI、SDK 和 RPC 共用应用入口。默认组合由 `host/builder.py` 绑定工作区和技能目录。恢复、追问、压缩与分支摘要检查以会话保存的工作区为准。`Config.from_env` 保留用户运行设置和环境覆盖信息，跨工作区时重新应用目标项目获准的运行设置。直接构造的 `Config` 使用宿主提供的值。跨项目撤掉一次性许可，保留显式禁止。配置记录解析时的工作区和项目根。若项目根在构建后改变，旧运行时在加载扩展前拒绝开始下一轮，须按新项目重新构建。

`AgentRuntime.turn` 复制并筛选工具声明，输入预检和执行共享技能目录、规则、工具顺序与提示词。`AgentCapabilities.execution_tools` 从这份声明生成执行表，绑定同一轮的会话权限和已声明的委派回调。独立预览、已结束或已绑定的轮次不能再绑定会话。退出时先关闭 `ToolScope`，随后释放本轮资源。借入的聊天扩展由原宿主清理，子会话不加载用户或项目扩展。

**工具与插件**　`plugins/` 中的文件、检索、Shell 和网络工具各自维护参数、执行与结果转换。`host/catalog.py` 保存静态清单与工具归属，`host/policy.py` 核验启用条件，`host/contributions.py` 为工具、提示段和资源提供者注入依赖。`host/tool_registry.py` 核对注册贡献的归属和配置，`host/lifecycle.py` 按当前权限、委派身份等条件筛选并绑定工具。

**发行包候选**　宿主从 `plugins/catalog.toml` 获取允许安装的标识，按标识定位静态清单。旧版顺序和审计名称保存在 `host/compatibility.py`。只有选中的贡献可以进入注册批次，命令处理器只接收解析所需的事实。会话读写操作由宿主绑定到当前工具权限或一次只读锁。

**插件授权与发布**　用户及项目的 `.coding-agent/plugins/` 由 `plugin_runtime/discovery.py` 读取静态 JSON 描述，支持同名单文件和带 `plugin.json`、`plugin.py` 的目录。宿主确定来源，拒绝重复 ID、伪造来源、非法版本和越界链接。新入口执行前同时要求项目可执行授权及本项目 `Config.plugin_grants` 对来源和 ID 的明确授权。旧项目 `register(registry)` 和已启用的本地 wheel 仍由原入口与索引校验，资源授权不能替代执行授权。所有进程内 Python 代码都必须受信，接口检查无法限制任意 Python 副作用。

`host/trust.py` 校验授权和配置快照，`loader.py` 执行入口注册，`instance.py` 管理单个实例的贡献、激活、事件与清理。`host/extensions.py` 组合工作区中的多个来源，激活后按项目根、来源、包启用记录和权限复核整批贡献，移除失效实例再发布。聊天按指纹复用，失败只回退到同根仍获授权的实例。实例和清理回调分别逆序释放。普通事件失败隔离，安全检查 `before_tool` 只接受明确的 True，异常拒绝，取消传播。最终命令仍受原审批与命令策略约束。

**本地 MCP**　`plugins/mcp/` 读取宿主授权，使用可选的官方 Python SDK 管理每轮独立的 stdio 进程。`plugins/mcp/tools.py` 校验动态声明与参数，生成审批提议并转换结果。Harness 在扩展加载后发现外部工具，由宿主独占 `mcp__` 前缀，由 ToolScope、Hook 和 ToolRegistry 处理模型提议。应用层持会话锁重验授权与动态声明，记录单次批准后通过独立连接调用。退出轮次时先收回执行权限，再释放客户端。见[工具契约](../spec/mcp.md)。

**可选网页工具**　`plugins/web_fetch`、`plugins/web_search` 与 `plugins/browser` 分别注册，复用公共的外部文本处理与网络传输。宿主的 `host/network.py` 按项目读取用户或 SDK 授权，校验地址、固定解析结果并计数。浏览器上下文路由和搜索 Provider 与抓取复用同一传输实现。每轮各自持有网络预算。浏览器关闭回调由工具注册表持有，退出轮次时先关闭执行权限，随后异步释放浏览器资源，再清理本轮拥有的扩展。图片通过现有会话附件路径反馈。详见[网页工具契约](../spec/web.md)。

**能力与提示**　内置工具组和资源提供者通过统一 `register(ctx)` 接入。宿主先按插件选择、搜索开关、委派资格、只读模式及工具允许列表缩小工具表。模型声明和分发共用该表。`AgentCapabilities.tool_info` 记录来源、用途和调用指导，`preview` 给出排序后的段落、来源、最终文本及分项计量输入。规则保持原文，技能只公布目录。审批继续重新绑定会话工作区，命令执行前复核授权。模型请求前的检查点被取消时，循环在稳定边界保存取消状态，工具执行后的检查点失败仍禁止自动重试。详见[首日交接](../history/log-20261218-plugin-runtime.md)。

**组合与恢复**　`host/presets.py` 在构建时解析 Coding、Minimal、Review 和自定义预设。工具及插件允许列表取交集，禁用项累加。会话记录预设名称和组合摘要，恢复时重新检查来源、版本、授权和必需插件注册结果，再追加追问。Plan 分开保存宿主下限与会话选择，打开和分叉按目标历史恢复。工具表、提示预览、快捷命令与实际执行均受当前限制。

**事件与状态**　`host/events.py` 串接宿主事件和压缩回调。5 个决策点为启动前、模型请求前、工具调用前后及压缩前。参数副本只供检查，结果过滤不能更改审批与执行状态。异步回调限时 5 秒，同步回调返回后才能判定超时。配置按清单默认值、用户、受信项目、预设、宿主覆盖，限插件声明的键。`PluginStorage` 以来源和 ID 隔离 global、project、session、turn，访问时复核实例与权限，结束轮次后旧任务失去访问权。

**交互与扩展**　内置命令清单 `builtin.registry.PLUGIN_COMMANDS` 同时驱动帮助、保留名和聊天分发，通过 `builtin.commands.dispatch` 调用注册入口。外部命令由获授权实例提供。`PluginUI` 在聊天中绑定提问、通知、状态、快捷键与渲染，清理时释放贡献。SDK、RPC 和非交互环境不读取终端输入。详见[两阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)。

`loop.run` 已实现消息组装、模型调用、顺序调度工具与结果回灌。每步代表一次模型请求尝试，消费完整响应并确认 done 后才执行工具。CLI 通过 `render.py` 的 `StreamRenderer` 消费通知，stdout 逐片显示正文，stderr 显示模型/会话、等待模型、工具开始、结果摘要、耗时和错误；最终展示累计步数及 token 汇总并抑制已显示的最终正文。正文关闭 Rich 标记解析、语法高亮和 emoji 替换，不展示 reasoning。`--no-stream` 使用原最终结果渲染，`--verbose-tools` 展示完整工具返回。渲染器不修改状态或驱动保存。

`AgentState` 是运行状态的唯一入口，保存消息、步数、token 用量、近期动作和停止原因。`Tool` 与 `ToolResult` 属于通用运行时；read、edit、write、bash 及默认工具集的组装属于编程应用。

`coding_agent.sdk.AgentSession` 提供进程内的异步调用入口，使用与 CLI、RPC 相同的应用入口和文件会话锁。句柄负责绑定会话 ID、分发订阅和协调等待中的任务取消。见 [Python SDK](../spec/sdk.md)。

`agent_core.events.RunEvent` 提供独立于存储的通知接口。主循环及三个应用入口接受 `on_event`，串行通知正文/reasoning 分片、完整 assistant、工具开始/结束、turn 与运行结束以及错误；载荷为独立副本，普通订阅异常只停用订阅者，取消继续传播。工具开始事件在执行前日志成功后发出，结束通知区分结果是否落盘；完整消息通知中取消不会保存未配对的工具请求。具体关联字段、回调和保存语义见 [运行事件协议](../spec/runtime-events.md)。模型流在退出消费时显式关闭，覆盖通知回调中的取消；CLI 已消费事件实时渲染，工具中途更新见同一协议。

应用层的 `host/convergence.py` 可从完整工具历史增量识别重复证据。开启后，应用在扩展变换后尝试把提示附到最新工具结果的发送副本，重新估算预算。超额时沿用无提示视图，不向通用循环增加停止原因。

运行时的可选 `prepare_messages(messages, schemas)` 回调支持同步结果或 Awaitable，接收完整历史并返回本次发送视图，不覆盖 `AgentState.messages`。应用默认注入 `SummaryContext`，按完整 assistant 与本批全部 tool 结果分组，保留所有 system、初始任务和最新非 system 组，reasoning 随对应消息保留。`summary_input.py` 为自动和手动压缩组装紧凑的分批输入。每批由 SummaryContext 校验候选，应用持锁保存进度。失败时保留已完成批次，并在可用时回退到预算内的发送视图。固定内容仍无法容纳时以 `context_overflow` 停止，不增加请求步数；取消向上传播。

摘要正文、覆盖边界和错误保存在 `AgentState`，已报告的成功或失败摘要用量通过可重复调用的 flush 并入总用量。摘要模型不接收工具，旧 reasoning 不作为摘要来源，摘要以标记为数据的 user 消息注入，不提升为 system 指令。

`loop.run` 接收可选 `initial_state`、`on_checkpoint` 和 `before_tools`。恢复从已保存步数 + 1 开始。`max_steps` 默认为 `None`，显式传入正整数时以 `turn_start_step + max_steps` 为终点。旧单轮会话起点为 0，恢复继续使用已保存的起点，步数上限由本次运行决定。已完成状态直接返回，审批、无进展和不确定工具状态禁止自动恢复。消息准备完成后、工具批次完成后和稳定的停止边界调用 checkpoint，完整快照中的工具请求须配齐结果。

`AgentState.next_turn(prompt)` 仅从 `done` 生成新轮副本，追加 user、清空停止标记及近期动作，将起点设为当前累计步数；历史、用量和摘要保留。应用 `submit_turn` 持锁加载并检查工作区，先保存该新轮，再复用 `_execute`。存储校验该转换，禁止中途改变起点；旧快照缺少起点时按 0 读取，缺少新增的上下文诊断与分批字段时按空值读取。重新打开完成会话追加与 `resume_task` 恢复分别定义，CLI 暂无追问入口。

应用默认创建会话，使用存储在头记录的绝对工作区续跑，并通过线程执行文件 IO；取消时等待在途写入结束后才释放锁。每次 checkpoint 先 flush 摘要元数据及新增已报告用量，恢复时重用保存的摘要与边界。`SessionStore` 回放 JSONL 得到完整状态，落盘格式和完整性边界见[会话日志与恢复边界](../spec/runtime-events.md#会话日志与恢复边界)。

会话名称使用独立的 name 日志记录，修改时获取会话锁。`SessionStore.summaries` 按绝对工作区筛选，按文件修改时间排序，供离线 sessions 和 chat 的列表及最近会话选择复用。打开时仍使用已有的完整状态检查。

`SessionStore.fork` 持有源会话锁，验证完成状态后复制有效日志前缀，重写会话 ID 并记录来源 ID。完整新文件刷盘后通过同目录硬链接发布，目标冲突时失败。分支继承工作区、全部状态快照及用量，后续追问仍由 `submit_turn` 处理。

`SessionStore.history` 从 checkpoint 定位已完成轮次，每轮选择最近的完成边界。`fork(turn=N)` 截取到该轮完成边界，继承该点的摘要和计数，记录来源轮次。历史中后续轮次的摘要和状态保留在源会话内。

`SessionStore.user_history` 按完整历史位置列出用户消息，`fork(message=N)` 截取到所选用户消息首次保存的记录，并追加 `fork_draft` 标记。所选原文是未执行的最后一条 user 消息；此前的工具批次完整保留，后续记录不复制。待编辑状态由日志回放派生，打开 chat 时取回原文，resume、compact、快照推进及工具执行均拒绝此状态。

`submit_turn` 对待编辑分支调用 `submit_draft`，追加 `fork_prompt` 记录，仅允许替换尚未执行的最后一条用户原文，随后复用 `_execute`。首次提问的任务绑定随此记录更新；此前快照仍按当时的任务校验。记录只改变这条原文，不改变历史前缀、摘要、步数、用量或本轮起点。普通追问和方向调整分别沿用所选保存点的新轮与原轮预算；不使用 `done` 伪造中间完成状态。现有 v2 JSONL 增加这两类记录，旧读取器会拒绝包含新记录的日志，其他日志格式保持原样。

显式 `fork(summary=True)` 在源锁内记录 `branch_summary_source`，包含源 ID、零起点半开消息范围和源消息前缀 SHA-256。`host.runtime.summarize_branch` 持有目标锁，仅在读取源时短暂获取源锁，核验冻结前缀后使用现有 summarize / stream_chat 请求。用户消息选择从原文开始，完成轮次选择从轮次末尾之后开始；源分支后续追加不扩大冻结范围。新分支先发布，失败、取消或来源不可用时仍可打开；`/branch-summary` 可重试尚未成功的请求。

`branch_summary` 日志记录正文或错误、来源、模型、已报告用量和用量是否已知。回放只在目标正常完成或待编辑状态接受记录，用量并入目标累计计数，不改变原历史、步骤与轮次预算；重复读取不重新计费，成功记录禁止再次生成。追加完整记录后刷盘报错时仍以回放结果为准。源会话不追加新记录。已保存摘要的导入、导出和重开不依赖源文件；重试尚未完成的摘要需要原来源可访问且指纹一致。

运行及手动压缩共用 SummaryContext，载入当前分支成功的摘要记录，在发送视图的固定初始 user 中附加带来源的历史数据，不提升为 system，也不改变原 user 消息。分支摘要与 compact 摘要分别保存；分支摘要为固定预算内容，源请求或发送视图无法容纳时明确报错，不偷偷截断来源。多次分叉保留目标日志前缀已有的摘要；未保留的源侧摘要会作为源数据参与新的摘要生成。完整工具请求/结果配对与现有恢复保护保持不变。

CLI 使用 `SessionStore.summaries` 中的来源元数据渲染会话分支树。树构建采用迭代遍历，每个 ID 展示一次，导入会话作为独立根节点。旧版分叉继承的导入标记按父子关系识别，当前分叉会清除该继承标记，来源关系仍由父会话 ID 表达。

`message_nodes` 从完整历史及快照列出所有消息。用户节点复用原文回填；非用户节点只有处于完整快照末尾且停止状态安全时才可选择。工具请求与批次中间结果仅供查看，不能截断分叉。`fork(node=N)` 复制所选日志前缀，记录 parent_node；完成回复沿用正常追问，中间安全节点追加 navigation 记录，保留计数和原轮预算并暂停为 steered。该记录只能在无未决工具的非用户安全边界出现，直到提交唯一一条新 user 才解除等待。resume、compact、直接推进快照或执行工具均拒绝自动越过这一等待状态。

应用 submit_turn 对 navigation 分支复用 steer 转换和单一主循环，事件、快照、锁及取消收尾不另建实现。导航分支可重开、导入导出及显式生成分叉摘要，现有 /open 切换已完成或待导航输入的会话。以独立日志分叉提供用户操作，不实现 Pi 的同文件 leaf 指针格式；不恢复文件系统。旧读取器会拒绝新 navigation 记录，旧日志保持可读。

应用 `_execute` 在主模型流外包一层请求记录。模型调用前刷盘 `request_info`，记录步数、模型 ID、发送视图估算、输入预算、输出上限、预算来源、轮次步数预算和发送消息数。写入成功后才调用底层模型流，记录与显示回调独立。摘要请求复用模型适配并单独记录用量。外层流关闭时继续关闭原流。主请求校准样本随会话快照保存，恢复后按[上下文契约](../spec/context.md)校验发送前缀、工具 Schema 和模型配置。

请求记录必须位于没有未决工具且非完成、非等待用户输入的边界，step 为最近快照 step+1。解析器回放白名单字段，不改变 AgentState、历史或累计计数。`diagnostics` 在会话锁内读取稳定日志，最后请求、未形成完整快照的请求和未决工具分开显示；旧日志字段不推断。CLI 统一渲染停止原因及建议、摘要范围和失败文本标记对应工具节点，当前配置仅在 chat 另行展示；已知凭据和 sk- 字符串显示时过滤，存储原文不修改。

运行时仅在真实 ToolResult 带 requires_approval 时，在持久化 tool 消息中加入 approval_required 标记；发送视图移除该内部标记。视图与原历史按位置对应，避免复制消息后用对象身份计算错误的自动摘要边界。

`host/session/approval.py` 从暂停快照提取唯一的 Bash 审批请求，校验 ASK 及参数，将完整状态和实际执行上下文绑定为标识。chat 审批面板将用户的键盘选择与展示时的标识一并提交，独立 CLI 通过参数接收标识和决定。应用持目标会话锁重新核对后追加 approval_choice。批准记录刷盘后才调用原 Bash 执行器，内部 approved_command 参数不在模型 Schema 中；DENY 始终先拒绝。同批其他工具保持原来的跳过结果。

批准期间派生未决工具状态，普通快照无法清除。只有匹配的 approval_result 才追加审计 user、独立调用 ID 的 assistant 和完整 tool 结果，再复用 _execute 继续。拒绝追加用户拒绝决定后继续模型，取消只保留审计和暂停。工具执行不增加模型步数，接续使用原轮起点和本次进程的步数设置。历史回放用记录中的原绑定会话/工作区核验，重绑导入不能变成新授权；脱敏改变绑定时拒绝导入。底层通用 resume 和不确定副作用保护不放宽。

`host.runtime.compact_session` 持锁加载原工作区，用 `SummaryContext.manual` 主动摘要新增历史。已有摘要参与增量生成，候选摘要与系统提示、工具及保留消息一起校验预算。成功或模型返回失败后保存摘要元数据和已报告用量。原始消息与主循环步数沿用原值。

`SessionStore.export` 在源会话锁内读取有效日志，通过 `host/session/export.py` 过滤凭据并生成 HTML 或 JSONL。HTML 对动态文本做转义，JSONL 保留日志结构。输出用已刷盘的临时文件经硬链接发布，已有目标会使操作失败。导出允许查看未决工具记录，并在 HTML 中突出显示未确认状态。

`SessionStore.import_session` 对有界读入的完整 JSONL 复用存储解析器，验证版本、消息配对和快照转换。分配新 ID 后过滤凭据并再次验证，随后原子发布到存储目录。来源 ID 作为元数据保存，工作区仅在用户显式指定时重绑，导入后的状态继续由已有恢复入口检查。

`MemorySessionStore` 使用内存中的同格式日志，复用存储解析器、转换校验、命名、历史和导出操作。会话互斥使用进程内锁，发布和修改时间查询由内存实现提供。应用入口继续使用相同的模型及工具循环。

主循环可在模型请求前和正常正文响应结束后检查方向调整信号。已请求的工具批次先完成并保存，再进入该检查；受保护的停止原因优先返回。安全暂停记为 steered，`AgentState.steer` 追加用户要求并保留本轮预算。存储以精确状态转换校验该追加。

CLI 的 `RunInput` 同时等待原生终端输入和当前执行任务，分别维护方向调整与后续消息队列。队列项在新用户消息保存后移除，取消发生在写入收尾时会核对实际快照。Ctrl+C 保留未消费队列与编辑草稿，后续消息仅在正常完成后提交。消息级历史的轮次编号以完成状态转换为准，方向调整属于原轮次。

Chat 通过 `builtin.subagent` 注册 `delegate_task`，`host/runtime.py` 提供会话创建、执行、审批与保存回调。`plugins.subagent.service.run_delegation` 负责等待子任务、接续审批、处理超时和取消，`plugins/subagent/tools.py` 将状态转换成工具结果。父子会话共用工作区，分别持锁并使用同一套单轮执行流程。新建时子会话只接收任务说明。续聊通过 `next_turn` 追加要求并沿用自身历史，不能继续委派。详见[工具契约](../spec/tools.md#delegate_task)。

自动委派由宿主决定是否向父模型提供工具。手动 `start` 和 `send` 使用相同的工具和审批路径，父模型不参与改写。`host/subagent_roles.py` 复用可信预设目录，将子角色工具与已开放的工具取交集，解析模型和推理强度。父预设继续生效，角色提示只进入子请求。模型与工具的独立额度和共享额度在同一次安全记录事务内预留。恢复根据子会话保存的角色摘要、模型及端点重新核对授权。参见[设计取舍](decisions.md#d34)。

通用循环用 `current_tool_call_id` 在执行期间绑定原调用。应用层将该标识和会话关系写入日志，`host/session/delegation_log.py` 在回放时核对未决请求。`plugins/subagent/tasks.py` 负责按轮取证、续聊资格、查询、活动任务定位和补交条件。应用持锁绑定原调用与子轮次。手动追问复用同一委派工具和权限检查，运行中的调整交给子循环，后续追问只在当前 Chat 中排队。`plugins/entry/subagents.py` 为两种 Chat 界面提供同一套命令。单项停止只作用于当前存储实例中匹配的父子会话，不能通过读取日志重新取得活动句柄。

`evals/runner.py` 已复用 `coding_agent.host.runtime.run_task`：复制初始工程、执行 Agent、独立验证，再保存结构化结果与汇总。公开题另由 `verify_aider.py` 加载原始测试并核对哈希，任务与初始工程位于 `evals/`，报告见 [Day 4 公开评测](../reports/day4-public-eval.md)。

**跨模块接入**　前台 [只读任务组](agents.md)由 `host.groups.send_group` 绑定一组子会话，按 `plugins.agents` 给出的名额派发。每项沿用单项委派的权限检查与计量，父级按声明顺序交付结果。会话回放核验已交付首轮的证据。

普通和全屏 Chat 都在本地分发 [项目记忆](memory.md) 和 [知识库](knowledge.md) 命令。确认状态按会话和模块隔离。记忆由内置插件在授权下提供，`host/runner.py` 在模型请求前复核已组装的笔记。知识库的来源核对与索引事务由 `plugins/knowledge/knowledge_sources.py` 和 `knowledge_store.py` 处理，确认问答使用无工具的独立请求。两个功能包互不导入。

## Skills 的实现边界

- `host/skills.py` 维护 `SkillGrant` 授权校验、快照指纹和元数据读取边界。`plugins/skills/parser.py` 解析技能文件，`plugins/skills/plugin.py` 发现来源、诊断冲突并展开显式调用。规模上限与读取边界见 [Skills 契约](../spec/skills.md)。
- `plugins/skills/ignore.py`：逐目录读取 `.gitignore`/`.ignore`/`.fdignore`，实现 gitignore 常用子集，不引入新依赖。
- `host/config.py`：按有效工作区加载运行设置，并以用户决定和单次参数判定[项目资源信任](../spec/context.md#项目资源信任)。
- `host/skill_settings.py`：Skills 配置、来源顺序和加载开关。它复用项目资源判定，兼容仅限 Skills 的决定，并持锁更新用户文件。
- `plugins/entry/skill_view.py`：`/skills` 列表渲染、刷新差异与进程内快照缓存；`/skill:` 补全与草稿处理在 `plugins/entry/terminal.py`。
- `host/session/input_history.py`：显式调用的冻结消息解析与显示视图；历史、分支草稿与 HTML 导出显示原文，JSONL 保留完整正文。
- 应用在 run 启动、chat 每条新消息保存前、resume 启动各扫描一次；整轮复用同一 catalog，工具批次中途不换表。

## UI 定制的实现边界

- `host/ui_settings.py`：读取用户与可信项目 `ui` 子节，解析主题预设/单项覆盖、快捷键动作与展示选项；字段级错误回退默认并留诊断，设置文件无法解析时置 `load_failed` 供调用方保留上一份可用配置。契约见 [UI 定制契约](../spec/ui.md)。
- `host/packages.py`：本地 wheel 的安装、启用、固定、更新与移除，按用户/项目作用域保存索引，提取静态资源及显式选择的扩展入口。`resource_dirs` 接入 Skills 与提示模板，`enabled_extensions` 提供已启用包的候选入口及指纹。契约见 [扩展包契约](../spec/packages.md)。
- `plugins/entry/keys.py`：按快捷键覆盖构建输入区绑定，某动作按键无效时回退默认序列并记录诊断；跨动作同键（含别名）检测冲突并把引入覆盖的动作回退默认，不静默覆盖；默认绑定与历史 `new_prompt` 内联绑定一致。
- `host/console/transcript.py`：展示快照持有主题与展示选项，工具面板配色、代码主题、reasoning 展示与工具预览行数由此读取；默认值等价历史硬编码样式。
- `plugins/entry/terminal.py`：启动时按会话绑定工作区解析 UI 设置并传给实际 `PromptSession`；`/reload` 在两条轮次之间重载 UI 设置、Skills、提示模板及受信项目扩展，重绑实际输入区并保留草稿、历史和默认动作。运行中的输入由 `plugins/entry/run_input.py` 拒绝 `/reload`。
- `host/extensions.py`：按项目根校验可执行扩展授权与入口，组合项目入口及已启用的本地包。chat 为各来源独立注册、激活和替换实例；普通轮次与交互命令共享当前实例。独立运行保留单次加载和清理。

## 当前实现状态

各功能的实现状态与已知限制以 [功能清单](../product/features.md) 为准，本文不重复记录交付进度。工具参数、输出与进程契约见 [工具契约](../spec/tools.md)，事件协议见 [运行事件协议](../spec/runtime-events.md)，预算与摘要见 [上下文契约](../spec/context.md)，审批见 [审批契约](../spec/approval.md)，重试见 [重试策略](../spec/retry.md)。

## 会话与上下文的实现边界

以下是会话与上下文相关模块的当前边界。

- `host/session/store.py` 实现 v2 快照与执行前日志，校验状态类型、原始任务、工具配对、摘要边界和状态不倒退。完整 pending 记录未被对应请求和结果快照结束时拒绝自动恢复。旧 v1 快照只保留读取兼容，不能作为新式工具执行日志使用。非阻塞进程锁在 Windows 使用 `msvcrt`，在 POSIX 使用 `flock`。
- `host/project_rules.py` 发现工作区规则，`host/prompt.py` 通过 PromptRegistry 合并插件与宿主片段，`plugins/entry/plugin_view.py` 负责独立检查。`AgentCapabilities` 在一轮首次预检或准备模型请求时读取并缓存，流式终端通过 `turn_start` 显示路径。规则发现与预算口径见 [上下文契约](../spec/context.md)。
- `host/view.py` 估算发送视图的预算并划分完整消息组。`plugins/context/summary/strategy.py` 负责按组截断和增量摘要缓存。系统提示是主请求的固定内容，规则文本与历史共用预算，摘要覆盖范围仍按会话历史索引计算。
- `host/safety.py` 在具体工具执行前接入路径和命令检查；人工审批见 [审批契约](../spec/approval.md)。
- `plugins/entry/welcome.py` 在新会话开始前收集工作区与模型。CLI 先根据选定目录解析设置，再初始化聊天编辑器、Skills 和扩展。`plugins/entry/terminal.py` 把同一套字标一次性打印到终端历史，实时聊天布局只绘制消息和输入区。启动时明确选择的非默认模型通过已有选模记录和新会话一起写入。
- 普通 chat 在已完成轮次的实时输入区退出后一次性打印未提交的 `Transcript` 内容，终端负责保存滚动历史。输入区保留本轮工具卡片，F7 使用同一记录区浏览包括已提交轮次在内的会话历史。普通与全屏 chat 都按当前渲染帧的卡片标题定位鼠标点击，展开状态随各次工具调用保留在展示层。
- 全屏 chat 复用 `PromptSession` 编辑器和 `Transcript`，由 `plugins/entry/fullscreen/sidebar.py` 管理分栏、焦点及独立视口。实时状态来自运行事件，打开持久会话时回放已保存消息和最近主请求诊断。日志回放在遇到新的主请求时清空前次用量，防止把缓存命中率配给失败的重试或另一次请求。
- `edit.py` 计算单次编辑的差异，并通过 `tool_end` 交给聊天的 Transcript。`host/console/edit_diff.py` 保留每次调用的展开状态与浏览位置，由输入区和 Transcript 切换键盘焦点。折叠和滚动只更新视图。
- `host/config.py` 解析预算和来源，`host/runtime.py` 预检输入并配置模型请求，`host/runner.py` 使用同一配置构建发送视图、计量并保存检查点。各入口默认使用本地输出预留计算输入预算，由服务端决定单次输出上限。预算口径见[上下文契约](../spec/context.md)。新任务调用 `run_task`，后续追问调用 `submit_turn`，每轮复用 `StreamRenderer`。打开会话时检查锁、快照、完成状态及工作区，截断会话打开后由用户输入 `/resume` 接续。运行时将 SIGINT 转给当前轮次，等待模型、工具和文件操作清理后再显示输入。工具中止可能留下 pending，阻止自动续跑。

## 新功能放在哪里

| 功能 | 所属目录 |
| --- | --- |
| 模型协议与流式解析 | `src/agent_ai/` |
| 通用调度、终止、状态逻辑 | `src/agent_core/` |
| 应用入口、会话绑定与依赖注入 | `src/coding_agent/host/runtime.py` |
| 预设、单轮能力、模型请求与检查点编排 | `src/coding_agent/host/` |
| 通用插件协议、发现与注册生命周期 | `src/coding_agent/plugin_runtime/` |
| 内置清单、启用条件与注册 | `src/coding_agent/plugins/catalog.toml` 和 `host/policy.py` |
| 有独立流程和状态的业务功能 | `src/coding_agent/plugins/<功能名>/` |
| 提示词片段组装、预览与计量输入 | `src/coding_agent/host/prompt.py` |
| grep、find 等编程工具 | `src/coding_agent/plugins/search/` |
| 编程上下文、安全、会话管理 | `host/view.py`、`host/security.py` 和 `host/session/` |
| 终端参数和展示 | `src/coding_agent/host/main.py` 和 `plugins/entry/` |
| 行为测试 | `tests/` 对应分层 |
| 评测任务和独立样例仓库 | `evals/tasks/`、`evals/fixtures/` |

### 接入约定

1. 先确定入口、需要的权限和关闭后的行为。单一工具、命令或提示段直接扩展对应目录。遇到需要独立协调多步操作的功能，在同一插件内拆分业务模块，例如委派要跨越执行、审批和取消三个阶段。
2. 功能模块从包入口公开操作和结果类型，独立维护自身状态和测试。宿主通过参数传入具体操作。业务逻辑通过受限操作访问宿主，不能直接导入其他插件的私有实现。前端通过宿主公开的会话操作提交和恢复任务。共享的会话、审批与存储规则由 `host/session/` 维护。
3. 内置插件登记 ID、能力和归属，通过 `register(ctx)` 发布贡献。通用开关和预设限制由 `plugin_runtime.discovery.configured` 判断，专属启用条件放在 `host/policy.py`。使用既有能力的普通新插件只需提供包，更新安装表和组合，并补充测试。只有增加新的受限操作时才需调整宿主。配置和存储按来源、插件 ID 与作用域隔离。
4. 在宿主组装处注入会话相关回调。预检和执行沿用同一轮能力，禁用后不得通过回调补回工具。执行时重新检查授权，涉及外部副作用的操作保留审批、执行前日志和未决保护。通用循环不识别功能名。
5. 分别验证功能逻辑、注册与禁用、权限收紧和清理。涉及持久化时覆盖恢复及配置变化。用[架构测试](../../tests/architecture/test_dependencies.py)检查静态导入方向和跨模块循环，动态加载、撤权和真实资源释放由运行测试验证。

### 工具执行边界

隔离插件由 host/isolated.py 在静态发现阶段核对用户按项目固定的来源、入口摘要和工具声明。工具分发前后复核文件和授权。仅在 Linux 子进程内由 isolated_worker.py 载入工具代码，工具只收 JSON 参数，宿主只接收布尔结果与正文。进程内扩展属于独立的完全信任模式，两种加载模式互斥。见[隔离配置](../product/manual.md#linux-工具插件隔离)。

`host/delegation.py` 保存父任务的工具、权限、审计和预算限制，重开时只允许收紧。`host/security.py` 将模型、工具和审批执行的预留关联至父会话。写入受文件锁和原子替换保护，临时会话仅用内存。`plugins/subagent/supervisor.py` 让超时和取消等待同一次清理，实际进程、流和未决状态的收尾仍归各执行层负责。

ToolScope 在工具开始前准备单次回调，执行时复查权限和工作区身份。`host/file_access.py` 管理普通文件访问与替换。local_bash.py 负责受限进程的操作系统隔离及退出清理，具体限制见[工具契约](../spec/tools.md#project-only)。
