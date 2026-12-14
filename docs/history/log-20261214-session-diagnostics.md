# 2026-12-14 会话诊断与检查证据

关联 [Issue #22](https://github.com/lsgoblin/Li-Agent/issues/22)、SES-05.1、MOD-06.2、RUN-03.1。基于 main 的 9a3b001 和工作区既有改动开发，用户审核通过，提交见 Git 历史。

在主请求诊断中补充裁剪前后范围、估算来源、自动摘要输入规模与处理阶段。回放时关联原有用量、审批日志和工具结果，在 diagnose、show 和 /session 中显示。字段见[事件契约](../spec/runtime-events.md)，使用限制见[手册](../product/manual.md)。

## 验收

- 在 macOS 上运行 coding_agent 下的 diagnostics、summary_context、approval、session*、model_metrics、context*、usage_sse 测试文件，使用 `-k 'not live'`。默认临时路径过长导致审批菜单换行，7 项连续文本断言失败。改用独立短路径 `--basetemp=$(mktemp -d /tmp/li.XXXX)` 复测，最终 281 项通过，4 项 Windows 按句柄删除测试跳过，13 项 live 用例未选入该组。
- 脱敏 JSONL 导出后导入，复原 5→3 条消息、被移除的第 2 组、摘要本地超预算、pytest 非零退出和后续写入待核验。验证重复调用 ID、旧记录、无用量、非法字段和审批后结果。流错误与长序列回退用离线记录检查展示。
- 单独运行 3 个真实 API 用例，均通过。test_live_diagnostics_match_real_model_and_saved_context 核对诊断和快照，test_live_summary_cache_and_incremental_source 核对应用摘要与增量来源，test_live_cli_run_pause_resume_and_show 核对恢复后编辑仅执行一次、请求条数及输入输出累计量。
- 未执行全仓测试、真实端点故障注入或 1M 边界探测。未形成主请求时没有该次 context_trace。命令识别仅提供检查线索，无法自动判定业务验收是否齐全。
