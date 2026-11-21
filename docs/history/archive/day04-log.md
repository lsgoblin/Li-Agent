# Day 4：最小可复跑评测闭环

> 历史阶段记录：正文按开发过程保留。Day 4 已由 `2093199` 和 `780d811` 收尾；当前产品目标与后续安排从 [文档导航](../../README.md) 查看。

日期：2026-11-01。基于 Day 3 提交 `5f93d6c`，本轮先完成一条可执行评测，不扩充任务集。

## 已实现

- `evals/runner.py` 串行加载和执行 YAML 任务，复用 `coding_agent.app.run_task`，不另写 Agent 循环。
- 每次复制 fixture 到独立目录，保留工作区、会话日志、单任务结果与汇总。重复运行重新复制原件。
- Agent 执行和验证命令分别限时。验证复用 bash 工具的进程清理和有限头尾输出。
- 求和 fixture 有意保留 `range(n)` 的边界错误。Agent 可使用工作区测试调试；runner 持有独立验证命令，检查 0、1、2、5、10、100，不依赖可被修改的测试文件。
- 通过要求 Agent 以 `done` 停止且独立验证退出 0。记录可观察的停止原因、退出码、超时和输出。
- 全部任务（含失败）进入通过率、平均步数、平均输入/输出 token 和总 token。异常时回读已保存计数，用量不全标记 `metrics_complete=false`，不估算金额。
- `--list` 无需密钥；未知 ID、空任务集和非法任务不会静默产生空成绩。默认目录绑定 runner 位置，CLI 的退出码为通过 0、失败 1、配置或报告保存错误 2。

字段与口径见 [评测任务说明](../../../evals/tasks/README.md)。运行环境仍使用已有 Python、uv 和依赖，没有新增依赖或修改 `src/`。

## 验收

```powershell
uv run --extra dev pytest -q tests/evals/test_runner.py
uv run python -m evals.runner --only 001-sum-off-by-one
uv run --extra dev pytest -q
```

- 第一轮专项：10 passed，包含两次真实 API 修复；每次使用不同目录，原 fixture 不变。
- CLI 实跑：1/1 通过，6 步，输入 6,674、输出 620 token，总计 7,294。独立验证退出 0，`metrics_complete=true`。
- CLI 报告：`evals/results/run-zyngk1tk/summary.json`。该目录保留本机证据且已被 Git 忽略，不纳入提交。
- 补齐验收后全量：**266 passed，无跳过，124.65 秒**，原基线 253 项，新增 13 项。新增真实 API 验收覆盖重复修复、正常结束但验证失败、验证超时、Agent 超时。
- 自审修正了凭据过滤可能误改 JSON 数值的边界问题，随后定向离线验证：**11 passed，2 deselected**。过滤仅处理字符串，保留数值/布尔类型。
- 验收输出按 UTF-8 捕获，展示前过滤实际密钥与 `sk-` 凭据。未提交本机验收辅助脚本或原始会话。

## 审核与后续

用户已验收并授权本轮 commit，不 push。本轮提交包含 runner、fixture、任务定义、测试、全局规则 `.AGENTS.md` 与相关文档；README 只提交本轮新增的评测说明。开工前已有的 README 参考文字、`docs/architecture.md` 改动、未跟踪 `docs/day1.md` 和 `docs/day2.md` 保留，不纳入本轮提交。

后续用户明确要求选用公开测试集的小部分任务，以发现产品使用问题。已接入 Aider Polyglot Python 的固定 5 题并完成首轮真实 API 测试，任务通过 3/5；来源、结果和产品改进项见 [公开子集报告](../../reports/day4-public-eval.md)。这组主要覆盖功能实现，跨文件重构仍未覆盖，不再以手工凑齐三类题目作为当前交付目标。

任务与验证命令均为可信代码，工作区机制不是文件系统沙箱；POSIX 进程清理未在本机实测。人工审批、流式展示与异常分片专项仍按 Day 3 交接保留。
