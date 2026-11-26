# 2026-11-25 四项核验记录：UI-04 / RUN-03.2 / TOOL-06 / MOD-01.2

- 日期/时区：2026-11-25 / Asia/Shanghai。
- 分支/HEAD：`main` / `1134226`；本轮只做核验，不改产品代码、测试与功能状态。
- 对应台账：[20261125-01～04](../tasks/20261125-tasks.md)。
- 采集脚本与原始数据在 `D:\temp\li25-verify`（不入库）：`harness01.py`～`harness04.py`、`harness02b.py`、`harness03b.py`、`out/*.json`、`ui04-demo.py`。

## 1. 环境与前提

| 项 | 实测值 |
| --- | --- |
| 运行环境 | Windows + PowerShell；uv 0.11.30；venv Python 3.13.5；pytest 全量收集 684 项 |
| 真实模型 | `.env` 的 `AGENT_MODEL=DeepSeek-V4.1-Flash`，`li-agent run` 真实调用正常 |
| Bash | `resolve_bash` 选中 `D:\Git\bin\bash.exe`（Git Bash）；WSL 侧 Ubuntu bash 5.2.21 / python3 3.12.3 |
| 系统代理 | Windows 系统代理开启（127.0.0.1:7897），httpx2 会把 127.0.0.1 也送进代理并返回 502；本地 mock 必须 `NO_PROXY=127.0.0.1,localhost` |
| 颜色 | 本 agent shell 带 `NO_COLOR=1`，Rich 会关闭颜色；检查背景色需先清除该变量 |
| 中文捕获 | 管道捕获中文需 `PYTHONIOENCODING=utf-8`（对应已知限制 FIX-008） |

## 2. RUN-03.2 工具中途更新跨场景联验

驱动方式：真实 API，`run_task` / `submit_turn` / `resume_task` / `compact_session` 加 `on_event` 采集（程序调用路径，即 RUN-03 要求“可订阅同一事件序列”的入口）。

| 场景 | 触发 | 观测 |
| --- | --- | --- |
| 单轮运行 | 一次 bash 执行 4 秒分段输出 | 17 事件、6 次 `tool_update`；`tool_call_id` 与 start/end 完全一致；`sequence` 1…17 连续；末尾 `stop_reason=done`；tokens 7234/78 |
| 追问（chat 追问同路径） | `submit_turn` 再执行一条命令 | 17 事件、6 次更新；新 `run_id`；旧块 `display_id` 不冲突 |
| resume | `max_steps=2` 截断后 `resume_task` | 首轮 22 事件（2 个工具各 5 次更新）、`max_steps`；续跑新 `run_id` 16 事件、`sequence` 从 1 重启、5 次更新、`done` |
| compact | 完成后 `compact_session` 再追问 | 消息数 4→4、`summary_until` 生效；追问 17 事件、6 次更新、`done` |
| 中止 | bash 执行中取消任务 | 10 事件：`tool_end(result=None, interrupted=True)` → `turn_end` → `error(interrupted_tools)` → `run_end(finished=false, persisted=false, interrupted_tools=true)` |

全局断言（脚本检查）：每轮 `sequence` 为 1…n；每条 `tool_update` 都有同 `run_id` 的 `tool_start`；首事件必为 `run_start`、末事件必为 `run_end`；41 条工具事件只对应 6 个 `(run_id, step, tool_call_id)`，无重复或串块。

界面侧：`Transcript` 对 `result=None + interrupted` 的块状态为「中止·结果未确认 · 2.00s」，与[事件协议](../spec/runtime-events.md)第 55、67 行“UI 不将它显示为成功”一致；取消时 `error` 事件符合协议第 39 行“取消也发 error”。默认按 `run_id:step:tool_call_id` 生成 `display_id`，跨轮不会撞块。

未覆盖：chat 的交互输入界面本身未单独回放（本机无 PTY 自动化）；其事件消费与块渲染由第 5 节的渲染检查覆盖。

## 3. TOOL-06 完整联验与跨平台覆盖

### 3.1 本机（Git Bash）

| 项 | 实测 |
| --- | --- |
| 长输出（按行） | `seq 1 3000` 执行后：`truncated_by=lines`，保留 2000 行，提示「显示 1001～3000 / 3000 行」，完整日志 `D:\temp\li-agent-bash-*.log` 存在 |
| 长输出（按字节） | 120 行 × 约 600 字节（72720 字节）：`truncated_by=bytes`，输出 50903 字节，提示「显示 37～120 / 120 行」 |
| 中文编码 | `python -c "print('中文…')"` 与 `echo 原生命令中文` 均正常；Git Bash 输出的行尾为 CRLF，显示时可见 |
| 超时 | `sleep 47011` + `timeout=1`：`timed_out=true`、`exit_code=1`、耗时 1.65s；无残留进程 |
| 取消 | 执行中取消：`CancelledError` 正常传播；最终 `tool_update.result.meta.cancelled=true`；无残留进程 |
| 界面状态 | 超时块 footer 为「超时」，失败块为「失败」，均可与完成态区分 |

### 3.2 WSL（POSIX）

| 项 | 实测 |
| --- | --- |
| 长输出 | `uname -s` + `seq 1 3000` → 3001 行；`truncated_by=lines`，保留 2000 行，提示「显示 1002～3001 / 3001 行」 |
| 中文 | `python3 -c` 与 `echo` 输出中文均正常 |
| 通道 | 走产品自带 legacy WSL 桥（`local_bash.py:119-148` + `wsl_supervisor.py`），要求 WSL python3 ≥ 3.12，本机 3.12.3 满足 |

### 3.3 真实 API 端到端

| 任务 | 结果 |
| --- | --- |
| 让模型跑 `seq 1 3000` 并答首末行 | 工具结果按截断口径入库，模型据此再跑一次取首末行并正确回答；整个任务 tokens 22990/204、`done` |
| 让模型跑 `echo 中文端到端测试` | 输出原样回传，tokens 7184/71、`done` |
| `AGENT_BASH_PATH` 指向 WSL bash，跑 `uname -s` | 返回 `Linux`，tokens 7173/116、`done`，证明配置能贯通到 POSIX 通道 |

观察（不属缺陷，未改范围）：单次 2000 行截断结果在真实请求中约占 2.3 万输入 tokens，默认输入预算 32000 时单次长输出可占约七成；连续多次长输出会更容易触发 `context_overflow`。

未覆盖：真实网络断流/连接重置未构造（401/403 与重试边界已有 live 用例覆盖）；WSL 子进程在 Windows 进程表不可见，WSL 侧的取消/超时残留只核到桥进程。

## 4. MOD-01.2 异常协议专项核验

方式：本地 SSE mock + 真实 openai SDK（3.40.0）+ 真实适配器与主循环；每类记录 `stop_reason`、事件序列、工具配对、用量、落盘。

| 构造 | stop_reason | 事件数 | 工具配对 | 用量 | 落盘消息 |
| --- | --- | --- | --- | --- | --- |
| 非法 JSON 分片 | `model_error:JSONDecodeError` | 5 | 无工具 | 0/0 | 1（仅用户消息） |
| 非对象工具参数 `["not-an-object"]` | `max_steps`（工具报错后继续） | 12 | `c1` 双侧配对 | 22/14 | 5 |
| 重复工具调用 id | `model_error:RuntimeError` | 5 | 无工具 | 0/0 | 1 |
| 缺少 done（无结束原因） | `model_error:RuntimeError` | 6（含 1 条 `text_delta`） | 无工具 | 0/0 | 1（分片未落盘） |
| 结束原因后仍有正文分片 | `done`（合并入同一消息） | 7 | 无工具 | 11/7 | 2 |
| 分片顺序（name 晚于 arguments） | `max_steps` | 16 | `c6` 双侧配对 | 0/0 | 5 |
| 附加：choice index 非 0 | `model_error:ValueError` | 5 | 无工具 | 0/0 | 1 |
| 重复结束原因分片 | `done`（合并为一次结束） | 6 | 无工具 | 0/0 | 2 |
| 错误前已收到用量 | `model_error:JSONDecodeError` | 6 | 无工具 | 0/0（记为未知） | 1 |

结论分类：

- **已覆盖（9 类）**：上述九类在本系统中都有确定的行为——要么给出明确的停止原因，要么按容错口径继续；没有出现挂起、工具配对错乱或半成品落盘。协议类错误统一走 `model_error:<异常类型>`，事件序列保持 `run_start → … → turn_end → error → run_end`。
- **需补实现：0 项**。未发现必须改代码才能满足条目的点。
- **需补文档：2 项**。① `error` 事件与 `stop_reason` 只到异常类型粒度，同类不同原因不可区分（本轮三种 `RuntimeError` 都是同一字符串）；② 请求中途异常时，即使已收到 usage 分片，用量记为未知（为空）而不是 0 —— 该口径正确，但未在用户文档写明。2026-11-26 两项已补入 `manual.md` §10 与指标口径。
- 说明：`invalid_response` 守卫（done 之后再出现分片）无法由本适配器触发，因为适配器保证 `done` 是最后一个事件；该类只能由单元测试直接构造事件流验证。非法 JSON 由 SDK 层抛出，未经过本项目代码包装，因此结论只能写成“本系统中呈现为 `model_error:JSONDecodeError`”。

## 5. UI-04 渲染层检查（80/120/160 列）

| 项 | 80 | 120 | 160 |
| --- | --- | --- | --- |
| 最大行宽 / 是否溢出 | 80 / 否 | 120 / 否 | 160 / 否 |
| 名称+参数 → 返回 → 状态/耗时分层 | 有 | 有 | 有 |
| 截断警告与完整日志入口 | 有 | 有 | 有 |
| 折叠：仅尾 5 行 + 省略计数 | 有 | 有 | 有 |
| footer 状态 + 耗时 + Ctrl+O 提示 | 有 | 有 | 有 |
| 五态（运行中/完成/失败/超时/中止） | 有 | 有 | 有 |
| 三色背景（运行中/完成/失败） | 有 | 有 | 有 |

展开/收起：折叠态隐藏中段（`MIDDLE标记` 不可见、显示省略计数），`Ctrl+O` 对应 `Transcript.toggle_tool` 展开后 HEAD/中段/TAIL 齐全，100 列下仍不溢出。

未覆盖（需人工终端）：独立终端窗口内的真实观感——背景块在浅色/深色主题下的对比、80 列极窄时中文混排的实际断行、PageUp/PageDown 与 Ctrl+O 的按键反馈。检查步骤见台账 3.3 节与 `ui04-demo.py`（真实终端里运行可看五种状态的实际渲染）。

### 5.1 真实终端实测发现（用户反馈，2026-11-25 夜间）

用户在独立终端跑 chat、让 bash 输出 200 行并按 Ctrl+O 展开后，屏幕出现「提示符在上、工具块面板在下」的错位，上方还留着上一帧的「等待模型 · step=6」「运行结束 · done · 已保存」，块内另有一处残留字符（`line-196` 右侧的「6」）；会话数据与停止状态均正确。

环境与复现条件（2026-11-25 确认）：Windows Terminal 里的 `cmd.exe`；与 Ctrl+O 相关；重复/错位的程度随历史长度与块高变化，间歇出现（块高超过屏幕剩余空间时最明显）。后续 3 张截图补充了「整份工具块与两轮通知重画两次」「展开面板从 `line-173` 开始、无顶部边框、夹杂 `6`/`走` 残留」「多轮 step=2～5 后历史重复出现」三种形态。

离线对照：单帧渲染（80/100/101 列）布局正确；连续两次 `prompt_async` 时第二帧仍重复打印第一轮已显示的 transcript 行，说明每轮把整份记录在新窗口重画，旧帧留在终端回滚区。据此登记 [FIX-010](../fix/README.md#fix-010)，状态未修。**本项视觉验收因此不通过，01 不能按“渲染层通过”结项。**

后续修复（2026-11-25 夜间）：记录区改为按轮提交渲染（FIX-010/FIX-011，台账 20261125-06/07，决策 D21），全量 pytest 681 passed；2026-11-26 用户真实终端复验未发现问题，01 随修复通过。

## 6. 2026-11-26 复验（coding-agent 自检，按用户指示）

| 项 | 重跑范围 | 结果 |
| --- | --- | --- |
| RUN-03.2 | 真实 API 四场景（单轮/追问/resume/compact）+ 中止 | 事件数、`tool_update` 次数、`sequence` 连续性、`run_id` 重启、配对均与 11-25 一致；断言 PASS |
| TOOL-06 | 本机 3000 行/72720 字节、中文、`timeout=1`、取消、WSL 截断与中文、真实 API 三次端到端 | 截断按 2000 行 / 51200 字节、中文正常、超时 1.41s 且无残留、取消 `cancelled=true` 且无残留；API 三次 `done` |
| MOD-01.2 | mock 九类 | `stop_reason`、事件数、工具配对、用量、落盘与 11-25 完全一致 |

证据：`D:\temp\li25-verify\out\verify-20261126\`（不入库）。

## 7. 结论与限制

- RUN-03.2、TOOL-06（本机 + WSL）、MOD-01.2 在所述口径下满足条目验收；建议由用户审核后再更新[功能清单](../product/features.md)状态，本记录不改状态。
- UI-04 渲染层通过，但真实终端实测出现重绘错位与历史重复（FIX-010），视觉验收不通过，待定位与修复授权。
- 未覆盖项：chat 交互界面回放、真实网络断流、WSL 子进程残留可见性、独立终端视觉。
- 本轮不修改产品代码、测试与功能状态；新增本记录并在 `docs/README.md` 导航登记；未提交。
