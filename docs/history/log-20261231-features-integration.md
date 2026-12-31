# 第一批功能并行开发与初次联调

2026-12-31 · macOS · Python 3.12.16 · 本地开发快照，待审核

从[共同方案](../design/features-integration.md)提交 `7a83d18ddb530c9c421e340a6652d93a868f90cb` 启动四个工作树。每条功能分支对应一个独立聊天。主联调在 `codex/features-integration` 维护公共入口和交叉验证。三项功能都在开发，工作流与定时调度尚未启动。

| 任务 | 分支 | 初次真实 API 验证范围 | 通过 |
| --- | --- | --- | --- |
| LOCAL-02.4 | `codex/feat-agents` | 两名只读成员的请求重叠、按声明顺序交付、重开和整组停止 | 2 |
| MEM-01.1、MEM-01.2 | `codex/feat-memory` | 拒绝与确认、跨会话召回、项目隔离、替换、撤权与遗忘 | 1 |
| KB-01.1、KB-01.2 | `codex/feat-knowledge` | 一次确认发送，核对问题、授权片段和来源行号，排除混入的文档指令 | 1 |

以上为三条分支各自的实测记录，分别见各工作树同日台账 09、10、11。各自使用临时项目，未向模型发送实际项目内容。

## 集成树的改动

- 普通和全屏 Chat 共用 [项目命令分发](../../src/coding_agent/cli/chat.py)。两个命令独立加载，缺少模块时给出本地提示。拒绝排队、停止状态、受限子会话和多行输入，不将其按普通消息发送。确认状态按会话和模块隔离，输错确认码保留临时索引。
- 用户在前台开启自动建议后，只对正常结束的普通输入尝试提取候选。写入仍需确认。[发送入口](../../src/coding_agent/harness/runner.py)在原插件决策通过后复核已组装的项目记忆。另一会话在组装后删除笔记时，阻止该请求。
- 临时副本按集成、Agents、Memory、Knowledge 的顺序应用未提交的源码和测试改动。三个共用文件 `cli/chat.py`、`cli/run_input.py`、`core/builtin_commands.py` 均通过补丁检查。副本不改变任何分支。

## 验证与限制

集成树单独运行 87 通过、5 跳过，其中 3 项需要其他分支的实现，2 项需要真实 API。联合副本扩大回归时，默认收集遇到同名测试，切换 importlib 模式又影响旧测试的平级导入。给三个新测试目录各加包标记后，保留默认收集方式。

联合副本在 240 列下运行下列离线回归，300 通过、7 跳过。基线的旧插件诊断断言在 80 列换行时失败，另见主目录 FIX-166。未修改这条断言。

```sh
COLUMNS=240 AGENT_API_KEY='' uv run --offline --no-sync python -m pytest -q -rs \
  tests/architecture/test_dependencies.py \
  tests/coding_agent/builtin/test_{review_memory,plan_todo,groups}.py \
  tests/coding_agent/features/subagent/test_{roles,service,role_recovery}.py \
  tests/coding_agent/features/{agents,memory,knowledge} \
  tests/coding_agent/test_{plugin_commands,chat,project_commands,agents_live,child_limits,tool_layer}.py \
  tests/coding_agent/plugin_runtime/test_storage.py tests/coding_agent/prompts/test_assembly.py
```

离线跳过的 7 项包含表中 4 项。另 3 项在临时联合副本单独调用真实 API，均通过。

1. [父会话本地检索与项目记忆](../../tests/coding_agent/test_project_commands.py)使用合成文档，检索标记只出现在本地展示，未进入后续主模型请求或历史。单次普通请求完成后产生候选，拒绝后记忆为空。
2. [连续追问与重开](../../tests/coding_agent/test_chat.py)在合成项目内保留原对话并完成两次编辑。
3. 同一文件的中断测试覆盖真实模型流和指定 Bash 任务的停止与返回输入。

这些检查来自不同时间点的开发快照。功能代码尚未提交或合并。待核对各分支最终改动、手册和权限边界，在固定版本复验。未跑全仓回归、Linux 或 Windows。
