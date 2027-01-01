# 功能模块解耦设计基线

2026-12-30，`codex/architecture-subagent` 分支，源码基线 `cd5f6c5`。围绕 EXT-03、HAR-01、HAR-06、LOCAL-02 和 SES-01 整理[边界提案](../design/module-boundaries.md)和[决策记录 D31](../design/decisions.md)。只调整文档。以下结果用于与后续实现对照，不代表迁移完成。

## 静态依赖

复用 [test_dependencies.py](../../tests/architecture/test_dependencies.py) 的 `graph` 和 `reachable`。按模块去重解析 `src/**/*.py`，包初始化文件归于包名，计入相对导入和函数内静态导入。排除自身及无法映射到源码的目标。共 158 个模块、535 条直接依赖。`app.py` 和 `cli/chat.py` 各有 41 个直接依赖目标。

对每个可以沿导入路径返回自身的模块，收集它能抵达且也能抵达它的所有模块。按成员集合去重，得到三组循环。

| 相互可达的模块，省略 `coding_agent.` | 形成循环的依赖 |
| --- | --- |
| `cli.render`、`cli.transcript`、`cli.edit_diff` | 渲染器使用 transcript，transcript 和 diff 又从渲染器获取格式化函数 |
| `core.file_references`、`core.safety`、`core.skill_message` | 文件引用使用安全策略，策略还原用户原始输入，技能消息再从文件引用模块取剥离函数 |
| `core.skills`、`core.skill_settings` | 扫描读取设置，设置解析从扫描模块引入 `SkillDiagnostic` |

已核对的架构测试限制顶层依赖方向、部分模块循环、静态发现及功能模块公开入口。没有覆盖所有模块的环、隐式写权限或动态导入。上述统计不表示每次启动时实际加载的模块数。

## 离线基线

macOS、Python 3.12.16，使用项目虚拟环境和独立临时工作目录、用户目录，不载入项目凭据。以下为两组不重叠的测试文件，路径相对 `tests/`。

| 范围 | 文件 | 结果 |
| --- | --- | --- |
| 架构与应用 | `architecture/test_dependencies.py`、`coding_agent/builtin/test_plan_todo.py`、`coding_agent/builtin/test_review_memory.py`、`coding_agent/test_plugin_commands.py`、`coding_agent/harness/test_execution.py`、`coding_agent/features/subagent/test_service.py`、`coding_agent/features/subagent/test_reuse_recovery.py` | 67 通过 |
| 会话与审批 | `coding_agent/test_session_snapshots.py`、`coding_agent/test_session_recovery.py`、`coding_agent/test_approval.py`、`coding_agent/test_parallel_tools.py`、`coding_agent/plugin_runtime/test_storage.py` | 初次 60 通过、7 失败、2 跳过。短路径复测 67 通过、2 跳过 |

第二组的 7 项失败均位于[审批菜单测试](../../tests/coding_agent/test_approval.py)的工作目录整行匹配。测试终端为 80 列，首次隔离临时目录的路径加标题超过一行。使用独立的短临时目录并将 pytest 的 `--basetemp` 设在该目录下再跑同组，未修改测试或断言。这个结果只覆盖原测试要求的单行路径。

最终合计 134 通过、2 项真实模型审批接续测试因未配置凭据跳过。未请求真实模型，未运行全量测试、跨平台验收或目标架构的新增检查。文档未提交。
