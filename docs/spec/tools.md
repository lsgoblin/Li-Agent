# 工具契约

本文定义编程工具的参数、输出、截断、日志、超时与进程清理。用户操作方式见 [产品说明书](../product/manual.md)，事件字段见 [运行事件协议](runtime-events.md)。

本地 MCP 服务按工作区授权，动态工具使用保留前缀 `mcp__`。见[本地 MCP 工具契约](mcp.md)。

可选的网页抓取、搜索与隔离浏览器使用[网页工具契约](web.md)。

## Python 调用与注册

工具定义放在 [对应的功能插件](../../src/coding_agent/plugins/)。直接调用时由调用方传入受信参数和服务，例如 `create_bash_tool(workspace_root, options=...)`。工具工厂不负责插件授权。向模型发布时，宿主通过 `coding_agent.host.tools.build_default_registry` 组装内置工具，核对归属和启用条件，限制模型可传字段。每轮再由 ToolScope 复核执行权限。独立分发插件时必须包含它引用的工具、共享模块与对应可选依赖。

`AgentRuntime.turn` 为预检和执行提供同一组工具声明。`AgentCapabilities.execution_tools` 在会话锁内绑定一次执行权限，保留工具名、顺序和参数。独立预览和已结束的轮次不能领取执行权限。只有声明、缺少执行入口的旧扩展工具仍可展示，调用时单独失败。

### 内置插件与命令

[静态清单](../../src/coding_agent/builtin/registry.py)声明插件 ID、能力和名称归属。[注册入口](../../src/coding_agent/builtin/contributions.py)按当前配置筛选工具、命令、提示段及资源，核对插件声明的能力，由宿主绑定来源。工具按宿主规定的顺序发布，过滤后的工具表、说明和模型参数声明一致。停用资源插件会跳过对应扫描。

[命令宿主](../../src/coding_agent/builtin/commands.py)把参数元组和下表中的必要信息交给解析函数。解析函数返回操作意图、反馈和可选草稿。宿主核对命令名、来源、操作和会话限制后才更改状态或读取记录。

| 命令 | 来源 | 解析时可见的额外信息 | 宿主操作 |
| --- | --- | --- | --- |
| `/review` | `builtin.review` | 无 | 校验预设切换，收紧工具与权限。切换成功后填入草稿，等用户提交 |
| `/plan` | `builtin.plan` | 规划模式是否生效 | 查询或切换模式。已有会话保存变更，强制规划不能用 `off` 解除 |
| `/todo` | `builtin.todo` | 是否已有会话 | 持会话锁读取当前任务清单，与模型工具使用相同的会话键 |
| `/usage` | `builtin.usage_monitor` | 无 | 读取当前会话的请求指标，按模型汇总，缺失的用量保留为未知 |

停用后，以上命令从帮助和补全中移除，手动输入也不会调用旧处理函数。名称继续保留。外部命令仍按[项目扩展协议](context.md#可执行项目扩展)接收命令上下文，返回同样的操作意图不会触发宿主操作。见[命令回归](../../tests/coding_agent/builtin/test_contributions.py)和[外部命令边界](../../tests/coding_agent/builtin/test_project_plugins.py)。

## delegate_task

`delegate_task(task)` 用非空说明新建子会话。首次允许可选字符串 `role` 和 `model`。角色名匹配 `^[a-z][a-z0-9_-]{0,63}$`，模型名必须在当前授权目录内。优先使用显式模型，其次角色模型，最后父模型。无可用配置时拒绝请求。只提供 task 时沿用原行为。`delegate_task(task, child_session_id=ID)` 追加新轮，ID 取上次返回的 32 位小写十六进制标识，不能附加角色或模型。传空值、格式不对或归属不符时失败，禁止改为新建。

Chat 使用宿主审批回调。自动委派关闭时不向模型注册工具。手动新建、发送和补交可在宿主授权下使用同一工具。两条路径均受 `builtin.subagent`、预设和当前权限约束。子会话沿用工作区，独立记账，不继承父会话消息或项目扩展，不能继续委派。会话头用 `delegated_from` 关联父会话，用 `delegation_scope` 保存工具、权限和预算上限。

[单项委派](../../src/coding_agent/harness/children.py)复用宿主提供的执行和审批入口。Chat 在创建空闲父会话前检查 `builtin.subagent`。实际执行时还须在父会话锁内核对绑定及本轮工具权限。关闭自动委派只影响模型发起的新请求，不能替代停用委派插件。

有角色或指定模型时，子会话头的 `child_profile` 与父级首轮关联的 `profile` 对应。记录角色名、角色摘要、模型、选择来源（`explicit`、`role` 或 `parent`）、推理强度、父子端点摘要。后续轮次沿用原绑定。角色提示与凭据不写入绑定。`ToolResult.meta` 增加 `role`、`model`、`model_source`、`reasoning_effort`。工具和模型限额在父级安全记录的同一事务中检查和预留，子级额度按 ID 跨轮累计。详见[配置与操作](../product/manual.md#43-子-agent-委派)。

复用时，在父子锁内核对原父会话、工作区、模型及端点、预设和原调用。子会话必须正常完成，无未决工具，且最近一轮有可见、已交付、证据节点一致的结果。权限、可用工具和预算继续受原上限及当前宿主约束。追加消息沿用子会话自己的历史、摘要和累计用量。直接在子会话独立开启新轮会解除原调用绑定，保留父级已保存结果。导入或分叉不能继承复用权。

`ToolResult.meta` 中的 `delegation_status` 表示运行中、等待审批、完成、失败、超时或取消，对应 `running`、`waiting_approval`、`done`、`failed`、`timed_out`、`cancelled`。`child_session_id` 在尚未创建子会话时为空，`timed_out` 只在超时时为真。审批决定绑定子会话的当前请求，过期后重新获取并选择。超时与取消等待同一次清理，未决工具禁止自动重放。

### 委派日志和补交

父模型委派时，父会话在 `pending` 和工具批次快照之间追加 `delegation`。首轮用 `version=1` 和 `child_session_id`，续聊用 `version=2` 并含从 2 开始递增的 `turn`。开始记录的 `call_id` 必须匹配该步未决的 `delegate_task` 和目标 ID。结果记录的 `result` 只写入对应轮一次，也可从 `ToolResult.meta.delegation_result` 读取。模型仍收到文本工具消息。

手动 `start`、`send` 与排队后实际发出的 `follow` 用单条 `direct_delegation` 保存 `task`、`child_session_id`、`turn` 和宿主生成的 `call_id`。仅 `start` 含 `profile` 且轮次为 1。回放时同时还原父级用户输入、未决工具批次和关联。父级完成交付时计一个工具步骤，直接结束该轮，无父模型请求。以记录类型确定手动来源，不能通过模型自选调用 ID 获得这一行为。

子会话首轮头及每个续聊起始快照以 `delegation_call` 绑定父级步数和调用 ID，续聊绑定和新增用户消息一起写入。回放得到子轮号 `delegation_turn` 和消息起点 `delegation_start`。父级回放以 `delegations` 指向最新一轮，旧轮归 `delegation_history`。若父级已关联但子级未写入对应新轮，显示状态无法确认，禁止用上轮结果补交。

| 结果字段 | 含义 |
| --- | --- |
| `status`、`stop_reason` | 委派终态与子会话停止原因。超时可对应子会话取消，工具结果不明时标为 `interrupted_tools` |
| `body`、`elapsed_ms` | 脱敏正文或失败详情、委派耗时。异常退出后补建记录时按已记执行耗时求和 |
| `changes`、`tests` | 该轮最近一次成功文件工具变更与最近可识别的独立检查及退出码。不能推断完整 diff、Bash 引起的修改或全套测试结论 |
| `evidence`、`unresolved` | 子会话 ID 和消息节点引用、未决提示或未完成原因。缺失证据用 `null` 表示未知 |

正常交付和补交均经过 `after_tool_call`。插件屏蔽委派结果时，父级消息使用隐藏提示，结果记录与查询中的 `body`、`changes`、`tests` 和 `unresolved` 均为 `null`。仅有关联而尚无父级结果记录时，查询同样隐藏这四项。若结果已保存而补交时才被屏蔽，先为同一未决步和轮次追加 `hidden=true`。回放后隐藏该轮内容并禁止续聊。后续补交不能重新公开正文，原始本地日志中已写入的内容不会被追溯擦除。脱敏保留协议字段、状态和会话标识。

关联或结果写入失败时中断父级执行，保留未决保护，不能将存储异常作为普通工具回复交给模型。缺少可核实的关联时不能补交。

父级工具快照才确认交付。单项显式补交只允许原批次仅有一条委派、子会话原轮已完成、没有未决工具且双方绑定匹配的情况。核对当前工作区、模型、端点、预设、工具策略和 STOP，按原执行前记录补齐消息、步数与用量，模型委派还会更新无进展计数。重复请求不追加，不自动运行模型或工具。旧日志仅凭 `delegated_from` 可以查询，无法补交。导入、分叉不取得原任务的交付权。

### 前台只读组

[任务组](../../src/coding_agent/harness/groups.py)要求 `builtin.agents` 和 `builtin.subagent` 同时可用。新建与补交都核对这两个开关。停用 `builtin.agents` 不影响单项委派。保留查看已有组和停止当前前台任务的入口。停止只作用于原存储实例中仍在运行的组。

用户通过 [Chat 任务组命令](../product/manual.md#并行运行只读任务)提交有序的 `item_id`、`role`、`task` 和可选 `model`。该入口不扩展模型的 `delegate_task` 参数。整组校验通过后，父级用 `delegation_group` 版本 1 登记组、父步数和有序成员，各子会话以 `group_member` 标记组与成员。每项复用单层委派的只读工具、审批禁用、额度和结果过滤。并发上限为两项。

成员结果中的 `member` 须同时对应组、成员、父步数、调用和子轮次。整组停止或撤权写入 `delegation_group_stop`。只有父级完整快照才表示交付，整个组只计一个父工具步骤，不自动请求父模型。已交付的原轮证据在后续独立追问前冻结。缺失、冲突或未决的证据阻止整组补交，禁止把组成员作为单项补交。详见[组回放约束](../design/agents.md)。

## 项目记忆与知识库

`/memory` 和 `/knowledge` 分别归属 `builtin.memory`、`builtin.knowledge`。宿主在分派前核对插件选择，处理命令时再核对项目、会话及操作权限。显式排除的命令不出现在帮助或补全中，也不能作为普通消息转发。未显式排除 `/memory` 时可查看用法，查看用法不授予笔记访问权。

`builtin.knowledge` 和 `builtin.agents` 单独登记为本地命令插件，不计入旧会话的模型插件摘要。它们仍受当前允许列表和停用列表限制。已有确认或历史记录不能替代当前授权。

`memory` 工具仅在插件和项目授权均有效时出现。`search` 查询笔记。`save` 与 `forget` 返回建议，不修改存储或生成确认码。前台 [记忆命令](../product/manual.md#44-项目记忆)将用户选定的文本或 ID 与版本、会话和授权绑定，锁内重读并核验后才能替换记录。模型请求发送前复核已组装的私有笔记段。

[知识库命令](../product/manual.md#45-项目知识库)不注册模型工具。收录与模型发送分别绑定确认码。一次问答请求只带问题与有编号的原文片段，工具列表为空。已有会话沿用主模型预算与请求指标，不向主消息历史追加问答。发送前及展示前核对来源版本、索引、权限与确认范围。详见[引用与失效规则](../design/knowledge.md)。

## 默认工具集

coding 默认注册 read、edit、write、bash，当前模型已声明图片能力时增加 read_image 并绑定工作区；`AGENT_DISCOVERY_TOOLS=true` 时额外注册 grep、find、ls。grep 和 find 直接启动 PATH 上的 ripgrep（`rg`），ls 在磁盘线程中读取一层目录；三者共用工作区路径检查与输出上限。

默认情况下，read、edit、write 在访问文件前检查解析后的目标路径，限制在绑定工作区内；read 另允许当前已登记技能的只读资源。write 自动创建父目录，与 edit 共用同目录临时文件和等待磁盘操作收尾的机制。

## 宿主权限

[模式表与操作示例](../product/manual.md#permissions)。SDK 使用 `Config(…, permissions="workspace-write", approval_policy="ask")`。宿主可另设 `permission_limit`，从低到高为 read-only、workspace-write、default、full-access，取较低值。上限默认 full-access，自身不授予完全访问。Plan 和只读预设继续限制工具。未声明参数不能覆盖宿主绑定。工具只在所属轮次内有效，子任务沿用父配置且不得再次委派。

read、read_image、edit、write、grep、find、ls 按真实目标路径检查。仅有效 full-access 可解除一般工作区路径限制。明确的项目限定优先，与 workspace-write 共用下方写入限制。工作区绑定同时检查设备号与 inode。常见敏感名称由 core/safety.py 的 PROTECTED_NAMES 定义，含 .git、.env 及其变体、凭据目录、部分私钥后缀与应用授权文件，full-access 也适用。ls 可显示 .git 目录名。grep 拒绝直接读取多硬链接文件，递归时在返回匹配行前复查敏感路径、常规文件类型、链接数和路径稳定性。grep 与 find 的递归过滤涵盖 .coding-agent/stop-*。此复查无法阻止外部搜索进程在检查前读取文件。Linux 文本读写、文件引用和图片读取通过目录描述符逐级打开父目录，拒绝末级符号链接替换和多硬链接文件。写回先准备同目录临时文件，创建时不覆盖并发新增文件。无法覆盖所有并发重命名、挂载、递归搜索和导出竞态。只读工具表不限制受信 Python 插件自身的文件访问。

## read

- 默认读取 400 行；结果提示仍有剩余时，调用方须用 `offset` 继续。
- 行号、截断、编码及路径错误必须明确；图片读取与消息发送不属于本工具。

## read_image

- builtin.filesystem 提供只读调用 `read_image(path)`。只接受非空文件路径，按绑定工作区解析。沿用文件权限和项目限定，不借用技能目录授权。minimal、review 的工具允许列表未包含此工具。
- 单帧 PNG、JPEG（.jpg 或 .jpeg）、WebP，扩展名与内容须一致。最多 5 MiB，单边最多 8192 像素，总计最多 1600 万像素。限长读取后用 Pillow 校验并解码同一份数据，不缩放、不截图、不写临时文件。
- 需要生成截图或裁剪图且允许写入时，优先保存在工作区内的 `.li-checks/`，用相对路径读取。路径越界时返回请求路径、工作区和重试建议，不自动移动文件或扩大授权。
- 失败、拒绝或结果被隐藏时无图片。成功时结果正文仅含文件信息，图片按[会话协议](runtime-events.md)随配对结果保存。取消时等待磁盘线程结束，遵循已有中断恢复规则。

## write / edit

- write 创建文件或完整写入，可创建父目录；edit 用 `old_string / new_string` 精确匹配，要求唯一出现，匹配失败时返回最相似片段，不修改文件。
- 写入使用同目录临时文件；失败不损坏原文件；取消时等待在途写入结束后释放锁。
- 成功的 `edit` 在 `ToolResult.meta.edit_diff` 中记录输入路径 `path`、新增行数 `added`、删除行数 `removed` 以及 `rows`。每行是 `[标记, 旧行号, 新行号, 文本]`，缺位的行号为 `null`。标记为 `@` 的行描述变更段范围或文件末尾换行信息。Diff 来自此次写入的前后文本，变更段两端各保留最多三行上下文。模型和会话快照继续使用原有的文本摘要。

<a id="project-only"></a>

## 仅项目内写入

用户消息包含“写入范围：项目内”“仅在项目内写入”等明确限定时，应用按已绑定工作区根执行。后续请求和审批继续从用户历史核对。系统提示提醒临时文件与清理也受限。仅暴露内置工具，关闭委派和扩展工具。拒绝和审批分类保持原优先级。审批时绑定实际命令、目录与含临时目录的环境。

macOS 本地 Bash 通过 /usr/bin/sandbox-exec 约束自身及子进程的文件写入，允许工作区和 /dev/null。临时目录变量 TMPDIR、TEMP、TMP 与长输出日志指向工作区。Linux 要求可执行的 /usr/bin/bwrap 或 ~/.local/bin/bwrap 在工作区外。受限 Bash 使用系统 Bash 和独立命名空间，只读挂载 /usr，将工作区映射到可写的 /work，使用私有 /tmp、/dev 和 /proc，不共享宿主网络。只继承 LANG、LC_ALL、TERM、TZ，固定 PATH、HOME 和临时目录变量。长输出日志仍由应用保存在项目内。工作区内的敏感文件、现有硬链接、IPC 端点和嵌套挂载须由宿主排除。其他平台、不可用的执行器、注入后端或越界 cwd 不执行受限命令。普通文件工具仍做真实路径检查。macOS 写入规则不隔离网络、其他服务、已加载扩展自身代码、宿主外部手动 Shell、应用会话与配置存储。自然语言模式不解析任意路径或更窄的子目录。

## bash 参数

- 公开参数只有 `command` 和可选 `timeout`（秒，允许小数）。`timeout` 必须有限、大于 0、最大 2147483.647 秒；省略时默认 120 秒。历史待批命令沿用[创建时契约](approval.md#契约版本)。
- 未知字段、空命令、空字节及非法超时在启动前拒绝。模型不能设置后端、环境或审批选项。
- 旧参数 `timeout_sec` 只允许从结构完整的历史审批读取，必须是范围内正整数，保留原参数及历史 token；新请求不接受。

## 输出采集与截断

- 默认使用异步 stdout/stderr 管道，按回调接收顺序汇入同一增量 UTF-8 累积器，不承诺两个流的操作系统全局写入顺序。
- 增量 UTF-8 解码，跨块中文/emoji 保持完整，非法字节替换为 `�`，开头的 UTF-8 BOM 按 Pi 规则消耗。原生命令确实输出其他编码时，用 `AGENT_BASH_FALLBACK_ENCODING` 显式指定整个输出流的兼容编码（如 `gbk`），不自动猜码。
- 工具只返回尾部最多 2000 行或 51200 字节，先达到者生效；优先保留完整行，仅超长末行允许部分截取。
- 正常短输出不创建日志；超过原始字节、解码字节或行数阈值时创建单个 `li-agent-bash-*.log`，保存经宿主过滤的合流字节。应用绑定的 Bash 在写入内存、推送更新及写日志之前过滤已配置且至少 8 个字符的模型密钥，覆盖原值、常用 URL 编码与 Base64。按原始接收字节计算硬上限，异常中断可丢弃末尾待识别的分片。直接调用无宿主配置的底层后端没有此过滤。短值、其他秘密、任意变形和图片不在保证范围。结果的 `full_output_path` 是该日志的绝对路径；正在执行的截断快照可以读取同一路径，结束时冲刷关闭。
- 日志创建、写入、flush 或 close 失败会报告失败，不发布虚构路径。日志位于系统临时目录，正常结束、超时或取消后保留；BashOptions.max_output_bytes 限制单次原始输出，默认 64 MiB，超过即终止并报告失败。没有跨调用总配额、轮转或自动清理。
- 运行时按 dirty 标记最多约每 100ms 发布有界快照；最后一块后静默仍更新，收尾强制最终快照并停止计时。
- Bash 折叠显示最近 5 个视觉行和此前省略量；展开保留完整参数与实际尾部结果；截断范围/部分末行、完整日志入口和耗时独立显示。

## 进程与取消

- Windows 使用 Job Object（含 kill-on-close）拥有整个进程树；POSIX 使用独立进程组，正常退出、SIGTERM、SIGHUP 走取消收尾。
- 应用保留 `PYTHONIOENCODING=utf-8`、`PYTHONUNBUFFERED=1` 适配，其余环境从应用继承。默认情况下工作区仅作为 Bash 的初始目录，项目内写入模式另见上文。
- 父退出后按 100ms 管道空闲宽限结束，持续输出重置宽限；读任务停止后关闭句柄。
- 取消即使日志 close 失败也继续传播并附带不确定性，不伪装成可恢复的工具失败结果；未确认结果按未决工具处理，不自动重放。

## Shell 选择

按以下顺序选择：显式绝对路径（`AGENT_BASH_PATH` 或应用注入）→ Windows 已知 Git Bash 位置/PATH（保留通过 Git cmd 目录定位相邻 bin 的兼容规则，优先于旧 WSL）→ Unix `/bin/bash`、PATH 上的 bash/sh 回退。

普通 Shell 使用 argv 的 `-c`；Windows 旧 WSL 入口使用 `-s` 和 stdin，并在 WSL 内以同一 POSIX 后端监督进程，防止父退出导致桥接断开、后代尾部丢失。该分支要求 WSL 内 Python 3.12+、`wslpath` 及可访问的应用安装目录；缺少时明确失败，可改用 Git Bash。WSL 环境变量传递遵循 `WSLENV`。

<a id="tool-environment"></a>

## 工具子进程的环境

- 工具运行前从用户 settings.json 读取 providers 的 apiKeyEnv 名称。设置文件缺失时采用内置列表，读取或解析失败、凭据引用非法时停止创建 Bash 或 rg 进程。离线导出仍尽量遮盖可解析的凭据。
- Bash 在调用纯 spawn_hook 前和取得最终上下文后，按名称忽略大小写删除 AGENT_API_KEY、AGENT_RPC_TOKEN、LI_AGENT_TAVILY_SEARCH_KEY、LI_AGENT_DEEPSEEK_SEARCH_KEY 和用户声明的凭据变量。普通模式保留其他构建环境。审批摘要使用实际交给后端的环境。
- grep 和 find 通过绝对路径运行 rg，只传系统中已有且未声明为凭据的 SYSTEMROOT、HOME、USERPROFILE、XDG_CONFIG_HOME。ls 不启动 rg。
- 该策略只限制这些入口显式传入的变量。未声明的凭据别名、磁盘文件、Shell 启动脚本、进程内受信代码及其他进程入口不在此保证内。

## 应用注入（BashOptions）

Linux 工作区受限模式可设置 sandbox_max_processes、sandbox_file_bytes 和 sandbox_tmp_bytes。分别通过系统 prlimit 限制实际用户的进程数量和单个文件字节数，并用 Bubblewrap 限制 /tmp 的容量。均为可选正整数，临时目录容量需按系统页对齐，变更会影响审批绑定。指定限制但无法应用时拒绝运行。进程计数可能受同 UID 的其他程序影响。单文件限制不能约束整个工作区的总写入量。

将旧导入 `coding_agent.core.tools` 改成 `coding_agent.host.tools`，可继续使用 `build_default_registry`、`BashOptions`、`create_bash_tool`、`create_local_bash_operations`。registry 的 `bash_options` 或应用 Config 的 `bash_options` 接入同一工厂。这不是新的模型参数或环境配置入口。

- `shell_path`：应用指定 Shell；优先于后端默认及普通配置，审批显示实际 Shell。
- `operations`：可替换的异步执行函数，接收 command/cwd、on_data、timeout、env、shell_path，返回 exit_code/timed_out；必须 await 字节回调以保留有界背压，并遵守超时/取消及上下文契约。这里只提供接口，没有 SSH/容器实现。
- `command_prefix`：前缀与原命令之间加换行，仅拼接一次。
- `spawn_hook`：同步、无副作用的上下文解析函数，接收并返回 command/cwd/env。只有应用显式声明 `spawn_hook_is_pure=True` 才允许调用；开发者负责纯度。不得在解析时启动进程或做外部写入。

原始和实际命令均检查安全规则。默认 ASK/DENY 不调用真正的执行后端；前缀或纯 hook 引入 ASK 时也暂停。审批 token 绑定会话、原参数、工作区、实际 command/cwd/shell、完整 env 的摘要及 operations 身份；批准落盘后直接使用已绑定上下文，不为执行再运行 hook。

## 安全规则

执行前检查命令规则，按 DENY、ASK、ALLOW 的优先级处理。直接使用 `npm i` 和 `npm install` 都归入 ASK。默认 ASK 返回 `requires_approval`，命令不会启动；DENY 始终拒绝。文件工具的路径检查与 Bash 的命令规则**不构成文件系统沙箱**：命令仍可能访问工作区之外的路径。审批流程见 [审批契约](approval.md)。
