# 上下文耗尽压力测试（23-01）

- 日期/时区：2026-11-23 / Asia/Shanghai。
- 环境：Windows 11（10.0.26200）、Python 3.13.5；代码 `main/1134226`；真实 API（`.env` 配置的 DeepSeek-V4.1-Flash 端点）。
- 方法：两个全新会话，非交互 `run` 入口，真实调用模型。判定依据是会话 JSONL 里的 `state`、`request_info`、`request_metrics`、`execution_metrics` 与进程退出码，不构造模型响应。
- 预算覆盖：`AGENT_CONTEXT_TOKEN_BUDGET=100000`、`AGENT_MAX_OUTPUT_TOKENS=8000`、`AGENT_CONTEXT_SAFETY_MARGIN=2000`，即 `input_budget=90000`。生产 `.env` 的值是 `1,000,000 / 393,216 / 4,000`，对应 `input_budget=602,784`；两个测试走的是同一条代码路径，只改阈值。
- 口径提醒：这里的“预算”单位是 **UTF-8 字节**，不是 token。`estimate_prompt_tokens` 按 JSON 序列化后的字节数加封装余量估算（`core/context.py`）。

## 1. 结果

| # | 场景 | 操作 | 观察证据 | 结果 |
| --- | --- | --- | --- | --- |
| A | 单批次大输出 | `run` 让模型执行 2 条各 60,000 字符的命令；模型在一步内**并行**发起 2 个 bash | step 1 输入估计 13,942 字节；两条结果各截断到 51,283 字符（输出上限 2000 行 / 50KB）；step 2 前发送视图估计 **103,669 字节 > 90,000**；最新组（assistant + 2 条 tool）约 102.5KB，单独超预算；**未发起摘要请求**（tokens 仍为 3,595/474，`summary_error` 为空）；`stop_reason=context_overflow`、`step=1`、`finished=false`、退出码 1，状态已落盘 | 硬溢出，无自愈 |
| A2 | 溢出后恢复 | `resume` | 0.13 秒后再次 `context_overflow`，`tokens in=0 out=0`，没有模型请求；只追加一条快照 | 无效 |
| A3 | 溢出后压缩 | `compact` | 报“没有新增的可压缩历史”，退出码 1；最新组受保护，无处可压 | 无效 |
| A4 | 溢出后分叉 | `fork --turn 1`、`fork --message 1` | 报“会话尚未完成（context_overflow）”，退出码 1 | 无效 |
| A5 | 溢出后追问 | 提交新消息 | 被 `AgentState.next_turn` 守卫拦下：只有 `finished && stop_reason=="done"` 才允许 | 无效 |
| B | 渐进填充 | `run` 让模型串行执行 6 条各 20,000 字符的命令 | 输入估计 14,196 → 34,646 → 55,139 → 75,591；第 4 步后触发自动摘要，`summary_until` 3 → 5 → 7、摘要 817 → 931 → 1,055 字；压缩后发送视图稳定在 76,993 / 77,144 / 77,345；`stop_reason=done`、7 步、tokens in=173,467 / out=4,129；14 条原始消息完整保留，只压缩发送视图 | 通过 |

会话文件：A 为 `.agent-sessions/1e9997795924418bb3926dcaff63c7ec.jsonl`，B 为 `.agent-sessions/45a6ce76a44342b98053b67e9295e7f9.jsonl`。另有两个准备性会话（`f0210767…`、`eb94ddcb…`）因模型改写了命令引号导致语法错误、正常 `done`，不计入本报告。

## 2. 机制与代码证据

- 预算口径：`estimate_prompt_tokens` 返回 UTF-8 字节数 + `16×消息数` + 64（`core/context.py`）。`request_info.input_estimate` 就是这个数，`input_budget` 由 `context_token_budget - max_output_tokens - context_safety_margin` 得出（`config.py`）。
- 触发：`should_compact` 在发送视图估计严格超过预算时返回真。
- 摘要：`SummaryContext.__call__` 先计算 `fallback = compact(base, …)`，再尝试摘要。**当最新一组（一次 assistant 的全部工具结果）单独超过预算时，`compact` 直接抛 `OverflowError`，摘要代码执行不到**；该异常被 `loop.py` 映射为 `stop_reason=context_overflow`，循环结束。
- 状态：溢出前的检查点在 `state.step = step` 之前执行，所以 A 的 `step` 停在 1，但消息（含两条 50KB 工具结果）已完整落盘。
- 死局成因：`compact` 保护固定内容与最新组（保证工具调用与结果配对），因此最新组自身超预算时既压不掉也摘要不了；`resume` 只清除 `stop_reason` 后重跑同一份历史，必然再次溢出；`compact` 的 `manual` 路径要求存在可移除的历史组，最新组受保护；`fork` 要求会话已完成；`next_turn` 要求 `done`。

## 3. 未覆盖

- 生产预算 602,784 字节下的硬溢出：单条工具输出上限 50KB，需要一次批次里约 12 条以上大输出才会触发，本轮没有构造。
- 模型真实窗口与字节预算的换算：未核实提供方的上下文窗口大小。中文内容约 2 字节/token，`602,784` 字节可能对应 150K–300K 真实 token，“预算内”不保证“窗口内”；这类超窗会以 `model_error:…` 失败，不是 `context_overflow`。
- `summary_no_room`、`summary_too_large` 两条独立分支没有单独构造（本轮只覆盖了“compact 先失败”和“摘要成功”两种）。
- chat 终端里的交互表现、真实 TTY；本轮只走非交互 `run`/`resume`/`compact`/`fork`/`diagnose`。
- 计费金额：只有 token 数，未核实单价。

## 4. 结论

自动摘要在“最新组可容纳”的前提下工作正常：发送视图被持续压回预算内，任务能跑到 `done`，原始历史完整保留。单个 assistant 批次的结果合计超过预算时则是硬停：不尝试摘要、`resume` 立即复现、`compact`/`fork`/新消息全部被拒，会话成为死局。触发条件是“一批太大”而不是“历史太长”；生产预算下概率低，但并行工具调用使其可达。

## 5. 发现的问题（未修，登记候选）

1. **硬溢出无自愈路径。** 最新组超预算时没有降级手段，且四条恢复入口全部失效。建议让压缩允许截断最新组的工具结果（完整输出已溢写到 `D:\temp\li-agent-*.log`，可替换为“已截断，完整日志：<路径>”的存根并保持配对），或把摘要/截断尝试放到硬 `compact` 之前。
2. **诊断文案误导。** `diagnose` 对 `context_overflow` 输出“可尝试 resume”，实际 resume 只会立刻复现溢出。建议改为“需压缩或分叉，resume 会复现”。
3. **预算口径风险。** 字节估算与真实 token 不是一一对应，中文密集时差距约 2 倍；生产预算可能超过模型窗口。建议接入经过验证的 tokenizer，或按内容类型校准系数。
4. **次要：重定向时中文乱码。** 输出按 UTF-8 写、Windows 控制台按 GBK 显示，属捕获端问题，不影响落盘数据；登记备查。

## 6. 复现

```powershell
cd D:\test\coding-agent
$env:AGENT_CONTEXT_TOKEN_BUDGET='100000'; $env:AGENT_MAX_OUTPUT_TOKENS='8000'; $env:AGENT_CONTEXT_SAFETY_MARGIN='2000'
.\.venv\Scripts\python.exe -m coding_agent run "<任务>" --workspace D:/test/agent-playground --sessions-dir .agent-sessions
.\.venv\Scripts\python.exe -m coding_agent diagnose <session_id>
.\.venv\Scripts\python.exe -m coding_agent resume <session_id>
.\.venv\Scripts\python.exe -m coding_agent compact <session_id>
```

场景 A 的任务让模型执行 `python -c 'import sys;sys.stdout.write(chr(88)*60000)'` 与 `chr(89)` 两条；场景 B 为 `chr(65)` 到 `chr(70)` 六条、各 20,000 字符。用 `chr()` 写法是为了避开模型改写命令内层引号导致语法错误（准备性会话里已复现该现象）。
