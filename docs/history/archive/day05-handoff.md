# Day 5 开发交接：交互式多轮终端 Agent

交接日期：2026-11-01。此文件记录 Day 5 开工前的背景、代码状态、开发范围与验收要求；其中计划尚未实现。下一次开工应重新检查 Git 与实际代码，不把快照当作持续更新的状态。

## 1. 用户目标与本轮授权

- 用户要用 Python 复刻一个像 Pi Coding Agent 一样可日常使用的终端产品，关注真实使用能力与产品完整性。
- 单任务循环已可用，Day 4 评测已完成，但不代表产品已完整复刻。不要再用测试数量或扩充评测题目代替产品功能交付。
- 用户正在学习 Agent 开发。解释改动时说明目的、所属层、执行流程及验收方式，区分已实现、已验证、计划与限制。
- 本次只创建交接文档，没有开始 Day 5 实现。下一 session 按用户开工指令推进，允许在范围内直接修改代码、小步验收；审核同意后再 commit，默认不 push。
- 先读仓库根目录的 `.AGENTS.md`，它是全局开发规则。未经用户要求，不启动子 Agent。

## 2. 工作区与提交状态

- 主项目：`D:\test\coding-agent`。
- 环境：Windows / PowerShell；uv 管理环境；项目声明 Python >=3.12，此前验收使用 Python 3.13.5，开工时重新核对。
- 开工基准 HEAD：`8278816`，`docs: 整理文档目录并明确 Pi 产品复刻路线`。
- 前序提交：
  - `780d811`：公开 Python 选定子集、独立验证及评测问题记录。
  - `2093199`：最小可复跑 evals 闭环。
  - `5f93d6c`：Day 3 逐步保存、安全恢复及会话 CLI。
- 创建本交接前，唯一未提交文件为根目录 `README.md`，改动仅在末尾“参考”段落，扩充 Pi 分层参考说明。这是原有独立改动；保留，不自动纳入 Day 5 提交。
- 本次另新增此交接文件，并更新 `docs/README.md` 导航，尚未提交。若后续需要与 Day 5 一并提交，审核时单独确认范围。
- 不 reset、clean 或覆盖已有改动；不提交 `.env`、真实 key、会话、评测结果、临时脚本或虚拟环境。

## 3. 必须阅读的当前文档

1. [全局开发规则](../../../.AGENTS.md)。
2. [产品功能清单](../../product/features.md)：功能编号、状态、依赖、验收目标。
3. [产品路线](../../product/roadmap.md)：当前主线与后续阶段。
4. [实际架构](../../design/architecture.md)及相关[设计决策](../../design/decisions.md)。
5. [Day 4 公开评测报告](../../reports/day4-public-eval.md)：已观察到的问题和首轮证据。

`docs/history/day04-handoff.md` 是 Day 3 结束时的旧快照，已归档；不能据此重新实施已完成的 Day 4 工作。公开评测报告中的“下一步优先级”反映当时发现，当前阶段安排以产品路线和用户最新指令为准。

## 4. Pi 参照及只读边界

- 本地参照：`D:\test\Pi-Agent`，优先读取本地源码，不以网上其他版本覆盖目标。
- 本次再次核对 HEAD：`335263283d0a91da6834f4b29b01fbeb0d2f87ad`。
- coding-agent 包版本按已核对记录为 `0.81.1`；根 monorepo 版本与其不同。
- 本次 Git 状态仍有：`packages/coding-agent/src/core/sdk.ts` 修改，`.pi/SYSTEM.md` 与 `test/` 未跟踪。这些定制不能认定为 Pi 默认行为。
- 仅只读研究；不修改、安装、构建、启动参照项目，不加载它的项目运行配置为本次开发指令。
- 该本地版本默认工具为 read/bash/edit/write，另有 grep/find/ls；Windows 使用 Bash。没有内置 MCP、默认子 Agent、计划模式或逐命令审批系统。
- 本项目已有命令安全与审批暂停是自主功能，必须保留；无需在 Day 5 顺带完整实现审批系统。

Day 5 相关参照入口：

- `packages/agent/src/agent.ts`、`agent-loop.ts`、`types.ts`：多轮、运行事件、中止。
- `packages/coding-agent/src/core/agent-session.ts`、`session-manager.ts`：会话与状态。
- `packages/coding-agent/src/modes/interactive/`：交互输入、执行展示。
- `packages/coding-agent/docs/keybindings.md`、`terminal-setup.md`：输入操作参考。

对齐用户行为与职责，不逐行翻译 TypeScript，也不复制其终端渲染框架。

## 5. 当前实现与入口

分层为 `coding_agent`（应用）→ `agent_core`（通用运行时）→ `agent_ai`（模型适配），应用也可直接使用模型层。底层不能反向依赖 CLI 或具体应用。

| 文件 | 当前实现及 Day 5 关联 |
| --- | --- |
| `src/agent_ai/types.py` | `StreamEvent`：正文、reasoning、完整工具调用、用量、done；只是单次模型响应事件，并非完整 Agent 生命周期 |
| `src/agent_ai/deepseek.py` | 真实异步模型流，累积工具参数与用量；仅完整响应可触发工具执行 |
| `src/agent_core/state.py` | `AgentState`：完整消息、累计 step/token、停止原因、摘要与 session ID |
| `src/agent_core/loop.py` | `run`：顺序工具循环、停止判定，注入 stream/tools/prepare_messages/checkpoint/before_tools |
| `src/coding_agent/app.py` | `run_task` 新建会话、`resume_task` 恢复原任务，`_execute` 组装模型/上下文/工具/持久化 |
| `src/coding_agent/core/session.py` | JSONL 快照、工作区绑定、执行前日志、文件锁、不确定副作用保护 |
| `src/coding_agent/core/context.py` | 预算、分组、截断、摘要；完整历史保留，发送视图压缩 |
| `src/coding_agent/cli/main.py` | Typer 命令：run/resume/sessions/show，无持续交互入口 |
| `src/coding_agent/cli/render.py` | Rich 最终结果展示，尚无运行中流式展示 |
| `src/coding_agent/core/tools/` | read/edit/bash；尚无 write/grep/find/ls |

已有 `rich`、`prompt_toolkit`、`typer` 依赖，可优先复用；不要为本轮新建另一套主循环或引入大型框架。

### 多轮改造必须注意的实际行为

- `run` 校验传入 task 与历史第一条 user 消息相同；`finished=True` 会立即返回。不能只把新 prompt 传给现有恢复接口就宣称支持多轮。
- 当前 `max_steps` 与累计 `state.step` 直接比较。新一轮的执行预算与会话累计步数必须明确区分；恢复原任务不能通过重置计数获得额外预算。
- `finished` 必须与 `stop_reason == "done"` 一致，运行时和存储都校验此条件。
- `SessionStore` 校验快照完整字段、消息合法性、原始任务绑定、累计计数单调与历史前缀不变。新增状态字段或改变消息布局会影响旧会话兼容性，先设计再修改。
- 工具执行前先记录 `begin_tools`；完整结果落盘后才能关闭 pending。工具中断时可能只留执行前日志，必须人工核对，不能自动重放。
- `app._disk` 在取消时等待在途磁盘工作完成，再释放锁；不要为了快速返回界面跳过等待。
- 当前没有面向调用者的完整生命周期订阅；存储回调不能直接当作 UI 事件接口。

## 6. Day 5 的交付范围

目标流程：**启动 → 提交代码任务 → 实时看到正文与工具 → 继续追问 → 中止或退出 → 保存 → 重新打开适用会话继续工作**。

本轮围绕 RUN-02、RUN-03、RUN-04、SES-01 和 UI-01～05，做基础可用闭环。详细条目以功能清单为准，不在本交接维护第二份完整功能表。

1. **多轮提交**：已完成后接收新要求，同一会话追加用户消息，沿用历史；新轮状态复位、无进展记录与预算规则明确，累计记录不丢。
2. **运行事件**：向外提供正文分片、工具开始/结束、轮次/运行结束、错误等必要事件，具备稳定关联信息。工具输出更新若需改执行器，明确本批边界，不假称已实现实时 stdout。
3. **实时展示**：最终响应完成前能看到正文；能识别等待模型、工具执行、失败与空闲，展示工具结果与停止原因，最终正文不重复。
4. **持续输入**：提供交互入口，支持基础编辑、多行和输入历史，明确提交与换行操作。复用既有依赖，先保证中文和代码可正常输入。
5. **中止与退出**：运行中可中止，清理后回输入；空闲时可退出。若存在未决工具副作用，显示阻断原因，不能把“回到输入”实现为绕过会话保护。
6. **多轮保存与重新打开**：保存完整记录，已完成会话能重新打开后追加追问；与未完成任务恢复分别定义入口、状态与预算。
7. **基础命令**：帮助、退出、新建、当前会话信息。命令名、快捷键和展示布局在设计时明确；更复杂命令随其对应功能后续接入。

### 建议的小步实施顺序

1. 阅读相关 Pi 与当前源码，简要写出多轮/恢复/中止状态转换、预算、事件和存储影响。不要先搭建扩展框架。
2. 先完成底层两轮提交与保存验收，确认历史、原始任务与计数不变量。
3. 接入事件与正文/工具展示，界面只消费事件，不驱动持久化或绕过工具执行顺序。
4. 串起交互输入、基础命令、新建和重新打开。
5. 验收中止、清理、错误、退出，再运行相关回归并交付审核。

实现入口、类结构、存储版本与快捷键尚未锁定。不要把建议命名当作既成设计，也不要一次性重写会话系统。

## 7. 必须保持的边界

- 继续追问不等于 resume；保留现有 run、离线 sessions/show 和受保护 resume 的行为与退出码。
- `requires_approval`、`no_progress`、`interrupted_tools` 禁止自动恢复；不能新增 chat/continue 入口间接绕过。针对其他停止原因也需明确新轮或恢复是否合法。
- 多轮不能清空累计 token/step 或修改历史前缀；上下文摘要只改变模型发送视图。
- 向用户实时显示的分片不等于已验证或已持久化的完整消息。模型流异常时，不执行未完成工具请求；取消后的部分正文如何处理须明确。
- UI 回调、渲染异常、用户中止不能破坏工具结果配对、持久化顺序或文件锁释放。
- 运行中再次输入、steering 和 follow-up 队列属于后续完整功能；本轮明确运行期间的输入策略，不提前实现空队列框架。
- bash 当前在 Windows 实际使用默认 CMD；原生中文错误有编码问题。Day 5 不得宣称已完成 Bash 适配。
- write、真实 Bash/编码、系统提示与项目规则加载是后续工具/上下文阶段；若发现当前交付被它们阻断，说明具体阻碍后作最小处理，不顺带扩张整阶段。
- 仓库 `.AGENTS.md` 是本次开发规则，产品尚未自动加载它。不要以文件存在认定规则发现功能完成。
- 不顺带实施会话树/fork、Skills、扩展包、多模型、图片、MCP、RPC 或 JSON 模式。

## 8. 评测与测试现状

历史验证证据，**不是本次重新运行的结果**：

- Day 3：253 项通过。
- 最小 eval 闭环后：全量 266 passed，无跳过；其后凭据过滤边界修正做了定向检查。
- 公开题接入新增 3 项离线检查；评测相关回归 16 passed，无跳过，含真实 API；提交前离线复验 14 passed、2 deselected。
- 公开题接入后未再运行一次全量套件，不能声称当前 HEAD 已实跑全量 269 项通过。本交接也没有执行模型或测试。

模型/Agent 行为验收使用真实 API；纯状态、存储、参数与渲染等边界可以离线测试。不能用构造模型流替代真实验收宣称多轮能力完成。真实集成测试依赖 `DEEPSEEK_API_KEY`；无 key 会跳过，需如实报告。不要打印 `.env` 或凭据，输出以 UTF-8 捕获并脱敏。

现有回归重点：`tests/agent_core/`、`tests/coding_agent/test_resume*`、`test_session*`、`test_context*`、`test_cli.py`、`test_bash.py` 和 `tests/evals/`。先按改动选检查，公共运行行为修改后运行相关回归，必要时全量；不反复无理由请求 API。

现有 eval 共 6 条：本地求和修复 1 条，Aider Python 固定子集 5 条，两组分开统计。首轮公开子集为 3/5；两题停在 requires_approval，实际含删除命令，并非规则误匹配。报告只能称“选定子集结果”。详情见公开报告，不在本轮靠放松安全规则提高成绩。

```powershell
# 项目根目录执行；实际跑前按需要核对配置，不展示密钥。
uv run coding-agent --help
uv run python -m evals.runner --list
uv run python -m evals.runner --tasks evals/tasks/aider-python --list
uv run --extra dev pytest -q
```

最后一条含真实 API 测试，可能产生费用；按本轮验证需要执行。Day 5 不以扩充或反复跑 eval 为主要交付。

## 9. Day 5 最小验收场景

- 在独立临时工程中先修改已有函数，完成后继续要求补测试；同一进程、同一会话，模型能获取第一轮内容。
- 运行未结束时已可见正文和工具状态；最终输出不丢字、不重复，错误及停止原因可见。
- 中文、多行代码、输入历史与基础命令可用；新建会话后历史不串用。
- 等待模型和运行长命令时分别中止；模型流/子进程/在途写入清理正确。安全状态可继续输入，不确定状态明确阻断。
- 正常退出后重新打开已完成会话继续追问，历史和累计计数不倒退，工作区仍绑定。
- 未完成任务恢复仍遵守累计预算和 pending 保护；chat 不能绕过禁止恢复的状态。
- 原有一次性 run、sessions/show、resume 的相关回归通过；测试跳过与未覆盖的平台明确说明。

结束后同步产品状态、必要架构说明及阶段记录，说明已实现/已验证/剩余项。交给用户审核后再提交，不 push，保留 README 独立改动。

## 10. 可粘贴到下一 session 的开场指令

```text
继续开发 D:\test\coding-agent，进入 Day 5。先读取 .AGENTS.md、docs/history/day05-handoff.md、docs/product/roadmap.md、docs/product/features.md，以及相关实际代码和 Git 状态。
当前交接基准提交 8278816，Day 4 已完成，Day 5 尚未实现。目标是用 Python 复刻本地 D:\test\Pi-Agent 这样的终端 Coding Agent 产品；参考仓库只读。
Day 5 聚焦交互式多轮会话：多轮提交与保存、运行事件、实时正文和工具反馈、持续输入、基础命令、中止清理，以及已完成会话重新打开后的追问。先明确状态转换、每轮与累计预算、事件和存储边界，再从最小两轮提交与保存闭环开始，小步实现与真实 API 验收。
保留现有 run/sessions/show/resume 及会话安全保护，不通过新入口绕过 requires_approval/no_progress/interrupted_tools 或未决工具副作用。不要把扩大 eval 当成产品主线；后续 write/Bash/规则加载等按路线处理。
交接时 README.md 有独立参考文字改动，另有本交接与 docs 导航未提交；重新核对并保留。允许直接修改范围内代码，交付审核后再 commit，不 push。未经我要求，不启动子 Agent。
```
