# Li-Agent

Li-Agent 是自研终端编程助手。Python 3.12+ + OpenAI Chat Completions 兼容接口，目标是直接操作本地仓库：读文件、改代码、跑命令，跑到测试变绿为止。

已实现配置读取、CLI、工具注册与工作区绑定、状态结构、重复动作检测，以及 read、edit、write、bash 工具和路径、命令安全检查。兼容接口的流式适配与 Agent 主循环已接通消息、模型、工具执行和结果回灌，支持 token 统计、步数上限、无进展停止、保留完整历史的截断与自动摘要，以及逐步保存和受保护的会话恢复。已有单任务可复跑评测闭环；run/resume 支持实时正文与工具状态，chat 支持持续对话及绑定具体 Bash 请求的人工审批。

read、edit、write 的目标路径受工作区检查。write 接受完整 UTF-8 文本，创建缺失的父目录或原子替换已有文件。局部替换使用 edit。bash 使用 Bash 语法，以工作区作为初始目录，执行前进行命令规则检查。当前机制不构成文件系统沙箱。需要审批的命令返回 requires_approval，尚未执行；用 /approval 或 approval ID 查看，再显式决定。DENY 规则不能被批准覆盖。

## 定位

投 Agent 开发岗的主力项目。面试深聊的是 agent runtime 的实现取舍，不是功能数量。所以本项目刻意不堆功能，只把内核做透。

## 目录职责

源码采用 `src/` 布局，三个 Python 包共用一个项目配置，依赖方向为：

```text
coding_agent -> agent_core -> agent_ai
      └────────────────────> agent_ai
```

`coding_agent` 组装具体模型与工具，`agent_core` 通过注入的模型流和工具接口运行。
文档入口见 [文档导航](docs/README.md)，完整目录和模块边界见 [架构说明](docs/design/architecture.md)，产品范围见 [功能清单](docs/product/features.md)。

每天开工按 [每日任务规则](docs/tasks/README.md) 创建或续写 `docs/tasks/YYYYMMDD-tasks.md`，记录当日范围、工期、完成情况及临时新增；首份台账见 [2026-11-09](docs/tasks/20261109-tasks.md)。

当前 Skills 三天计划见 [11-15 任务](docs/tasks/20261115-tasks.md)、[11-16 任务](docs/tasks/20261116-tasks.md)、[11-17 任务](docs/tasks/20261117-tasks.md)：首日六项基础实现和适用验证已获审核（2026-11-20），真实自动/显式隐藏调用与重定向 CLI 已通过；后两日继续补齐模块及验收交付，仍待开始。详见[首日交付报告](docs/reports/20261115-skills-first-day.md)。排期快照为 main/beb7e66；此前 Bash 已审核提交，见 [11-14 台账](docs/tasks/20261114-tasks.md)。旧交接、失败证据及独立改动保留，父级完成统计不因排期提升。

| 路径 | 职责 | 谁来写 |
| --- | --- | --- |
| `src/agent_ai/openai_compatible.py`、`types.py` | 模型调用、流式分片累积、统一事件与用量结构 | 必须自己写 |
| `src/agent_core/loop.py`、`state.py` | 通用主循环、终止条件、无进展检测与状态 | 必须自己写 |
| `src/agent_core/tools.py` | 通用工具类型与注册表 | 必须自己写 |
| `src/coding_agent/app.py` | 组装模型、工具与运行时，后续接入会话等应用能力 | 必须自己写 |
| `src/coding_agent/core/tools/` | 编程工具定义、默认工具集与执行（read / edit / write / bash） | 必须自己写 |
| `src/coding_agent/core/context.py` | 上下文压缩（截断 / 摘要 / 可选检索召回） | 必须自己写 |
| `src/coding_agent/core/safety.py` | 危险命令审批、路径白名单 | 必须自己写 |
| `src/coding_agent/core/session.py` | session 持久化、崩溃恢复 | 必须自己写 |
| `src/coding_agent/__main__.py`、`cli/` | 启动入口、参数解析、终端展示 | 可借 AI，审后接受 |
| `tests/ai/`、`tests/agent_core/`、`tests/coding_agent/` | 分层测试与应用组装验证 | 随实现补充 |
| `evals/` | 评测任务集与 runner | 必须自己写 |

判断标准只有一条：**这段代码将来会不会被问到「为什么」**。会，就自己写。

## 硬约束

- 不用 LangChain / LlamaIndex，agent loop 裸写
- 全异步：`asyncio` + `openai.AsyncClient`
- 终端渲染用 `prompt_toolkit` + `rich`，不自研
- 不上类型体操，`dataclass` + 少量 `Protocol` 就够
- 状态集中在一个 `AgentState` 结构体里，不散在十几个变量中

## 跑起来

面向使用者的完整操作说明见 [产品说明书](docs/product/manual.md)，包含安装配置、日常操作、命令速查和排障。

```bash
cp .env.example .env        # 填 AGENT_API_KEY、AGENT_BASE_URL、AGENT_MODEL
uv sync --extra dev
uv run python -m coding_agent run "把 tests 里失败的用例修好"
# 也可以使用安装后的命令：
uv run li-agent run "把 tests 里失败的用例修好"
uv run --extra dev pytest -q
```

`uv sync --extra dev` 会将三个源码包以可编辑模式安装，并安装测试依赖。
`run` 默认创建会话并打印 session_id，展示停止原因、累计步数和 token 统计，默认逐片输出 assistant 正文，并在 stderr 显示等待模型、工具动作、结果摘要、耗时和错误；最终汇总不重复正文。正文保留 Rich 标记和 emoji 原文，不展示 reasoning。`--no-stream` 恢复仅最终结果的展示，`--verbose-tools` 显示工具完整返回与参数（工具自身的截断仍有效）。模型正常结束时退出码为 0，运行未完成时为 1；配置、存储、锁冲突或恢复拒绝等已捕获错误返回 2。模型正常结束不代表修改已经通过测试，仍需检查任务结果。

会话默认保存到启动目录的 `.agent-sessions/`，可通过 `AGENT_SESSION_DIR` 或 `--sessions-dir` 指定。以下命令中的 SESSION_ID 使用 run 输出的实际 ID：

```powershell
uv run li-agent run "修改并验证代码" --workspace . --max-steps 10
uv run li-agent sessions
uv run li-agent sessions --workspace .
uv run li-agent tree --workspace D:/test/agent-playground
uv run li-agent name SESSION_ID "修复搜索功能"
uv run li-agent fork SESSION_ID
uv run li-agent history SESSION_ID
uv run li-agent fork SESSION_ID --turn 1
uv run li-agent history SESSION_ID --messages
uv run li-agent history SESSION_ID --all
uv run li-agent fork SESSION_ID --node 3
uv run li-agent fork SESSION_ID --message 4
uv run li-agent fork SESSION_ID --message 4 --summary
uv run li-agent fork SESSION_ID --turn 1 --summary
uv run li-agent compact SESSION_ID --focus "保留接口名称和未完成事项"
uv run li-agent export SESSION_ID conversation.html
uv run li-agent export SESSION_ID conversation.jsonl
uv run li-agent import conversation.jsonl
# 显式迁移工作区绑定
uv run li-agent import conversation.jsonl --workspace D:/test/agent-playground
uv run li-agent show SESSION_ID
uv run li-agent diagnose SESSION_ID
uv run li-agent resume SESSION_ID --max-steps 40
# 自定义存储目录时，各命令均可传 --sessions-dir D:\agent-sessions
```

`--max-steps` 是本轮请求步数上限，恢复沿用本轮已用步数，不归零；单轮旧会话行为与原来一致。resume 使用保存的原始任务和绝对工作区，保留完整消息、用量、近期动作及已成功生成的摘要；摘要已报告用量不会重复计入。已完成的会话直接展示保存结果，不再请求模型。sessions 和 show 无需 API key，也不请求模型。

在交互式终端运行 `uv run li-agent chat --workspace .`。Enter 提交，Ctrl+J 插入换行，空白输入时可用上下键浏览本会话的输入历史。输入 `/help` 看命令，输入 `/` 后按 Tab 补全。

使用 `uv run li-agent chat --temporary` 或 `uv run li-agent run "任务" --temporary` 可将会话记录保存在内存中。临时模式仍会实际操作工作区文件。进程内支持追问、命名、分叉、导入和显式导出，退出后可通过已导出的文件另行导入。

运行过程中可继续编辑输入。普通消息或 `/steer <消息>` 会在当前模型响应及已请求的整批工具结束后进入。方向调整沿用本轮步数预算。`/follow <消息>` 在当前工作正常完成后作为下一轮执行。空闲时也可先排队，再提交主任务。

- `/session` 查看会话 ID、工作区、停止原因与累计用量。
- `/pending` 查看尚未消费的方向调整和后续消息。`/take [steer|follow]` 将一条排队消息放回输入区，默认先取方向调整；`/clear-queue` 显式清空队列。
- `/resume` 在当前进程恢复适用的未完成轮次，支持临时会话。审批、无进展和未决工具状态继续受原恢复规则约束。
- `/approval` 展示待审批命令、工作区、Bash 路径和绑定标识；`/approve TOKEN` 批准这一条命令并继续，`/reject TOKEN` 不执行该命令并让模型改用其他方案，`/cancel-approval TOKEN` 保留暂停且不请求模型。普通 resume 不处理审批。批准执行前先保存日志，中止或结果未确认时禁止重放。同批其他工具不会被此次批准自动执行。
- `/sessions` 列出当前工作区的会话，显示名称和停止状态，最近修改的在前。
- `/tree` 按来源关系展示当前工作区的会话分支，标出当前会话、来源轮次和停止状态。使用 `/open <ID>` 切换，`/history` 查看可分叉轮次。
- `/name <名称>` 命名当前会话，支持中文和空格，最多 80 个字符。
- `/new` 切换到新会话，提交第一条任务时才创建记录。
- `/open <会话 ID>` 打开已完成会话；也可启动时传 `chat --session <会话 ID>`，ID 可由 `sessions` 查到。追问沿用保存的工作区。
- `/open last` 打开当前工作区最近修改的会话。启动时可用 `chat --continue --workspace .`；该工作区暂无会话时进入新会话。未完成的会话会提示使用 resume。
- `/fork` 从当前已完成会话末尾创建并切换到新会话，复制完整历史、名称、累计计数及摘要。新会话沿用原工作区，后续命令操作同一份项目文件。
- `/history` 列出已完成轮次的编号和任务摘要，`/fork 1` 从第一轮末尾创建并切换到新会话。分支使用所选轮次末尾的历史、摘要、步数和用量，继承当前显示名称。
- `/history --messages` 列出历史用户消息（含方向调整）的全文和消息编号。`/fork --message 4` 选择其中编号为 4 的消息，创建并切换到待编辑分支，把原文放回输入区；修改并提交后才请求模型。编号是完整历史的位置，工具请求和结果也占位置，因此不一定连续。
- `/history --all` 浏览全部消息节点的角色、内容摘要及可选状态。`/fork --node N` 从安全节点创建并切换分支，可加 `--summary`；`--node`、`--message` 和轮次选择互斥。用户节点取回原文，助手回复或完整工具批次末尾接受新的继续要求；工具请求及批次中间结果不可选。
- 中间节点的分支保存为 navigation，等待显式提交，不自动运行；可以退出后重开，也可用 `/open` 切回其他已完成分支。此时 `resume`、`compact` 和工具执行会被阻止。中间节点继续沿用原轮剩余预算，正常完成的回复后追加要求获得新轮预算。分支树与 show 展示来源节点编号。
- 待编辑分支可以退出后用 `/open <ID>` 或 `chat --session <ID>` 重新打开取回原文；不能用 `resume` 自动执行原文，也不能在提交前 compact。只有明确提交的修改会保存，尚在输入区的编辑仍是进程内草稿。
- `/fork --message 4 --summary` 或 `/fork 1 --summary` 在分叉后显式请求模型整理源分支后续探索。新分支先创建；摘要失败或 Ctrl+C 中止时分支和原文仍保留，可用 `/branch-summary` 重试，成功后该命令只展示已有摘要，不重复请求。普通 `/fork` 保持离线行为。
- 跨分支摘要独立保存来源会话、消息范围、模型、结果及已报告用量；`show` 和 HTML 导出也可查看。摘要作为历史数据进入上下文，不表示文件已恢复或工具已重放；摘要和用量在重开后保留，缺失用量明确标记。它与 `/compact` 的当前分支历史摘要分别保存，两者都计入输入预算。
- `/export 路径.html` 导出可离线浏览的会话页面，`/export 路径.jsonl` 导出结构化日志。路径可包含空格，直接输入完整路径即可。
- `/import 路径.jsonl` 校验并保存为新会话，显示 ID 与工作区，随后可用 `/open 新ID` 打开已完成会话。
- `/compact [保留重点]` 主动请求模型整理历史摘要，保留初始任务和最新完整消息组，随后可继续追问。Ctrl+C 可中止摘要请求。
- `/exit` 或 EOF 退出。等待输入时 Ctrl+C 清空编辑。运行中 Ctrl+C 停止当前任务，清理结束后返回输入。可输入 /new 开始新任务，或退出后用 resume 续跑适用的会话。有未决工具记录时，先核对工作区。

中止后，尚未消费的队列仍可查看和取回，正在编辑的草稿会回到输入区。新用户消息保存成功后才从队列移除。遇到审批、无进展或未决工具状态时，队列保留并等待用户处理。切换或新建会话前先取回或清空队列。队列属于当前进程，正常退出时会显示未消费内容。

应用层已提供 `coding_agent.app.submit_turn(session_id, prompt, config)`：正常完成后先保存新要求，再沿用历史执行；累计步数与 token 保留，新轮获得独立步数预算。对于显式创建的待编辑分支，此入口保存原文的修改后继续所选消息所在的轮次。未完成任务仍使用 `resume_task`，审批、无进展和未决工具状态不能通过提交新轮绕过。Python 调用与终端 chat 共用此入口；见 [Day 5 第一小步](docs/history/archive/day05-log.md)。

会话名称以独立记录追加到日志。未命名时，列表显示首条任务的前 80 个字符。离线 `name`、`sessions`、`show` 均可在无 API key 时使用。`sessions` 默认列出所有可读会话，`--workspace` 按绝对工作区精确筛选；未筛选时损坏会话显示为 unreadable。

`diagnose SESSION_ID` 离线展示停止原因和安全建议、工作区有效性、本轮与累计步数、完整快照用量、未决批次、消息与工具统计、摘要覆盖范围及失败工具消息位置，不展开正文或工具参数。`/session` 使用同一诊断并另外显示当前进程配置，`show` 保留原有快照查看并附加诊断，显示时过滤已知凭据。新的主模型请求会保存模型 ID、步数和当时发送视图的粗估输入量、预算及输出上限；旧日志未知字段显示 unknown，最后一次请求粗估不表示模型窗口，也不表示压缩或新消息之后的当前占用。记录不包含 API key、端点、提示正文或工具参数，诊断本身不请求模型或自动恢复任务。

离线 `tree` 展示存储目录中的分支关系，也可用 `--workspace` 筛选。导入会话作为独立来源展示，其后创建的分支挂在该导入会话下面。来源位于筛选范围外时标注“来源不可见”，循环来源关系会截断重复连接并标注。

离线 `fork SESSION_ID` 创建独立会话并输出新 ID，随后可用 `chat --session 新ID` 继续。`show 新ID` 显示来源 ID。分叉要求源会话已完成、工作区有效且进程锁可获取；发布完整新日志需要会话存储目录支持硬链接。

离线 `history SESSION_ID` 可查看轮次，再用 `fork SESSION_ID --turn 轮次` 选择历史点。`show 新ID` 显示来源会话与轮次。历史点分叉沿用当前工作区的文件内容。

离线 `history SESSION_ID --messages` 可查看用户消息，再用 `fork SESSION_ID --message 消息编号` 创建待编辑分支（不能与 `--turn` 同用），随后用 `chat --session 新ID` 修改提交。分支只保留截至所选原文保存时的日志，不包含该消息之后的回复或摘要；原文标为待提交，不会自动执行。首次消息从零步开始；追问保留其新轮预算，方向调整保留原轮剩余预算。计数沿用所选历史点，不代表所有分支的合计费用。消息分叉同样要求源会话正常完成，不恢复文件系统，也不会重放历史工具。验收见 [Day 8 第一小步](docs/history/archive/day08-log.md)。

加 `--summary` 会请求真实模型。消息选择的摘要从该条用户原文开始，到分叉时源分支末尾；轮次选择从该轮末尾之后开始，不重复总结共同前缀。分支来源以零起点、左闭右开的消息范围显示，并校验源历史的冻结前缀。来源丢失或改变、请求或候选摘要超预算时明确失败，不自动截断来源或扩大预算。失败不妨碍打开分支，已报告的摘要用量累计到目标分支，源会话不变；默认从末尾分叉通常没有新增历史可摘要。跨会话的任意分支切换摘要仍待消息节点导航阶段交付。

导出命令在无 API key 时也可使用。HTML 包含正文、工具调用与结果、摘要和未决工具提示；JSONL 保留完整有效日志字段，包括 reasoning_content。输出过滤当前环境和 .env 中的 AGENT_API_KEY，以及 sk- 形式字符串。导出到已存在的目录中，文件后缀须为 .html 或 .jsonl，目标应位于会话存储目录之外。已有目标文件会保留。文件采用同目录临时文件和硬链接发布，输出目录须支持硬链接。可以先打开导出的 HTML 核对内容再分享。

导入接受本项目格式的完整 UTF-8 JSONL，兼容格式版本 1 和 2，上限为 32 MiB。导入会验证快照递增、消息与工具配对和摘要边界，过滤已知凭据，使用新 ID 保存并记录来源 ID。原有停止原因和未决状态继续受恢复规则约束。默认保留日志中的工作区；`--workspace` 可显式更新路径绑定，项目文件需已存在于目标目录。导入命令可离线使用。

`compact SESSION_ID --focus "保留重点"` 使用当前模型请求摘要并保存到原会话，需要有效 API 配置。摘要和保留消息须满足输入预算，原始历史仍可读取。摘要请求已报告的用量计入累计 token，主循环步数沿用原值。失败时保留已有摘要，记录错误；未决工具、审批和无进展状态须先按恢复规则处理。

环境变量优先于启动目录的 `.env`。若终端继承的旧密钥影响了中转站配置，可在 PowerShell 中清除该变量，让应用读取 `.env`。当前中转站 `agi.tongji.edu.cn` 在 Windows 系统代理下曾返回访问拒绝，以下启动方式已通过连通性检查。

```powershell
Remove-Item Env:\AGENT_API_KEY -ErrorAction SilentlyContinue
$env:NO_PROXY = "agi.tongji.edu.cn"
uv run li-agent chat
```

`run_task / resume_task / submit_turn` 支持可选的同步或异步 `on_event(event)` 回调，订阅正文分片、完整响应、工具开始/结束、轮次和运行结束以及错误。事件携带运行 ID、会话 ID、累计步数和序号，工具事件携带调用 ID、结果及耗时。事件契约及保存边界见 [运行事件](docs/spec/runtime-events.md)；CLI 消费工具更新快照及最终结果；Bash 使用合流尾部输出，100ms 尾沿更新、最终/取消快照与最近 5 个视觉行展示已接入，完整路径/警告/耗时独立，适用证据见[对齐映射](docs/reports/20261113-bash-alignment.md)。

工具批次执行前先写入并 fsync 执行前记录，整批完成后再保存配对完整的快照。如果写文件已经发生，但取消、崩溃或磁盘错误使结果未保存，resume 会拒绝自动重放；show 可查看 pending_step 与计划工具名称，需人工核对。requires_approval 和 no_progress 停止也不能靠 resume 绕过。新会话使用 v2 JSONL 日志和进程文件锁；残缺尾行可恢复，完整损坏记录会报错。旧 v1 快照仍可读取，但没有可用工作区/执行日志时禁止自动续跑；系统不承诺外部工具副作用恰好执行一次。

应用默认在每次模型请求前检查上下文，按完整消息组删除最旧的可删内容，保留全部 system、初始任务和最新组及对应 reasoning。完整历史留在状态中；固定内容仍超预算时以 `context_overflow` 停止，不发送下一次请求，也不增加请求步数。

`AGENT_BASH_PATH` 可指定 Bash 的绝对路径，例如 Windows 上的 `D:/Git/bin/bash.exe`。留空时，Windows 依次检查 Program Files 中的 Git Bash、PATH 中 Git 的同安装目录、PATH 中的 Bash。PATH 回退可识别旧 WSL 启动器，以 -s/stdin 传命令并在 WSL 内复用 POSIX 后端监督，需要 WSL Python 3.12+ 和 wslpath；其他平台先检查 /bin/bash，再查 PATH Bash，最后回退 sh。找不到 Bash 时，工具会提示如何配置。

stdout/stderr 使用异步管道按接收顺序合流，默认增量 UTF-8，非法字节替换；`AGENT_BASH_FALLBACK_ENCODING` 仅显式选择整个流的兼容编码（如 gbk），不自动猜码。公开参数为 command/可选 timeout（秒，允许小数，省略无超时）；只返回尾部最多 2000 行或 51200 字节，截断时提供系统临时目录中的单个完整原始日志路径，短输出不创建文件。日志关闭后保留，用户手动清理；历史超时兼容及平台范围见[说明书](docs/product/manual.md)。

模型请求带有系统提示，说明工作区、操作系统、可用工具和 Bash 环境。规则先从 `~/.coding-agent/` 加载，再从最近的 Git 根目录向下加载到工作区。工作区不在 Git 仓库内时只检查工作区本身和用户目录。每个目录按 `AGENTS.md`、`AGENTS.MD`、`.AGENTS.md`、`CLAUDE.md`、`CLAUDE.MD` 的顺序选第一个有效候选。越接近工作区的规则优先，解析后的同一文件只加载一次，指向作用域外的链接会被跳过。

规则须为 UTF-8，可带 BOM。规则与工具 Schema、历史消息共用输入预算。默认流式 CLI 在首次主模型请求前显示已加载路径。规则在每次运行、恢复或继续对话时重新读取，恢复和追问使用会话原工作区。运行时将规则组装到请求视图，保存会话时沿用原始对话历史。

设置 `AGENT_DISCOVERY_TOOLS=true` 可启用工作区浏览工具。默认关闭。将 ripgrep（`rg`）加入 PATH 后即可使用 `grep` 和 `find`。

- `grep` 搜索文件或目录中的文本，返回相对路径、行号和匹配行。支持正则、字面匹配和忽略大小写。直接指定文件会搜索该文件。
- `find` 按区分大小写的 glob 递归查找文件。示例为 `*.py` 和 `src/**/*.py`。输出路径相对于搜索目录。
- `ls` 列出一层目录，按名称排序，显示点文件，目录名带 `/`。

递归搜索由 ripgrep 应用忽略规则（包括 `.gitignore`），跳过 `.git` 和链接目录。结果按条数和约 12 KB 限制，达到上限时有提示。搜索无匹配时返回成功和明确提示。

`AGENT_USE_SUMMARY` 默认 true，超预算时尝试生成事实摘要，后续只摘要新增的历史范围并复用已有摘要。摘要作为 user 数据消息加入发送视图，保留原始完整历史；来源超限、生成失败或摘要过大时回退到截断。同一失败范围不会反复发起摘要请求，已报告的摘要用量并入总用量；设为 false 时保留已有摘要，超预算时只做截断。手动 compact 可显式请求生成摘要。

`.env` 支持 `AGENT_CONTEXT_TOKEN_BUDGET`（默认 40000）、`AGENT_MAX_OUTPUT_TOKENS`（4000）和 `AGENT_CONTEXT_SAFETY_MARGIN`（4000）。有效输入预算为总预算减去输出上限与安全余量，默认 32000；输入计数使用 UTF-8 字节数加封装余量粗估。该值是开发预算，不是模型窗口或精确 token 数，预算校准与 tokenizer 留待后期。输出上限通过 API 的 `max_tokens` 参数执行；配置不合法时 CLI 返回 2，达到生成上限时运行以 `model_length` 停止。

`tests/ai/test_openai_compatible.py` 使用已配置的真实兼容接口，覆盖文本与用量、鉴权失败、两个工具调用和结果回传，以及提前关闭流、主动关闭真实 HTTP 响应后的资源释放。`tests/coding_agent/test_loop_live.py` 覆盖读改验证、步数上限、重复动作、工具错误回传、审批后停止同批后续调用、缺参、错误类型、未知工具、额外工作区参数拦截及取消传播；也检查入口参数和不可达端点。CLI 有真实调用测试。配置 `AGENT_API_KEY`时运行真实服务测试会实际请求接口；未配置时对应测试会跳过，本地参数校验和不可达端点测试仍会执行。

## 评测

```powershell
uv run python -m evals.runner --list
uv run python -m evals.runner --only 001-sum-off-by-one
```

runner 复制原 fixture 到独立工作区，复用真实 Agent，再限时执行独立验证命令。通过率、全部任务的平均步数与输入/输出 token、失败证据保存在 `evals/results/run-*/summary.json`，每条还保留工作区和会话；重复执行重新复制原件。默认组保留一条求和修复任务；另有 [Aider Polyglot Python 选定子集](evals/tasks/aider-python/README.md)，可用 `--tasks evals/tasks/aider-python` 运行 5 条公开任务。首轮结果和产品问题见 [公开子集报告](docs/reports/day4-public-eval.md)。字段、固定统计口径和退出码见 [评测任务说明](evals/tasks/README.md)。

## 实现顺序

1. 已完成：read、edit、write、bash 工具，以及路径和命令安全检查；Bash ASK 请求支持显式绑定审批。
2. 已实现 `agent_ai.openai_compatible.stream_chat()` 的异步事件流，并通过真实文本、工具调用、取消、提前关闭、主动断开真实 HTTP 响应和输出上限触发 length 的验证；非法 JSON、异常调用 ID、特定分片顺序等情况尚未做专项验证。
3. 已实现 `agent_core.loop.run()` 的最小闭环，由 `coding_agent.app` 组装，支持工具失败回传、审批暂停和明确的停止原因。
4. 已接入 CLI 实时正文、工具状态与最终汇总，以及 token 统计、步数限制与无进展检测。
5. Day 3 已完成：上下文预算、完整消息组截断、自动摘要缓存与用量统计，以及逐步保存、工作区绑定恢复和 run / sessions / show / resume CLI。会话通过执行前日志拒绝自动重放不确定工具批次。阶段记录见 [Day 3](docs/history/archive/day03-log.md)。
6. Day 4 已完成最小评测闭环与 5 条公开子集首轮验收，结果为 3/5。验收记录见 [Day 4](docs/history/archive/day04-log.md)；后续按 [Pi 产品复刻路线](docs/product/roadmap.md) 推进交互式产品能力。

新建、列出、查看和恢复会话已有命令入口；chat 可连续追问、切换到新会话或打开已完成会话。

## 验收线

1. 在真实仓库里完成三类任务：修 bug / 加小功能 / 跨文件重构
2. `evals/` 一键复跑，输出通过率、平均步数、平均 token
3. 能现场回答五个追问：上下文怎么切、工具失败怎么恢复、怎么防死循环、怎么保证改对文件、成本怎么控

## 不做

IDE 插件、多模型路由、RAG 知识库、Web UI、并行子 agent（有余力再说）。

## 参考

本项目架构参考 pi-agent（`earendil-works/pi`）的分层设计：模型层 `packages/ai`、通用 Agent 运行时 `packages/agent` 和编程应用层 `packages/coding-agent`，分别对应本项目的 `agent_ai`、`agent_core` 和 `coding_agent`。

在这一分层思路基础上，本项目使用 Python 实现模型适配、Agent 主循环、工具执行和安全检查，终端展示采用 Rich 与 prompt_toolkit。

11-10 01～05 已提交 `03d81ed`：已配置模型显式切换、403 边界与真实续跑、缓存/执行指标及 CLI 底栏；见 [Day 9](docs/history/archive/day09-log.md)与[使用说明](docs/product/manual.md#12-模型切换与运行指标)。

通用接口：使用 `AGENT_API_KEY`、`AGENT_BASE_URL`、`AGENT_MODEL` 指定 Chat Completions 兼容服务。三项均为必填，无默认端点/模型；旧配置名和旧模块已移除；见[配置说明](docs/product/manual.md#3-配置参考)。

审核登记（2026-11-14）：用户已审核通过本次 Bash 对齐及精确格式修正交付，并授权中文 commit；仅认可实际交付和适用证据，未覆盖不变。独立改动保留，不 push，实际提交以 Git 记录为准。
