# Day 7 结束交接 · 接续产品路线

快照日期：2026-11-07（北京时间）。开发仓库为 `D:\test\coding-agent`，分支为 `main`，HEAD 为 `dde10ab0a72490e328d3ac6312ebf89dbc6adcab`。恢复时先读 [.AGENTS.md](../../../.AGENTS.md)，再核对 Git；本文是交接快照，不覆盖后续用户指令与实际代码。

## 1. 当前结论

- Day 1～7 已交付各日约定范围；Day 7 收尾已通过用户审核并提交到本地，没有 push。
- Day 7 的明确收尾范围为临时会话、运行中方向调整、后续消息队列和综合验收，已经完成。
- 整个 Pi 产品复刻尚未完成。第三阶段仍有消息级历史点选择、跨分支摘要、外部分享等缺口；第四、五阶段大部分待实现。
- 尚未确定 Day 8 的具体交付范围，也没有固定总工期。Day 编号是开发阶段记录，不能直接当作自然日。
- 本轮只整理交接，不新增产品功能、不运行真实 API、不提交交接文档。

阅读顺序：[全局规则](../../../.AGENTS.md) → 本文 → [功能清单](../../product/features.md) → [路线图](../../product/roadmap.md) → [架构](../../design/architecture.md) → 所选模块源码与 Pi 对应实现。

## 2. Git 与必须保留的独立改动

本轮整理前，暂存区为空，工作区状态为：

```text
## main
 M README.md
 M docs/README.md
?? docs/history/day05-handoff.md
?? docs/history/day06-handoff.md
```

- `README.md` 的 `## 参考` 下两段改动属于独立范围。
- `docs/README.md` 原有导航改动，以及未跟踪的 Day 5、Day 6 交接文档属于独立范围。
- 本轮新增本交接文档，并补充 README 与文档导航入口；导航同时纠正 Day 6 已完成状态，原有独立内容保留。
- 不使用 `git add .` 一并提交。以后如提交 README 或导航，要区分本轮 hunk 与原有独立改动。不要 reset、clean 或覆盖旧文档。
- 继续“小步实现 → 验收 → 用户审核 → 本地 commit”的协作方式，不 push。此前提交授权针对已完成的 Day 7 改动，不自动覆盖后续功能与本轮文档。

最近关键提交：

| 提交 | 内容 |
| --- | --- |
| `dde10ab` | 临时会话、运行中方向调整与后续消息队列 |
| `fb46f36` | 会话分支树与当前会话标记 |
| `1aff123` | JSONL 校验导入与恢复保护 |
| `f9763d1` | 脱敏导出 HTML / JSONL |
| `667ace6` | 固定公开子集复验报告与代理排障 |
| `c7e8d6d` | 按已完成历史轮次分叉 |
| `751e72b` | 可指定重点的手动 compact |
| `997a7b5` | 从已完成会话末尾分叉 |
| `30d5dc5` | 会话命名、工作区列表与最近会话 |
| `12b4ccb` | 可选 grep / find / ls |
| `be5f01e` | 系统提示与项目规则加载 |
| `01b4aa8` | 可配置 Bash 与 Windows 输出解码 |
| `838200a` | write 工具与安全写入 |

## 3. 已有能力与进度口径

目前可持续对话、继续追问、实时查看正文与工具开始/结束、中止后返回输入；可读写和编辑文件，执行 Bash；可保存、恢复、命名、切换、分叉、压缩、导入和导出会话。

Day 6 的 write、Bash、系统提示、项目规则与可选搜索工具均已交付。Day 7 已交付会话管理、按完成轮次分叉、分支树、手动压缩、导入导出、临时会话及运行控制，见 [Day 7 记录](day07-log.md)。

按当前功能表的 45 项复刻条目统计，18 项“可用”、18 项“有基础”、9 项“未实现”；自主安全审批 LOCAL-01 另计，仍有基础。用户已获知：40% 条目标记可用；若把部分实现按一半折算约为 60%，但这只是覆盖估算，不代表工作量或 Pi 行为对齐完成度。不要以后将“60%”当作正式验收结论。

主要剩余缺口：

| 范围 | 尚需交付 |
| --- | --- |
| 终端与运行 | 持续状态区、工具中途输出事件、进阶输入、有限重试等 |
| 第三阶段会话 | 消息级历史点选择、跨分支摘要、外部分享；完整诊断与安全审批交互另需完善 |
| 第四阶段 | 用户/项目配置及优先级、资源信任、Skills、提示模板、扩展、主题、资源重载与包管理 |
| 第五阶段 | 逐一验收多提供商、模型选择/切换、认证、图片、缓存与成本统计、JSON 事件、RPC、Python SDK |

## 4. 下一 session 如何开始

1. 核对 Git 和本文后，以功能清单及源码为准确认当前缺口；不要继续执行旧 Day 6 交接里的“write 待审核、下一步 Bash”。那些工作已经完成。
2. 用户若未指定具体功能，先说明待选范围和建议：按路线顺序先补第三阶段的消息级历史导航与分支摘要，再进入第四阶段配置与资源信任。外部分享需要先明确目标与交付形式，不擅自对外上传记录。
3. 上述是建议顺序，尚未确认为 Day 8 计划。不要把此次交接请求理解为立即开工或授权发布。用户要求继续工程时，再按可独立验收的小步推进。
4. 每步先只读研究本地 Pi 对应源码，再落地 Python 等价行为。保持已有三层与单一主循环，不搭占位框架。

Pi 参照为只读 `D:\test\Pi-Agent`，coding-agent 版本 `0.81.1`，已核对提交 `335263283d0a91da6834f4b29b01fbeb0d2f87ad`。它有本地定制，详情见路线图；不得修改、安装、启动或自动加载该仓库配置。当前参照不内置 MCP、子 Agent 或计划模式，不将这些加入默认范围。未经用户明确要求不启动子 Agent。

## 5. 配置、独立工作区与真实 API 环境

- 用户要求独立工具工作区，已创建并配置 `D:\test\agent-playground`。最后确认 `.env` 的 `AGENT_WORKSPACE` 指向该目录；后续按实际配置核对。开发仓库仍为 `D:\test\coding-agent`。
- 新 run/chat 读默认工作区；已有会话使用其保存的工作区。更换默认值不会迁移旧会话。Bash 初始目录与路径检查不是文件系统沙箱。
- `.env` 位于开发仓库根目录，被 Git 忽略；从仓库目录启动，以免读取其他目录下的 `.env`。环境变量优先于 `.env`。
- 模型设置为 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`、`DEEPSEEK_API_KEY`。不要打印 `.env` 或真实密钥。
- 输出上限为 `AGENT_MAX_OUTPUT_TOKENS`；Config 默认 4000。总预算默认 40000、安全余量 4000；改变输出上限要同时检查剩余输入预算。
- 最后真实验收模型为 `DeepSeek-V4.1-Flash`，中转站主机为 `agi.tongji.edu.cn`。模型与地址以后以本地配置为准。

真实验收曾被旧环境密钥与 Windows 系统代理干扰，模型首请求返回 PermissionDeniedError。用户明确给出的有效启动方式是清除当前进程继承的密钥、让标准配置读取同一份 `.env`，并为中转站设置 NO_PROXY。仅检查 HTTP_PROXY 等环境变量不足以排除 Windows 系统代理。

在验收子进程使用以下方式，不修改全局代理或密钥：

```powershell
Remove-Item Env:\DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
$env:NO_PROXY = 'agi.tongji.edu.cn'
$env:PYTHONIOENCODING = 'utf-8'
# 在此进程中运行 uv run ...
```

## 6. 验收证据与复验入口

以下是上一开发轮的结果，本轮文档整理没有重跑测试。

- Windows 离线回归：`331 passed, 54 deselected`。
- Day 7 真实 API 综合复验：`4 passed`，覆盖临时会话中的读文件、方向调整与后续消息，追问和重开，模型与 Bash 中止清理，以及手动 compact 后继续对话。
- 纯存储、参数与本地故障边界可离线检查；模型和 Agent 行为验收使用真实 API。不要把构造响应或离线检查称为真实模型验收。

离线命令：

```powershell
uv run --extra dev pytest -q -k 'not live and not executes_real_task'
```

需要验证相关改动时，在上节真实 API 进程环境中运行：

```powershell
uv run --extra dev pytest -q tests/coding_agent/test_day7_controls.py::test_live_temporary_chat_handles_steering_and_followup tests/coding_agent/test_chat.py::test_live_chat_interrupts_model_and_bash_then_returns_to_input tests/coding_agent/test_chat.py::test_live_chat_follows_up_and_reopens tests/coding_agent/test_manual_compact.py::test_live_manual_summary_can_continue_with_saved_context
```

固定公开五题记录见 [Day 6 复验报告](../../reports/day6-public-eval.md)：

- Day 4 为 3/5；Day 6 环境对齐后的复验为 4/5、独立测试 75/87、全部任务平均 5.8 步。
- transpose 因 `model_length` 未通过，证据保留。其他四题通过。
- 成功访问后的复验产物为 `evals/results/run-8mjptvge/`；此前网络拒绝导致的 0/5 为 `evals/results/run-5m3x77rs/`，也保留。
- Day 4 基线产物为 `evals/results/run-clzbyw3f/`。模型、提示与工具均有变化，不能将成绩差异单独归因于某项改动。
- 评测代码基线为 `c7e8d6d`，不是当前 HEAD 的整体验收。原 fixture 未改；产物目录被忽略，不提交会话或工作区副本。

## 7. 代码接续入口与必须维护的语义

| 层次/入口 | 责任 |
| --- | --- |
| `src/agent_ai/deepseek.py`、`types.py` | 模型流、统一消息、工具调用与用量 |
| `src/agent_core/loop.py`、`state.py`、`events.py` | 通用循环、安全边界、steer 状态与事件 |
| `src/coding_agent/app.py` | run/resume/submit_turn/compact 共用应用编排 |
| `src/coding_agent/core/session.py` | JSONL 校验、执行前日志、锁、历史、分叉、导入导出 |
| `src/coding_agent/core/memory_session.py` | 临时会话内存存储，复用原有日志与应用行为 |
| `src/coding_agent/cli/chat.py`、`run_input.py` | 持续输入、运行控制、消息队列、草稿与 Ctrl+C |
| `src/coding_agent/core/context.py`、`prompt.py` | 预算、摘要、系统提示与项目规则 |
| `src/coding_agent/config.py`、`core/tools/` | 配置及具体工具 |

- 方向调整仅在安全边界进入：已请求工具批次完整执行并保存后再处理，不打断批次以插入消息。steer 保留本轮步数预算；正常完成后的 follow-up 获得新轮预算。累计用量与完整历史保留。
- 用户消息保存后才消费队列；保存报错或取消时，需核对实际已写入的快照，避免重复或丢失消息。
- 队列和草稿属于当前进程；中止可取回，退出显示未消费内容，不宣称已跨进程持久化。连续 Ctrl+C 等待同一清理过程。
- 临时会话不自动保存到磁盘，可显式 export；文件工具仍真实修改工作区。
- 当前历史选择是已完成轮次，分支树是会话之间的关系。分叉不恢复文件系统，不将会话分支宣传为 Git checkpoint。
- 保持执行前日志、刷盘、快照、进程锁和取消清理。不绕过 `requires_approval`、`no_progress`、`interrupted_tools`，不自动重放有不确定副作用的工具。

## 8. 可粘贴到下一 session 的开场

> 继续 D:\test\coding-agent。请先读 .AGENTS.md、docs/history/day07-handoff.md、docs/product/roadmap.md 和 docs/product/features.md，并核对 Git。Day 7 已审核并提交到本地，HEAD 快照为 dde10ab。保留交接列出的独立改动，不重复实现旧交接中的已完成工作。先说明下一小步建议、对应功能编号和验收范围；后续按我确认的范围开发，验收并审核后再单独提交，不 push。真实 API 验收沿用交接中的进程密钥和 NO_PROXY 处理方式。
