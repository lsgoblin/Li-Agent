# 评测任务

每条任务一个 yaml，对应 `evals/fixtures/<fixture>` 里的一个小仓库。默认目录有一条求和修复任务，用于验证可复跑闭环；公开题目单独放在 [Aider Polyglot Python 选定子集](aider-python/README.md)，共 5 条，通过 `--tasks evals/tasks/aider-python` 选择，两组不混算。

## 运行与判定

在项目根目录执行：

```powershell
uv sync --extra dev
uv run python -m evals.runner --list
uv run python -m evals.runner --only 001-sum-off-by-one
uv run python -m evals.runner
```

执行使用 `.env` 或环境变量中的真实模型配置，实际请求 API；`--list` 离线可用。可用 `--tasks`、`--fixtures`、`--output` 覆盖目录；默认路径相对于 runner 文件，不依赖启动目录。`.env` 仍按应用现有规则从启动目录加载。

每次运行在 `evals/results/run-*/` 下创建独立目录。每条任务保留 `workspace/`、`sessions/` 和 `result.json`，汇总写入 `summary.json`；失败也保留，不自动删除。重复运行重新复制原 fixture，不恢复旧会话。结果目录已被 Git 忽略。进程中断时已完成任务的报告仍在，`completed=false` 表示部分运行，不能作为完整任务集成绩。

通过条件固定为：Agent 以 `done` 停止，且独立验证命令在时限内退出 0。提前停止即使文件已修复也判失败，并保留验证证据。CLI 全通过退出 0，存在失败退出 1，任务/配置/报告 IO 错误退出 2。

YAML 和 fixture 属于可信的仓库代码，会执行其中的命令；现有工作区检查不是文件系统沙箱。runner 复用 bash 工具的安全规则、超时清理、stdout/stderr 有限头尾输出。验证命令被规则拦截时也判失败。求和任务的断言写在 runner 持有的命令中，以 `python -I` 独立检查 0、1、2、5、10、100，工作区内的测试文件仅供 Agent 调试；删改它们不会通过独立判定。这不能抵御有意攻击评测器的代码。

## 固定统计口径

- 通过率 = 通过任务数 / 本次选择的全部任务数。
- 平均步数 = 全部任务的主循环模型请求步数之和 / 任务数，包含失败任务。摘要请求不增加主循环步数。
- 平均输入/输出 token 分别取全部任务的 `AgentState.tokens_in/tokens_out` 均值；平均总 token 为两者之和，包括已报告的摘要用量。
- API/存储异常、超时或取消可能没有完整用量。优先回读最近快照及执行前日志的计数，标记 `metrics_complete=false`；此时均值仅为已知计数，不声称是完整计费 token。未启动模型的任务计 0。
- `failure_kind` 记录可观察证据：Agent 的原始停止原因（如 `max_steps`、`no_progress`、`context_overflow`、`model_error:*`），或 `agent_timeout`、`agent_error`、`verify_failed`、`verify_timeout`、阶段错误；验证退出码、超时标记和输出单独保留。不自动推断“上下文丢失”“未定位根因”等主观分类。
- 不估算金额，待有已核实的模型单价和适用口径再加入。

报告不保存 Config/API key；JSON 会过滤实际 key 与 `sk-` 形式的凭据。原始会话和工作区用于本地排障，可能含任务及工具输出，不应直接提交或公开。

## 字段

| 字段 | 说明 |
| --- | --- |
| `id` | 唯一编号，建议 `序号-简短描述` |
| `fixture` | `evals/fixtures/` 下的目录名，评测时复制一份再跑，别污染原件 |
| `prompt` | 给 agent 的任务描述，写成真实用户会说的话 |
| `verify_command` | 独立判定命令，需 Agent 正常完成且退出码 0 才通过 |
| `max_steps` | 主循环步数上限，默认 20 |
| `timeout_sec` | Agent 执行时限，默认 300 秒；取消时仍等待工具和会话写入清理 |
| `verify_timeout_sec` | 验证命令时限，默认 30 秒 |
| `notes` | 出题人备注：考什么、怎么算通过 |

## 难度分级

后续按真实需求扩充，覆盖以下类型；当前不承诺任务数量：

1. **单文件修 bug**：一个函数写错，测试已存在
2. **加小功能**：新增函数 / 新增接口，测试可能要先补
3. **跨文件重构**：改签名、抽公共模块，涉及 3 个以上文件

## 出题纪律

- 判定必须可执行，不允许"看起来对"这种标准
- 每条任务都要有唯一确定的解，否则测的是运气
- 失败要能归类，归类结果直接进 README 的表格
