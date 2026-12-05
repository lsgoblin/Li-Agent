# EXT-03.2 返修：内建命令保留集与事件副本隔离

- 日期：2026-12-05 / Asia/Shanghai。关联任务：EXT-03.2 返修（日任务 `20261205-01`，承接 `20261204-05` 的独立审核 REWORK）。基线：本地 `main` `b2474d677f65dce51709c054b1049d82d446a982` / tree `7cd6d3708e3edc7aee2722137cfb33c87a4267a4`。被返修对象：60,350 B 补丁，SHA-256 `c67903f18b6144716e71c8fedf71ea538a4f36125b2ab9bb17de530dc1f93497`，tree `e84bae571ffeb13624ebe885f4ed7dd4e3e30723`。
- 审核结论：coding-agent-17 独立只读审核 **REWORK**，阻断 B1 + 非阻断 N1/N2。证据 `D:/temp/li-independent-dec04-05-ext032-verify/evidence/SUMMARY.md`。N2（审批后继续执行的 Bash 事件不经扩展 hook）只观察，不扩范围。
- B1 修复：内建命令名称抽到 `coding_agent/core/builtin_commands.py` 作为唯一来源；chat 与 app 共用 `COMMAND_NAMES`。扩展保留名在注册入口统一为去掉前导 `/` 的小写名称，`register_command` 也按同一规则比较。chat 启动/`/reload`/`/new`/`/open`、`run`/`resume` 执行、压缩与分支摘要加载点都传入同一保留集合。冲突时丢弃本次扩展全部能力并产生明确诊断。
- N1 修复：`ExtensionRuntime.emit` 为每个 hook 传入 `replace(event, data=deepcopy(event.data))` 的独立副本；hook 改写 `data` 不影响外层 `RunEvent`、其他 hook 或 UI/JSONL/RPC 观察者。hook 顺序、事件字段、`CancelledError` 传播与失败停用语义不变。
- 验证：新增 5 项定向覆盖真实 `COMMANDS` 冲突、chat/run 入口零残留与内建 `/help` 正常、hook 副本隔离、真实观察者对照；扩展相邻宽定向 64 通过 / 8 跳过；副本自身 `src` 串行离线全量 **906 通过 / 59 跳过**（12-04 基线 901 + 新增 5）。原审探针红→绿：`register_command('help'/'model'/'exit'/'reload')` 由 ACCEPTED 变 REJECTED，外层观察者不再看到注入；补充真实 `run_task` 探针确认冲突扩展工具未进入请求、无激活日志、诊断可见且运行正常结束。
- 未覆盖：N2 仅观察；完整扩展代码热重载、可执行包管理/远程安装、非 Windows 联验、真实外部模型与视觉端点、异步生命周期回调仍不在本轮范围。扩展仍是用户显式授信的宿主代码，不提供沙箱。
- 交付状态：实现与文档完成，待独立复审；未提交、未合并、未推送、无 PR。契约见[可执行项目扩展](../spec/context.md#可执行项目扩展)，事件补充见[运行事件协议](../spec/runtime-events.md)。
