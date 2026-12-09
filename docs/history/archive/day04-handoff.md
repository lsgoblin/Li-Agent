# Day 4 开工上下文

> 已归档：这是 Day 3 结束、Day 4 开工前的交接快照。正文中的任务建议、授权和旧路径保留用于追溯，不能作为当前开发指令。新会话先读 [文档导航](../../README.md)、[全局规则](../../../.AGENTS.md) 和实际 Git 状态。

交接日期：2026-11-01。本文与 Day 3 收尾代码同一提交，可用 `git log -1 --oneline -- docs/day4-handoff.md` 查到该提交；后续开发先核对实际代码和 Git 状态。

## 项目与协作约定

- 路径 `D:\test\coding-agent`；Windows、PowerShell、uv，用户环境 Python 3.13.5，项目声明 Python >=3.12。
- 学习与求职用终端 Coding Agent，自研运行时，架构参考 pi-agent；依赖方向 `coding_agent → agent_core → agent_ai`。
- 当前模型 `deepseek-flash`，通过 OpenAI 异步 SDK 接入。密钥在本地环境或 `.env`，不得打印或提交。
- 用户已允许直接修改业务代码，不需要粘贴到聊天框；先读取实际代码，小步推进，测试和文档同步维护。Day 4 的提交沿用先验收、用户审核后 commit 的方式；本次 commit 授权仅覆盖 Day 3 收尾，不自动 push。
- 优先标准库，保持简单，不引入暂时用不到的抽象。不使用 LangChain/LlamaIndex。
- 模型验收必须用真实 API，不构造模拟模型流；本地存储、纯函数及参数校验可以独立测试。

## 已完成到哪里

Day 1/2 已完成 read/edit/bash、安全检查、模型流适配与工具调用累积，以及消息→模型→工具→结果回灌主循环。支持用量统计、步数上限、无进展检测、工具错误回传和审批暂停；CLI 显示最终正文。

Day 3 已完成：

1. 输入预算与完整消息组截断。保留全部 system、初始任务、最新完整消息组；assistant 工具请求、全部对应结果及 reasoning 整组处理。完整历史仍保留在 AgentState，发送视图单独准备；保护内容仍超预算时以 context_overflow 停止，不发下一次请求。
2. 自动事实摘要与失败回退。摘要请求不带工具、不包含旧 reasoning，摘要作为明确标记的数据 user 消息注入。保存摘要正文、覆盖边界、错误与已报告用量；恢复后重用摘要，旧费用不重复计入。
3. 逐步保存与恢复。v2 JSONL 保存完整快照，绑定原始任务和绝对工作区；保留累计步数、用量及近期动作。max_steps 是会话累计上限；已完成状态不再请求模型。
4. 工具执行前写入并 fsync pending 日志，只有对应请求及完整结果快照可以结束该记录。工具可能执行但结果未落盘时拒绝自动恢复，避免静默重复 edit/bash。进程文件锁防止并行续跑，进程退出后由操作系统释放；取消等待在途磁盘写入结束再释放锁。
5. CLI 提供 run / resume / sessions / show；后两者离线可用且不要求 API key。默认会话目录 `.agent-sessions/`，可用 AGENT_SESSION_DIR 或 --sessions-dir 指定。

## 关键入口与约束

| 文件 | 内容 |
| --- | --- |
| `src/agent_ai/deepseek.py` | 真实模型异步流、正文/reasoning、完整工具调用和用量 |
| `src/agent_core/loop.py` | 通用循环，注入 prepare_messages、initial_state、on_checkpoint、before_tools |
| `src/agent_core/state.py` | 完整消息、累计计数、停止状态、摘要元数据与 session_id |
| `src/coding_agent/core/context.py` | CompactPolicy、group_messages、compact、summarize、SummaryContext |
| `src/coding_agent/core/session.py` | SessionStore，完整性校验、快照/执行前日志、原生进程锁 |
| `src/coding_agent/app.py` | run_task/resume_task，组装模型、工具、上下文与持久化 |
| `src/coding_agent/config.py` | 配置、预算及环境变量，api_key 不进入 repr |
| `src/coding_agent/cli/main.py` | 四个命令与退出码 |

- 默认总预算 40,000，输出上限 4,000，安全余量 4,000，得到输入预算 32,000。当前是开发用粗估阈值，不代表模型窗口大小；用户已同意 tokenizer 与真实窗口校准后期再做，不能宣称已支持完整 1M 窗口保护。
- requires_approval、no_progress、interrupted_tools 禁止自动续跑；不要用 resume 或 force 参数绕过。
- 残缺尾行忽略并在下次追加前修复，完整损坏记录报错。旧 v1 可读取，缺少工作区绑定或新式执行日志能力时不自动执行工具。
- 保存的是完整快照；长会话的增量格式仍待实际需要。当前不承诺工具外部副作用恰好执行一次，也没有不确定批次的自动核对功能。
- read/edit 检查工作区路径；bash 只有初始目录和命令规则检查，不是文件系统沙箱。人工审批交互尚未实现。

## 验收基线与 Git 状态

- Day 3 收尾最终单次全量：**253 passed，无跳过，96.34 秒**；包含真实 API、真实 CLI 暂停/恢复、成功 edit 不重放、写入后保存失败/取消的恢复拒绝、真实子进程死亡释放锁等测试。
- 命令：`uv run --extra dev pytest -q`。上述结果来自收尾验收；本次整理和提交只改文档，没有重新请求 API。
- API 测试输出应以 UTF-8 捕获，并在展示前过滤实际密钥和 sk- 开头凭据；不要在失败日志中展开凭据。Config 已隐藏 key 的 repr。
- 前一提交 `5b37dd6` 为自动摘要与基础会话存储，基线 220 项。更早 Day 2 基线 `30b50e4` 为 92 项。
- 本次提交有意保留独立的历史工作区改动：README 末尾 pi-agent 参考文字、docs/architecture.md 的 Day 1/2 链接与目录条目，以及未跟踪 docs/day1.md、docs/day2.md。新 session 不要误删或自动纳入其他提交；仓库不保证 clean。
- Windows 锁分支已实测；POSIX flock 分支未在此环境实测。

## 建议的 Day 4 范围（待新 session 确认）

建议按 README 下一项推进可复跑评测；这是建议，尚未实现或承诺任务数量。

实际已有 `evals/runner.py` 的 Task/Result、YAML 加载和 --list/--only 参数，执行函数仍抛 NotImplementedError。`evals/tasks/001-example.yaml` 引用尚待补齐的 calc fixture，`evals/tasks/README.md` 记录任务格式与指标约定。

1. 先读 runner、任务定义及 app，明确通过率、所有任务平均步数、输入/输出 token 的统计口径，包含失败任务，不用模型自评。
2. 从一条可执行任务开始：复制 fixture 到临时工作区 → 复用 coding_agent.app.run_task → 执行验证命令 → 输出并落盘结构化结果。验证用确定性测试或文件检查，设置超时，保留失败证据，不污染原 fixture。
3. 真正跑通单任务后，再补少量代表性任务和汇总；失败分类以证据为准。成本单价若无已核实来源则先不计算金额，不猜价格。

人工审批交互、终端实时流式展示、连续追问/会话切换和模型异常分片专项测试仍待后续；不要默认为 Day 4 必须同时完成。异常 JSON、调用 ID、缺少/重复 done、特定分片顺序等缺口应继续记录，不能把真实断流测试说成穷尽全部异常。

## 新 session 可直接使用的提示

> 继续开发 D:\test\coding-agent，进入 Day 4。先读取 docs/day4-handoff.md、实际代码与 Git 状态。Day 3 已完成，最近全量 253 项通过，使用真实 API。可以直接修改代码，不用贴到聊天框；保持简单、小步验收，审核后 commit，不 push。先检查 evals/runner.py 与任务格式，按交接建议实现最小可复跑评测闭环；保留交接中列出的独立未提交文档改动。
