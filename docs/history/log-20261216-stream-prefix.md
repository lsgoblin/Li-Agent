# 2026-12-16 长流渲染与恢复后的输入估算

本地当天台账 02～04 · main / 88e0468 · 开发时基线，审核结果见文末。保留既有审批、上下文校准、可选分词和评测改动。只读分析本地工厂对照及 li.csv、pi.csv，未打开原会话。

<a id="stream"></a>

## 02 · Rich Live

旧路径每次 delta 都执行全历史 ansi_lines、ANSI 转换和同步刷新。新路径逐片保留正文，每个新块立即显示首片，连续分片间隔至少 50 ms 刷新，异步定时器负责停顿时补刷。消息结束、工具、错误及运行结束立即刷新并撤销待刷计时器。预览从末块向前排满一屏，长块只排版尾段，跨屏 Markdown 格式可能暂时不完整。关闭 Live 时按完整内容重新排版。管道、JSON 和 chat 独立展示路径保持原行为。

[固定流脚本](../../scripts/replay_stream.py)使用 80×24 Rich 模拟终端、内存输出和编号正文，片间不等待。old 关闭节流并恢复全量 ansi_lines，off 仅消费片段。首片、末片均从回放开始计至对应回调返回。单位 ms，单次观测，刷新含 message_end，最终 close 另计。排版和 update 分列，ANSI 转换等开销计入总时长。

| 片数 | 模式 | 刷新次数 | 首片 | 末片 | 总时长 | CPU | 排版 | update | close |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
|8|old|9|0.607|1.974|2.174|2.177|1.329|0.494|0.142|
|8|off|0|0|0.001|0.001|0.001|0|0|0|
|8|live|2|0.171|0.180|0.489|0.490|0.219|0.090|0.130|
|512|old|513|0.178|548.971|550.885|550.593|395.484|115.122|1.580|
|512|off|0|0|0.029|0.029|0.030|0|0|0|
|512|live|2|0.193|0.427|3.356|3.356|1.078|0.316|1.610|

逐片拼接与原文相等。[展示测试](../../tests/coding_agent/test_stream_render.py)覆盖停顿、末片、取消及未完成提示。回归包含审批暂停与继续、取消及保存边界。未测真实终端写入延迟、Windows ConPTY 和网络。无法据此分解历史 28.2 与 242.3 Token/s 的端到端差距。

<a id="prefix"></a>

## 03～04 · 相同历史与预算

历史 Li 71 次主请求中 70 次有用量，8 次 local 绝对相对误差中位数 237.4%，62 次 prefix_usage 为 3.1%。第 70 步 868,614 对 256,962。第 31 步摘要前 631,078 超过 602,784，摘要后估算 547,396，实报 166,794。命中 1,024，未命中 165,770。摘要另耗输入 947、输出 1,182。已知主请求未命中 240,280，加摘要为 241,227。第 32 步命中 167,040，未命中 258。缺少原始线上请求及缓存时效控制，无法把全部未命中归给摘要或重启。

[离线样本](../../tests/coding_agent/test_resume_prefix.py)采用六组固定代码工具往返，前五组模板计数模拟上一请求回报。预算 18,000，默认 Flash 启发式估算，独立用固定版本本地模板和词表计算参考值。重建 SessionStore 和 SummaryContext，另测新 Python 进程及应用 run → resume。旧快照对照仅移除样本，其他输入相同。下表以与上一请求逐 Token 相等的最长前缀模拟理想缓存，忽略缓存块大小、有效期及服务端模板差异。供应商命中和未命中均未知。

| 路径 | 摘要前估算 | 模板参考 | 绝对相对误差 | 自动摘要 | 共同前缀 | 其余输入 | 模拟摘要输入 / 输出 |
|---|---:|---:|---:|---|---:|---:|---:|
|连续|14,263|11,061|28.9%|未触发|9,266|1,795|0 / 0|
|重开快照|14,263|11,061|28.9%|未触发|9,266|1,795|0 / 0|
|无样本恢复|30,266|11,061|173.6%|触发|288|3,618|4,997 / 14|

新快照沿用已确认的主请求计量，不累计旧费用。变更模型、端点、推理档位、工具、历史或截断原前缀均回退。缺用量时清除样本。摘要替换历史后独立估算。旧审批快照缺字段时保持原绑定。连续和重开视图相同，仍有新增部分估算误差。保留原预算与摘要规则。模拟摘要验证初始限制原文、完整工具组、保留后缀、覆盖边界和重载不重复计费。固定模拟正文无法验证真实模型总结事实的质量。

## 复验

在仓库根目录执行。模板对照需要 output/deepseek-v41-tokenizer-3bd368ab 与可选分词依赖。

```bash
export PATH="$PWD/.venv/bin:$PATH" TERM=xterm-256color
python scripts/replay_stream.py
python -m pytest -qs tests/coding_agent/test_resume_prefix.py -k 'not test_live'
python -m pytest -q tests/agent_core/test_{events,context_preparation}.py tests/coding_agent/test_{cli_interactive_approval,approval,chat,cli,session_cli,json_events_cli,stream_render,session,session_recovery,session_import,session_fork,session_export,transcript,calibrated_context,context_compact,summary_context,summary_batches,resume_prefix}.py -k 'not test_live and not test_run_command_executes_real_task' --basetemp="$(mktemp -d /tmp/li.XXXXXX)/t"
```

初跑发现摘要完成时样本重置位置有误，已修正。扩大回归发现换模型但未实际请求时快照变动，已限制样本写入时机。默认 dumb 终端下 Live 不可用且交互测试退出失败，指定模拟终端和 TERM 后复验。最终 259 通过、11 排除。全仓 git diff --check 另报告原有 .gitignore 末尾空行，未改动。

### 仅供用户自行运行的付费对照

确认已配置 DeepSeek-V4.1-Flash 和测试凭据。以下命令未向供应商执行。首条用合成历史预热、连续发送、重开快照、调用摘要再发送改写视图，打印输入、命中、未命中和输出，缺字段显示 None。顺序运行会预热缓存，重开组与连续组同进程，不能隔离服务端时效。第二条独立检查模型保留事实。均使用测试临时目录。

```bash
LI_RUN_CACHE_PROBE=1 .venv/bin/python -m pytest -qs --tb=short tests/coding_agent/test_resume_prefix.py::test_live_prefix_cache_comparison
.venv/bin/python -m pytest -q --tb=short tests/coding_agent/test_summary_batches.py::test_live_two_batches_keep_facts
```


## 提交前独立审核

2026-12-16 审核通过。复查时发现审批后重复打印已输出片段、受限任务可能展示与发现工具同名的扩展。已修复并覆盖回归。只包含本次变更的隔离版本回归 532 项通过，跳过 4 项 Windows/WSL 检查和 1 项可选词表对照，筛除 13 项。另单独运行以下两份测试，17 项通过，包含被名称过滤的两项本地渲染测试。上文开发阶段的分词实测使用独立工作区中的可选分词模块与词表，均未随本次交付。未调用供应商。

```bash
python -m pytest -q tests/coding_agent/test_stream_render.py tests/coding_agent/test_p1_tools.py
```
